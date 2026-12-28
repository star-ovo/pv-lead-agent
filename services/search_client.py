"""搜索获客：支持 Serper / SerpAPI / Google Custom Search / Bing 四种搜索 API。"""
import re

import requests

from db import domain_of, get_settings

BLOCKED_DOMAINS = [
    "alibaba.com", "made-in-china.com", "globalsources.com", "indiamart.com",
    "tradeindia.com", "europages.com", "europages.co.uk", "amazon.com", "amazon.de",
    "amazon.co.uk", "ebay.com", "linkedin.com", "facebook.com", "youtube.com",
    "twitter.com", "x.com", "instagram.com", "pinterest.com", "wikipedia.org",
    "yelp.com", "yellowpages.com", "crunchbase.com", "bloomberg.com", "reuters.com",
    "prnewswire.com", "businesswire.com", "glassdoor.com", "indeed.com", "reddit.com",
    "quora.com", "tiktok.com", "1688.com", "hc360.com", "enfsolar.com", "solarbe.com",
    "googleshopping.com", "allexportimport.com", "kompass.com", "dnb.com",
]

COUNTRY_CODES = {
    "德国": "de", "美国": "us", "巴西": "br", "荷兰": "nl", "西班牙": "es", "意大利": "it",
    "波兰": "pl", "澳大利亚": "au", "日本": "jp", "南非": "za", "印度": "in", "越南": "vn",
    "沙特": "sa", "沙特阿拉伯": "sa", "阿联酋": "ae", "土耳其": "tr", "墨西哥": "mx",
    "智利": "cl", "法国": "fr", "英国": "uk", "泰国": "th", "菲律宾": "ph", "印尼": "id",
    "印度尼西亚": "id", "马来西亚": "my", "韩国": "kr", "加拿大": "ca", "奥地利": "at",
    "瑞士": "ch", "比利时": "be", "瑞典": "se", "丹麦": "dk", "挪威": "no", "葡萄牙": "pt",
    "希腊": "gr", "以色列": "il", "埃及": "eg", "尼日利亚": "ng", "肯尼亚": "ke",
    "哥伦比亚": "co", "阿根廷": "ar", "秘鲁": "pe", "巴基斯坦": "pk", "孟加拉": "bd",
    "乌克兰": "ua", "罗马尼亚": "ro", "匈牙利": "hu", "捷克": "cz", "新西兰": "nz",
    "germany": "de", "usa": "us", "united states": "us", "brazil": "br",
    "netherlands": "nl", "spain": "es", "italy": "it", "poland": "pl",
    "australia": "au", "japan": "jp", "south africa": "za", "india": "in",
    "vietnam": "vn", "saudi arabia": "sa", "uae": "ae", "turkey": "tr",
    "mexico": "mx", "chile": "cl", "france": "fr", "uk": "uk", "thailand": "th",
}

BLOCKED_SUFFIX = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip")


class SearchError(Exception):
    pass


def country_code(region):
    region = (region or "").strip()
    if not region:
        return ""
    return COUNTRY_CODES.get(region.lower()) or COUNTRY_CODES.get(region) or ""


def _is_blocked(domain):
    for blocked in BLOCKED_DOMAINS:
        if domain == blocked or domain.endswith("." + blocked):
            return True
    return False


def _extract_name(title, domain):
    name = re.sub(r"\s+", " ", title or "").strip()
    name = re.split(r"\s+[\|–—]\s+|\s+-\s+", name)[0].strip()
    name = re.sub(r"\s*(official site|official website|homepage|home page|home)\s*$", "", name, flags=re.I)
    if not name:
        label = (domain.split(".")[0] if domain else "").replace("-", " ").strip()
        name = label.title()
    return name[:80]


def _query(keyword, region):
    keyword = (keyword or "").strip()
    region = (region or "").strip()
    return f"{keyword} {region}".strip() if region else keyword


def _request_json(method, url, **kwargs):
    try:
        resp = requests.request(method, url, timeout=30, **kwargs)
    except requests.RequestException as exc:
        raise SearchError(f"搜索接口请求失败：{exc}")
    if resp.status_code >= 400:
        detail = resp.text[:300].replace("\n", " ")
        raise SearchError(f"搜索接口返回 {resp.status_code}：{detail}")
    try:
        return resp.json()
    except ValueError:
        raise SearchError("搜索接口返回的不是 JSON，请检查 Key 或服务商选择")


def _serper(key, query, region, num):
    data = _request_json(
        "POST", "https://google.serper.dev/search",
        headers={"X-API-KEY": key, "Content-Type": "application/json"},
        json={"q": query, "num": num, "hl": "en", "gl": country_code(region) or "us"},
    )
    return data.get("organic") or []


def _serpapi(key, query, region, num):
    data = _request_json(
        "GET", "https://serpapi.com/search.json",
        params={
            "engine": "google", "q": query, "num": num, "hl": "en",
            "gl": country_code(region) or "us", "api_key": key,
        },
    )
    return data.get("organic_results") or []


def _google_cse(key, cx, query, region, num):
    data = _request_json(
        "GET", "https://www.googleapis.com/customsearch/v1",
        params={
            "key": key, "cx": cx, "q": query, "num": min(num, 10),
            "hl": "en", "gl": country_code(region) or "us",
        },
    )
    return data.get("items") or []


def _bing(key, query, region, num):
    data = _request_json(
        "GET", "https://api.bing.microsoft.com/v7.0/search",
        headers={"Ocp-Apim-Subscription-Key": key},
        params={"q": query, "count": num, "mkt": "en-US", "responseFilter": "Webpages"},
    )
    return ((data.get("webPages") or {}).get("value")) or []


def run_search(conn, keyword, region="", num=10, overrides=None):
    """执行搜索并返回候选公司列表；未配置 Key 时给出明确提示。"""
    settings = get_settings(conn)
    provider = settings.get("search_provider") or "serper"
    key = (settings.get("search_api_key") or "").strip()
    cx = (settings.get("search_cx") or "").strip()
    for field, value in (overrides or {}).items():
        if not str(value or "").strip():
            continue
        if field == "search_provider":
            provider = str(value).strip()
        elif field == "search_api_key":
            key = str(value).strip()
        elif field == "search_cx":
            cx = str(value).strip()
    if not key:
        raise SearchError("未配置搜索 API Key。可在「设置」页填写，或使用页面上的「手动粘贴 URL 列表」导入方式。")
    if not (keyword or "").strip():
        raise SearchError("请填写产品关键词")
    try:
        num = max(1, min(int(num or 10), 20))
    except (TypeError, ValueError):
        num = 10
    query = _query(keyword, region)

    if provider == "serper":
        items = _serper(key, query, region, num)
    elif provider == "serpapi":
        items = _serpapi(key, query, region, num)
    elif provider == "google_cse":
        if not cx:
            raise SearchError("Google Custom Search 需要同时填写 API Key 与搜索引擎 ID（cx）。")
        items = _google_cse(key, cx, query, region, num)
    elif provider == "bing":
        items = _bing(key, query, region, num)
    else:
        raise SearchError(f"不支持的搜索服务商：{provider}")

    candidates = []
    seen_domains = set()
    for item in items:
        link = (item.get("link") or item.get("url") or "").strip()
        if not link.lower().startswith("http") or link.lower().endswith(BLOCKED_SUFFIX):
            continue
        domain = domain_of(link)
        if not domain or _is_blocked(domain) or domain in seen_domains:
            continue
        seen_domains.add(domain)
        title = item.get("title") or ""
        snippet = item.get("snippet") or item.get("description") or ""
        candidates.append({
            "name": _extract_name(title, domain),
            "website": link,
            "domain": domain,
            "snippet": re.sub(r"\s+", " ", snippet).strip()[:300],
            "title": title,
            "provider": provider,
        })
    return candidates


def test_search(conn, overrides=None):
    settings = get_settings(conn)
    key = (settings.get("search_api_key") or "").strip()
    for field, value in (overrides or {}).items():
        if field == "search_api_key" and str(value or "").strip():
            key = str(value).strip()
    if not key:
        return {"ok": False, "message": "尚未填写搜索 API Key"}
    candidates = run_search(conn, "solar panel distributor", "Germany", num=3, overrides=overrides)
    return {"ok": True, "count": len(candidates),
            "message": f"搜索接口可用，测试查询返回 {len(candidates)} 条候选公司"}
