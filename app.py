"""光伏外贸获客 Agent —— Flask 单机应用（界面为主 + 后台 Agent 定时跑，本地 127.0.0.1）。"""
import json
import os
import re
import socket
import threading
import time
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_file

import db
from services import agent, ai_client, crawler, importer, jobs, scheduler, search_client

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AI_PRESETS = {
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "models": ["gpt-4o-mini", "gpt-4.1-mini"]},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com", "models": ["deepseek-chat"]},
    "qwen": {"label": "通义千问（兼容模式）", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "models": ["qwen-plus", "qwen-max"]},
    "doubao": {"label": "豆包（火山方舟）", "base_url": "https://ark.cn-beijing.volces.com/api/v3", "models": ["doubao-seed-1-6-250615"]},
    "custom": {"label": "其他 OpenAI 兼容服务", "base_url": "", "models": []},
}
SEARCH_PRESETS = {
    "serper": {"label": "Serper（Google 结果，性价比高）", "url": "https://serper.dev"},
    "serpapi": {"label": "SerpAPI（Google 结果）", "url": "https://serpapi.com"},
    "google_cse": {"label": "Google Custom Search（需 Key + cx）", "url": "https://programmablesearchengine.google.com"},
    "bing": {"label": "Bing Web Search API", "url": "https://portal.azure.com"},
}
SECRET_KEYS = ("ai_api_key", "search_api_key")
APP_VERSION = "2026.12.27-agent.2"
APP_STARTED_AT = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _seed_default_agent_task():
    """首次启动时给一个可用的示例任务（默认不启用，避免打扰）。"""
    conn = db.get_conn()
    try:
        if conn.execute("SELECT COUNT(*) AS c FROM agent_tasks").fetchone()["c"]:
            return
        conn.execute(
            "INSERT INTO agent_tasks (name, keywords, markets, goal, max_steps, enabled, schedule_mode, "
            "interval_minutes, daily_time, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("光伏渠道线索日更", "solar panel distributor, solar mounting system supplier",
             "德国,美国,西班牙", "寻找当地光伏经销商 / EPC / 安装商，补充待审核线索",
             15, 0, "daily", 60, "08:00", db.now_str(), db.now_str()),
        )
        conn.commit()
    finally:
        conn.close()


def create_app():
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
    app.config["JSON_AS_ASCII"] = False
    db.init_db()
    jobs.reset_stale_jobs()
    agent.reset_stale_runs()
    _seed_default_agent_task()
    if os.environ.get("CRM_NO_SCHEDULER") != "1":
        scheduler.start_scheduler()

    # ---------- 通用 ----------
    def body():
        return request.get_json(silent=True) or {}

    def fail(message, status=400):
        return jsonify({"ok": False, "error": message}), status

    def to_int(value, default=0):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def company_filters(args):
        where, params = [], []
        q = (args.get("q") or "").strip()
        if q:
            like = f"%{q}%"
            where.append("(name LIKE ? OR website LIKE ? OR email LIKE ? OR main_products LIKE ? OR tags LIKE ? OR country LIKE ?)")
            params.extend([like] * 6)
        if args.get("status") and args.get("status") != "all":
            where.append("status = ?")
            params.append(args["status"])
        if args.get("country"):
            where.append("country = ?")
            params.append(args["country"])
        if args.get("tag"):
            where.append("tags LIKE ?")
            params.append(f"%{args['tag']}%")
        if args.get("source"):
            where.append("source_channel = ?")
            params.append(args["source"])
        if args.get("min_score"):
            where.append("ai_score IS NOT NULL AND ai_score >= ?")
            params.append(to_int(args["min_score"]))
        if args.get("max_score"):
            where.append("ai_score IS NOT NULL AND ai_score <= ?")
            params.append(to_int(args["max_score"]))
        if args.get("unscored") == "1":
            where.append("ai_score IS NULL")
        if args.get("followup") == "today":
            where.append("next_follow_up = ?")
            params.append(db.today_str())
        elif args.get("followup") == "overdue":
            where.append("next_follow_up <> '' AND next_follow_up < ?")
            params.append(db.today_str())
        ids = (args.get("ids") or "").strip()
        if ids:
            id_list = [to_int(i) for i in ids.split(",") if i.strip().isdigit()]
            if id_list:
                where.append("id IN (" + ",".join("?" for _ in id_list) + ")")
                params.extend(id_list)
        return where, params

    order_map = {
        "created_desc": "created_at DESC, id DESC",
        "created_asc": "created_at ASC, id ASC",
        "score_desc": "ai_score IS NULL, ai_score DESC, id DESC",
        "score_asc": "ai_score IS NULL, ai_score ASC, id DESC",
        "followup_asc": "next_follow_up = '', next_follow_up ASC, id DESC",
        "name_asc": "name ASC",
    }

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/meta")
    def meta():
        conn = db.get_conn()
        try:
            settings = db.get_settings(conn)
            countries = [row["country"] for row in conn.execute(
                "SELECT DISTINCT country FROM companies WHERE country <> '' ORDER BY country"
            )]
            tags = []
            for row in conn.execute("SELECT tags FROM companies WHERE tags <> ''"):
                for tag in re.split(r"[,，;；]", row["tags"]):
                    tag = tag.strip()
                    if tag and tag not in tags:
                        tags.append(tag)
            db.sync_followup_todos(conn)
            todo_counts = {item: 0 for item in db.TODO_TYPES}
            for row in conn.execute(
                "SELECT todo_type, COUNT(*) AS c FROM todos WHERE status = 'pending' GROUP BY todo_type"
            ):
                todo_counts[row["todo_type"]] = row["c"]
            return jsonify({
                "ok": True,
                "statuses": db.STATUSES,
                "company_types": db.COMPANY_TYPES,
                "sources": db.SOURCES,
                "deal_stages": db.DEAL_STAGES,
                "activity_types": db.ACTIVITY_TYPES,
                "countries": countries,
                "tags": tags[:60],
                "has_ai_key": bool((settings.get("ai_api_key") or "").strip()),
                "has_search_key": bool((settings.get("search_api_key") or "").strip()),
                "ai_provider": settings.get("ai_provider"),
                "ai_model": settings.get("ai_model"),
                "search_provider": settings.get("search_provider"),
                "ai_presets": AI_PRESETS,
                "search_presets": SEARCH_PRESETS,
                "todo_counts": todo_counts,
                "todo_type_labels": db.TODO_TYPE_LABELS,
                "todo_status_labels": db.TODO_STATUS_LABELS,
                "scheduler_ready": scheduler.APS_OK,
                "app_version": APP_VERSION,
                "app_started_at": APP_STARTED_AT,
                "pid": os.getpid(),
            })
        finally:
            conn.close()

    # ---------- 设置 ----------
    @app.get("/api/settings")
    def get_settings_api():
        conn = db.get_conn()
        try:
            settings = db.get_settings(conn)
            out = {k: v for k, v in settings.items() if k not in SECRET_KEYS}
            out["ai_api_key_set"] = bool((settings.get("ai_api_key") or "").strip())
            out["search_api_key_set"] = bool((settings.get("search_api_key") or "").strip())
            return jsonify({"ok": True, "settings": out})
        finally:
            conn.close()

    @app.put("/api/settings")
    def save_settings_api():
        data = body()
        conn = db.get_conn()
        try:
            values = {}
            for key in list(db.DEFAULT_SETTINGS.keys()):
                if key not in data:
                    continue
                value = data[key]
                if key in SECRET_KEYS:
                    if value == "__clear__":
                        values[key] = ""
                    elif str(value or "").strip():
                        values[key] = str(value).strip()
                    continue
                values[key] = str(value).strip() if value is not None else ""
            db.save_settings(conn, values)
            if values.get("crawl_respect_robots") is None:
                pass
            return jsonify({"ok": True, "message": "设置已保存"})
        finally:
            conn.close()

    @app.post("/api/settings/test-ai")
    def test_ai_api():
        data = body()
        overrides = {key: data.get(key) for key in ("provider", "base_url", "model", "api_key")}
        result = jobs.test_ai(overrides)
        return jsonify({"ok": result.get("ok", False), "message": result.get("message", "")})

    @app.post("/api/settings/test-search")
    def test_search_api():
        data = body()
        overrides = {
            "search_provider": data.get("search_provider"),
            "search_api_key": data.get("search_api_key"),
            "search_cx": data.get("search_cx"),
        }
        conn = db.get_conn()
        try:
            result = search_client.test_search(conn, overrides)
            return jsonify(result)
        except search_client.SearchError as exc:
            return jsonify({"ok": False, "message": str(exc)})
        finally:
            conn.close()

    # ---------- 看板 ----------
    @app.get("/api/dashboard")
    def dashboard():
        conn = db.get_conn()
        try:
            today = db.today_str()
            monday = (datetime.now() - timedelta(days=datetime.now().weekday())).strftime("%Y-%m-%d 00:00:00")
            status_counts = {status: 0 for status in db.STATUSES}
            for row in conn.execute("SELECT status, COUNT(*) AS c FROM companies GROUP BY status"):
                status_counts[row["status"]] = row["c"]
            total = conn.execute("SELECT COUNT(*) AS c FROM companies").fetchone()["c"]
            week_new = conn.execute(
                "SELECT COUNT(*) AS c FROM companies WHERE created_at >= ?", (monday,)
            ).fetchone()["c"]
            scored = conn.execute("SELECT COUNT(*) AS c, AVG(ai_score) AS a FROM companies WHERE ai_score IS NOT NULL").fetchone()
            buckets = [
                ("80-100 高优先级", "ai_score >= 80"),
                ("60-79 值得跟进", "ai_score >= 60 AND ai_score < 80"),
                ("40-59 待核实", "ai_score >= 40 AND ai_score < 60"),
                ("0-39 低相关", "ai_score < 40"),
            ]
            score_buckets = [
                {"label": label, "count": conn.execute(f"SELECT COUNT(*) AS c FROM companies WHERE {cond}").fetchone()["c"]}
                for label, cond in buckets
            ]
            sources = [dict(row) for row in conn.execute(
                "SELECT source_channel AS source, COUNT(*) AS count FROM companies GROUP BY source_channel ORDER BY count DESC"
            )]
            follow_cols = "id, name, country, status, ai_score, email, phone, next_follow_up, tags"
            today_rows = [dict(r) for r in conn.execute(
                f"SELECT {follow_cols} FROM companies WHERE next_follow_up = ? AND status NOT IN ('成交','无效') "
                "ORDER BY ai_score IS NULL, ai_score DESC LIMIT 20", (today,)
            )]
            overdue_rows = [dict(r) for r in conn.execute(
                f"SELECT {follow_cols} FROM companies WHERE next_follow_up <> '' AND next_follow_up < ? "
                "AND status NOT IN ('成交','无效') ORDER BY next_follow_up ASC LIMIT 20", (today,)
            )]
            today_count = conn.execute(
                "SELECT COUNT(*) AS c FROM companies WHERE next_follow_up = ? AND status NOT IN ('成交','无效')", (today,)
            ).fetchone()["c"]
            overdue_count = conn.execute(
                "SELECT COUNT(*) AS c FROM companies WHERE next_follow_up <> '' AND next_follow_up < ? "
                "AND status NOT IN ('成交','无效')", (today,)
            ).fetchone()["c"]
            recent = [dict(r) for r in conn.execute(
                "SELECT id, name, country, status, ai_score, source_channel, created_at FROM companies "
                "ORDER BY created_at DESC, id DESC LIMIT 6"
            )]
            open_deals = conn.execute(
                "SELECT COUNT(*) AS c, COALESCE(SUM(amount), 0) AS s FROM deals WHERE stage NOT IN ('赢单','丢单')"
            ).fetchone()
            db.sync_followup_todos(conn)
            todo_counts = {item: 0 for item in db.TODO_TYPES}
            for row in conn.execute(
                "SELECT todo_type, COUNT(*) AS c FROM todos WHERE status = 'pending' GROUP BY todo_type"
            ):
                todo_counts[row["todo_type"]] = row["c"]
            todo_status = {"pending": 0, "accepted": 0, "ignored": 0}
            for row in conn.execute("SELECT status, COUNT(*) AS c FROM todos GROUP BY status"):
                todo_status[row["status"]] = row["c"]
            week_leads = conn.execute(
                "SELECT COUNT(*) AS c FROM todos WHERE todo_type = 'lead' AND created_at >= ?", (monday,)
            ).fetchone()["c"]
            handled = conn.execute(
                "SELECT SUM(CASE WHEN status='accepted' THEN 1 ELSE 0 END) AS a, "
                "SUM(CASE WHEN status='ignored' THEN 1 ELSE 0 END) AS i FROM todos "
                "WHERE todo_type IN ('lead','email')"
            ).fetchone()
            accepted = handled["a"] or 0
            ignored = handled["i"] or 0
            accept_rate = round(accepted * 100.0 / (accepted + ignored), 1) if (accepted + ignored) else None
            runs_week = conn.execute(
                "SELECT COUNT(*) AS c FROM agent_runs WHERE created_at >= ?", (monday,)
            ).fetchone()["c"]
            last_run_row = conn.execute(
                "SELECT id, task_name, status, mode, todos_created, summary, created_at, finished_at "
                "FROM agent_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            running_runs = conn.execute(
                "SELECT COUNT(*) AS c FROM agent_runs WHERE status = '运行中'"
            ).fetchone()["c"]
            return jsonify({
                "ok": True,
                "total": total,
                "week_new": week_new,
                "avg_score": round(scored["a"], 1) if scored["a"] is not None else None,
                "scored": scored["c"],
                "status_counts": status_counts,
                "funnel": [{"status": s, "count": status_counts.get(s, 0)} for s in db.STATUSES],
                "score_buckets": score_buckets,
                "sources": sources,
                "today": today_rows,
                "overdue": overdue_rows,
                "today_count": today_count,
                "overdue_count": overdue_count,
                "recent": recent,
                "open_deals": open_deals["c"],
                "open_deal_amount": open_deals["s"],
                "todo_counts": todo_counts,
                "todo_status": todo_status,
                "week_new_leads": week_leads,
                "accepted_count": accepted,
                "ignored_count": ignored,
                "accept_rate": accept_rate,
                "runs_week": runs_week,
                "last_run": dict(last_run_row) if last_run_row else None,
                "running_runs": running_runs,
            })
        finally:
            conn.close()

    @app.get("/api/summary")
    def summary():
        conn = db.get_conn()
        try:
            today = db.today_str()
            today_count = conn.execute(
                "SELECT COUNT(*) AS c FROM companies WHERE next_follow_up = ? AND status NOT IN ('成交','无效')", (today,)
            ).fetchone()["c"]
            overdue_count = conn.execute(
                "SELECT COUNT(*) AS c FROM companies WHERE next_follow_up <> '' AND next_follow_up < ? "
                "AND status NOT IN ('成交','无效')", (today,)
            ).fetchone()["c"]
            total = conn.execute("SELECT COUNT(*) AS c FROM companies").fetchone()["c"]
            new_count = conn.execute("SELECT COUNT(*) AS c FROM companies WHERE status = '新线索'").fetchone()["c"]
            return jsonify({
                "ok": True, "today_count": today_count, "overdue_count": overdue_count,
                "total": total, "new_count": new_count,
            })
        finally:
            conn.close()

    # ---------- 公司 ----------
    @app.get("/api/companies")
    def list_companies():
        conn = db.get_conn()
        try:
            where, params = company_filters(request.args)
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute(f"SELECT COUNT(*) AS c FROM companies {where_sql}", params).fetchone()["c"]
            sort = order_map.get(request.args.get("sort", "created_desc"), order_map["created_desc"])
            limit = max(1, min(200, to_int(request.args.get("limit"), 20)))
            offset = max(0, to_int(request.args.get("offset"), 0))
            rows = [dict(r) for r in conn.execute(
                f"SELECT * FROM companies {where_sql} ORDER BY {sort} LIMIT ? OFFSET ?",
                params + [limit, offset],
            )]
            return jsonify({"ok": True, "items": rows, "total": total, "limit": limit, "offset": offset})
        finally:
            conn.close()

    @app.post("/api/companies")
    def create_company():
        data = body()
        if not (data.get("name") or "").strip():
            return fail("公司名称不能为空")
        conn = db.get_conn()
        try:
            company_id, created = db.upsert_company(conn, data)
            return jsonify({
                "ok": True, "id": company_id, "duplicate": not created,
                "message": "已新建公司" if created else "已存在同名或同域名公司，已合并空白信息",
            })
        except ValueError as exc:
            return fail(str(exc))
        finally:
            conn.close()

    @app.get("/api/companies/<int:company_id>")
    def company_detail(company_id):
        conn = db.get_conn()
        try:
            company = db.get_company(conn, company_id)
            if not company:
                return fail("公司不存在", 404)
            contacts = [dict(r) for r in conn.execute(
                "SELECT * FROM contacts WHERE company_id = ? ORDER BY id ASC", (company_id,)
            )]
            deals = [dict(r) for r in conn.execute(
                "SELECT * FROM deals WHERE company_id = ? ORDER BY id DESC", (company_id,)
            )]
            activities = [dict(r) for r in conn.execute(
                "SELECT * FROM activities WHERE company_id = ? ORDER BY created_at DESC, id DESC", (company_id,)
            )]
            return jsonify({"ok": True, "company": company, "contacts": contacts, "deals": deals, "activities": activities})
        finally:
            conn.close()

    @app.put("/api/companies/<int:company_id>")
    def update_company_api(company_id):
        data = body()
        conn = db.get_conn()
        try:
            if not db.get_company(conn, company_id):
                return fail("公司不存在", 404)
            db.update_company(conn, company_id, data)
            return jsonify({"ok": True, "company": db.get_company(conn, company_id)})
        finally:
            conn.close()

    @app.delete("/api/companies/<int:company_id>")
    def delete_company(company_id):
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM contacts WHERE company_id = ?", (company_id,))
            conn.execute("DELETE FROM deals WHERE company_id = ?", (company_id,))
            conn.execute("DELETE FROM activities WHERE company_id = ?", (company_id,))
            conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    @app.post("/api/companies/<int:company_id>/score")
    def score_company_api(company_id):
        conn = db.get_conn()
        try:
            company = db.get_company(conn, company_id)
            if not company:
                return fail("公司不存在", 404)
            result, mode, message = ai_client.score_company(conn, company)
            db.update_company(conn, company_id, {
                "ai_score": result["score"],
                "ai_reasons": json.dumps(result["reasons"], ensure_ascii=False),
                "ai_pitch": result["pitch"],
                "ai_summary": result["summary"],
                "ai_scored_at": db.now_str(),
                "ai_mode": mode,
                **({"company_type": result["company_type"]} if result["company_type"] != "未知" else {}),
            })
            return jsonify({
                "ok": True, "mode": mode, "message": message,
                "company": db.get_company(conn, company_id),
            })
        finally:
            conn.close()

    @app.post("/api/companies/<int:company_id>/crawl")
    def crawl_company_api(company_id):
        conn = db.get_conn()
        try:
            company = db.get_company(conn, company_id)
            if not company:
                return fail("公司不存在", 404)
            if not company.get("website"):
                return fail("该公司没有官网地址，无法深挖")
            settings = db.get_settings(conn)
            result = crawler.crawl_site(company["website"], settings)
            updates = {
                "crawled_at": db.now_str(),
                "crawl_pages": json.dumps(result.get("pages", []), ensure_ascii=False),
            }
            if result.get("ok"):
                updates["crawl_text"] = result.get("text", "")
                if result.get("website"):
                    updates["website"] = result["website"]
                if result.get("emails") and not (company.get("email") or "").strip():
                    updates["email"] = result["emails"][0]
                if result.get("phones") and not (company.get("phone") or "").strip():
                    updates["phone"] = result["phones"][0]
                if result.get("address") and not (company.get("address") or "").strip():
                    updates["address"] = result["address"]
                if result.get("description") and not (company.get("main_products") or "").strip():
                    updates["main_products"] = result["description"][:200]
            db.update_company(conn, company_id, updates)
            return jsonify({
                "ok": True,
                "crawl": result,
                "company": db.get_company(conn, company_id),
                "message": "抓取完成" if result.get("ok") else (result.get("error") or "抓取失败"),
            })
        finally:
            conn.close()

    @app.post("/api/companies/<int:company_id>/email")
    def email_api(company_id):
        data = body()
        conn = db.get_conn()
        try:
            company = db.get_company(conn, company_id)
            if not company:
                return fail("公司不存在", 404)
            result, mode, message = ai_client.generate_email(
                conn, company,
                template_type=data.get("template_type", "inquiry"),
                length=data.get("length", "medium"),
                tone=data.get("tone", "formal"),
                extra=(data.get("extra") or "").strip(),
            )
            return jsonify({"ok": True, "subject": result["subject"], "body": result["body"],
                            "mode": mode, "message": message})
        finally:
            conn.close()

    @app.post("/api/companies/score-batch")
    def score_batch():
        ids = body().get("ids") or []
        if not ids:
            return fail("请选择要评分的公司")
        job_id = jobs.start_score_job(ids)
        return jsonify({"ok": True, "job_id": job_id})

    @app.post("/api/companies/crawl-batch")
    def crawl_batch():
        data = body()
        ids = data.get("ids") or []
        if not ids:
            return fail("请选择要深挖的公司")
        job_id = jobs.start_crawl_job(ids, do_score=bool(data.get("score", True)))
        return jsonify({"ok": True, "job_id": job_id})

    # ---------- 获客 ----------
    @app.post("/api/prospects/search")
    def prospects_search():
        data = body()
        keyword = (data.get("keyword") or "").strip()
        if not keyword:
            return fail("请填写产品关键词")
        region = (data.get("region") or "").strip()
        channel = (data.get("channel") or "搜索").strip()
        job_id = jobs.start_search_job(keyword, region, channel, to_int(data.get("num"), 10))
        return jsonify({"ok": True, "job_id": job_id})

    @app.get("/api/jobs")
    def list_jobs():
        conn = db.get_conn()
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, job_type, keyword, region, channel, status, total, progress, found_count, "
                "added_count, skipped_count, error, duration_ms, created_at, finished_at "
                "FROM crawl_jobs ORDER BY id DESC LIMIT 30"
            )]
            return jsonify({"ok": True, "items": rows})
        finally:
            conn.close()

    @app.get("/api/jobs/<int:job_id>")
    def job_detail(job_id):
        conn = db.get_conn()
        try:
            row = conn.execute("SELECT * FROM crawl_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return fail("任务不存在", 404)
            job = dict(row)
            try:
                job["results"] = json.loads(job.pop("result_json") or "[]")
            except ValueError:
                job["results"] = []
            return jsonify({"ok": True, "job": job})
        finally:
            conn.close()

    @app.post("/api/prospects/urls")
    def prospects_urls():
        data = body()
        lines = data.get("urls") or []
        if isinstance(lines, str):
            lines = lines.splitlines()
        region = (data.get("region") or "").strip()
        created, skipped, failed = [], 0, []
        conn = db.get_conn()
        try:
            for raw in lines:
                line = (raw or "").strip()
                if not line:
                    continue
                match = re.search(r"(https?://[^\s,，]+|www\.[^\s,，]+|(?:[a-z0-9\-]+\.)+[a-z]{2,})", line, re.I)
                if not match:
                    failed.append(line)
                    continue
                url = match.group(0)
                rest = (line[:match.start()] + " " + line[match.end():]).strip(" ,，\t")
                website = db.normalize_website(url)
                domain = db.domain_of(website)
                if not domain:
                    failed.append(line)
                    continue
                name = rest or domain.split(".")[0].replace("-", " ").title()
                company_id, is_new = db.upsert_company(conn, {
                    "name": name,
                    "website": website,
                    "country": region,
                    "source_channel": "手动",
                    "source_keyword": "手动链接导入",
                })
                if is_new:
                    created.append({"id": company_id, "name": name, "website": website})
                else:
                    skipped += 1
            return jsonify({"ok": True, "created": created, "skipped": skipped, "failed": failed})
        finally:
            conn.close()

    # ---------- 导入导出 ----------
    @app.post("/api/import/preview")
    def import_preview():
        file = request.files.get("file")
        if not file or not file.filename:
            return fail("请选择要上传的 Excel / CSV 文件")
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in (".xlsx", ".xlsm", ".csv", ".txt", ".xls"):
            return fail("仅支持 .xlsx / .csv 文件")
        os.makedirs(db.UPLOAD_DIR, exist_ok=True)
        token = uuid.uuid4().hex + ext
        path = os.path.join(db.UPLOAD_DIR, token)
        file.save(path)
        try:
            headers, rows = importer.parse_file(path)
        except importer.ImportError_ as exc:
            try:
                os.remove(path)
            except OSError:
                pass
            return fail(str(exc))
        return jsonify({
            "ok": True,
            "token": token,
            "headers": headers,
            "preview": rows[:5],
            "total": len(rows),
            "suggested": importer.suggest_mapping(headers),
            "fields": [{"key": key, "label": label} for key, label, _ in importer.FIELD_DEFS],
        })

    @app.post("/api/import/run")
    def import_run():
        data = body()
        token = (data.get("token") or "").strip()
        if not re.match(r"^[a-f0-9]{32}\.(xlsx|xlsm|csv|txt|xls)$", token):
            return fail("导入文件标识无效，请重新上传")
        path = os.path.join(db.UPLOAD_DIR, token)
        if not os.path.exists(path):
            return fail("上传文件已过期，请重新上传")
        conn = db.get_conn()
        try:
            _headers, rows = importer.parse_file(path)
            result = importer.import_rows(
                conn, rows, data.get("mapping") or {},
                default_country=(data.get("default_country") or "").strip(),
            )
            return jsonify({"ok": True, **result})
        except importer.ImportError_ as exc:
            return fail(str(exc))
        finally:
            conn.close()

    @app.get("/api/export/companies.xlsx")
    def export_companies():
        conn = db.get_conn()
        try:
            where, params = company_filters(request.args)
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            rows = [dict(r) for r in conn.execute(
                f"SELECT * FROM companies {where_sql} ORDER BY ai_score IS NULL, ai_score DESC, id DESC", params
            )]
            stream = importer.build_companies_xlsx(rows)
            name = f"客户列表_{db.today_str()}.xlsx"
            return send_file(
                stream,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                as_attachment=True,
                download_name=name,
            )
        finally:
            conn.close()

    @app.get("/api/export/import-template.csv")
    def export_template():
        stream = io_bytes(importer.build_import_template_csv())
        return send_file(stream, mimetype="text/csv", as_attachment=True, download_name="客户导入模板.csv")

    # ---------- 联系人 ----------
    @app.post("/api/companies/<int:company_id>/contacts")
    def create_contact(company_id):
        data = body()
        conn = db.get_conn()
        try:
            if not db.get_company(conn, company_id):
                return fail("公司不存在", 404)
            cur = conn.execute(
                "INSERT INTO contacts (company_id, name, title, email, phone, linkedin, notes, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (company_id, (data.get("name") or "").strip(), (data.get("title") or "").strip(),
                 (data.get("email") or "").strip(), (data.get("phone") or "").strip(),
                 (data.get("linkedin") or "").strip(), (data.get("notes") or "").strip(), db.now_str()),
            )
            conn.commit()
            return jsonify({"ok": True, "id": cur.lastrowid})
        finally:
            conn.close()

    @app.put("/api/contacts/<int:contact_id>")
    def update_contact(contact_id):
        data = body()
        allowed = ["name", "title", "email", "phone", "linkedin", "notes"]
        updates = {k: data[k] for k in allowed if k in data}
        if not updates:
            return jsonify({"ok": True})
        conn = db.get_conn()
        try:
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE contacts SET {sets} WHERE id = ?", list(updates.values()) + [contact_id])
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    @app.delete("/api/contacts/<int:contact_id>")
    def delete_contact(contact_id):
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    # ---------- 商机 ----------
    @app.get("/api/deals")
    def list_deals():
        conn = db.get_conn()
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT d.*, c.name AS company_name FROM deals d LEFT JOIN companies c ON c.id = d.company_id "
                "ORDER BY d.id DESC"
            )]
            return jsonify({"ok": True, "items": rows})
        finally:
            conn.close()

    @app.post("/api/deals")
    def create_deal():
        data = body()
        if not (data.get("name") or "").strip():
            return fail("请填写商机名称")
        stage = data.get("stage") or "初步接洽"
        if stage not in db.DEAL_STAGES:
            stage = "初步接洽"
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO deals (name, company_id, amount, currency, stage, expected_close_date, "
                "win_reason, lost_reason, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ((data.get("name") or "").strip(), data.get("company_id") or None,
                 float(data.get("amount") or 0), data.get("currency") or "USD", stage,
                 data.get("expected_close_date") or "", data.get("win_reason") or "",
                 data.get("lost_reason") or "", data.get("notes") or "", db.now_str(), db.now_str()),
            )
            conn.commit()
            return jsonify({"ok": True, "id": cur.lastrowid})
        finally:
            conn.close()

    @app.put("/api/deals/<int:deal_id>")
    def update_deal(deal_id):
        data = body()
        allowed = ["name", "company_id", "amount", "currency", "stage", "expected_close_date",
                   "win_reason", "lost_reason", "notes"]
        updates = {k: data[k] for k in allowed if k in data}
        if "stage" in updates and updates["stage"] not in db.DEAL_STAGES:
            updates["stage"] = "初步接洽"
        if not updates:
            return jsonify({"ok": True})
        updates["updated_at"] = db.now_str()
        conn = db.get_conn()
        try:
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE deals SET {sets} WHERE id = ?", list(updates.values()) + [deal_id])
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    @app.delete("/api/deals/<int:deal_id>")
    def delete_deal(deal_id):
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM deals WHERE id = ?", (deal_id,))
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    # ---------- 跟进 ----------
    @app.get("/api/activities")
    def list_activities():
        conn = db.get_conn()
        try:
            where, params, order = [], [], "a.created_at DESC, a.id DESC"
            scope = request.args.get("scope", "all")
            today = db.today_str()
            if scope == "today":
                where.append("a.done = 0 AND a.next_follow_up = ?")
                params.append(today)
                order = "a.next_follow_up ASC, a.id DESC"
            elif scope == "overdue":
                where.append("a.done = 0 AND a.next_follow_up <> '' AND a.next_follow_up < ?")
                params.append(today)
                order = "a.next_follow_up ASC, a.id DESC"
            elif scope == "open":
                where.append("a.done = 0")
            elif scope == "done":
                where.append("a.done = 1")
            if request.args.get("company_id"):
                where.append("a.company_id = ?")
                params.append(to_int(request.args.get("company_id")))
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            rows = [dict(r) for r in conn.execute(
                f"SELECT a.*, c.name AS company_name, ct.name AS contact_name FROM activities a "
                f"LEFT JOIN companies c ON c.id = a.company_id "
                f"LEFT JOIN contacts ct ON ct.id = a.contact_id "
                f"{where_sql} ORDER BY {order} LIMIT 300",
                params,
            )]
            return jsonify({"ok": True, "items": rows})
        finally:
            conn.close()

    @app.post("/api/activities")
    def create_activity():
        data = body()
        content = (data.get("content") or "").strip()
        if not content:
            return fail("请填写跟进内容")
        act_type = data.get("type") or "其他"
        if act_type not in db.ACTIVITY_TYPES:
            act_type = "其他"
        company_id = data.get("company_id") or None
        next_follow = (data.get("next_follow_up") or "").strip()
        done = 1 if data.get("done") else 0
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO activities (company_id, contact_id, type, content, next_follow_up, done, created_at, done_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (company_id, data.get("contact_id") or None, act_type, content, next_follow,
                 done, db.now_str(), db.now_str() if done else ""),
            )
            if company_id:
                company = db.get_company(conn, int(company_id))
                if company:
                    updates = {"last_contact_at": db.now_str()}
                    if next_follow:
                        updates["next_follow_up"] = next_follow
                    if company["status"] == "新线索":
                        updates["status"] = "已联系"
                    db.update_company(conn, int(company_id), updates)
            conn.commit()
            return jsonify({"ok": True, "id": cur.lastrowid})
        finally:
            conn.close()

    @app.put("/api/activities/<int:activity_id>")
    def update_activity(activity_id):
        data = body()
        conn = db.get_conn()
        try:
            row = conn.execute("SELECT * FROM activities WHERE id = ?", (activity_id,)).fetchone()
            if not row:
                return fail("跟进记录不存在", 404)
            updates = {}
            for key in ("content", "next_follow_up", "contact_id"):
                if key in data:
                    updates[key] = data[key]
            if "type" in data:
                updates["type"] = data["type"] if data["type"] in db.ACTIVITY_TYPES else "其他"
            if "done" in data:
                done = 1 if data["done"] else 0
                updates["done"] = done
                updates["done_at"] = db.now_str() if done else ""
            if not updates:
                return jsonify({"ok": True})
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE activities SET {sets} WHERE id = ?", list(updates.values()) + [activity_id])
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    @app.delete("/api/activities/<int:activity_id>")
    def delete_activity(activity_id):
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM activities WHERE id = ?", (activity_id,))
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    # ---------- 邮件模板 ----------
    @app.get("/api/email-templates")
    def list_templates():
        conn = db.get_conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM email_templates ORDER BY id DESC")]
            return jsonify({"ok": True, "items": rows})
        finally:
            conn.close()

    @app.post("/api/email-templates")
    def create_template():
        data = body()
        if not (data.get("name") or "").strip():
            return fail("请填写模板名称")
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO email_templates (name, subject, body, template_type, created_at) VALUES (?, ?, ?, ?, ?)",
                ((data.get("name") or "").strip(), data.get("subject") or "", data.get("body") or "",
                 data.get("template_type") or "inquiry", db.now_str()),
            )
            conn.commit()
            return jsonify({"ok": True, "id": cur.lastrowid})
        finally:
            conn.close()

    @app.delete("/api/email-templates/<int:template_id>")
    def delete_template(template_id):
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM email_templates WHERE id = ?", (template_id,))
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    # ---------- 待办中心 ----------
    def todo_row(conn, todo_id):
        row = conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
        return dict(row) if row else None

    def accept_todo(conn, todo):
        ts = db.now_str()
        company_id = todo.get("company_id")
        if todo["todo_type"] == "lead":
            company_id, _created = db.upsert_company(conn, {
                "name": todo["company_name"],
                "website": todo["website"],
                "country": todo["country"],
                "company_type": todo["company_type"] or "未知",
                "main_products": todo["main_products"],
                "email": todo["email"],
                "phone": todo["phone"],
                "address": todo["address"],
                "source_channel": "Agent",
                "source_keyword": todo["source_keyword"],
                "notes": "来自待办中心审核（运行 #%s）" % (todo["agent_run_id"] or "-"),
            })
            updates = {"ai_mode": "agent", "ai_scored_at": ts}
            if todo["score"] is not None:
                updates["ai_score"] = todo["score"]
            if todo["reasons"]:
                updates["ai_reasons"] = todo["reasons"]
            if todo["pitch"]:
                updates["ai_pitch"] = todo["pitch"]
            db.update_company(conn, company_id, updates)
        elif todo["todo_type"] == "email":
            if not company_id:
                row = conn.execute(
                    "SELECT id FROM companies WHERE domain = ? LIMIT 1", (todo["domain"] or "___",)
                ).fetchone()
                company_id = row["id"] if row else None
            if not company_id:
                company_id, _created = db.upsert_company(conn, {
                    "name": todo["company_name"], "website": todo["website"],
                    "country": todo["country"], "company_type": todo["company_type"] or "未知",
                    "main_products": todo["main_products"], "email": todo["email"],
                    "phone": todo["phone"], "address": todo["address"],
                    "source_channel": "Agent", "source_keyword": todo["source_keyword"],
                    "notes": "由待确认开发信采纳进入客户库",
                })
                db.update_company(conn, company_id, {
                    "ai_mode": "agent", "ai_score": todo["score"],
                    "ai_reasons": todo["reasons"], "ai_pitch": todo["pitch"], "ai_scored_at": ts,
                })
            if company_id:
                conn.execute(
                    "INSERT INTO activities (company_id, type, content, done, created_at, done_at) "
                    "VALUES (?, '邮件', ?, 1, ?, ?)",
                    (company_id, "开发信草稿已确认（未自动发送）：\n" + (todo["email_subject"] or ""), ts, ts),
                )
        else:  # followup：确认已跟进，顺延 7 天
            nxt = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
            if company_id:
                company = db.get_company(conn, company_id)
                if company:
                    updates = {"next_follow_up": nxt}
                    if company["status"] == "新线索":
                        updates["status"] = "已联系"
                    db.update_company(conn, company_id, updates)
                    conn.execute(
                        "INSERT INTO activities (company_id, type, content, next_follow_up, done, created_at, done_at) "
                        "VALUES (?, '其他', ?, ?, 1, ?, ?)",
                        (company_id, "待办中心确认跟进完成", nxt, ts, ts),
                    )
        conn.execute(
            "UPDATE todos SET status = 'accepted', company_id = ?, acted_at = ?, updated_at = ? WHERE id = ?",
            (company_id, ts, ts, todo["id"]),
        )
        conn.commit()
        return company_id

    @app.get("/api/todos")
    def list_todos():
        conn = db.get_conn()
        try:
            db.sync_followup_todos(conn)
            todo_type = (request.args.get("type") or "all").strip()
            status = (request.args.get("status") or "pending").strip()
            where, params = [], []
            if todo_type in db.TODO_TYPES:
                where.append("todo_type = ?")
                params.append(todo_type)
            if status == "handled":
                where.append("status IN ('accepted','ignored')")
            elif status in db.TODO_STATUS_LABELS:
                where.append("status = ?")
                params.append(status)
            q = (request.args.get("q") or "").strip()
            if q:
                like = f"%{q}%"
                where.append("(company_name LIKE ? OR country LIKE ? OR main_products LIKE ? OR email LIKE ?)")
                params.extend([like] * 4)
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            total = conn.execute(f"SELECT COUNT(*) AS c FROM todos {where_sql}", params).fetchone()["c"]
            if status == "handled":
                order = "acted_at DESC, id DESC"
            elif todo_type == "followup":
                order = "id ASC"
            else:
                order = "score IS NULL, score DESC, id DESC"
            limit = max(1, min(200, to_int(request.args.get("limit"), 50)))
            offset = max(0, to_int(request.args.get("offset"), 0))
            items = [dict(row) for row in conn.execute(
                f"SELECT * FROM todos {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
                params + [limit, offset],
            )]
            counts = {item: 0 for item in db.TODO_TYPES}
            for row in conn.execute(
                "SELECT todo_type, COUNT(*) AS c FROM todos WHERE status = 'pending' GROUP BY todo_type"
            ):
                counts[row["todo_type"]] = row["c"]
            handled = conn.execute(
                "SELECT SUM(CASE WHEN status='accepted' THEN 1 ELSE 0 END) AS a, "
                "SUM(CASE WHEN status='ignored' THEN 1 ELSE 0 END) AS i FROM todos"
            ).fetchone()
            return jsonify({
                "ok": True, "items": items, "total": total, "limit": limit, "offset": offset,
                "counts": counts, "pending_total": sum(counts.values()),
                "accepted": handled["a"] or 0, "ignored": handled["i"] or 0,
            })
        finally:
            conn.close()

    @app.get("/api/todos/<int:todo_id>")
    def todo_detail(todo_id):
        conn = db.get_conn()
        try:
            todo = todo_row(conn, todo_id)
            if not todo:
                return fail("待办不存在", 404)
            return jsonify({"ok": True, "todo": todo})
        finally:
            conn.close()

    @app.post("/api/todos/<int:todo_id>/accept")
    def todo_accept(todo_id):
        conn = db.get_conn()
        try:
            todo = todo_row(conn, todo_id)
            if not todo:
                return fail("待办不存在", 404)
            if todo["status"] != "pending":
                return fail("该待办已处理")
            company_id = accept_todo(conn, todo)
            label = db.TODO_TYPE_LABELS.get(todo["todo_type"], "待办")
            message = f"已采纳（{label}）"
            if todo["todo_type"] == "lead":
                message = "已采纳，公司已进入客户库"
            return jsonify({"ok": True, "company_id": company_id, "message": message})
        finally:
            conn.close()

    @app.post("/api/todos/accept-batch")
    def todo_accept_batch():
        data = body()
        ids = [to_int(i) for i in (data.get("ids") or []) if str(i).strip().isdigit()]
        if not ids:
            return fail("请选择要采纳的待办")
        conn = db.get_conn()
        try:
            accepted, skipped = 0, 0
            for todo_id in ids:
                todo = todo_row(conn, todo_id)
                if not todo or todo["status"] != "pending":
                    skipped += 1
                    continue
                accept_todo(conn, todo)
                accepted += 1
            return jsonify({
                "ok": True, "accepted": accepted, "skipped": skipped,
                "message": f"已采纳 {accepted} 条" + (f"，跳过 {skipped} 条" if skipped else ""),
            })
        finally:
            conn.close()

    @app.post("/api/todos/<int:todo_id>/ignore")
    def todo_ignore(todo_id):
        conn = db.get_conn()
        try:
            todo = todo_row(conn, todo_id)
            if not todo:
                return fail("待办不存在", 404)
            if todo["status"] != "pending":
                return fail("该待办已处理")
            ts = db.now_str()
            conn.execute(
                "UPDATE todos SET status = 'ignored', acted_at = ?, updated_at = ? WHERE id = ?",
                (ts, ts, todo_id),
            )
            conn.commit()
            if todo["todo_type"] == "lead":
                db.add_blacklist(conn, todo["domain"], todo["company_name"], "待办中心人工忽略")
            elif todo["todo_type"] == "followup" and todo["company_id"]:
                nxt = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
                db.update_company(conn, todo["company_id"], {"next_follow_up": nxt})
            return jsonify({"ok": True, "message": "已忽略" + ("，并加入黑名单，不再重复推荐" if todo["todo_type"] == "lead" else "")})
        finally:
            conn.close()

    @app.post("/api/todos/<int:todo_id>/email")
    def todo_email(todo_id):
        data = body()
        conn = db.get_conn()
        try:
            todo = todo_row(conn, todo_id)
            if not todo:
                return fail("待办不存在", 404)
            company = {
                "name": todo["company_name"], "country": todo["country"],
                "company_type": todo["company_type"], "main_products": todo["main_products"],
                "website": todo["website"], "email": todo["email"],
                "notes": todo["note"] or "",
            }
            result, mode, message = ai_client.generate_email(
                conn, company,
                template_type=data.get("template_type", "inquiry"),
                length=data.get("length", "medium"),
                tone=data.get("tone", "formal"),
                extra=(data.get("extra") or "").strip(),
            )
            payload = {
                "todo_type": "email",
                "company_name": todo["company_name"],
                "website": todo["website"],
                "domain": todo["domain"],
                "country": todo["country"],
                "company_type": todo["company_type"],
                "main_products": todo["main_products"],
                "email": todo["email"],
                "phone": todo["phone"],
                "score": todo["score"],
                "reasons": todo["reasons"],
                "source_url": todo["source_url"],
                "source_keyword": todo["source_keyword"],
                "source_channel": "Agent",
                "email_subject": result["subject"],
                "email_body": result["body"],
                "email_type": data.get("template_type", "inquiry"),
                "related_todo_id": todo_id,
                "note": "开发信草稿，发送前必须人工确认",
            }
            existing = db.pending_todo(conn, "email", todo["domain"], todo["name_norm"])
            if existing:
                conn.execute(
                    "UPDATE todos SET email_subject = ?, email_body = ?, email_type = ?, "
                    "related_todo_id = ?, updated_at = ? WHERE id = ?",
                    (result["subject"], result["body"], payload["email_type"], todo_id, db.now_str(), existing),
                )
                conn.commit()
                email_todo_id, created = existing, False
            else:
                email_todo_id, created = db.create_todo(conn, payload)
            return jsonify({
                "ok": True, "todo_id": email_todo_id, "created": created,
                "subject": result["subject"], "body": result["body"],
                "mode": mode, "message": message or "开发信草稿已生成，已放入「待确认开发信」",
            })
        finally:
            conn.close()

    # ---------- Agent 任务 ----------
    def task_payload(data, existing=None):
        payload = {
            "name": "", "keywords": "", "markets": "", "goal": "", "max_steps": 15,
            "enabled": 0, "schedule_mode": "manual", "interval_minutes": 60, "daily_time": "08:00",
        }
        if existing:
            payload.update({key: existing.get(key) for key in payload if key in existing})
        for key in ("name", "keywords", "markets", "goal", "schedule_mode", "daily_time"):
            if key in data:
                payload[key] = (data.get(key) or "").strip()
        for key in ("max_steps", "interval_minutes"):
            if key in data:
                payload[key] = to_int(data.get(key), payload.get(key) or 0)
        if "enabled" in data:
            payload["enabled"] = 1 if str(data.get("enabled")) in ("1", "true", "True", "on") else 0
        payload["max_steps"] = max(1, min(15, int(payload.get("max_steps") or 15)))
        payload["interval_minutes"] = max(1, min(1440, int(payload.get("interval_minutes") or 60)))
        if payload.get("schedule_mode") not in ("manual", "interval", "daily"):
            payload["schedule_mode"] = "manual"
        if not re.match(r"^\d{1,2}:\d{2}$", payload.get("daily_time") or ""):
            payload["daily_time"] = "08:00"
        return payload

    @app.get("/api/agent/tasks")
    def list_agent_tasks():
        conn = db.get_conn()
        try:
            rows = [dict(row) for row in conn.execute("SELECT * FROM agent_tasks ORDER BY id DESC")]
            next_map = scheduler.next_run_map()
            running = {row["task_id"] for row in conn.execute(
                "SELECT DISTINCT task_id FROM agent_runs WHERE status = '运行中'"
            )}
            for row in rows:
                row["enabled"] = int(row.get("enabled") or 0)
                row["next_run"] = next_map.get(row["id"], "")
                row["running"] = row["id"] in running or scheduler.is_busy(row["id"])
            return jsonify({"ok": True, "items": rows, "scheduler_ready": scheduler.APS_OK})
        finally:
            conn.close()

    @app.post("/api/agent/tasks")
    def create_agent_task():
        data = body()
        if not (data.get("name") or "").strip():
            return fail("请填写任务名称")
        payload = task_payload(data)
        ts = db.now_str()
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO agent_tasks (name, keywords, markets, goal, max_steps, enabled, schedule_mode, "
                "interval_minutes, daily_time, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (payload["name"], payload.get("keywords", ""), payload.get("markets", ""),
                 payload.get("goal", ""), payload["max_steps"], payload["enabled"],
                 payload["schedule_mode"], payload["interval_minutes"], payload["daily_time"], ts, ts),
            )
            conn.commit()
            task = db.get_agent_task(conn, cur.lastrowid)
            scheduler.sync_task(task)
            return jsonify({"ok": True, "id": cur.lastrowid, "message": "任务已创建"})
        finally:
            conn.close()

    @app.put("/api/agent/tasks/<int:task_id>")
    def update_agent_task(task_id):
        conn = db.get_conn()
        try:
            task = db.get_agent_task(conn, task_id)
            if not task:
                return fail("任务不存在", 404)
            payload = task_payload(body(), task)
            conn.execute(
                "UPDATE agent_tasks SET name = ?, keywords = ?, markets = ?, goal = ?, max_steps = ?, "
                "enabled = ?, schedule_mode = ?, interval_minutes = ?, daily_time = ?, updated_at = ? WHERE id = ?",
                (payload["name"], payload.get("keywords", ""), payload.get("markets", ""),
                 payload.get("goal", ""), payload["max_steps"], payload["enabled"],
                 payload["schedule_mode"], payload["interval_minutes"], payload["daily_time"],
                 db.now_str(), task_id),
            )
            conn.commit()
            scheduler.sync_task(db.get_agent_task(conn, task_id))
            return jsonify({"ok": True, "message": "任务已更新"})
        finally:
            conn.close()

    @app.delete("/api/agent/tasks/<int:task_id>")
    def delete_agent_task(task_id):
        scheduler.remove_task_job(task_id)
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM agent_tasks WHERE id = ?", (task_id,))
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()

    @app.post("/api/agent/tasks/<int:task_id>/run")
    def run_agent_task(task_id):
        result = scheduler.run_now(task_id)
        return jsonify(result), (200 if result.get("ok") else 409)

    @app.get("/api/agent/runs")
    def list_agent_runs():
        conn = db.get_conn()
        try:
            where, params = [], []
            if request.args.get("task_id"):
                where.append("task_id = ?")
                params.append(to_int(request.args.get("task_id")))
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            rows = [dict(row) for row in conn.execute(
                "SELECT id, task_id, task_name, trigger_type, status, mode, steps, todos_created, "
                f"summary, error, created_at, finished_at, duration_ms FROM agent_runs {where_sql} "
                "ORDER BY id DESC LIMIT 30", params,
            )]
            return jsonify({"ok": True, "items": rows})
        finally:
            conn.close()

    @app.get("/api/agent/runs/<int:run_id>")
    def agent_run_detail(run_id):
        conn = db.get_conn()
        try:
            row = conn.execute("SELECT * FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                return fail("运行记录不存在", 404)
            run = dict(row)
            try:
                run["logs"] = json.loads(run.pop("log_json") or "[]")
            except ValueError:
                run["logs"] = []
            return jsonify({"ok": True, "run": run})
        finally:
            conn.close()

    @app.get("/api/agent/status")
    def agent_status():
        conn = db.get_conn()
        try:
            rows = [dict(row) for row in conn.execute(
                "SELECT id, task_id, task_name, steps, created_at FROM agent_runs WHERE status = '运行中' ORDER BY id DESC"
            )]
            last = conn.execute(
                "SELECT id, task_name, status, mode, todos_created, summary, created_at, finished_at "
                "FROM agent_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return jsonify({
                "ok": True, "running": rows, "scheduler_ready": scheduler.APS_OK,
                "last_run": dict(last) if last else None,
            })
        finally:
            conn.close()

    # ---------- 客户库 CSV 导出 ----------
    @app.get("/api/export/companies.csv")
    def export_companies_csv():
        import csv
        import io
        conn = db.get_conn()
        try:
            where, params = company_filters(request.args)
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            rows = [dict(r) for r in conn.execute(
                f"SELECT * FROM companies {where_sql} ORDER BY ai_score IS NULL, ai_score DESC, id DESC", params
            )]
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow([label for _key, label in importer.EXPORT_COLUMNS])
            for company in rows:
                values = []
                for key, _label in importer.EXPORT_COLUMNS:
                    value = company.get(key, "")
                    if key == "ai_reasons" and value:
                        try:
                            value = " / ".join(json.loads(value))
                        except (ValueError, TypeError):
                            pass
                    values.append("" if value is None else value)
                writer.writerow(values)
            data = buf.getvalue().encode("utf-8-sig")
            return send_file(
                io.BytesIO(data), mimetype="text/csv", as_attachment=True,
                download_name=f"客户库_{db.today_str()}.csv",
            )
        finally:
            conn.close()

    @app.errorhandler(413)
    def too_large(_err):
        return fail("文件太大（上限 20MB）", 413)

    return app


def io_bytes(data):
    import io
    return io.BytesIO(data)


def pick_port(preferred=8765):
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def existing_instance(port):
    """检测该端口上是否已有本程序实例，返回它的 /api/meta 内容（不是本程序则返回 None）。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data if data.get("ok") and data.get("todo_type_labels") else None
    except Exception:
        return None


def main():
    preferred = int(os.environ.get("CRM_PORT") or 8765)
    running = existing_instance(preferred)
    if running:
        url = f"http://127.0.0.1:{preferred}"
        print("=" * 56)
        print("  检测到本程序已在运行，本次不重复启动")
        print(f"  访问地址：{url}")
        print(f"  运行中版本：{running.get('app_version')}（启动于 {running.get('app_started_at')}，PID {running.get('pid')}）")
        print("  如需重启：先关闭已有的启动窗口（或结束该 python 进程），再双击 start.bat")
        print("=" * 56)
        if os.environ.get("CRM_NO_BROWSER") != "1":
            webbrowser.open(url)
        return
    port = int(os.environ.get("CRM_PORT") or pick_port(preferred))
    url = f"http://127.0.0.1:{port}"
    app = create_app()
    print("=" * 56)
    print("  光伏外贸获客 Agent 已启动")
    print(f"  访问地址：{url}")
    print(f"  程序版本：{APP_VERSION}")
    print("  后台定时任务随本窗口运行，关闭窗口即停止（数据保存在 data\\crm.db）")
    print("=" * 56)
    if os.environ.get("CRM_NO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
