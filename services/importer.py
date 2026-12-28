"""Excel / CSV 批量导入导出：列名映射、去重、错误行提示。"""
import csv
import io
import os
import re
from datetime import datetime

from db import COMPANY_TYPES, STATUSES, normalize_website, upsert_company

FIELD_DEFS = [
    ("name", "公司名称*", ["公司名称", "公司", "客户名称", "企业名称", "company", "company name", "name", "organization"]),
    ("website", "官网", ["官网", "网址", "网站", "公司网址", "website", "url", "web", "domain", "site"]),
    ("country", "国家/地区", ["国家", "地区", "国家地区", "国家/地区", "country", "region"]),
    ("company_type", "类型", ["类型", "公司类型", "客户类型", "type", "company type"]),
    ("main_products", "主营产品", ["主营产品", "产品", "业务", "经营范围", "products", "main products", "business"]),
    ("size_hint", "规模线索", ["规模", "公司规模", "员工数", "size", "employees", "company size"]),
    ("email", "邮箱", ["邮箱", "邮箱地址", "电子邮箱", "email", "e-mail", "mail"]),
    ("phone", "电话", ["电话", "联系电话", "手机", "phone", "tel", "telephone", "mobile"]),
    ("address", "地址", ["地址", "公司地址", "address"]),
    ("status", "状态", ["状态", "客户状态", "status"]),
    ("tags", "标签", ["标签", "tag", "tags"]),
    ("next_follow_up", "下次跟进", ["下次跟进", "跟进时间", "next follow up", "next_follow_up"]),
    ("notes", "备注", ["备注", "说明", "notes", "remark", "remarks", "comment"]),
]

EXPORT_COLUMNS = [
    ("name", "公司名称"), ("website", "官网"), ("country", "国家/地区"),
    ("company_type", "类型"), ("main_products", "主营产品"), ("size_hint", "规模线索"),
    ("email", "邮箱"), ("phone", "电话"), ("address", "地址"),
    ("source_channel", "来源渠道"), ("source_keyword", "来源关键词"),
    ("ai_score", "AI评分"), ("ai_reasons", "AI评分理由"), ("status", "状态"),
    ("tags", "标签"), ("next_follow_up", "下次跟进"), ("last_contact_at", "最近跟进"),
    ("created_at", "创建时间"), ("notes", "备注"),
]

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


class ImportError_(Exception):
    pass


def _norm_header(text):
    return re.sub(r"[\s_\-/（）()]+", "", str(text or "").lower())


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise ImportError_("缺少 openpyxl，请先执行 pip install -r requirements.txt")
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            raise ImportError_("表格是空的")
        headers = [_cell(h) or f"列{i + 1}" for i, h in enumerate(rows[0])]
        data = []
        for raw in rows[1:]:
            if raw is None:
                continue
            item = {headers[i]: _cell(raw[i]) if i < len(raw) else "" for i in range(len(headers))}
            if any(v for v in item.values()):
                data.append(item)
        return headers, data
    if ext in (".csv", ".txt"):
        raw = open(path, "rb").read()
        text = None
        for encoding in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin-1"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ImportError_("无法识别文件编码，请另存为 UTF-8 或 GBK 编码的 CSV")
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
        reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        if not reader:
            raise ImportError_("文件是空的")
        headers = [_cell(h) or f"列{i + 1}" for i, h in enumerate(reader[0])]
        data = []
        for raw_row in reader[1:]:
            item = {headers[i]: _cell(raw_row[i]) if i < len(raw_row) else "" for i in range(len(headers))}
            if any(v for v in item.values()):
                data.append(item)
        return headers, data
    if ext == ".xls":
        raise ImportError_("暂不支持旧版 .xls，请在 Excel 中另存为 .xlsx 或 .csv 后再导入")
    raise ImportError_("仅支持 .xlsx / .csv 文件")


def suggest_mapping(headers):
    mapping = {}
    normalized = [(h, _norm_header(h)) for h in headers]
    for field, _label, synonyms in FIELD_DEFS:
        matched = ""
        for synonym in synonyms:
            key = _norm_header(synonym)
            for header, norm in normalized:
                if norm == key:
                    matched = header
                    break
            if matched:
                break
        if not matched:
            for synonym in synonyms:
                key = _norm_header(synonym)
                for header, norm in normalized:
                    if key and (key in norm or norm in key):
                        matched = header
                        break
                if matched:
                    break
        mapping[field] = matched
    return mapping


def import_rows(conn, rows, mapping, default_country="", keyword=""):
    name_header = (mapping or {}).get("name") or ""
    if not name_header:
        raise ImportError_("请先映射「公司名称」列")

    created = 0
    skipped = 0
    errors = []
    for index, row in enumerate(rows, start=2):
        if len(errors) >= 100:
            errors.append({"row": index, "message": "错误过多，已停止记录后续错误"})
            break

        def value(field):
            header = (mapping or {}).get(field) or ""
            return (row.get(header) or "").strip() if header else ""

        name = value("name")
        if not name:
            if any((v or "").strip() for v in row.values()):
                errors.append({"row": index, "message": "缺少公司名称"})
            continue
        email = value("email")
        if email and not EMAIL_RE.match(email):
            errors.append({"row": index, "message": f"邮箱格式不正确：{email}"})
            continue
        website = normalize_website(value("website"))
        if website and "." not in website.replace("https://", "").replace("http://", ""):
            errors.append({"row": index, "message": f"官网地址不合法：{website}"})
            continue

        company_type = value("company_type") or "未知"
        if company_type not in COMPANY_TYPES:
            company_type = "未知"
        status = value("status") or "新线索"
        if status not in STATUSES:
            status = "新线索"

        data = {
            "name": name,
            "website": website,
            "country": value("country") or default_country,
            "company_type": company_type,
            "main_products": value("main_products"),
            "size_hint": value("size_hint"),
            "email": email,
            "phone": value("phone"),
            "address": value("address"),
            "status": status,
            "tags": value("tags"),
            "next_follow_up": value("next_follow_up"),
            "notes": value("notes"),
            "source_channel": "导入",
            "source_keyword": keyword,
        }
        try:
            _cid, is_new = upsert_company(conn, data)
        except ValueError as exc:
            errors.append({"row": index, "message": str(exc)})
            continue
        if is_new:
            created += 1
        else:
            skipped += 1
    return {
        "total_rows": len(rows),
        "created": created,
        "skipped": skipped,
        "errors": errors,
    }


def build_companies_xlsx(companies):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "客户列表"
    header_fill = PatternFill("solid", fgColor="1D4ED8")
    header_font = Font(color="FFFFFF", bold=True)

    for col, (_key, label) in enumerate(EXPORT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center")

    for row_index, company in enumerate(companies, start=2):
        for col, (key, _label) in enumerate(EXPORT_COLUMNS, start=1):
            value = company.get(key, "")
            if key == "ai_reasons" and value:
                try:
                    import json
                    value = "\n".join(json.loads(value))
                except (ValueError, TypeError):
                    pass
            ws.cell(row=row_index, column=col, value=value if value is not None else "")

    widths = [30, 32, 12, 10, 34, 14, 28, 20, 34, 10, 18, 8, 40, 10, 16, 12, 18, 18, 34]
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(EXPORT_COLUMNS))}{max(2, len(companies) + 1)}"
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    return stream


def build_import_template_csv():
    headers = ["公司名称", "官网", "国家/地区", "类型", "主营产品", "规模线索", "邮箱", "电话", "地址", "状态", "标签", "下次跟进", "备注"]
    sample = ["Sun Power Trading GmbH", "https://example.com", "德国", "经销商", "solar panels, inverters", "20-50人", "sales@example.com", "+49 30 123456", "Berlin, Germany", "新线索", "示例,经销商", "2026-01-10", "示例行，可删除"]
    text = ",".join(headers) + "\n" + ",".join(sample) + "\n"
    return text.encode("utf-8-sig")
