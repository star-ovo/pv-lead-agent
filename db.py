"""SQLite 数据层：建库建表、设置读写、公司去重与通用工具。"""
import os
import re
import sqlite3
from datetime import datetime
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "crm.db")

STATUSES = ["新线索", "已联系", "有意向", "报价中", "成交", "无效"]
COMPANY_TYPES = ["制造商", "经销商", "EPC", "安装商", "贸易商", "未知"]
SOURCES = ["搜索", "官网抓取", "手动", "导入"]
DEAL_STAGES = ["初步接洽", "需求确认", "报价", "谈判", "赢单", "丢单"]
ACTIVITY_TYPES = ["邮件", "电话", "领英", "展会", "其他"]
CLOSED_STATUSES = ("成交", "无效")

DEFAULT_SETTINGS = {
    "ai_provider": "deepseek",
    "ai_base_url": "https://api.deepseek.com",
    "ai_model": "deepseek-chat",
    "ai_api_key": "",
    "search_provider": "serper",
    "search_api_key": "",
    "search_cx": "",
    "search_local_urls": "",
    "crawl_concurrency": "2",
    "crawl_interval_min": "1.0",
    "crawl_interval_max": "3.0",
    "crawl_timeout": "15",
    "crawl_respect_robots": "1",
    "crawl_max_pages": "3",
    "agent_max_steps": "15",
    "agent_max_leads": "5",
    "agent_email_threshold": "65",
    "our_company": "Sunrise Solar Co., Ltd.",
    "our_name": "Alex",
    "our_products": "solar panels, PV mounting systems, hybrid inverters",
    "our_signature": "Best regards,\nAlex\nSunrise Solar Co., Ltd.",
}

TODO_TYPES = ["lead", "email", "followup"]
TODO_TYPE_LABELS = {"lead": "待审核线索", "email": "待确认开发信", "followup": "待跟进客户"}
TODO_STATUS_LABELS = {"pending": "待处理", "accepted": "已采纳", "ignored": "已忽略"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL DEFAULT '',
    domain TEXT DEFAULT '',
    website TEXT DEFAULT '',
    country TEXT DEFAULT '',
    company_type TEXT DEFAULT '未知',
    main_products TEXT DEFAULT '',
    size_hint TEXT DEFAULT '',
    email TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    address TEXT DEFAULT '',
    source_channel TEXT DEFAULT '手动',
    source_keyword TEXT DEFAULT '',
    ai_score INTEGER,
    ai_reasons TEXT DEFAULT '',
    ai_pitch TEXT DEFAULT '',
    ai_summary TEXT DEFAULT '',
    ai_scored_at TEXT DEFAULT '',
    ai_mode TEXT DEFAULT '',
    status TEXT DEFAULT '新线索',
    tags TEXT DEFAULT '',
    next_follow_up TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    crawl_text TEXT DEFAULT '',
    crawl_pages TEXT DEFAULT '',
    crawled_at TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT '',
    last_contact_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_companies_name ON companies(name_norm);
CREATE INDEX IF NOT EXISTS idx_companies_domain ON companies(domain);
CREATE INDEX IF NOT EXISTS idx_companies_status ON companies(status);
CREATE INDEX IF NOT EXISTS idx_companies_followup ON companies(next_follow_up);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL,
    name TEXT DEFAULT '',
    title TEXT DEFAULT '',
    email TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    linkedin TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company_id);

CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    company_id INTEGER,
    amount REAL DEFAULT 0,
    currency TEXT DEFAULT 'USD',
    stage TEXT DEFAULT '初步接洽',
    expected_close_date TEXT DEFAULT '',
    win_reason TEXT DEFAULT '',
    lost_reason TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_deals_company ON deals(company_id);

CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER,
    contact_id INTEGER,
    type TEXT DEFAULT '邮件',
    content TEXT DEFAULT '',
    next_follow_up TEXT DEFAULT '',
    done INTEGER DEFAULT 0,
    created_at TEXT DEFAULT '',
    done_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_activities_company ON activities(company_id);
CREATE INDEX IF NOT EXISTS idx_activities_next ON activities(next_follow_up);

CREATE TABLE IF NOT EXISTS crawl_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type TEXT DEFAULT 'search',
    keyword TEXT DEFAULT '',
    region TEXT DEFAULT '',
    channel TEXT DEFAULT '',
    status TEXT DEFAULT '排队中',
    total INTEGER DEFAULT 0,
    progress INTEGER DEFAULT 0,
    found_count INTEGER DEFAULT 0,
    added_count INTEGER DEFAULT 0,
    skipped_count INTEGER DEFAULT 0,
    error TEXT DEFAULT '',
    duration_ms INTEGER DEFAULT 0,
    result_json TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    finished_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS email_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    subject TEXT DEFAULT '',
    body TEXT DEFAULT '',
    template_type TEXT DEFAULT 'inquiry',
    created_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    todo_type TEXT NOT NULL DEFAULT 'lead',
    status TEXT NOT NULL DEFAULT 'pending',
    company_name TEXT DEFAULT '',
    name_norm TEXT DEFAULT '',
    domain TEXT DEFAULT '',
    website TEXT DEFAULT '',
    country TEXT DEFAULT '',
    company_type TEXT DEFAULT '',
    main_products TEXT DEFAULT '',
    email TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    address TEXT DEFAULT '',
    score INTEGER,
    reasons TEXT DEFAULT '',
    pitch TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    source_keyword TEXT DEFAULT '',
    source_channel TEXT DEFAULT '',
    email_subject TEXT DEFAULT '',
    email_body TEXT DEFAULT '',
    email_type TEXT DEFAULT 'inquiry',
    company_id INTEGER,
    related_todo_id INTEGER,
    agent_run_id INTEGER,
    note TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT '',
    acted_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_todos_type ON todos(todo_type, status);
CREATE INDEX IF NOT EXISTS idx_todos_domain ON todos(domain);
CREATE INDEX IF NOT EXISTS idx_todos_company ON todos(company_id);
CREATE INDEX IF NOT EXISTS idx_todos_created ON todos(created_at);

CREATE TABLE IF NOT EXISTS agent_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    keywords TEXT DEFAULT '',
    markets TEXT DEFAULT '',
    goal TEXT DEFAULT '',
    max_steps INTEGER DEFAULT 15,
    enabled INTEGER DEFAULT 1,
    schedule_mode TEXT DEFAULT 'manual',
    interval_minutes INTEGER DEFAULT 60,
    daily_time TEXT DEFAULT '08:00',
    last_run_at TEXT DEFAULT '',
    last_status TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,
    task_name TEXT DEFAULT '',
    trigger_type TEXT DEFAULT 'manual',
    status TEXT DEFAULT '运行中',
    mode TEXT DEFAULT '',
    steps INTEGER DEFAULT 0,
    todos_created INTEGER DEFAULT 0,
    summary TEXT DEFAULT '',
    error TEXT DEFAULT '',
    log_json TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    finished_at TEXT DEFAULT '',
    duration_ms INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_runs_task ON agent_runs(task_id, id);

CREATE TABLE IF NOT EXISTS blacklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT DEFAULT '',
    name_norm TEXT DEFAULT '',
    company_name TEXT DEFAULT '',
    reason TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_blacklist_domain ON blacklist(domain);
CREATE INDEX IF NOT EXISTS idx_blacklist_name ON blacklist(name_norm);
"""

LEGAL_WORDS = [
    "co ltd", "co", "company limited", "limited", "ltd", "llc", "inc",
    "corp", "corporation", "gmbh", "ag", "bv", "nv", "srl", "spa", "sas",
    "sarl", "pty", "plc", "pvt", "jsc", "ooo", "kft", "sl", "ab", "oy",
    "company", "group", "holdings", "international",
]
CN_LEGAL_WORDS = ["股份有限公司", "有限责任公司", "有限公司", "集团", "公司"]


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str():
    return datetime.now().strftime("%Y-%m-%d")


def get_conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def get_settings(conn):
    values = dict(DEFAULT_SETTINGS)
    try:
        for row in conn.execute("SELECT key, value FROM settings"):
            values[row["key"]] = row["value"] if row["value"] is not None else ""
    except sqlite3.Error:
        pass
    return values


def save_settings(conn, values):
    for key, value in values.items():
        if key not in DEFAULT_SETTINGS and key not in ("ai_provider", "search_provider"):
            continue
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, "" if value is None else str(value)),
        )
    conn.commit()


def normalize_name(name):
    s = (name or "").lower().strip()
    s = re.sub(r"[\(\)\[\]{}<>\"'“”‘’.,;:!?\-/\\|&+*_#@]", " ", s)
    s = re.sub(r"\s+", " ", s)
    for word in sorted(LEGAL_WORDS, key=len, reverse=True):
        s = re.sub(r"\b" + re.escape(word) + r"\b", " ", s)
    for word in CN_LEGAL_WORDS:
        s = s.replace(word, "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_website(url):
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    url = url.split("#")[0]
    return url.rstrip("/")


def domain_of(url):
    url = normalize_website(url)
    if not url:
        return ""
    try:
        host = urlparse(url).netloc.lower().split(":")[0]
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def find_duplicate(conn, name, domain=""):
    """按域名优先、公司名归一化次之查找重复公司。返回公司 id 或 None。"""
    domain = (domain or "").strip().lower()
    if domain:
        row = conn.execute(
            "SELECT id FROM companies WHERE domain = ? LIMIT 1", (domain,)
        ).fetchone()
        if row:
            return row["id"]
    norm = normalize_name(name)
    if norm:
        row = conn.execute(
            "SELECT id FROM companies WHERE name_norm = ? LIMIT 1", (norm,)
        ).fetchone()
        if row:
            return row["id"]
    return None


def upsert_company(conn, data):
    """新建公司；若命中重复，则仅补齐空白字段。返回 (id, created)。"""
    name = (data.get("name") or "").strip()
    if not name:
        raise ValueError("公司名称不能为空")
    website = normalize_website(data.get("website", ""))
    domain = data.get("domain") or domain_of(website)
    company_type = data.get("company_type") or "未知"
    if company_type not in COMPANY_TYPES:
        company_type = "未知"
    status = data.get("status") or "新线索"
    if status not in STATUSES:
        status = "新线索"
    source = data.get("source_channel") or "手动"
    if source not in SOURCES:
        source = "手动"
    ts = now_str()

    existing_id = find_duplicate(conn, name, domain)
    if existing_id:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (existing_id,)).fetchone()
        fill = {}
        for key in ("website", "domain", "country", "main_products", "size_hint",
                    "email", "phone", "address", "tags", "notes", "next_follow_up"):
            value = (data.get(key) or "").strip() if isinstance(data.get(key), str) else data.get(key)
            if value and not (row[key] or "").strip():
                fill[key] = value
        if domain and not row["domain"]:
            fill["domain"] = domain
        if fill:
            fill["updated_at"] = ts
            sets = ", ".join(f"{k} = ?" for k in fill)
            conn.execute(
                f"UPDATE companies SET {sets} WHERE id = ?",
                list(fill.values()) + [existing_id],
            )
            conn.commit()
        return existing_id, False

    fields = {
        "name": name,
        "name_norm": normalize_name(name),
        "domain": domain,
        "website": website,
        "country": (data.get("country") or "").strip(),
        "company_type": company_type,
        "main_products": (data.get("main_products") or "").strip(),
        "size_hint": (data.get("size_hint") or "").strip(),
        "email": (data.get("email") or "").strip(),
        "phone": (data.get("phone") or "").strip(),
        "address": (data.get("address") or "").strip(),
        "source_channel": source,
        "source_keyword": (data.get("source_keyword") or "").strip(),
        "status": status,
        "tags": (data.get("tags") or "").strip(),
        "next_follow_up": (data.get("next_follow_up") or "").strip(),
        "notes": (data.get("notes") or "").strip(),
        "created_at": ts,
        "updated_at": ts,
    }
    cols = ", ".join(fields.keys())
    marks = ", ".join("?" for _ in fields)
    cur = conn.execute(
        f"INSERT INTO companies ({cols}) VALUES ({marks})", list(fields.values())
    )
    conn.commit()
    return cur.lastrowid, True


def get_company(conn, company_id):
    row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    return dict(row) if row else None


def is_blacklisted(conn, domain="", name=""):
    """域名或公司名命中黑名单（人工忽略过的线索）时返回 True。"""
    domain = (domain or "").strip().lower()
    norm = normalize_name(name)
    if domain:
        row = conn.execute("SELECT id FROM blacklist WHERE domain = ? LIMIT 1", (domain,)).fetchone()
        if row:
            return True
    if norm:
        row = conn.execute("SELECT id FROM blacklist WHERE name_norm = ? LIMIT 1", (norm,)).fetchone()
        if row:
            return True
    return False


def add_blacklist(conn, domain="", name="", reason="人工忽略"):
    ts = now_str()
    conn.execute(
        "INSERT INTO blacklist (domain, name_norm, company_name, reason, created_at) VALUES (?, ?, ?, ?, ?)",
        ((domain or "").strip().lower(), normalize_name(name), (name or "").strip(), reason, ts),
    )
    conn.commit()


def pending_todo(conn, todo_type="lead", domain="", name_norm=""):
    """同类待办里是否已有相同域名/公司名（防止重复推荐）。"""
    domain = (domain or "").strip().lower()
    if domain:
        row = conn.execute(
            "SELECT id FROM todos WHERE todo_type = ? AND status = 'pending' AND domain = ? LIMIT 1",
            (todo_type, domain),
        ).fetchone()
        if row:
            return row["id"]
    if name_norm:
        row = conn.execute(
            "SELECT id FROM todos WHERE todo_type = ? AND status = 'pending' AND name_norm = ? LIMIT 1",
            (todo_type, name_norm),
        ).fetchone()
        if row:
            return row["id"]
    return None


TODO_FIELDS = [
    "todo_type", "company_name", "domain", "website", "country", "company_type",
    "main_products", "email", "phone", "address", "score", "reasons", "pitch",
    "source_url", "source_keyword", "source_channel", "email_subject", "email_body",
    "email_type", "company_id", "related_todo_id", "agent_run_id", "note",
]


def create_todo(conn, data, dedupe=True):
    """写入待办；默认按「同类型 + 域名/公司名」去重。返回 (id, created)。"""
    name = (data.get("company_name") or "").strip()
    if not name:
        raise ValueError("待办缺少公司名称")
    domain = (data.get("domain") or domain_of(data.get("website", ""))).strip().lower()
    norm = normalize_name(name)
    todo_type = data.get("todo_type") or "lead"
    if todo_type not in TODO_TYPES:
        todo_type = "lead"
    if dedupe and todo_type in ("lead", "email"):
        exists = pending_todo(conn, todo_type, domain, norm)
        if exists:
            return exists, False
    fields = {
        "name_norm": norm,
        "status": "pending",
        "created_at": now_str(),
        "updated_at": now_str(),
    }
    for key in TODO_FIELDS:
        value = data.get(key)
        if value is None:
            continue
        fields[key] = value.strip() if isinstance(value, str) else value
    fields["todo_type"] = todo_type
    cols = ", ".join(fields.keys())
    marks = ", ".join("?" for _ in fields)
    cur = conn.execute(f"INSERT INTO todos ({cols}) VALUES ({marks})", list(fields.values()))
    conn.commit()
    return cur.lastrowid, True


def sync_followup_todos(conn):
    """把客户库中已到跟进日期的客户补成「待跟进客户」待办。"""
    today = today_str()
    rows = conn.execute(
        "SELECT id, name, country, company_type, main_products, email, phone, website, domain, "
        "next_follow_up, ai_score, ai_reasons, ai_pitch FROM companies "
        "WHERE next_follow_up <> '' AND next_follow_up <= ? AND status NOT IN ('成交','无效')",
        (today,),
    ).fetchall()
    created = 0
    for row in rows:
        if conn.execute(
            "SELECT id FROM todos WHERE todo_type = 'followup' AND status = 'pending' AND company_id = ? LIMIT 1",
            (row["id"],),
        ).fetchone():
            continue
        conn.execute(
            "INSERT INTO todos (todo_type, status, company_name, name_norm, domain, website, country, "
            "company_type, main_products, email, phone, score, reasons, pitch, source_url, source_channel, "
            "company_id, note, created_at, updated_at) VALUES "
            "('followup','pending',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["name"], normalize_name(row["name"]), row["domain"] or "", row["website"] or "",
             row["country"] or "", row["company_type"] or "", row["main_products"] or "",
             row["email"] or "", row["phone"] or "", row["ai_score"], row["ai_reasons"] or "",
             row["ai_pitch"] or "", row["website"] or "", "客户库", row["id"],
             "计划跟进日期：" + (row["next_follow_up"] or ""), now_str(), now_str()),
        )
        created += 1
    if created:
        conn.commit()
    return created


def get_agent_task(conn, task_id):
    row = conn.execute("SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(row) if row else None


def update_company(conn, company_id, data):
    allowed = [
        "name", "website", "country", "company_type", "main_products", "size_hint",
        "email", "phone", "address", "source_channel", "source_keyword", "status",
        "tags", "next_follow_up", "notes", "ai_score", "ai_reasons", "ai_pitch",
        "ai_summary", "ai_scored_at", "ai_mode", "crawl_text", "crawl_pages",
        "crawled_at", "last_contact_at",
    ]
    updates = {}
    for key in allowed:
        if key not in data:
            continue
        value = data[key]
        if key == "website":
            value = normalize_website(value)
            updates["domain"] = domain_of(value)
        if key == "name":
            value = (value or "").strip()
            if not value:
                continue
            updates["name_norm"] = normalize_name(value)
        if key == "company_type" and value not in COMPANY_TYPES:
            value = "未知"
        if key == "status" and value not in STATUSES:
            value = "新线索"
        updates[key] = value
    if not updates:
        return
    updates["updated_at"] = now_str()
    sets = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(
        f"UPDATE companies SET {sets} WHERE id = ?",
        list(updates.values()) + [company_id],
    )
    conn.commit()
