"""后台任务：关键词搜索获客、官网深挖、批量 AI 评分（线程执行 + 进度落库）。"""
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import db
from services import ai_client, crawler, search_client


def _create_job(job_type, keyword="", region="", channel="", total=0):
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO crawl_jobs (job_type, keyword, region, channel, status, total, progress, created_at) "
            "VALUES (?, ?, ?, ?, '排队中', ?, 0, ?)",
            (job_type, keyword, region, channel, total, db.now_str()),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _update_job(job_id, **fields):
    if not fields:
        return
    conn = db.get_conn()
    try:
        sets = ", ".join(f"{key} = ?" for key in fields)
        conn.execute(
            f"UPDATE crawl_jobs SET {sets} WHERE id = ?",
            list(fields.values()) + [job_id],
        )
        conn.commit()
    finally:
        conn.close()


def _fail(job_id, started, message):
    _update_job(
        job_id, status="失败", error=(message or "未知错误")[:800],
        duration_ms=int((time.time() - started) * 1000), finished_at=db.now_str(),
    )


def reset_stale_jobs():
    """程序重启后，把上次未完成的任务标记为已中断。"""
    conn = db.get_conn()
    try:
        conn.execute(
            "UPDATE crawl_jobs SET status = '已中断', error = CASE WHEN error = '' THEN '程序重启前任务未完成' ELSE error END "
            "WHERE status IN ('排队中', '运行中')"
        )
        conn.commit()
    finally:
        conn.close()


def start_search_job(keyword, region="", channel="搜索", num=10):
    job_id = _create_job("search", keyword=keyword, region=region, channel=channel)
    threading.Thread(
        target=_run_search, args=(job_id, keyword, region, channel, num), daemon=True
    ).start()
    return job_id


def _run_search(job_id, keyword, region, channel, num):
    started = time.time()
    conn = db.get_conn()
    try:
        _update_job(job_id, status="运行中")
        candidates = search_client.run_search(conn, keyword, region, num=num)
        _update_job(job_id, total=len(candidates))
        results = []
        added = 0
        skipped = 0
        for item in candidates:
            data = {
                "name": item["name"],
                "website": item["website"],
                "country": region,
                "source_channel": channel or "搜索",
                "source_keyword": keyword,
                "notes": ("搜索摘要：" + item["snippet"]) if item.get("snippet") else "",
            }
            company_id, is_new = db.upsert_company(conn, data)
            if is_new:
                added += 1
            else:
                skipped += 1
            results.append({
                "id": company_id, "name": item["name"], "website": item["website"],
                "created": is_new,
            })
        _update_job(
            job_id, status="完成", progress=len(candidates), found_count=len(candidates),
            added_count=added, skipped_count=skipped,
            result_json=json.dumps(results, ensure_ascii=False),
            duration_ms=int((time.time() - started) * 1000), finished_at=db.now_str(),
        )
    except Exception as exc:
        _fail(job_id, started, str(exc))
    finally:
        conn.close()


def _apply_score(conn, company_id, do_crawl_text=""):
    company = db.get_company(conn, company_id)
    if not company:
        return None, ""
    result, mode, message = ai_client.score_company(conn, company)
    updates = {
        "ai_score": result["score"],
        "ai_reasons": json.dumps(result["reasons"], ensure_ascii=False),
        "ai_pitch": result["pitch"],
        "ai_summary": result["summary"],
        "ai_scored_at": db.now_str(),
        "ai_mode": mode,
    }
    if result.get("company_type") and result["company_type"] != "未知":
        updates["company_type"] = result["company_type"]
    db.update_company(conn, company_id, updates)
    return result, message


def start_crawl_job(company_ids, do_score=True):
    ids = [int(i) for i in company_ids if str(i).strip().isdigit()]
    job_id = _create_job("crawl", channel="官网抓取", total=len(ids))
    threading.Thread(target=_run_crawl, args=(job_id, ids, do_score), daemon=True).start()
    return job_id


def _run_crawl(job_id, ids, do_score):
    started = time.time()
    try:
        conn = db.get_conn()
        settings = db.get_settings(conn)
        conn.close()
        try:
            concurrency = max(1, min(4, int(settings.get("crawl_concurrency", 2) or 2)))
        except ValueError:
            concurrency = 2

        results = []
        lock = threading.Lock()
        progress = {"done": 0}

        def work(company_id):
            own = db.get_conn()
            entry = {"id": company_id, "name": "", "ok": False, "email": "", "phone": "", "score": None, "error": ""}
            try:
                company = db.get_company(own, company_id)
                if not company:
                    entry["error"] = "公司不存在"
                    return entry
                entry["name"] = company["name"]
                if not company.get("website"):
                    entry["error"] = "没有官网地址"
                    return entry
                crawl = crawler.crawl_site(company["website"], settings)
                updates = {
                    "crawled_at": db.now_str(),
                    "crawl_pages": json.dumps(crawl.get("pages", []), ensure_ascii=False),
                }
                if crawl.get("ok"):
                    updates["crawl_text"] = crawl.get("text", "")
                    if crawl.get("website"):
                        updates["website"] = crawl["website"]
                    if crawl.get("emails") and not (company.get("email") or "").strip():
                        updates["email"] = crawl["emails"][0]
                    if crawl.get("phones") and not (company.get("phone") or "").strip():
                        updates["phone"] = crawl["phones"][0]
                    if crawl.get("address") and not (company.get("address") or "").strip():
                        updates["address"] = crawl["address"]
                    if crawl.get("description") and not (company.get("main_products") or "").strip():
                        updates["main_products"] = crawl["description"][:200]
                    entry["ok"] = True
                    entry["email"] = (crawl.get("emails") or [""])[0]
                    entry["phone"] = (crawl.get("phones") or [""])[0]
                else:
                    entry["error"] = crawl.get("error") or "抓取失败"
                db.update_company(own, company_id, updates)

                if do_score:
                    score_result, _msg = _apply_score(own, company_id)
                    if score_result:
                        entry["score"] = score_result["score"]
                        entry["company_type"] = score_result["company_type"]
            except Exception as exc:
                entry["error"] = str(exc)[:300]
            finally:
                own.close()
                with lock:
                    progress["done"] += 1
                    _update_job(job_id, progress=progress["done"])
            return entry

        _update_job(job_id, status="运行中")
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            for entry in pool.map(work, ids):
                results.append(entry)

        succeeded = sum(1 for item in results if item["ok"])
        _update_job(
            job_id, status="完成", found_count=succeeded, total=len(ids),
            result_json=json.dumps(results, ensure_ascii=False),
            duration_ms=int((time.time() - started) * 1000), finished_at=db.now_str(),
        )
    except Exception as exc:
        _fail(job_id, started, str(exc))


def start_score_job(company_ids):
    ids = [int(i) for i in company_ids if str(i).strip().isdigit()]
    job_id = _create_job("score", channel="AI 评分", total=len(ids))
    threading.Thread(target=_run_score, args=(job_id, ids), daemon=True).start()
    return job_id


def _run_score(job_id, ids):
    started = time.time()
    results = []
    try:
        _update_job(job_id, status="运行中")
        conn = db.get_conn()
        try:
            for index, company_id in enumerate(ids, start=1):
                company = db.get_company(conn, company_id)
                if not company:
                    results.append({"id": company_id, "name": "", "ok": False, "error": "公司不存在"})
                    continue
                try:
                    result, message = _apply_score(conn, company_id)
                    results.append({
                        "id": company_id, "name": company["name"], "ok": True,
                        "score": result["score"], "mode": message,
                    })
                except Exception as exc:
                    results.append({"id": company_id, "name": company["name"], "ok": False, "error": str(exc)[:200]})
                _update_job(job_id, progress=index)
        finally:
            conn.close()
        _update_job(
            job_id, status="完成", found_count=sum(1 for item in results if item["ok"]),
            result_json=json.dumps(results, ensure_ascii=False),
            duration_ms=int((time.time() - started) * 1000), finished_at=db.now_str(),
        )
    except Exception as exc:
        _fail(job_id, started, str(exc))


def test_ai(overrides=None):
    conn = db.get_conn()
    try:
        started = time.time()
        result = ai_client.test_connection(conn, overrides)
        result["duration_ms"] = int((time.time() - started) * 1000)
        return result
    finally:
        conn.close()
