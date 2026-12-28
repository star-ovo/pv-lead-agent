"""官网信息抓取：遵守 robots.txt、限制并发与间隔、失败重试、只读取公开页面。"""
import random
import re
import threading
import time
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from db import domain_of, normalize_website

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 LocalCRMResearch/1.0"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+|00)?\d[\d\s().\-]{6,18}\d")
BAD_EMAIL_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js", ".ico")
BAD_EMAIL_PARTS = ("example.com", "sentry", "wixpress", "domain.com", "email.com", "yourdomain")

CONTACT_HINTS = ["contact", "contact-us", "contactus", "kontakt", "contacto", "contatti", "联系", "about", "about-us",
                 "aboutus", "company", "impressum", "uber-uns", "quienes-somos", "chi-siamo", "nous-connaitre"]

_robots_cache = {}
_robots_lock = threading.Lock()


def _clean(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def robots_allowed(url, timeout=8):
    """检查 robots.txt 是否允许抓取。无法获取 robots.txt 时按允许处理。"""
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return False
    root = f"{parsed.scheme}://{parsed.netloc}"
    with _robots_lock:
        parser = _robots_cache.get(root)
        if parser is None:
            parser = RobotFileParser()
            try:
                resp = requests.get(root + "/robots.txt", headers=HEADERS, timeout=timeout)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                elif resp.status_code in (401, 403):
                    parser.disallow_all = True
                else:
                    parser.allow_all = True
            except requests.RequestException:
                parser.allow_all = True
            _robots_cache[root] = parser
    try:
        return parser.can_fetch(USER_AGENT, url)
    except Exception:
        return True


def fetch_page(url, timeout=15, respect_robots=True):
    result = {"url": url, "ok": False, "status": 0, "error": "", "skipped": False, "html": "", "final_url": url}
    if respect_robots and not robots_allowed(url, timeout=min(timeout, 8)):
        result["skipped"] = True
        result["error"] = "robots.txt 不允许抓取"
        return result

    last_error = ""
    for attempt in range(3):  # 首次请求 + 最多 2 次重试
        try:
            resp = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
            result["status"] = resp.status_code
            result["final_url"] = resp.url
            if resp.status_code >= 400:
                last_error = f"HTTP {resp.status_code}"
            else:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "html" not in ctype and "text" not in ctype:
                    last_error = f"非网页内容（{ctype or '未知'}），已跳过"
                    result["error"] = last_error
                    return result
                resp.encoding = resp.apparent_encoding or resp.encoding or "utf-8"
                result["ok"] = True
                result["html"] = resp.text
                return result
        except requests.RequestException as exc:
            last_error = str(exc)[:200]
        if attempt < 2:
            time.sleep(1.2 * (attempt + 1))
    result["error"] = last_error or "请求失败"
    return result


def extract(html, base_url):
    """从页面 HTML 中提取公开的联系方式、简介、地址与候选子页面链接。"""
    info = {
        "emails": [], "phones": [], "description": "", "title": "",
        "address": "", "text": "", "links": [],
    }
    raw_emails = EMAIL_RE.findall(html or "")
    emails = []
    for email in raw_emails:
        e = email.strip().strip(".").lower()
        if e.endswith(BAD_EMAIL_SUFFIX) or any(p in e for p in BAD_EMAIL_PARTS):
            continue
        if len(e) > 80:
            continue
        if e not in emails:
            emails.append(e)
    info["emails"] = emails[:8]

    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    title_tag = soup.find("title")
    info["title"] = _clean(title_tag.get_text()) if title_tag else ""

    desc = ""
    meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    if meta and meta.get("content"):
        desc = _clean(meta["content"])
    if not desc:
        og = soup.find("meta", attrs={"property": "og:description"})
        if og and og.get("content"):
            desc = _clean(og["content"])
    info["description"] = desc[:400]

    text = _clean(soup.get_text(" ", strip=True))
    info["text"] = text[:9000]

    phones = []
    for match in PHONE_RE.findall(text):
        digits = re.sub(r"\D", "", match)
        if 8 <= len(digits) <= 15 and digits not in [re.sub(r"\D", "", p) for p in phones]:
            phones.append(_clean(match))
    info["phones"] = phones[:4]

    address = ""
    addr_tag = soup.find("address")
    if addr_tag:
        candidate = _clean(addr_tag.get_text(" "))
        if 8 <= len(candidate) <= 200:
            address = candidate
    if not address:
        pattern = re.compile("address|addr|headquarter|location|hq", re.I)
        for tag in soup.find_all(True):
            if tag.name in ("script", "style", "a", "span", "p", "li"):
                continue
            classes = " ".join(tag.get("class") or [])
            if pattern.search(classes) or pattern.search(tag.get("id") or ""):
                candidate = _clean(tag.get_text(" "))
                if 10 <= len(candidate) <= 200:
                    address = candidate
                    break
    info["address"] = address

    base_domain = domain_of(base_url)
    seen = set()
    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        full = urljoin(base_url, href)
        if not full.lower().startswith("http"):
            continue
        if domain_of(full) != base_domain or full in seen:
            continue
        label = (_clean(a.get_text(" ")) + " " + href).lower()
        if not any(hint in label for hint in CONTACT_HINTS):
            continue
        seen.add(full)
        is_contact = "contact" in label or "kontakt" in label or "联系" in label
        links.append((0 if is_contact else 1, full))
    links.sort(key=lambda item: item[0])
    info["links"] = [link for _, link in links[:6]]
    return info


def crawl_site(website, settings):
    """抓取首页 + About/Contact 等公开页面，返回汇总信息。"""
    respect_robots = str(settings.get("crawl_respect_robots", "1")) == "1"
    try:
        timeout = float(settings.get("crawl_timeout", 15) or 15)
    except ValueError:
        timeout = 15
    try:
        max_pages = max(1, int(settings.get("crawl_max_pages", 3) or 3))
    except ValueError:
        max_pages = 3
    try:
        interval_min = float(settings.get("crawl_interval_min", 1) or 1)
        interval_max = float(settings.get("crawl_interval_max", 3) or 3)
    except ValueError:
        interval_min, interval_max = 1.0, 3.0
    if interval_max < interval_min:
        interval_max = interval_min

    start = normalize_website(website)
    summary = {
        "ok": False, "website": start, "pages": [], "emails": [], "phones": [],
        "address": "", "description": "", "title": "", "text": "", "error": "",
        "robots_blocked": 0,
    }
    if not start:
        summary["error"] = "公司没有可抓取的官网地址"
        return summary

    home = fetch_page(start, timeout=timeout, respect_robots=respect_robots)
    if not home["ok"] and start.startswith("https://"):
        alt = "http://" + start[len("https://"):]
        home = fetch_page(alt, timeout=timeout, respect_robots=respect_robots)
    if not home["ok"]:
        summary["error"] = home["error"] or "首页抓取失败"
        summary["robots_blocked"] = 1 if home.get("skipped") else 0
        return summary

    base = home["final_url"]
    home_info = extract(home["html"], base)
    summary["pages"].append({"url": base, "status": home["status"], "type": "首页"})
    summary["robots_blocked"] += 0

    emails = list(home_info["emails"])
    phones = list(home_info["phones"])
    address = home_info["address"]
    description = home_info["description"]
    texts = [home_info["text"]]
    title = home_info["title"]

    sub_links = home_info["links"][: max_pages - 1]
    for link in sub_links:
        delay = random.uniform(interval_min, interval_max)
        time.sleep(delay)
        page = fetch_page(link, timeout=timeout, respect_robots=respect_robots)
        if page.get("skipped"):
            summary["robots_blocked"] += 1
            continue
        if not page["ok"]:
            continue
        info = extract(page["html"], page["final_url"])
        summary["pages"].append({"url": page["final_url"], "status": page["status"], "type": "子页面"})
        for email in info["emails"]:
            if email not in emails:
                emails.append(email)
        for phone in info["phones"]:
            if len(phones) < 4 and phone not in phones:
                phones.append(phone)
        if not address and info["address"]:
            address = info["address"]
        if not description and info["description"]:
            description = info["description"]
        texts.append(info["text"])

    root_domain = domain_of(base)
    preferred = [e for e in emails if e.endswith("@" + root_domain) or ("." + root_domain) in e.split("@")[-1]]
    rest = [e for e in emails if e not in preferred]
    summary["emails"] = (preferred + rest)[:6]
    summary["phones"] = phones[:4]
    summary["address"] = address
    summary["description"] = description
    summary["title"] = title
    summary["text"] = "\n".join(texts)[:6000]
    summary["website"] = f"{urlparse(base).scheme}://{urlparse(base).netloc}"
    summary["ok"] = True
    return summary
