"""Bounded XLSX import/export using Open XML; never executes workbook formulas."""
import io
import math
import posixpath
import re
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

from .schemas import RecordInput
from .rules import STATUS_LABELS, local_time, parse_start, schedule

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
N = {"m": NS}
ACCOUNT_COLUMNS = (
    ("游戏ID", "game_id"), ("登录账号", "login_account"), ("分类", "category"),
    ("账号维护状态", "management_status"), ("资产备注", "asset_notes"),
    ("皮肤/装备", "equipment"), ("其他备注", "notes"), ("SteamID", "steam_id"),
    ("绑定手机", "phone"), ("邮箱账号", "email"), ("邮箱登录地址", "email_url"),
)
LEGACY_COLUMNS = (
    ("账号状态", "source_status"), ("封禁开始时间", "ban_start"), ("封禁天数", "ban_days"),
    ("段位", "rank"), ("等级", "level"),
)
ALIASES = dict((*ACCOUNT_COLUMNS, *LEGACY_COLUMNS))
ALIASES.update({"游戏 ID": "game_id", "账号": "login_account", "备注": "notes", "邮箱": "email",
                "分组": "category", "自定义状态": "management_status"})


def _xml(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("不支持含外部实体的工作簿")
    return ET.fromstring(data)


def _cell_text(cell, strings, formats):
    if cell.find("m:f", N) is not None:
        return None, True
    value = cell.find("m:v", N)
    raw = value.text if value is not None and value.text is not None else ""
    kind = cell.attrib.get("t")
    if kind == "inlineStr":
        raw = "".join(node.text or "" for node in cell.findall(".//m:t", N))
    elif kind == "s":
        raw = strings[int(raw)] if raw else ""
    elif kind == "e":
        raise ValueError("工作表存在错误单元格")
    elif not kind and raw:
        # Preserve integer identifiers. Excel itself may already have rounded >15 digits.
        if re.fullmatch(r"[-+]?\d+(\.0+)?", raw):
            raw = raw.split(".")[0]
        code = formats.get(int(cell.attrib.get("s", 0)), "")
        if raw.isdigit() and re.fullmatch(r"0{2,}", code):
            raw = raw.zfill(len(code))
    return raw, False


def read_workbook(content, category_override="", desktop=False):
    if len(content) > 5 * 1024 * 1024:
        raise ValueError("Excel文件最大5MB")
    records, errors, total = [], [], 0
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            infos = archive.infolist()
            if len(infos) > 1000 or sum(info.file_size for info in infos) > 30 * 1024 * 1024:
                raise ValueError("工作簿解压后过大，请拆分文件")
            if any(info.flag_bits & 1 for info in infos):
                raise ValueError("请先解除Excel文件密码保护")
            if "xl/vbaProject.bin" in archive.namelist():
                raise ValueError("不接受含宏的工作簿，请另存为.xlsx")
            workbook = _xml(archive.read("xl/workbook.xml"))
            props = workbook.find("m:workbookPr", N)
            epoch = datetime(1904, 1, 1) if props is not None and props.attrib.get("date1904") in ("1", "true") else datetime(1899, 12, 30)
            relations = _xml(archive.read("xl/_rels/workbook.xml.rels"))
            targets = {r.attrib["Id"]: r.attrib.get("Target", "") for r in relations if r.attrib.get("TargetMode") != "External"}
            strings = []
            if "xl/sharedStrings.xml" in archive.namelist():
                strings = ["".join(node.text or "" for node in item.findall(".//m:t", N)) for item in _xml(archive.read("xl/sharedStrings.xml")).findall("m:si", N)]
            formats = {}
            if "xl/styles.xml" in archive.namelist():
                styles = _xml(archive.read("xl/styles.xml"))
                custom = {int(item.attrib["numFmtId"]): item.attrib.get("formatCode", "") for item in styles.findall("m:numFmts/m:numFmt", N)}
                formats = {i: custom.get(int(x.attrib.get("numFmtId", 0)), "") for i, x in enumerate(styles.findall("m:cellXfs/m:xf", N))}
            sheets = workbook.findall("m:sheets/m:sheet", N)
            if len(sheets) > 30:
                raise ValueError("最多支持30个工作表")
            matched = 0
            for sheet in sheets:
                target = targets.get(sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"), "")
                path = posixpath.normpath(target.lstrip("/")) if target.startswith("/") else posixpath.normpath("xl/" + target)
                if not path.startswith("xl/worksheets/") or path not in archive.namelist():
                    continue
                root = _xml(archive.read(path))
                rows = root.findall("m:sheetData/m:row", N)
                mapping, header_index = {}, -1
                for index, row in enumerate(rows[:10]):
                    labels = {}
                    for cell in row.findall("m:c", N):
                        label, formula = _cell_text(cell, strings, formats)
                        if not formula and label in ALIASES:
                            labels[re.sub(r"\d", "", cell.attrib.get("r", ""))] = ALIASES[label]
                    if {"login_account", "game_id"}.intersection(labels.values()):
                        if desktop:
                            old_fields = {field for _, field in LEGACY_COLUMNS}
                            labels = {column: field for column, field in labels.items() if field not in old_fields}
                        mapping, header_index = labels, index
                        break
                if not mapping:
                    continue  # Includes the reference workbook's dropdown-settings sheet.
                matched += 1
                for row in rows[header_index + 1:]:
                    total += 1
                    if total > 6000:
                        raise ValueError("单次最多处理6000行，请拆分文件")
                    data, formula_field, issue = {}, False, None
                    for cell in row.findall("m:c", N):
                        field = mapping.get(re.sub(r"\d", "", cell.attrib.get("r", "")))
                        if not field:
                            continue
                        try:
                            value, formula = _cell_text(cell, strings, formats)
                        except (ValueError, IndexError):
                            issue = "字段含错误单元格或非法引用"
                            break
                        if formula:
                            formula_field = True
                        data[field] = value or ""
                    # Formula-only formatting rows must not become phantom accounts.
                    if not (str(data.get("game_id", "")).strip() or str(data.get("login_account", "")).strip()):
                        if formula_field or issue or any(data.get(field) for field in ("email", "asset_notes", "management_status")):
                            reason = issue or ("账号输入字段不能使用公式，请粘贴为文本值" if formula_field else "缺少游戏ID或登录账号")
                            errors.append({"sheet": sheet.attrib.get("name", ""), "row": row.attrib.get("r", ""), "reason": reason})
                        continue
                    try:
                        if formula_field or issue:
                            raise ValueError(issue or "账号输入字段不能使用公式，请粘贴为文本值")
                        data["category"] = category_override.strip() or data.get("category") or sheet.attrib.get("name", "未分类")
                        data["source_status"] = str(data.get("source_status", "")).strip()
                        date = data.get("ban_start")
                        if date:
                            if re.fullmatch(r"\d+(\.\d+)?", str(date)):
                                date = (epoch + timedelta(days=float(date))).strftime("%Y-%m-%d %H:%M:%S")
                            data["ban_start"] = str(date).replace("/", "-")
                        else:
                            data["ban_start"] = None
                        data["ban_days"] = float(data["ban_days"]) if data.get("ban_days") not in ("", None) else None
                        record = RecordInput.model_validate(data).model_dump()
                        schedule(record["source_status"], parse_start(record["ban_start"]), record["ban_days"])
                        records.append(record)
                    except (ValueError, TypeError, OverflowError):
                        # Do not echo cell values or validation objects containing credentials.
                        errors.append({"sheet": sheet.attrib.get("name", ""), "row": row.attrib.get("r", ""),
                                       "reason": "账号字段、日期或封禁天数无效；需同时填写开始时间和天数，输入字段不能含公式"})
                    if len(records) > 5000:
                        raise ValueError("单次最多导入5000个账号，请拆分文件")
            if not matched:
                raise ValueError("未找到账号表头，请使用模板或包含游戏ID、登录账号的原表")
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, RuntimeError):
        raise ValueError("无法读取工作簿，请使用未加密的标准.xlsx文件")
    return records, errors


def column_name(index):
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _clean_xml(value):
    return "".join(char for char in str(value) if char in "\t\r\n" or 32 <= ord(char) <= 0xD7FF or 0xE000 <= ord(char) <= 0xFFFD or 0x10000 <= ord(char) <= 0x10FFFF)[:32000]


def build_export(rows, server_now, desktop=False, template=False):
    """Spreadsheet cells keep imported text as text, including leading equals signs."""
    ET.register_namespace("", NS)
    root = ET.Element("worksheet", xmlns=NS)
    views = ET.SubElement(root, "sheetViews")
    view = ET.SubElement(views, "sheetView", workbookViewId="0")
    ET.SubElement(view, "pane", ySplit="1", topLeftCell="A2", activePane="bottomLeft", state="frozen")
    cols = ET.SubElement(root, "cols")
    columns = ACCOUNT_COLUMNS if desktop else (*ACCOUNT_COLUMNS, *LEGACY_COLUMNS)
    export_headers = [label for label, _ in columns]
    if not template:
        export_headers.extend(["所属用户", "官方封禁状态", "官方段位", "官方RP", "官方等级", "最近比赛", "官方数据更新时间", "最近同步提示"])
        if not desktop:
            export_headers.extend(["解封时间", "剩余时间", "当前状态"])
    for i in range(1, len(export_headers) + 1):
        ET.SubElement(cols, "col", min=str(i), max=str(i), width="25" if i not in (1, 8, 13) else "12", customWidth="1")
    body = ET.SubElement(root, "sheetData")
    matrices = [export_headers]
    for row in rows:
        values = [row.get(field, "") for _, field in columns]
        official = row.get('official') or {}
        ban_label = {'normal': '正常', 'temp': '临时封禁', 'permanent': '永久封禁'}.get(official.get('status'))
        if ban_label and official.get("error") and not official.get("ban_ok"):
            ban_label = "上次：" + ban_label
        values.extend([row.get("owner_name", ""), ban_label or "未同步/未知", official.get('rank_tier',''),
                       official.get('rank_point',''), official.get('survival_level',''),
                       official.get('latest_match',''), local_time(official.get('updated')), official.get('error','')])
        if not desktop:
            remaining = max(0, math.ceil((row.get("ban_until") or 0) - server_now))
            countdown = f"{remaining // 86400}天{remaining % 86400 // 3600}小时{remaining % 3600 // 60}分钟" if row["current_status"] == "temp" else ""
            values.extend([local_time(row.get("ban_until")), countdown, STATUS_LABELS[row["current_status"]]])
        matrices.append(values)
    for i, values in enumerate(matrices, 1):
        row = ET.SubElement(body, "row", r=str(i), ht="27", customHeight="1")
        for j, value in enumerate(values, 1):
            cell = ET.SubElement(row, "c", r=f"{column_name(j)}{i}", s="1" if i == 1 else "0")
            if isinstance(value, (int, float)) and math.isfinite(value):
                ET.SubElement(cell, "v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                ET.SubElement(ET.SubElement(cell, "is"), "t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = _clean_xml(value or "")
    ET.SubElement(root, "autoFilter", ref=f"A1:{column_name(len(export_headers))}{max(1, len(matrices))}")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>''')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="账号台账" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        archive.writestr("xl/styles.xml", f'<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Arial"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Arial"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF34343B"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf fontId="0" fillId="0" borderId="0" numFmtId="0" xfId="0"/><xf fontId="1" fillId="2" borderId="0" numFmtId="0" xfId="0"/></cellXfs></styleSheet>')
        archive.writestr("xl/worksheets/sheet1.xml", ET.tostring(root, encoding="utf-8", xml_declaration=True))
    return output.getvalue()
