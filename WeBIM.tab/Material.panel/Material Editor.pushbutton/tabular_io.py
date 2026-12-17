# -*- coding: utf-8 -*-
"""Lightweight CSV and XLSX reader/writer compatible with IronPython 2.7 & Python 3.

No external packages (openpyxl/pandas/Excel COM) required.
"""

import codecs
import csv
import os
import zipfile
import xml.etree.ElementTree as ET

try:
    unicode
except NameError:
    unicode = str


def _to_unicode(val):
    if val is None:
        return u""
    if isinstance(val, unicode):
        return val
    for enc in ("utf-8-sig", "utf-8", "cp1258", "cp1252", "latin-1"):
        try:
            return val.decode(enc)
        except Exception:
            pass
    try:
        return unicode(str(val))
    except Exception:
        return u""


def _col_letters_to_index(col_str):
    """Convert Excel column letters (e.g. 'A', 'Z', 'AA') to 0-based index."""
    idx = 0
    for ch in col_str:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
        elif "a" <= ch <= "z":
            idx = idx * 26 + (ord(ch) - ord("a") + 1)
    return max(0, idx - 1)


def _split_cell_ref(ref):
    """Extract 0-based column index from cell reference like 'C12'."""
    if not ref:
        return None
    letters = []
    for ch in ref:
        if ch.isalpha():
            letters.append(ch)
        else:
            break
    if not letters:
        return None
    return _col_letters_to_index("".join(letters))


def _local_tag(tag):
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _read_xlsx_shared_strings(zf):
    """Parse xl/sharedStrings.xml into a list of unicode strings."""
    names = zf.namelist()
    target = None
    for n in names:
        if n.lower() == "xl/sharedstrings.xml":
            target = n
            break
    if not target:
        return []

    strings = []
    data = zf.read(target)
    root = ET.fromstring(data)
    for si in root:
        if _local_tag(si.tag) != "si":
            continue
        parts = []
        for elem in si.iter():
            if _local_tag(elem.tag) == "t" and elem.text:
                parts.append(_to_unicode(elem.text))
        strings.append(u"".join(parts))
    return strings


def _find_first_sheet_path(zf):
    """Find the first worksheet XML path inside the xlsx archive."""
    names = zf.namelist()
    # Prefer sheet1.xml if present
    for n in names:
        if n.lower() == "xl/worksheets/sheet1.xml":
            return n
    sheets = sorted([n for n in names if n.lower().startswith("xl/worksheets/sheet") and n.lower().endswith(".xml")])
    if sheets:
        return sheets[0]
    return None


def read_xlsx_rows(file_path):
    """Read rows from the first sheet of an .xlsx file as list of unicode string lists."""
    rows = []
    with zipfile.ZipFile(file_path, "r") as zf:
        shared = _read_xlsx_shared_strings(zf)
        sheet_path = _find_first_sheet_path(zf)
        if not sheet_path:
            raise ValueError(u"Không tìm thấy worksheet trong file XLSX.")

        root = ET.fromstring(zf.read(sheet_path))
        for elem in root.iter():
            if _local_tag(elem.tag) != "row":
                continue
            row_cells = {}
            max_col = -1
            next_col = 0
            for cell in elem:
                if _local_tag(cell.tag) != "c":
                    continue
                ref = cell.attrib.get("r", "")
                col_idx = _split_cell_ref(ref)
                if col_idx is None:
                    col_idx = next_col
                next_col = col_idx + 1
                if col_idx > max_col:
                    max_col = col_idx

                cell_type = cell.attrib.get("t", "")
                val = u""
                if cell_type == "inlineStr":
                    parts = []
                    for sub in cell.iter():
                        if _local_tag(sub.tag) == "t" and sub.text:
                            parts.append(_to_unicode(sub.text))
                    val = u"".join(parts)
                else:
                    v_text = None
                    for sub in cell:
                        if _local_tag(sub.tag) == "v":
                            v_text = sub.text
                            break
                    if v_text is not None:
                        if cell_type == "s":
                            try:
                                s_idx = int(v_text)
                                val = shared[s_idx] if 0 <= s_idx < len(shared) else u""
                            except Exception:
                                val = _to_unicode(v_text)
                        elif cell_type == "b":
                            val = u"TRUE" if v_text == "1" else u"FALSE"
                        else:
                            val = _to_unicode(v_text)
                row_cells[col_idx] = val

            if max_col >= 0:
                row_list = [row_cells.get(i, u"") for i in range(max_col + 1)]
                rows.append(row_list)
    return rows


def read_csv_rows(file_path):
    """Read rows from a CSV file as list of unicode string lists."""
    with open(file_path, "rb") as f:
        raw = f.read()

    text = _to_unicode(raw)
    if text.startswith(u"\ufeff"):
        text = text[1:]

    lines = text.splitlines()
    if not lines:
        return []

    # Detect delimiter from header line
    header = lines[0]
    delimiter = ","
    if header.count(";") > header.count(",") and header.count(";") >= header.count("\t"):
        delimiter = ";"
    elif header.count("\t") > header.count(","):
        delimiter = "\t"

    rows = []
    # IronPython csv module works with UTF-8 encoded str in Py2, or str in Py3
    is_py2 = unicode is not str
    if is_py2:
        encoded_lines = [line.encode("utf-8") for line in lines]
        reader = csv.reader(encoded_lines, delimiter=str(delimiter))
        for row in reader:
            rows.append([_to_unicode(c) for c in row])
    else:
        reader = csv.reader(lines, delimiter=delimiter)
        for row in reader:
            rows.append([_to_unicode(c) for c in row])
    return rows


def read_table_dicts(file_path):
    """Read .xlsx or .csv into (headers, list_of_dicts) with normalized header keys."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".xlsx":
        rows = read_xlsx_rows(file_path)
    elif ext == ".csv":
        rows = read_csv_rows(file_path)
    else:
        raise ValueError(u"Định dạng không hỗ trợ: {}. Hãy dùng .xlsx hoặc .csv.".format(ext))

    # Skip leading completely empty rows
    while rows and not any(c.strip() for c in rows[0]):
        rows.pop(0)

    if not rows:
        return [], []

    headers = [h.strip() for h in rows[0]]
    records = []
    for r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        rec = {}
        for idx, h in enumerate(headers):
            if not h:
                continue
            rec[h] = r[idx].strip() if idx < len(r) else u""
        records.append(rec)
    return headers, records


def write_csv_dicts(file_path, headers, records):
    """Write list of dicts to UTF-8 BOM CSV so Excel opens Vietnamese text cleanly."""
    is_py2 = unicode is not str
    if is_py2:
        with open(file_path, "wb") as f:
            f.write(codecs.BOM_UTF8)
            writer = csv.writer(f)
            writer.writerow([_to_unicode(h).encode("utf-8") for h in headers])
            for rec in records:
                writer.writerow([_to_unicode(rec.get(h, u"")).encode("utf-8") for h in headers])
    else:
        with open(file_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([_to_unicode(h) for h in headers])
            for rec in records:
                writer.writerow([_to_unicode(rec.get(h, u"")) for h in headers])
