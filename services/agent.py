"""后台 Agent：把能力拆成工具交给 DeepSeek 调用，最多 15 步；无 Key 时用内置计划跑通全链路。

工具清单：
1. search_web            关键词搜索（Serper/SerpAPI/Google CSE/Bing；无 Key 读本地 URL 列表或演示数据）
2. fetch_page            抓取指定网页并抽取正文（robots、1-3 秒间隔、单线程 ≤3 并发）
3. extract_company_info  从网页文本抽取公司信息
4. check_duplicate       按域名 + 公司名归一化查重（含黑名单）
5. score_lead            0-100 评分 + 2-3 条理由 + 切入话术
6. draft_email           生成英文开发信草稿（询盘/新品/价格跟进）
7. save_todo             把结果写入待办中心，等人工审核
"""
import json
import random
import re
import time
from datetime import datetime

import requests

import db
from services import ai_client, crawler, search_client

MAX_STEPS_LIMIT = 15
DEMO_DOMAIN_SUFFIX = ".example"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+|00)?\d[\d\s().\-]{7,18}\d")

COUNTRY_WORDS = {
    "germany": "德国", "deutschland": "德国", "usa": "美国", "united states": "美国",
    "brazil": "巴西", "brasil": "巴西", "netherlands": "荷兰", "spain": "西班牙",
    "italy": "意大利", "poland": "波兰", "australia": "澳大利亚", "japan": "日本",
    "south africa": "南非", "india": "印度", "vietnam": "越南", "saudi arabia": "沙特",
    "uae": "阿联酋", "turkey": "土耳其", "mexico": "墨西哥", "chile": "智利",
    "france": "法国", "uk": "英国", "united kingdom": "英国", "thailand": "泰国",
}

TYPE_RULES = [
    ("经销商", ["distributor", "wholesale", "wholesaler", "reseller", "stockist", "supplier"]),
    ("EPC", ["epc", "engineering procurement", "project developer", "solar project"]),
    ("安装商", ["installer", "installation", "contractor", "rooftop", "solar installer"]),
    ("制造商", ["manufacturer", "factory", "production line", "oem", "odm"]),
    ("贸易商", ["trading", "importer", "exporter", "sourcing company"]),
]

SOLAR_HINTS = ["solar", "photovoltaic", "pv", "panel", "module", "inverter", "mounting", "racking", "energy storage"]

# 无 AI Key 且未配置本地 URL 时使用的演示数据（.example 域名不会发起真实请求）
DEMO_LEADS = [
    {
        "name": "Nordlicht Solar GmbH", "market": "德国", "country": "德国",
        "domain": "nordlicht-solar" + DEMO_DOMAIN_SUFFIX, "company_type": "经销商",
        "products": "solar modules, hybrid inverters, mounting systems",
        "email": "sales@nordlicht-solar.example", "phone": "+49 30 8801 2244",
        "address": "Industriestrasse 18, 10115 Berlin, Germany",
        "city": "Berlin", "desc": "a PV wholesale distributor serving rooftop installers",
    },
    {
        "name": "BlueRoof Energy Solutions", "market": "德国", "country": "德国",
        "domain": "blueroof-energy" + DEMO_DOMAIN_SUFFIX, "company_type": "EPC",
        "products": "commercial rooftop PV systems and battery storage",
        "email": "info@blueroof-energy.example", "phone": "+49 89 4420 7781",
        "address": "Grafenberger Allee 100, 40237 Dusseldorf, Germany",
        "city": "Dusseldorf", "desc": "an EPC contractor focused on commercial rooftop projects",
    },
    {
        "name": "Sunrise Valley Trading LLC", "market": "美国", "country": "美国",
        "domain": "sunrise-valley" + DEMO_DOMAIN_SUFFIX, "company_type": "贸易商",
        "products": "solar panels, off-grid kits, portable power stations",
        "email": "purchasing@sunrise-valley.example", "phone": "+1 602 555 0182",
        "address": "2450 W Camelback Rd, Phoenix, AZ 85017, USA",
        "city": "Phoenix", "desc": "an importer and trading company for off-grid solar kits",
    },
    {
        "name": "Helios Instalaciones S.L.", "market": "西班牙", "country": "西班牙",
        "domain": "helios-instalaciones" + DEMO_DOMAIN_SUFFIX, "company_type": "安装商",
        "products": "residential solar installations and EV charging",
        "email": "hola@helios-instalaciones.example", "phone": "+34 91 555 7712",
        "address": "Calle Alcala 210, 28028 Madrid, Spain",
        "city": "Madrid", "desc": "a residential solar installer with 40 technicians",
    },
    {
        "name": "WattWorks Distribution BV", "market": "荷兰", "country": "荷兰",
        "domain": "wattworks-distribution" + DEMO_DOMAIN_SUFFIX, "company_type": "经销商",
        "products": "PV modules, string inverters, mounting rails",
        "email": "sales@wattworks-distribution.example", "phone": "+31 20 715 4408",
        "address": "Havenstraat 32, 3011 Rotterdam, Netherlands",
        "city": "Rotterdam", "desc": "a Benelux distributor of PV modules and racking",
    },
    {
        "name": "Solaris Proyectos SpA", "market": "智利", "country": "智利",
        "domain": "solaris-proyectos" + DEMO_DOMAIN_SUFFIX, "company_type": "EPC",
        "products": "utility-scale PV projects and O&M services",
        "email": "contacto@solaris-proyectos.example", "phone": "+56 2 2345 8890",
        "address": "Av. Apoquindo 4501, Santiago, Chile",
        "city": "Santiago", "desc": "an EPC company delivering utility-scale solar plants",
    },
]

SYSTEM_PROMPT = """你是光伏外贸获客 Agent，服务于一家中国光伏产品供应商。你的产出不会直接使用，而是写入「待办中心」等人工审核。

工作方式：
1. 根据目标里的关键词与市场，用 search_web 找到候选公司官网。
2. 对候选公司用 fetch_page 抓取公开页面（只抓首页/关于/联系等公开页面，禁止领英、登录页、付费内容）。
3. 用 extract_company_info 结构化公司信息，用 check_duplicate 查重（客户库、待办、黑名单）。
4. 对不重复的线索用 score_lead 打分，用 draft_email 给高分线索写英文开发信草稿。
5. 每条可用线索都用 save_todo 写入待办；不要臆造联系方式，缺失就留空。
6. 结束前做自我检查：重复的不要写入、缺邮箱/电话的要在 note 里标注、无效公司直接跳过。

约束：最多执行 15 步；每步只做一件明确的事；不要编造未抓到的信息；不要尝试自动发邮件；不要访问 linkedin.com。完成后用一句话总结产出。"""


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _split_list(raw):
    return [item.strip() for item in re.split(r"[,，;；\n]+", raw or "") if item.strip()]


def _clip(text, limit):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


def demo_lead_for(url):
    domain = db.domain_of(url)
    for lead in DEMO_LEADS:
        if lead["domain"] == domain:
            return lead
    return None


def is_demo_url(url):
    return db.domain_of(url).endswith(DEMO_DOMAIN_SUFFIX)


def _demo_page(url):
    lead = demo_lead_for(url)
    if not lead:
        return None
    text = (
        f"{lead['name']} is {lead['desc']} based in {lead['city']}, {lead['country']}. "
        f"Our product range covers {lead['products']}. We work with solar developers, "
        f"rooftop installers and wholesalers across the region. Contact email: {lead['email']}. "
        f"Phone: {lead['phone']}. Address: {lead['address']}. Company type: {lead['company_type']}."
    )
    return {
        "ok": True,
        "demo": True,
        "url": url,
        "title": f"{lead['name']} | Solar {lead['company_type']}",
        "text": text,
        "emails": [lead["email"]],
        "phones": [lead["phone"]],
        "address": lead["address"],
        "description": f"{lead['desc']} · {lead['products']}",
        "error": "",
    }


class Runner:
    """一次运行的上下文：步骤计数、日志、工具执行。"""

    def __init__(self, conn, run_id, task, settings):
        self.conn = conn
        self.run_id = run_id
        self.task = task
        self.settings = settings
        self.step = 0
        self.max_steps = min(MAX_STEPS_LIMIT, max(3, int(task.get("max_steps") or 15)))
        self.logs = []
        self.todo_ids = []
        self.last_fetch_at = 0.0
        self.mode = "mock"

    # ---------- 日志 ----------
    def start_step(self, title):
        if self.step >= self.max_steps:
            return False
        self.step += 1
        self.logs.append({
            "step": self.step, "tool": "step", "title": title,
            "detail": "", "ok": True, "ts": _now(),
        })
        self._flush()
        return True

    def record(self, tool, title, detail="", ok=True):
        self.logs.append({
            "step": self.step, "tool": tool, "title": title,
            "detail": _clip(detail, 420), "ok": bool(ok), "ts": _now(),
        })
        self._flush()

    def _flush(self):
        try:
            self.conn.execute(
                "UPDATE agent_runs SET steps = ?, log_json = ? WHERE id = ?",
                (self.step, json.dumps(self.logs, ensure_ascii=False), self.run_id),
            )
            self.conn.commit()
        except Exception:
            pass

    # ---------- 工具分发 ----------
    def call_tool(self, name, args):
        args = args or {}
        handlers = {
            "search_web": self.tool_search_web,
            "fetch_page": self.tool_fetch_page,
            "extract_company_info": self.tool_extract_company_info,
            "check_duplicate": self.tool_check_duplicate,
            "score_lead": self.tool_score_lead,
            "draft_email": self.tool_draft_email,
            "save_todo": self.tool_save_todo,
        }
        handler = handlers.get(name)
        if not handler:
            self.record(name, "未知工具", f"Agent 调用了不存在的工具：{name}", ok=False)
            return {"ok": False, "error": f"未知工具：{name}"}
        try:
            return handler(args)
        except Exception as exc:  # 工具异常不应中断整个任务
            self.record(name, "工具异常", str(exc), ok=False)
            return {"ok": False, "error": str(exc)[:300]}

    # ---------- 1. 关键词搜索 ----------
    def tool_search_web(self, args):
        keyword = (args.get("keyword") or "").strip()
        market = (args.get("market") or "").strip()
        try:
            limit = max(1, min(10, int(args.get("limit") or 5)))
        except (TypeError, ValueError):
            limit = 5
        if not keyword:
            self.record("search_web", "关键词搜索", "缺少 keyword", ok=False)
            return {"ok": False, "error": "缺少关键词"}
        api_key = (self.settings.get("search_api_key") or "").strip()
        candidates = []
        source = "demo"
        error = ""
        if api_key:
            try:
                candidates = search_client.run_search(self.conn, keyword, market, num=limit)
                source = "搜索 API（%s）" % (self.settings.get("search_provider") or "serper")
            except Exception as exc:
                error = str(exc)[:200]
        if not candidates:
            local_urls = _split_list(self.settings.get("search_local_urls") or "")
            if local_urls:
                source = "本地 URL 列表"
                for url in local_urls[:limit]:
                    website = db.normalize_website(url)
                    domain = db.domain_of(website)
                    if not domain:
                        continue
                    candidates.append({
                        "name": domain.split(".")[0].replace("-", " ").title(),
                        "website": website,
                        "domain": domain,
                        "snippet": "来自设置页的本地 URL 列表",
                    })
        if not candidates:
            source = "演示数据（mock）"
            pool = [lead for lead in DEMO_LEADS if not market or lead["market"] == market]
            if not pool:
                pool = DEMO_LEADS
            for lead in pool:
                candidates.append({
                    "name": lead["name"],
                    "website": "https://www." + lead["domain"],
                    "domain": lead["domain"],
                    "snippet": f"{lead['desc']} · {lead['products']}",
                })
        candidates = candidates[:limit]
        detail = "、".join(item["name"] for item in candidates[:4]) or "无结果"
        self.record("search_web", f"搜索「{keyword} {market}」".strip(),
                    f"来源：{source}；命中 {len(candidates)} 条：{detail}" + (f"；接口提示：{error}" if error else ""),
                    ok=bool(candidates))
        return {"ok": True, "source": source, "count": len(candidates), "candidates": candidates,
                "warning": error}

    # ---------- 2. 抓取网页 ----------
    def _sleep_interval(self):
        try:
            low = max(0.0, float(self.settings.get("crawl_interval_min", 1) or 1))
            high = max(low, float(self.settings.get("crawl_interval_max", 3) or 3))
        except (TypeError, ValueError):
            low, high = 1.0, 3.0
        wait = random.uniform(low, high) - (time.time() - self.last_fetch_at)
        if wait > 0:
            time.sleep(wait)
        self.last_fetch_at = time.time()

    def tool_fetch_page(self, args):
        url = (args.get("url") or "").strip()
        if not url:
            return {"ok": False, "error": "缺少 url"}
        if "linkedin.com" in url.lower():
            self.record("fetch_page", "抓取网页", "已跳过领英页面（合规限制）", ok=False)
            return {"ok": False, "error": "按合规要求不抓取领英页面"}
        if is_demo_url(url):
            page = _demo_page(url)
            if not page:
                return {"ok": False, "error": "演示数据中找不到该域名"}
            self.record("fetch_page", "抓取网页（演示数据）", page["url"])
            return page
        self._sleep_interval()
        respect = str(self.settings.get("crawl_respect_robots", "1")) == "1"
        try:
            timeout = float(self.settings.get("crawl_timeout", 15) or 15)
        except (TypeError, ValueError):
            timeout = 15
        result = crawler.fetch_page(url, timeout=timeout, respect_robots=respect)
        if not result.get("ok"):
            reason = result.get("error") or "抓取失败"
            self.record("fetch_page", "抓取网页失败", f"{url}：{reason}", ok=False)
            return {"ok": False, "url": url, "error": reason}
        info = crawler.extract(result["html"], result["final_url"])
        self.record("fetch_page", "抓取网页", f"{result['final_url']}（{len(info['text'])} 字符）")
        return {
            "ok": True, "url": result["final_url"], "title": info["title"],
            "text": info["text"][:4000], "emails": info["emails"], "phones": info["phones"],
            "address": info["address"], "description": info["description"], "demo": False,
        }

    # ---------- 3. 抽取公司信息 ----------
    def tool_extract_company_info(self, args):
        text = (args.get("text") or "").strip()
        url = (args.get("url") or "").strip()
        title = (args.get("title") or "").strip()
        market = (args.get("market") or "").strip()
        if not text and not title:
            return {"ok": False, "error": "缺少网页文本"}

        cfg = ai_client.ai_config(self.conn)
        info = None
        if ai_client.is_configured(cfg):
            prompt = (
                "从下面的公司网页文本中抽取信息，只输出 JSON："
                '{"name":"","country":"","company_type":"经销商|EPC|安装商|制造商|贸易商|未知",'
                '"main_products":"","email":"","phone":"","address":""}。'
                "不要编造；文本中没有的字段留空。国家用中文（如 德国）。\n"
                f"已知目标市场：{market or '未指定'}\n网页标题：{title}\n网页文本：\n{text[:3000]}"
            )
            try:
                raw = ai_client.chat(cfg, [
                    {"role": "system", "content": "你是网页信息抽取助手，只输出合法 JSON。"},
                    {"role": "user", "content": prompt},
                ], temperature=0.1, max_tokens=500)
                parsed = ai_client._parse_json(raw)
                if isinstance(parsed, dict):
                    info = {
                        "name": str(parsed.get("name") or "").strip(),
                        "country": str(parsed.get("country") or "").strip(),
                        "company_type": str(parsed.get("company_type") or "未知").strip(),
                        "main_products": str(parsed.get("main_products") or "").strip(),
                        "email": str(parsed.get("email") or "").strip(),
                        "phone": str(parsed.get("phone") or "").strip(),
                        "address": str(parsed.get("address") or "").strip(),
                    }
            except Exception:
                info = None
        if info is None:
            info = self._heuristic_info(text, url, title, market)
        if info["company_type"] not in db.COMPANY_TYPES:
            info["company_type"] = "未知"
        if not info["country"] and market:
            info["country"] = market
        self.record("extract_company_info", "抽取公司信息",
                    f"{info['name'] or '未识别名称'}｜{info['country'] or '未知国家'}｜"
                    f"{info['company_type']}｜{info['email'] or '无邮箱'}")
        info["ok"] = bool(info.get("name"))
        if not info["name"]:
            info["error"] = "未能识别公司名称"
        return info

    def _heuristic_info(self, text, url, title, market):
        emails = EMAIL_RE.findall(text)
        phones = PHONE_RE.findall(text)
        name = re.split(r"\s+[\|–—]\s+|\s+-\s+", title or "")[0].strip()
        if not name:
            domain = db.domain_of(url)
            name = (domain.split(".")[0] if domain else "").replace("-", " ").title()
        lowered = (text + " " + title).lower()
        company_type = "未知"
        explicit = re.search(r"company type[：:]\s*([^\n.]{2,20})", text, re.I)
        if explicit:
            value = explicit.group(1).strip()
            for label in db.COMPANY_TYPES:
                if label != "未知" and label in value:
                    company_type = label
                    break
            else:
                english_types = {
                    "distributor": "经销商", "wholesaler": "经销商", "epc": "EPC",
                    "installer": "安装商", "manufacturer": "制造商", "trading": "贸易商",
                }
                for word, label in english_types.items():
                    if word in value.lower():
                        company_type = label
                        break
        if company_type == "未知":
            for label, words in TYPE_RULES:
                if any(word in lowered for word in words):
                    company_type = label
                    break
        country = ""
        for word, cn in COUNTRY_WORDS.items():
            if word in lowered:
                country = cn
                break
        if not country:
            country = market or ""
        products = ""
        match = re.search(r"products?(?: range)?(?: covers|:)\s*([^.]{4,160})", text, re.I)
        if match:
            products = match.group(1).strip()
        if not products:
            for hint in SOLAR_HINTS:
                match = re.search(r"[^.]{0,80}" + re.escape(hint) + r"[^.]{0,80}\.", text, re.I)
                if match:
                    products = _clip(match.group(0), 160)
                    break
        address = ""
        match = re.search(r"Address:\s*([^.]{6,120})", text, re.I)
        if match:
            address = match.group(1).strip()
        return {
            "name": name[:80], "country": country, "company_type": company_type,
            "main_products": products, "email": emails[0] if emails else "",
            "phone": phones[0].strip() if phones else "", "address": address,
        }

    # ---------- 4. 查重 ----------
    def tool_check_duplicate(self, args):
        name = (args.get("name") or args.get("company_name") or "").strip()
        domain = (args.get("domain") or db.domain_of(args.get("website", ""))).strip().lower()
        if not name and not domain:
            return {"ok": False, "error": "缺少公司名或域名", "duplicate": True}
        if db.is_blacklisted(self.conn, domain, name):
            self.record("check_duplicate", "查重：黑名单", f"{name}（{domain or '无域名'}）已在黑名单", ok=False)
            return {"ok": True, "duplicate": True, "blacklisted": True, "reason": "已人工忽略（黑名单）"}
        company_id = db.find_duplicate(self.conn, name, domain)
        if company_id:
            self.record("check_duplicate", "查重：客户库已存在", f"{name} → 客户 #{company_id}")
            return {"ok": True, "duplicate": True, "reason": "客户库已存在", "company_id": company_id}
        todo_id = db.pending_todo(self.conn, "lead", domain, db.normalize_name(name))
        if todo_id:
            self.record("check_duplicate", "查重：待办已有", f"{name} → 待办 #{todo_id}")
            return {"ok": True, "duplicate": True, "reason": "待办中心已有相同线索", "todo_id": todo_id}
        self.record("check_duplicate", "查重通过", f"{name}（{domain or '无域名'}）")
        return {"ok": True, "duplicate": False}

    # ---------- 5. 评分 ----------
    def tool_score_lead(self, args):
        company = args.get("company") if isinstance(args.get("company"), dict) else args
        payload = {
            "name": company.get("name") or company.get("company_name") or "",
            "country": company.get("country") or "",
            "company_type": company.get("company_type") or "未知",
            "main_products": company.get("main_products") or "",
            "website": company.get("website") or "",
            "email": company.get("email") or "",
            "phone": company.get("phone") or "",
            "notes": company.get("description") or "",
            "crawl_text": company.get("text") or "",
        }
        result, mode, message = ai_client.score_company(self.conn, payload)
        self.mode = mode
        reasons = "；".join(result["reasons"])
        self.record("score_lead", f"评分 {result['score']}", f"{payload['name']}：{reasons}")
        return {
            "ok": True, "score": result["score"], "reasons": result["reasons"],
            "pitch": result["pitch"], "company_type": result["company_type"],
            "mode": mode, "message": message,
        }

    # ---------- 6. 开发信草稿 ----------
    def tool_draft_email(self, args):
        company = args.get("company") if isinstance(args.get("company"), dict) else args
        payload = {
            "name": company.get("name") or company.get("company_name") or "",
            "country": company.get("country") or "",
            "company_type": company.get("company_type") or "未知",
            "main_products": company.get("main_products") or "",
            "website": company.get("website") or "",
            "email": company.get("email") or "",
            "notes": company.get("description") or "",
            "crawl_text": company.get("text") or "",
        }
        email_type = args.get("email_type") or "inquiry"
        length = args.get("length") or "medium"
        tone = args.get("tone") or "formal"
        result, mode, message = ai_client.generate_email(
            self.conn, payload, template_type=email_type, length=length, tone=tone,
        )
        self.mode = mode
        self.record("draft_email", f"开发信草稿（{email_type}）",
                    f"收件方：{payload['name']}；主题：{result['subject']}")
        return {"ok": True, "subject": result["subject"], "body": result["body"],
                "mode": mode, "message": message}

    # ---------- 7. 写入待办 ----------
    def tool_save_todo(self, args):
        company = args.get("company") if isinstance(args.get("company"), dict) else {}
        name = (args.get("company_name") or company.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "缺少公司名称"}
        website = args.get("website") or company.get("website") or ""
        domain = args.get("domain") or db.domain_of(website)
        if db.is_blacklisted(self.conn, domain, name):
            self.record("save_todo", "跳过黑名单公司", name, ok=False)
            return {"ok": False, "error": "该公司在黑名单中，已跳过"}
        todo_type = args.get("todo_type") or "lead"
        reasons = args.get("reasons")
        if isinstance(reasons, list):
            reasons = json.dumps(reasons, ensure_ascii=False)
        data = {
            "todo_type": todo_type,
            "company_name": name,
            "website": website,
            "domain": domain,
            "country": args.get("country") or company.get("country") or "",
            "company_type": args.get("company_type") or company.get("company_type") or "未知",
            "main_products": args.get("main_products") or company.get("main_products") or "",
            "email": args.get("email") or company.get("email") or "",
            "phone": args.get("phone") or company.get("phone") or "",
            "address": args.get("address") or company.get("address") or "",
            "score": args.get("score") if args.get("score") is not None else company.get("score"),
            "reasons": reasons or "",
            "pitch": args.get("pitch") or company.get("pitch") or "",
            "source_url": args.get("source_url") or website,
            "source_keyword": args.get("source_keyword") or self.task.get("keywords") or "",
            "source_channel": "Agent",
            "email_subject": args.get("email_subject") or "",
            "email_body": args.get("email_body") or "",
            "email_type": args.get("email_type") or "inquiry",
            "agent_run_id": self.run_id,
            "note": args.get("note") or "",
        }
        todo_id, created = db.create_todo(self.conn, data)
        label = db.TODO_TYPE_LABELS.get(todo_type, todo_type)
        if created:
            self.todo_ids.append(todo_id)
            detail = f"{name} → {label} #{todo_id}"
        else:
            detail = f"{name} 已在{label}中（#{todo_id}），未重复写入"
        self.record("save_todo", "写入待办", detail, ok=True)
        return {"ok": True, "todo_id": todo_id, "created": created, "todo_type": todo_type}


# ---------- AI 工具定义 ----------
TOOL_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "按产品关键词和目标市场搜索潜在客户官网，返回公司名与网址列表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "英文产品关键词，如 solar panel distributor"},
                    "market": {"type": "string", "description": "目标国家/市场，如 Germany 或 德国"},
                    "limit": {"type": "integer", "description": "返回条数，1-10"},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": "抓取指定公司官网的公开页面并抽取正文、邮箱、电话、地址。遵守 robots.txt。",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "要抓取的网页地址"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_company_info",
            "description": "从网页文本中抽取公司名称、国家、类型、主营产品、邮箱、电话、地址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "title": {"type": "string"},
                    "text": {"type": "string", "description": "网页正文"},
                    "market": {"type": "string", "description": "目标市场，用于兜底国家"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_duplicate",
            "description": "按域名与公司名归一化查重，检查客户库、待办中心与黑名单。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "website": {"type": "string"},
                    "domain": {"type": "string"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "score_lead",
            "description": "给线索打 0-100 分，返回 2-3 条理由与一句英文切入话术。",
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {
                        "type": "object",
                        "description": "公司信息：name/country/company_type/main_products/website/email/phone/description/text",
                    }
                },
                "required": ["company"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draft_email",
            "description": "生成英文开发信草稿，types：inquiry（询盘）/ new_product（新品推荐）/ price_followup（价格跟进）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {"type": "object", "description": "公司信息"},
                    "email_type": {"type": "string", "enum": ["inquiry", "new_product", "price_followup"]},
                    "length": {"type": "string", "enum": ["short", "medium", "long"]},
                    "tone": {"type": "string", "enum": ["formal", "friendly", "concise"]},
                },
                "required": ["company"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_todo",
            "description": "把线索或开发信草稿写入待办中心，等人工审核。不要直接写客户库。",
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_type": {"type": "string", "enum": ["lead", "email"], "description": "lead=待审核线索，email=待确认开发信"},
                    "company_name": {"type": "string"},
                    "website": {"type": "string"},
                    "country": {"type": "string"},
                    "company_type": {"type": "string"},
                    "main_products": {"type": "string"},
                    "email": {"type": "string"},
                    "phone": {"type": "string"},
                    "address": {"type": "string"},
                    "score": {"type": "integer"},
                    "reasons": {"type": "array", "items": {"type": "string"}},
                    "pitch": {"type": "string"},
                    "source_url": {"type": "string"},
                    "note": {"type": "string"},
                    "email_subject": {"type": "string"},
                    "email_body": {"type": "string"},
                    "email_type": {"type": "string"},
                },
                "required": ["company_name"],
            },
        },
    },
]


def _chat_with_tools(cfg, messages, temperature=0.2, max_tokens=1500):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg["model"], "messages": messages, "temperature": temperature,
        "max_tokens": max_tokens, "tools": TOOL_SCHEMA, "tool_choice": "auto",
    }
    try:
        resp = requests.post(
            url, headers={"Authorization": "Bearer " + cfg["api_key"], "Content-Type": "application/json"},
            json=payload, timeout=90,
        )
    except requests.RequestException as exc:
        raise ai_client.AIError(f"无法连接 AI 接口：{exc}")
    if resp.status_code >= 400:
        raise ai_client.AIError(f"AI 接口返回 {resp.status_code}：{resp.text[:300]}")
    try:
        return resp.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError):
        raise ai_client.AIError("AI 返回格式无法识别，请检查 base_url 是否为 OpenAI 兼容地址")


def _goal_text(task):
    keywords = "、".join(_split_list(task.get("keywords"))) or "solar panel distributor"
    markets = "、".join(_split_list(task.get("markets"))) or "德国"
    goal = (task.get("goal") or "").strip() or "找到有采购潜力的海外光伏渠道客户"
    return (
        f"本次目标：{goal}\n产品关键词：{keywords}\n目标市场：{markets}\n"
        f"最多 {min(MAX_STEPS_LIMIT, int(task.get('max_steps') or 15))} 步。"
        "请先搜索，再逐一抓取官网、抽取信息、查重、评分，必要时写开发信草稿，"
        "最后把所有可用线索写入待办并做自我检查。"
    )


def _run_ai(runner, task):
    cfg = ai_client.ai_config(runner.conn)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _goal_text(task)},
    ]
    while runner.step < runner.max_steps:
        if not runner.start_step("第 %d 轮：规划并调用工具" % (runner.step + 1)):
            break
        try:
            message = _chat_with_tools(cfg, messages)
        except ai_client.AIError as exc:
            runner.record("ai", "AI 调用失败", str(exc), ok=False)
            return False
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            content = _clip(message.get("content") or "", 300)
            runner.record("ai", "Agent 收尾", content or "模型未继续调用工具")
            return True
        messages.append({
            "role": "assistant",
            "content": message.get("content") or "",
            "tool_calls": tool_calls,
        })
        for call in tool_calls:
            name = (call.get("function") or {}).get("name") or ""
            raw_args = (call.get("function") or {}).get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except ValueError:
                args = {}
                runner.record(name or "tool", "参数解析失败", raw_args, ok=False)
            result = runner.call_tool(name, args)
            messages.append({
                "role": "tool", "tool_call_id": call.get("id") or name,
                "content": json.dumps(result, ensure_ascii=False)[:6000],
            })
    return True


def _run_mock(runner, task, settings):
    """无 AI Key 时的固定计划：仍然走同一批工具，产出结构与 AI 模式一致。"""
    keywords = _split_list(task.get("keywords")) or ["solar panel distributor"]
    markets = _split_list(task.get("markets")) or ["德国"]
    try:
        max_leads = max(1, min(10, int(settings.get("agent_max_leads", 5) or 5)))
    except (TypeError, ValueError):
        max_leads = 5
    try:
        threshold = int(settings.get("agent_email_threshold", 65) or 65)
    except (TypeError, ValueError):
        threshold = 65

    runner.start_step("规划：确定关键词、市场与产出目标")
    runner.record("plan", "执行计划",
                  f"关键词：{'、'.join(keywords)}；市场：{'、'.join(markets)}；"
                  f"目标线索 {max_leads} 条；开发信阈值 {threshold} 分")

    pairs = []
    for keyword in keywords:
        for market in markets:
            pairs.append((keyword, market))
    pairs = pairs[:4]
    created_leads = 0
    for keyword, market in pairs:
        if created_leads >= max_leads or runner.step >= runner.max_steps:
            break
        if not runner.start_step(f"搜索：{keyword} / {market}"):
            break
        search = runner.call_tool("search_web", {"keyword": keyword, "market": market, "limit": max_leads})
        for candidate in search.get("candidates") or []:
            if created_leads >= max_leads or runner.step >= runner.max_steps:
                break
            if not runner.start_step(f"处理线索：{candidate['name']}"):
                break
            page = runner.call_tool("fetch_page", {"url": candidate["website"]})
            if not page.get("ok"):
                continue
            info = runner.call_tool("extract_company_info", {
                "url": page.get("url") or candidate["website"],
                "title": page.get("title") or candidate["name"],
                "text": page.get("text") or "",
                "market": market,
            })
            if not info.get("ok"):
                runner.record("check", "跳过", f"{candidate['name']} 未能识别公司名称", ok=False)
                continue
            info["website"] = page.get("url") or candidate["website"]
            if not info.get("address") and page.get("address"):
                info["address"] = page["address"]
            duplicate = runner.call_tool("check_duplicate", {
                "name": info["name"], "website": info["website"],
            })
            if duplicate.get("duplicate"):
                continue
            score = runner.call_tool("score_lead", {"company": info})
            note = ""
            if not info.get("email") and not info.get("phone"):
                note = "缺邮箱/电话，需人工补充联系方式"
            todo = runner.call_tool("save_todo", {
                "todo_type": "lead",
                "company_name": info["name"],
                "website": info["website"],
                "country": info.get("country") or market,
                "company_type": info.get("company_type") or "未知",
                "main_products": info.get("main_products") or "",
                "email": info.get("email") or "",
                "phone": info.get("phone") or "",
                "address": info.get("address") or "",
                "score": score.get("score"),
                "reasons": score.get("reasons") or [],
                "pitch": score.get("pitch") or "",
                "source_url": info["website"],
                "source_keyword": keyword,
                "note": note,
            })
            if not todo.get("created"):
                continue
            created_leads += 1
            if (score.get("score") or 0) >= threshold and runner.step < runner.max_steps:
                runner.start_step(f"给 {info['name']} 写开发信草稿")
                draft = runner.call_tool("draft_email", {
                    "company": info, "email_type": "inquiry", "length": "medium", "tone": "formal",
                })
                if draft.get("ok"):
                    runner.call_tool("save_todo", {
                        "todo_type": "email",
                        "company_name": info["name"],
                        "website": info["website"],
                        "country": info.get("country") or market,
                        "company_type": info.get("company_type") or "未知",
                        "main_products": info.get("main_products") or "",
                        "email": info.get("email") or "",
                        "score": score.get("score"),
                        "reasons": score.get("reasons") or [],
                        "source_url": info["website"],
                        "source_keyword": keyword,
                        "email_subject": draft.get("subject") or "",
                        "email_body": draft.get("body") or "",
                        "email_type": "inquiry",
                        "note": "Agent 生成的开发信草稿，发送前必须人工确认",
                    })
    return True


def _self_check(runner):
    if runner.step >= runner.max_steps:
        runner.record("check", "步数上限", f"已达到 {runner.max_steps} 步上限，提前收尾")
    rows = runner.conn.execute(
        "SELECT id, company_name, email, phone, domain FROM todos WHERE agent_run_id = ? AND todo_type = 'lead'",
        (runner.run_id,),
    ).fetchall()
    if not rows:
        runner.record("check", "自我检查", "本轮没有新增可用线索（可能全部重复或抓取失败）", ok=False)
        return
    missing = [row["company_name"] for row in rows if not (row["email"] or "").strip() and not (row["phone"] or "").strip()]
    if missing:
        runner.record("check", "自我检查", f"{len(missing)} 条线索缺邮箱/电话：{'、'.join(missing[:4])}", ok=False)
    domains = [row["domain"] for row in rows if row["domain"]]
    if len(domains) != len(set(domains)):
        runner.record("check", "自我检查", "本轮存在同域名线索，已按域名合并", ok=False)
    if not missing:
        runner.record("check", "自我检查", f"{len(rows)} 条线索均含联系方式，无重复域名")


def run_task(task, trigger_type="manual"):
    """执行一个 Agent 任务，返回 run_id。执行过程全部落库。"""
    conn = db.get_conn()
    settings = db.get_settings(conn)
    started = time.time()
    cur = conn.execute(
        "INSERT INTO agent_runs (task_id, task_name, trigger_type, status, created_at) "
        "VALUES (?, ?, ?, '运行中', ?)",
        (task.get("id"), task.get("name") or "", trigger_type, _now()),
    )
    run_id = cur.lastrowid
    conn.commit()

    runner = Runner(conn, run_id, task, settings)
    cfg = ai_client.ai_config(conn)
    status = "完成"
    error = ""
    try:
        if ai_client.is_configured(cfg):
            runner.mode = "ai"
            ok = _run_ai(runner, task)
            if not ok:
                runner.record("fallback", "降级执行", "AI 调用失败，改用本地计划继续跑完", ok=False)
                runner.mode = "mock"
                _run_mock(runner, task, settings)
        else:
            runner.mode = "mock"
            _run_mock(runner, task, settings)
        _self_check(runner)
    except Exception as exc:
        status = "失败"
        error = str(exc)[:500]
        runner.record("error", "运行异常", error, ok=False)

    counts = conn.execute(
        "SELECT todo_type, COUNT(*) AS c FROM todos WHERE agent_run_id = ? GROUP BY todo_type", (run_id,)
    ).fetchall()
    created = {row["todo_type"]: row["c"] for row in counts}
    total = sum(created.values())
    mode_label = "DeepSeek" if runner.mode == "ai" else "mock（本地规则）"
    summary = (
        f"新增 {created.get('lead', 0)} 条待审核线索、"
        f"{created.get('email', 0)} 封开发信草稿；模式：{mode_label}"
    )
    conn.execute(
        "UPDATE agent_runs SET status = ?, mode = ?, steps = ?, todos_created = ?, summary = ?, "
        "error = ?, log_json = ?, finished_at = ?, duration_ms = ? WHERE id = ?",
        (status, runner.mode, runner.step, total, summary, error,
         json.dumps(runner.logs, ensure_ascii=False), _now(),
         int((time.time() - started) * 1000), run_id),
    )
    conn.execute(
        "UPDATE agent_tasks SET last_run_at = ?, last_status = ?, updated_at = ? WHERE id = ?",
        (_now(), status, _now(), task.get("id")),
    )
    conn.commit()
    conn.close()
    return run_id


def has_running_run(task_id):
    conn = db.get_conn()
    try:
        row = conn.execute(
            "SELECT id FROM agent_runs WHERE task_id = ? AND status = '运行中' LIMIT 1", (task_id,)
        ).fetchone()
        return bool(row)
    finally:
        conn.close()


def reset_stale_runs():
    """程序重启后，把上次未完成的运行标记为已中断。"""
    conn = db.get_conn()
    try:
        conn.execute(
            "UPDATE agent_runs SET status = '已中断', error = CASE WHEN error = '' THEN '程序重启前运行未完成' ELSE error END "
            "WHERE status = '运行中'"
        )
        conn.commit()
    finally:
        conn.close()
