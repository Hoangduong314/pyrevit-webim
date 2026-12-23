# -*- coding: utf-8 -*-
"""Revit Command Palette - Chat-style Bottom-docked Quick Launcher.

Features:
- Bắt phím Enter toàn cục (Window-level): Click chuột chọn dòng bất kỳ rồi bấm Enter đều chạy ngay.
- Tự động nhận diện ĐÚNG MÀN HÌNH đang mở Revit (hỗ trợ hoàn hảo đa màn hình - Multi Monitor).
- Giao diện dạng Chat: Thanh gõ ở DƯỚI CÙNG màn hình, danh sách kết quả xổ lên trên.
- Cái mới nhất / Lệnh ưu tiên #1 nằm ở DƯỚI CÙNG (ngay sát trên ô gõ).
- Tự động neo sát đáy màn hình (Bottom Docked) phía trên thanh Taskbar.
- Phím mũi tên: ↑ để đi lên các gợi ý bên trên, ↓ để đi xuống về phía ô gõ.
- Ưu tiên lệnh có PHÍM TẮT SẴN trong Revit (WA, DR, WN...), sau đó là LỆNH VỪA DÙNG (Recent).
- Hiển thị đầy đủ Đường dẫn Ribbon (Paths) và Phím tắt giống hộp thoại Keyboard Shortcuts.
- Tìm kiếm tức thì Lệnh Revit, View và Bản vẽ (Sheet) trong Project Browser.
- Chuyển tab lọc nhanh: [Tất cả] [Lệnh] [Views] [Bản vẽ] bằng phím Tab hoặc click chuột.

Author: WeBIM
Context: zero-doc (Mở được ở mọi trạng thái của Revit)
"""

__title__ = "Command\nPalette"
__author__ = "WeBIM"
__doc__ = u"""Thanh tìm kiếm dạng Chat neo đáy màn hình cho Lệnh Revit, View và Bản vẽ (Sheet).

- Hỗ trợ click chuột chọn dòng rồi bấm Enter để chạy lệnh.
- Luôn xuất hiện ở đúng màn hình bạn đang thao tác Revit.
- Giao diện gõ ở đáy màn hình, danh sách kết quả xổ lên trên giống Chat.
"""

import os
import re
import sys
import json
import codecs
import traceback
import unicodedata
import xml.etree.ElementTree as ET

# 1. Nạp các assembly WPF & WinForms vào CLR để định vị màn hình chính xác
import clr
clr.AddReference("System")
clr.AddReference("System.Windows.Forms")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")

try:
    clr.AddReference("RevitAPI")
    clr.AddReference("RevitAPIUI")
except Exception:
    pass

import System
from System.Windows.Forms import Screen
from pyrevit import framework, forms, script
from pyrevit.framework import Windows, Input


try:
    unicode
except NameError:
    unicode = str

try:
    basestring
except NameError:
    basestring = str


# File lưu lịch sử và tần suất sử dụng
HISTORY_FILE = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit', 'command_palette_history.json')

# Cache danh sách lệnh Revit (dựng từ KeyboardShortcuts.xml + PostableCommand)
CATALOG_FILE = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit', 'command_palette_catalog.json')
CATALOG_SCHEMA = 2
SEARCH_DEBOUNCE_MS = 120
DOC_SCAN_DELAY_MS = 80

logger = script.get_logger()

ERROR_LOG = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit', 'command_palette_error.log')


def log_error(text):
    """Ghi lỗi ra file để đọc lại khi Revit/ironpython nuốt traceback."""
    try:
        with open(ERROR_LOG, "a") as f:
            try:
                f.write(to_unicode(text) + u"\n")
            except Exception:
                f.write(str(text) + "\n")
    except Exception:
        pass



def to_unicode(s):
    """Chuyển đổi an toàn mọi đối tượng/chuỗi thành unicode trong Python 2/3."""
    if s is None:
        return u""
    if isinstance(s, unicode):
        return s
    try:
        return unicode(s, "utf-8", errors="replace")
    except Exception:
        try:
            return unicode(str(s), "utf-8", errors="replace")
        except Exception:
            return unicode(repr(s))


def strip_accents(text):
    """Chuyển văn bản thành chữ thường không dấu để tìm kiếm cực nhanh."""
    if not text:
        return u""
    try:
        u_text = to_unicode(text)
        u_text = unicodedata.normalize('NFD', u_text)
        return u''.join(ch for ch in u_text if unicodedata.category(ch) != 'Mn').lower()
    except Exception:
        try:
            return to_unicode(text).lower()
        except Exception:
            return u""


def nospace(text):
    """Bỏ khoảng trắng và dấu nối để so khớp kiểu 'autodatum' -> 'auto datum'."""
    return re.sub(r"[\s_\-\.]+", u"", text or u"")


def make_acronym(norm_text):
    """Chữ cái đầu của từng từ: 'auto datum' -> 'ad'."""
    words = (norm_text or u"").split()
    return u"".join(w[0] for w in words)


def clean_command_name(raw_name):
    """Làm sạch tên lệnh từ KeyboardShortcuts.xml:
    VD: 'Wall; Wall:Wall: Architectural' -> 'Wall: Architectural'
    """
    if not raw_name:
        return u""
    name = raw_name.replace('\n', ' ').replace('\r', '').strip()
    parts = [p.strip() for p in name.split(';') if p.strip()]
    best = parts[-1] if len(parts) > 1 else (parts[0] if parts else raw_name)
    best = re.sub(r'(\w+):\1:\s*', r'\1: ', best)
    return re.sub(r'\s+', ' ', best).strip()


def clean_ribbon_path(raw_paths):
    """Chuyển đổi chuỗi path Revit 'Architecture>Build' thành dạng đẹp 'Architecture > Build'."""
    if not raw_paths:
        return u""
    parts = [p.strip() for p in raw_paths.split(';') if p.strip()]
    if not parts:
        return u""
    main_path = parts[0]
    for p in parts:
        if not p.startswith("Contextual"):
            main_path = p
            break
    segments = [seg.strip() for seg in main_path.split('>') if seg.strip()]
    return u" > ".join(segments)


# Từ khóa tiếng Việt tương ứng cho các lệnh phổ biến
VI_SYNONYMS = {
    "ID_OBJECTS_WALL": u"tuong ve tuong wall kien truc architectural",
    "ID_OBJECTS_STRUCTURAL_WALL": u"tuong ket cau structural wall",
    "ID_OBJECTS_DOOR": u"cua di cua door",
    "ID_OBJECTS_WINDOW": u"cua so window",
    "ID_OBJECTS_FLOOR": u"san ve san floor",
    "ID_PURGE_UNUSED": u"don dep purge unused pu",
    "ID_BUTTON_PURGE_UNUSED": u"don dep purge unused pu",
    "ID_THIN_LINES": u"net manh thin lines tl",
    "ID_VIEW_THIN_LINES": u"net manh thin lines tl",
    "ID_VIEW_CATEGORY_VISIBILITY": u"vg vv visibility graphics an hien",
    "ID_VISIBILITY_GRAPHICS": u"vg vv visibility graphics an hien",
    "ID_VIEW_DEFAULT_3DVIEW": u"3d view 3d mac dinh isometric",
    "ID_WINDOW_TILE_VERT": u"tile views wt chia view xem nhieu",
    "ID_SETTINGS_UNITS": u"don vi units un",
    "ID_SETTINGS_SHORTCUTS": u"phim tat keyboard shortcuts ks",
    "ID_OBJECTS_CURVE": u"duong net model line li",
    "ID_ANNOTATIONS_ALIGNED": u"kich thuoc dim dimension di al",
    "ID_BUTTON_SELECT": u"con tro modify select md",
    "ID_OBJECTS_FAMSYM": u"dat component place component cm",
    "ID_EDIT_GROUP": u"tao group create group gp",
    "ID_SETTINGS_OBJECT_STYLES": u"object styles net ve vat lieu",
    "ID_FILE_IMPORT_MANAGE_LINKS": u"manage links lien ket cad rvt ifc",
    "ID_COLLABORATE_SYNCH_AND_MODIFY": u"dong bo sync synchronize central",
    "ID_COLLABORATE_RELOAD_LATEST": u"tai moi nhat reload latest",
    "ID_WORKSETS": u"worksets phan quyen",
    "ID_WINDOW_CLOSE_HIDDEN": u"dong view an close inactive views",
    "ID_SETTINGS_MATERIALS": u"vat lieu materials",
    "ID_OBJECTS_GRID": u"luoi truc grid gr",
    "ID_OBJECTS_LEVEL": u"cao do level ll",
    "ID_VIEW_SECTION": u"mat cat section",
}


def load_history():
    """Tải lịch sử sử dụng và số lần dùng từ file JSON."""
    recent_list = []
    counts_dict = {}
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, 'r') as f:
                data = json.load(f)
                recent_list = data.get("recent", [])
                counts_dict = data.get("counts", {})
        except Exception:
            pass
    return recent_list, counts_dict


def save_history(recent_list, counts_dict):
    """Lưu lịch sử sử dụng ra file JSON."""
    try:
        folder = os.path.dirname(HISTORY_FILE)
        if not os.path.exists(folder):
            os.makedirs(folder)
        with open(HISTORY_FILE, 'w') as f:
            json.dump({
                "recent": recent_list[:35],
                "counts": counts_dict
            }, f, indent=2)
    except Exception:
        pass


class CommandItem(object):
    """Model đại diện cho 1 dòng gợi ý (Lệnh Revit, View, hoặc Sheet)."""
    def __init__(self, name, cat_type, cat_label, sub_category, action_type, payload,
                 unique_key, path_display=u"", shortcut=u"", extra_search=u"",
                 bg_color="#1E3A8A", fg_color="#93C5FD", pre=None):
        self.Name = to_unicode(name)
        self.CategoryType = cat_type                # "TOOL", "VIEW", "SHEET"
        self.CategoryLabel = to_unicode(cat_label)  # "⚡ Lệnh", "👁 View", "📄 Sheet"
        self.SubCategory = to_unicode(sub_category) # "Architecture", "FloorPlan"...
        self.ActionType = action_type              # "command_id", "postable", "view", "sheet"
        self.Payload = payload
        self.UniqueKey = to_unicode(unique_key)
        self.PathDisplay = to_unicode(path_display)
        self.Shortcut = to_unicode(shortcut)
        self.BadgeBg = bg_color
        self.BadgeFg = fg_color

        # WPF Visibility bindings trực tiếp
        self.PathVisibility = Windows.Visibility.Visible if self.PathDisplay else Windows.Visibility.Collapsed
        self.ShortcutVisibility = Windows.Visibility.Visible if self.Shortcut else Windows.Visibility.Collapsed

        if pre:
            # Dùng lại khoá đã chuẩn hoá từ cache catalog (mở palette nhanh hơn)
            self._search_key = to_unicode(pre.get("key", u""))
            self._name_norm = to_unicode(pre.get("name", u""))
            self._sc_norm = to_unicode(pre.get("sc", u""))
            self._name_words = self._name_norm.split()
            self._name_nospace = to_unicode(pre.get("name_ns", u""))
            self._key_nospace = to_unicode(pre.get("key_ns", u""))
            self._acronym = to_unicode(pre.get("acr", u""))
        else:
            # Khóa tìm kiếm chuẩn hóa: không dấu + chữ thường
            self._search_key = strip_accents(u"{} {} {} {} {} {}".format(
                self.Name, self.CategoryLabel, self.SubCategory, self.PathDisplay, self.Shortcut, extra_search
            ))
            # Tiền xử lý để tìm kiếm tức thì: chuẩn hóa sẵn tên, phím tắt và danh sách từ
            self._name_norm = strip_accents(self.Name)
            self._sc_norm = strip_accents(self.Shortcut)
            self._name_words = self._name_norm.split()
            self._name_nospace = nospace(self._name_norm)
            self._key_nospace = nospace(self._search_key)
            self._acronym = make_acronym(self._name_norm)

    def to_pre(self):
        """Bộ khoá đã chuẩn hoá để ghi vào cache catalog."""
        return {
            "key": self._search_key,
            "name": self._name_norm,
            "sc": self._sc_norm,
            "name_ns": self._name_nospace,
            "key_ns": self._key_nospace,
            "acr": self._acronym,
        }


def find_keyboard_shortcuts_file(uiapp):
    """Tìm file KeyboardShortcuts.xml của phiên bản Revit đang chạy."""
    appdata = os.environ.get('APPDATA', '')
    ver = None
    try:
        ver = str(uiapp.Application.VersionNumber)
    except Exception:
        pass

    candidates = []
    if ver:
        candidates.append(os.path.join(appdata, 'Autodesk', 'Revit', 'Autodesk Revit {}'.format(ver), 'KeyboardShortcuts.xml'))

    # Dự phòng các phiên bản phổ biến
    for v in ('2027', '2026', '2025', '2024'):
        candidates.append(os.path.join(appdata, 'Autodesk', 'Revit', 'Autodesk Revit {}'.format(v), 'KeyboardShortcuts.xml'))

    for p in candidates:
        if os.path.exists(p):
            return p
    return None



def _catalog_cache_valid(ks_file):
    """Catalog còn dùng được nếu file cache mới hơn XML shortcuts và đúng schema."""
    if not os.path.exists(CATALOG_FILE):
        return False
    try:
        with open(CATALOG_FILE, "r") as f:
            meta = json.load(f)
    except Exception:
        return False
    if meta.get("schema") != CATALOG_SCHEMA:
        return False
    if ks_file and os.path.exists(ks_file):
        try:
            cat_mtime = meta.get("mtime", 0)
            ks_mtime = os.path.getmtime(ks_file)
            if ks_mtime > cat_mtime:
                return False
        except Exception:
            return False
    return True


def _load_catalog(uiapp, ks_file):
    """Nạp catalog từ cache (không parse XML / reflection enum)."""
    with open(CATALOG_FILE, "r") as f:
        data = json.load(f)
    items = []
    TOOL_BG, TOOL_FG = "#1E3A8A", "#93C5FD"
    for row in data.get("items", []):
        it = CommandItem(
            name=row["name"],
            cat_type=row["cat"],
            cat_label=row["cat_lbl"],
            sub_category=row["sub"],
            action_type=row["atype"],
            payload=row["payload"],
            unique_key=row["key"],
            path_display=row.get("path", u""),
            shortcut=row.get("sc", u""),
            extra_search=u"",
            bg_color=row.get("bg", TOOL_BG),
            fg_color=row.get("fg", TOOL_FG),
            pre=row.get("pre"),
        )
        items.append(it)
    return items


def _resolve_catalog_payloads(items, uiapp):
    """PostableCommand enum values phải nạp lại (không serialize được)."""
    try:
        from Autodesk.Revit.UI import PostableCommand, RevitCommandId
        cmd_map = {}
        for cmd_enum in System.Enum.GetValues(PostableCommand):
            cmd_map[str(cmd_enum)] = cmd_enum
        for it in items:
            if it.ActionType == "postable" and isinstance(it.Payload, basestring):
                it.Payload = cmd_map.get(it.Payload, it.Payload)
    except Exception:
        pass


def _save_catalog(items, ks_file):
    """Lưu cache catalog — chỉ lệnh Revit (TOOL), không lưu View/Sheet runtime."""
    rows = []
    for it in items:
        if it.CategoryType != "TOOL":
            continue
        payload = it.Payload
        if not isinstance(payload, basestring):
            try:
                payload = str(payload)
            except Exception:
                payload = u""
        rows.append({
            "name": it.Name,
            "cat": it.CategoryType,
            "cat_lbl": it.CategoryLabel,
            "sub": it.SubCategory,
            "atype": it.ActionType,
            "payload": payload,
            "key": it.UniqueKey,
            "path": it.PathDisplay,
            "sc": it.Shortcut,
            "bg": it.BadgeBg,
            "fg": it.BadgeFg,
            "pre": it.to_pre(),
        })
    mtime = 0
    if ks_file and os.path.exists(ks_file):
        try:
            mtime = os.path.getmtime(ks_file)
        except Exception:
            pass
    folder = os.path.dirname(CATALOG_FILE)
    if not os.path.exists(folder):
        os.makedirs(folder)
    with open(CATALOG_FILE, "w") as f:
        json.dump({"schema": CATALOG_SCHEMA, "mtime": mtime, "items": rows}, f,
                  separators=(",", ":"))


def load_all_items(uiapp):
    """Tập hợp toàn bộ danh sách lệnh kèm Ribbon Paths & Shortcuts, cộng với Views và Sheets."""
    items = []
    registered_keys = set()

    TOOL_BG, TOOL_FG = "#1E3A8A", "#93C5FD"
    VIEW_BG, VIEW_FG = "#064E3B", "#6EE7B7"
    SHEET_BG, SHEET_FG = "#581C87", "#D8B4FE"

    # 1. Đọc toàn bộ lệnh từ KeyboardShortcuts.xml
    ks_file = find_keyboard_shortcuts_file(uiapp)
    if ks_file:
        try:
            tree = ET.parse(ks_file)
            root = tree.getroot()
            for elem in root:
                cid = elem.attrib.get('CommandId')
                if not cid or cid in registered_keys:
                    continue

                raw_name = elem.attrib.get('CommandName', '')
                clean_name_str = clean_command_name(raw_name)
                if not clean_name_str:
                    continue

                raw_shortcuts = elem.attrib.get('Shortcuts', '') or ''
                main_sc = raw_shortcuts.split('#')[0].strip() if raw_shortcuts else ''

                raw_paths = elem.attrib.get('Paths', '') or ''
                clean_path_str = clean_ribbon_path(raw_paths)

                subcat = u"Lệnh"
                if clean_path_str:
                    subcat = clean_path_str.split(' > ')[0].strip()

                extra = VI_SYNONYMS.get(cid, u"")

                items.append(CommandItem(
                    name=clean_name_str,
                    cat_type="TOOL",
                    cat_label=u"⚡ Lệnh",
                    sub_category=subcat,
                    action_type="command_id",
                    payload=cid,
                    unique_key=cid,
                    path_display=clean_path_str,
                    shortcut=main_sc,
                    extra_search=extra,
                    bg_color=TOOL_BG,
                    fg_color=TOOL_FG
                ))
                registered_keys.add(cid)
        except Exception as ex:
            logger.warning(u"Không đọc được KeyboardShortcuts.xml: {}".format(ex))

    # 2. Bổ sung các lệnh PostableCommand chưa có trong Shortcuts
    try:
        from Autodesk.Revit.UI import PostableCommand
        for cmd_enum in System.Enum.GetValues(PostableCommand):
            enum_str = str(cmd_enum)
            if enum_str in registered_keys:
                continue

            readable = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', enum_str)
            readable = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', readable).strip()

            items.append(CommandItem(
                name=readable,
                cat_type="TOOL",
                cat_label=u"⚡ Lệnh",
                sub_category=u"Revit Command",
                action_type="postable",
                payload=cmd_enum,
                unique_key=enum_str,
                path_display=u"Ribbon Command",
                shortcut=u"",
                extra_search=u"",
                bg_color=TOOL_BG,
                fg_color=TOOL_FG
            ))
            registered_keys.add(enum_str)
    except Exception as ex:
        logger.warning(u"Không nạp được danh sách PostableCommand: {}".format(ex))
    return items


def load_command_items(uiapp):
    """Lệnh Revit: lấy từ cache catalog nếu còn hợp lệ, không thì dựng mới rồi lưu."""
    items = None
    ks_file = find_keyboard_shortcuts_file(uiapp)
    if _catalog_cache_valid(ks_file):
        try:
            items = _load_catalog(uiapp, ks_file)
        except Exception as ex:
            logger.warning(u"Không đọc được catalog cache: {}".format(ex))
            items = None
    if items is None:
        items = load_all_items(uiapp)
        try:
            _save_catalog(items, ks_file)
        except Exception as ex:
            logger.warning(u"Không ghi được catalog cache: {}".format(ex))
    else:
        _resolve_catalog_payloads(items, uiapp)
    # Family types đã nạp trong project (scope /family)
    try:
        items.extend(load_family_type_items(uiapp))
    except Exception as ex:
        logger.warning(u"Không nạp được family type: {}".format(ex))
    return items

def load_family_type_items(uiapp):
    """Family type đã nạp trong project (mở nhanh bằng palette)."""
    items = []
    FAM_BG, FAM_FG = "#1F2937", "#FBBF24"
    try:
        uidoc = uiapp.ActiveUIDocument
        if not (uidoc and uidoc.Document):
            return items
        doc = uidoc.Document
        from Autodesk.Revit.DB import FilteredElementCollector, FamilySymbol
        for fs in FilteredElementCollector(doc).OfClass(FamilySymbol).ToElements():
            try:
                fam_name = to_unicode(fs.Family.Name)
                type_name = to_unicode(fs.Name)
                display = u"{} : {}".format(fam_name, type_name)
                items.append(CommandItem(
                    name=display,
                    cat_type="FAMILY",
                    cat_label=u"🧱 Family",
                    sub_category=to_unicode(str(fs.Category.Name)) if fs.Category else u"Family",
                    action_type="family_type",
                    payload=fs.Id,
                    unique_key=u"FAMILY:{}:{}".format(fam_name, type_name),
                    path_display=u"Project Browser > Families > {}".format(fam_name),
                    shortcut=u"",
                    extra_search=u"family type trong project",
                    bg_color=FAM_BG, fg_color=FAM_FG
                ))
            except Exception:
                continue
    except Exception as ex:
        logger.warning(u"Không quét được family type: {}".format(ex))
    return items


def load_document_items(uiapp):
    """Quét View/Sheet của tài liệu đang mở — gọi trong API context lúc mở palette."""
    items = []
    VIEW_BG, VIEW_FG = "#064E3B", "#6EE7B7"
    SHEET_BG, SHEET_FG = "#581C87", "#D8B4FE"

    # 3. Nạp Views & Sheets từ Active Document
    try:
        uidoc = uiapp.ActiveUIDocument
        if uidoc and uidoc.Document:
            doc = uidoc.Document

            # Quét Sheets (Bản vẽ)
            from Autodesk.Revit.DB import FilteredElementCollector, ViewSheet, View, ViewType
            sheet_collector = FilteredElementCollector(doc).OfClass(ViewSheet).ToElements()
            for s in sheet_collector:
                try:
                    sheet_title = u"{} - {}".format(to_unicode(s.SheetNumber), to_unicode(s.Name))
                    u_key = u"SHEET:{}".format(s.SheetNumber)
                    items.append(CommandItem(
                        name=sheet_title,
                        cat_type="SHEET",
                        cat_label=u"📄 Sheet",
                        sub_category=u"Bản vẽ",
                        action_type="sheet",
                        payload=s,
                        unique_key=u_key,
                        path_display=u"Project Browser > Sheets",
                        shortcut=to_unicode(s.SheetNumber),
                        extra_search=u"ban ve sheet",
                        bg_color=SHEET_BG,
                        fg_color=SHEET_FG
                    ))
                except Exception:
                    continue

            # Chỉ bỏ qua các loại view KHÔNG mở được; liệt kê phòng thủ vì
            # tên enum ViewType khác nhau giữa các phiên bản Revit.
            skip_types = set()
            for tname in ("DrawingSheet", "SystemBrowser", "ProjectInformation",
                          "Internal", "ProjectBrowser", "Report", "Presheet"):
                try:
                    skip_types.add(getattr(ViewType, tname))
                except Exception:
                    pass

            # Quét Views (Mặt bằng, 3D, Mặt cắt, Mặt đứng...)
            view_collector = FilteredElementCollector(doc).OfClass(View).ToElements()
            for v in view_collector:
                try:
                    if v.IsTemplate:
                        continue
                    v_type = v.ViewType
                    if v_type in skip_types:
                        continue

                    v_name = to_unicode(v.Name)
                    sub_type = to_unicode(str(v_type))
                    u_key = u"VIEW:{}:{}".format(sub_type, v_name)
                    path_str = u"Project Browser > Views > {}".format(sub_type)

                    items.append(CommandItem(
                        name=v_name,
                        cat_type="VIEW",
                        cat_label=u"👁 View",
                        sub_category=sub_type,
                        action_type="view",
                        payload=v,
                        unique_key=u_key,
                        path_display=path_str,
                        shortcut=u"",
                        extra_search=u"view nhin goc nhin " + sub_type,
                        bg_color=VIEW_BG,
                        fg_color=VIEW_FG
                    ))
                except Exception:
                    continue
    except Exception as ex:
        logger.warning(u"Không quét được Views/Sheets trong tài liệu: {}".format(ex))

    return items




# --- Phạm vi lọc khi gõ "/" ------------------------------------------------
SCOPE_DEFS = [
    (u"cmd",    "TOOL",   u"⚡ Lệnh",   u"Lệnh Revit + pyRevit"),
    (u"view",   "VIEW",   u"👁 View",    u"Mặt bằng, 3D, mặt cắt, mặt đứng..."),
    (u"sheet",  "SHEET",  u"📄 Sheet",  u"Bản vẽ (Sheet) trong Project Browser"),
    (u"family", "FAMILY", u"🧱 Family", u"Family type đã nạp trong project"),
    (u"all",    "ALL",    u"🌐 Tất cả", u"Tìm trong mọi loại"),
]
SCOPE_WORDS = set([d[0] for d in SCOPE_DEFS])


def resolve_scope(word):
    """Trả về CategoryType ứng với tên loại (khớp đúng hoặc tiền tố duy nhất)."""
    if not word:
        return None
    w = strip_accents(word).lower()
    if w in SCOPE_WORDS:
        return [d[1] for d in SCOPE_DEFS if d[0] == w][0]
    hits = [d for d in SCOPE_DEFS if d[0].startswith(w)]
    if len(hits) == 1:
        return hits[0][1]
    return None


class CommandPaletteWindow(forms.WPFWindow):
    def __init__(self, xaml_file, uiapp):
        forms.WPFWindow.__init__(self, xaml_file)
        self.uiapp = uiapp
        # Nạp đồng bộ ngay trong API context: gọi Revit API (collector) từ
        # Dispatcher callback làm Revit bung, nên KHÔNG defer nữa.
        self.all_items = []
        try:
            self.all_items = load_command_items(uiapp)
        except Exception as ex:
            log_error(u"load_command_items: {}".format(ex))
        try:
            self.all_items.extend(load_document_items(uiapp))
        except Exception as ex:
            log_error(u"load_document_items: {}".format(ex))
        self.selected_item = None
        self.active_tab = "ALL"  # "ALL", "TOOL", "VIEW", "SHEET"

        # Gắn TOÀN BỘ sự kiện trong Python sau khi load XAML thành công.
        # Tuyệt đối không khai báo event handler trong ui.xaml: trình nạp XAML của
        # IronPython bind tên handler ngay lúc parse và phá cả cửa sổ nếu sai tên.
        self.PreviewKeyDown += self.Window_PreviewKeyDown
        self.MouseLeftButtonDown += self.Window_MouseLeftButtonDown
        self.Loaded += self.Window_Loaded
        self.ResultsList.MouseDoubleClick += self.ResultsList_MouseDoubleClick
        self.SearchBox.TextChanged += self.SearchBox_TextChanged
        for tab in (self.TabAll, self.TabTools, self.TabViews, self.TabSheets):
            tab.MouseLeftButtonDown += self.FilterTab_Click

        # Tải lịch sử dùng & tần suất
        self.recent_list, self.counts_dict = load_history()
        self._recent_rank = {k: i for i, k in enumerate(self.recent_list)}
        self._autosuggest_pending = None  # lưu item đang chờ Tab

        # Tạo map unique_key -> CommandItem để tra cứu nhanh khi render Recent
        self.items_by_key = {it.UniqueKey: it for it in self.all_items}

        # Định vị cửa sổ neo ở đáy của ĐÚNG MÀN HÌNH mà Revit đang hiển thị
        self.set_bottom_position()

        # Hiển thị ban đầu
        self.apply_filter()
        self.SearchBox.Focus()


    def _px_to_dip(self, x_px, y_px):
        """Đổi tọa độ pixel (WinForms Screen) sang DIP của WPF cho màn hình DPI cao.
        Trước khi cửa sổ có nguồn hiển thị (trước Loaded) thì giữ nguyên giá trị."""
        try:
            src = Windows.PresentationSource.FromVisual(self)
            if src is not None:
                t = src.CompositionTarget.TransformFromDevice
                p = t.Transform(Windows.Point(float(x_px), float(y_px)))
                return float(p.X), float(p.Y)
        except Exception:
            pass
        return float(x_px), float(y_px)

    def set_bottom_position(self):
        """Định vị cửa sổ nằm ở giữa theo chiều ngang và neo sát đáy của ĐÚNG MÀN HÌNH Revit."""
        try:
            revit_hwnd = self.uiapp.MainWindowHandle
            screen = Screen.FromHandle(revit_hwnd)
            wa = screen.WorkingArea

            # Canh giữa màn hình Revit đang chạy và cách đáy 35px
            left, top = self._px_to_dip(
                float(wa.Left) + (float(wa.Width) - float(self.Width)) / 2.0,
                float(wa.Bottom) - float(self.Height) - 35.0,
            )
            self.Left = left
            self.Top = top
        except Exception:
            try:
                work_area = Windows.SystemParameters.WorkArea
                self.Left = float(work_area.Left) + (float(work_area.Width) - float(self.Width)) / 2.0
                self.Top = float(work_area.Bottom) - float(self.Height) - 35.0
            except Exception:
                pass

    def Window_Loaded(self, sender, args):
        """Khi cửa sổ hoàn tất render, bảo đảm vị trí chuẩn xác trên màn hình Revit."""
        try:
            self.set_bottom_position()
        except Exception:
            pass
        try:
            self.SearchBox.Focus()
        except Exception:
            pass

    def update_results(self, items):
        """Cập nhật danh sách và tự động chọn dòng DƯỚI CÙNG (cái mới nhất / ưu tiên nhất)."""
        self.ResultsList.ItemsSource = items
        count = len(items)
        if count > 0:
            # Chọn dòng dưới cùng (ngay sát trên thanh nhập lệnh)
            self.ResultsList.SelectedIndex = count - 1
            self.ResultsList.ScrollIntoView(self.ResultsList.SelectedItem)
        if hasattr(self, 'TxtCount') and self.TxtCount is not None:
            self.TxtCount.Text = u"{} kết quả".format(count)

    def Window_MouseLeftButtonDown(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def set_tab_styles(self):
        tabs = [
            (self.TabAll, "ALL"),
            (self.TabTools, "TOOL"),
            (self.TabViews, "VIEW"),
            (self.TabSheets, "SHEET"),
        ]
        active_brush = Windows.Media.SolidColorBrush(Windows.Media.ColorConverter.ConvertFromString("#2563EB"))
        inactive_brush = Windows.Media.SolidColorBrush(Windows.Media.ColorConverter.ConvertFromString("#161C26"))
        white_brush = Windows.Media.SolidColorBrush(Windows.Media.ColorConverter.ConvertFromString("#FFFFFF"))
        muted_brush = Windows.Media.SolidColorBrush(Windows.Media.ColorConverter.ConvertFromString("#94A3B8"))

        for border, tab_tag in tabs:
            if hasattr(border, 'Child') and border.Child is not None:
                txt_block = border.Child
                if tab_tag == self.active_tab:
                    border.Background = active_brush
                    txt_block.Foreground = white_brush
                else:
                    border.Background = inactive_brush
                    txt_block.Foreground = muted_brush

    def FilterTab_Click(self, sender, args):
        try:
            args.Handled = True   # chặn nổi lên Window kéo theo DragMove khi bấm tab
            tag = str(sender.Tag)
            self.active_tab = tag
            self.set_tab_styles()
            self.apply_filter()
            self.SearchBox.Focus()
        except Exception:
            pass

    def cycle_tab(self):
        tab_order = ["ALL", "TOOL", "VIEW", "SHEET"]
        try:
            idx = tab_order.index(self.active_tab)
            next_idx = (idx + 1) % len(tab_order)
            self.active_tab = tab_order[next_idx]
            self.set_tab_styles()
            self.apply_filter()
        except Exception:
            pass

    def accept_autosuggest(self):
        """Tab: chọn loại đang highlight trong menu /, hoặc xác nhận scope /cmd <từ>. Dòng dưới cùng là ưu tiên nhất."""
        try:
            sel = self.ResultsList.SelectedItem
            if sel and getattr(sel, "ActionType", None) == "filter_type":
                tab = sel.Payload if sel.Payload != "ALL" else "ALL"
                self.active_tab = tab
                self.set_tab_styles()
                self.SearchBox.Text = u"/" + sel.UniqueKey.split(":", 1)[1].lower() + u" "
                self._autosuggest_pending = None
                self.apply_filter()
                self.SearchBox.Focus()
            elif getattr(self, '_autosuggest_pending', None):
                # "/" đã hiện menu nhưng chưa chọn: chọn dòng dưới cùng (mới nhất)
                items = list(self.ResultsList.Items)
                if items:
                    last = items[-1]
                    self.active_tab = last.Payload
                    self.set_tab_styles()
                    self.SearchBox.Text = u"/" + last.UniqueKey.split(":", 1)[1].lower() + u" "
                    self._autosuggest_pending = None
                    self.apply_filter()
                    self.SearchBox.Focus()
        except Exception as ex:
            log_error(u"accept_autosuggest: {}".format(ex))

    def get_type_suggestions(self, rest=u""):
        """Danh sách loại đối tượng gợi ý khi gõ /... (Tab để xác nhận)."""
        out = []
        r = strip_accents(rest).lower() if rest else u""
        for word, tab_type, label, desc in SCOPE_DEFS:
            if r and not word.startswith(r):
                continue
            out.append(CommandItem(
                name=u"/{} — {}".format(word, label),
                cat_type="FILTER",
                cat_label=u"LOẠI",
                sub_category=desc,
                action_type="filter_type",
                payload=tab_type,
                unique_key=u"FILTERTYPE:{}".format(tab_type),
                path_display=u"Gõ tiếp sau /{} hoặc Tab để chọn".format(word),
                shortcut=u"TAB",
                extra_search=u"slash filter scope " + word,
                bg_color="#312E81", fg_color="#A5B4FC"
            ))
        return out

    def get_initial_suggestions(self, base_items):
        """Khi SearchBox trống:
        Thứ tự xếp từ trên xuống dưới sao cho LỆNH MỚI NHẤT / HAY DÙNG NHẤT nằm ở DƯỚI CÙNG:
        [ ... Các lệnh khác ]
        [ Các lệnh có phím tắt WA, DR, AL... ]
        [ Lệnh vừa dùng 2 ]
        [ Lệnh vừa dùng 1 (DƯỚI CÙNG - SÁT Ô GÕ) ]
        """
        recent_items = []
        shortcut_items = []
        other_items = []
        seen = set()

        for key in self.recent_list:
            if key in self.items_by_key:
                it = self.items_by_key[key]
                if self.active_tab == "ALL" or it.CategoryType == self.active_tab:
                    recent_items.append(it)
                    seen.add(it.UniqueKey)
            if len(recent_items) >= 8:
                break

        for it in base_items:
            if it.Shortcut and it.UniqueKey not in seen and not it.PathDisplay.startswith("Contextual"):
                shortcut_items.append(it)
                seen.add(it.UniqueKey)
            if len(shortcut_items) >= 25:
                break

        for it in base_items:
            if it.UniqueKey not in seen:
                other_items.append(it)
                seen.add(it.UniqueKey)
            if len(other_items) >= 15:
                break

        # Đảo ngược để mục vừa dùng nhất nằm ở cuối cùng (sát ô gõ)
        recent_items.reverse()
        shortcut_items.reverse()

        combined = other_items + shortcut_items + recent_items
        return combined[-40:] if len(combined) > 40 else combined

    def apply_filter(self):
        """Tính điểm sắp xếp và đảo ngược danh sách để KẾT QUẢ ĐIỂM CAO NHẤT nằm ở DƯỚI CÙNG."""
        try:
            text = self.SearchBox.Text if self.SearchBox else u""
            if hasattr(self, 'Placeholder') and self.Placeholder is not None:
                self.Placeholder.Visibility = Windows.Visibility.Collapsed if text else Windows.Visibility.Visible

            raw_query = text.strip() if text else u""
            tab_filter = self.active_tab
            query_str = raw_query
            self._autosuggest_pending = None  # reset trước mỗi gõ mới

            # Gõ "/" để chọn loại đối tượng: /cmd /view /sheet /family /all
            if raw_query.startswith(u"/"):
                body = raw_query[1:]
                parts = body.split(None, 1)
                head = parts[0].lower() if parts else u""
                tail = parts[1].strip() if len(parts) > 1 else u""
                scope = resolve_scope(head)
                if scope and (len(parts) > 1 or head in SCOPE_WORDS):
                    # Đã chọn xong loại -> lọc trong phạm vi đó
                    tab_filter = scope
                    query_str = tail
                else:
                    # Đang gõ tên loại -> hiện menu loại, Tab để xác nhận
                    self._autosuggest_pending = "MENU"
                    self.update_results(self.get_type_suggestions(head))
                    return

            if raw_query.startswith(u"v:") or raw_query.startswith(u"view:"):
                tab_filter = "VIEW"
                query_str = re.sub(r'^(v|view):', '', raw_query).strip()
            elif raw_query.startswith(u"s:") or raw_query.startswith(u"sheet:"):
                tab_filter = "SHEET"
                query_str = re.sub(r'^(s|sheet):', '', raw_query).strip()
            elif raw_query.startswith(u"t:") or raw_query.startswith(u"cmd:"):
                tab_filter = "TOOL"
                query_str = re.sub(r'^(t|cmd):', '', raw_query).strip()

            if tab_filter == "ALL":
                # ALL: lệnh + view + sheet (KHÔNG gồm family type, tránh phình list)
                base_items = [it for it in self.all_items if it.CategoryType != "FAMILY"]
            else:
                base_items = [it for it in self.all_items if it.CategoryType == tab_filter]

            if not query_str:
                self.update_results(self.get_initial_suggestions(base_items))
                return

            query_norm = strip_accents(query_str)
            query_ns = nospace(query_norm)   # "auto datum" -> "autodatum"
            tokens = query_norm.split()

            matches = []
            for item in base_items:
                s_key = item._search_key
                key_ns = getattr(item, "_key_nospace", u"")
                name_acr = getattr(item, "_acronym", u"")
                ok = all(t in s_key for t in tokens)
                if not ok and query_ns:
                    # gõ dính ("autodatum") hoặc viết tắt ("ad") vẫn phải lọt qua cổng lọc
                    ok = query_ns in key_ns or query_ns == name_acr
                if ok:
                    score = 0
                    item_name_norm = item._name_norm
                    item_sc_norm = item._sc_norm

                    # 1. Khớp từ khóa
                    if item_sc_norm == query_norm:
                        score += 1200
                    elif item_name_norm == query_norm:
                        score += 1000
                    elif item_sc_norm.startswith(query_norm):
                        score += 700
                    elif item_name_norm.startswith(query_norm):
                        score += 500
                    elif any(word.startswith(query_norm) for word in item._name_words):
                        score += 300
                    elif query_norm in item_name_norm:
                        score += 150
                    # Khớp kiểu gõ tắt: "autodatum" (bỏ dấu cách) hoặc "ad" (viết tắt)
                    elif query_ns and query_ns in item._name_nospace:
                        score += 130
                    elif query_ns and query_ns == item._acronym:
                        score += 110

                    # 2. ƯU TIÊN #1: CÓ PHÍM TẮT SẴN TRONG REVIT (+500 ĐIỂM)
                    if item.Shortcut:
                        score += 500

                    # 3. ƯU TIÊN #2: LỆNH VỪA DÙNG & TẦN SUẤT SỬ DỤNG
                    if item.UniqueKey in self._recent_rank:
                        r_idx = self._recent_rank[item.UniqueKey]
                        if r_idx == 0:
                            score += 350
                        elif r_idx < 4:
                            score += 200
                        elif r_idx < 10:
                            score += 100

                    cnt = self.counts_dict.get(item.UniqueKey, 0)
                    score += min(cnt * 50, 400)

                    # 4. Lệnh chính trên Ribbon > Contextual
                    if item.PathDisplay and not item.PathDisplay.startswith("Contextual"):
                        score += 60
                    else:
                        score -= 200

                    score -= len(item.Name) * 0.3
                    matches.append((score, item))

            matches.sort(key=lambda x: x[0], reverse=True)
            top_matches = [it for score, it in matches[:40]]

            # ĐẢO NGƯỢC: Để mục điểm cao nhất (tốt nhất) nằm ở DƯỚI CÙNG (sát trên ô gõ)
            top_matches.reverse()
            self.update_results(top_matches)
        except Exception:
            pass

    def SearchBox_TextChanged(self, sender, args):
        # Lọc trực tiếp: khoá tìm kiếm đã chuẩn hoá sẵn + cache catalog nên
        # đủ nhanh, không cần timer (timer/Dispatcher callback từng làm bung Revit).
        self.apply_filter()
        self.update_ghost_text()

    def update_ghost_text(self):
        """Hiện ghost text gợi ý hoàn thành scope sau chữ "/" đang gõ."""
        try:
            ghost = getattr(self, "GhostText", None)
            typed = getattr(self, "GhostTyped", None)
            rest_run = getattr(self, "GhostRest", None)
            if not (ghost and typed and rest_run):
                return
            text = self.SearchBox.Text or u""
            if text.startswith(u"/"):
                head = text[1:].split(" ")[0].lower() if len(text) > 1 else u""
                typed.Text = u"/" + text[1:text.index(" ")] if " " in text else text
                full = u""
                for d in SCOPE_DEFS:
                    word = d[0]
                    if word.startswith(head):
                        full = word
                        break
                if full and len(full) > len(head):
                    rest_run.Text = full[len(head):]
                    ghost.Visibility = Windows.Visibility.Visible
                else:
                    ghost.Visibility = Windows.Visibility.Collapsed
            else:
                ghost.Visibility = Windows.Visibility.Collapsed
        except Exception:
            pass

    def Window_PreviewKeyDown(self, sender, args):
        """Bắt phím toàn cục trên toàn cửa sổ (bất kể focus đang ở ô gõ hay danh sách kết quả)."""
        try:
            count = self.ResultsList.Items.Count
            if args.Key == Input.Key.Enter:
                # Dù đang focus ở ô gõ hay vừa click chuột vào 1 dòng, Enter luôn chạy lệnh!
                self.execute_selected()
                args.Handled = True
            elif args.Key == Input.Key.Escape:
                self.Close()
                args.Handled = True
            elif args.Key == Input.Key.Tab:
                # Tab = xác nhận autosuggest (menu loại "/"); không có gợi ý thì đổi tab
                if getattr(self, '_autosuggest_pending', None):
                    self.accept_autosuggest()
                else:
                    self.cycle_tab()
                args.Handled = True
            elif args.Key == Input.Key.Up:
                if self.ResultsList.SelectedIndex > 0:
                    self.ResultsList.SelectedIndex -= 1
                    self.ResultsList.ScrollIntoView(self.ResultsList.SelectedItem)
                args.Handled = True
            elif args.Key == Input.Key.Down:
                if self.ResultsList.SelectedIndex < count - 1:
                    self.ResultsList.SelectedIndex += 1
                    self.ResultsList.ScrollIntoView(self.ResultsList.SelectedItem)
                args.Handled = True
            else:
                # Nếu người dùng đang bấm phím chữ/số mà focus không ở SearchBox, tự động đưa focus về ô gõ
                if not self.SearchBox.IsFocused:
                    self.SearchBox.Focus()
        except Exception:
            pass

    def ResultsList_MouseDoubleClick(self, sender, args):
        self.execute_selected()

    def execute_selected(self):
        try:
            sel = self.ResultsList.SelectedItem
            if sel is None:
                return
            if getattr(sel, "ActionType", "") == "filter_type":
                # Đang ở menu loại "/": chọn loại rồi tiếp tục gõ, không đóng
                self.accept_autosuggest()
                return
            self.selected_item = sel
            self.Close()
        except Exception:
            pass


def record_usage(item, recent_list, counts_dict):
    """Ghi nhận lệnh vừa thực thi vào lịch sử và tăng biến đếm tần suất."""
    try:
        key = item.UniqueKey
        counts_dict[key] = counts_dict.get(key, 0) + 1
        if key in recent_list:
            recent_list.remove(key)
        recent_list.insert(0, key)
        save_history(recent_list, counts_dict)
    except Exception:
        pass


def main():
    """Hàm chạy chính của Command Palette."""
    from Autodesk.Revit.UI import RevitCommandId
    from Autodesk.Revit.DB import PostableCommand

    uiapp = __revit__
    xaml_file = script.get_bundle_file('ui.xaml')
    if not xaml_file or not os.path.exists(xaml_file):
        xaml_file = os.path.join(os.path.dirname(__file__), 'ui.xaml')

    palette = CommandPaletteWindow(xaml_file, uiapp)
    palette.show_dialog()

    if palette.selected_item:
        item = palette.selected_item

        # 1. Chạy lệnh Revit qua CommandId (từ KeyboardShortcuts.xml)
        if item.ActionType == "command_id":
            try:
                cmd_id = RevitCommandId.LookupCommandId(item.Payload)
                if cmd_id and uiapp.CanPostCommand(cmd_id):
                    uiapp.PostCommand(cmd_id)
                    record_usage(item, palette.recent_list, palette.counts_dict)
                else:
                    forms.alert(
                        u"Lệnh \"{}\" hiện không thể thực thi trong trạng thái hiện tại của Revit.\n\n"
                        u"• Đảm bảo đã mở Project hoặc Family.\n"
                        u"• Revit không bị khóa bởi lệnh khác hoặc chế độ Edit Mode.".format(item.Name),
                        title=u"Command Palette"
                    )
            except Exception as ex:
                forms.alert(u"Lỗi khi thực thi lệnh: {}".format(ex), title=u"Command Palette")

        # 2. Chạy lệnh Revit qua PostableCommand
        elif item.ActionType == "postable":
            try:
                cmd_id = RevitCommandId.LookupPostableCommandId(item.Payload)
                if cmd_id and uiapp.CanPostCommand(cmd_id):
                    uiapp.PostCommand(cmd_id)
                    record_usage(item, palette.recent_list, palette.counts_dict)
                else:
                    forms.alert(
                        u"Lệnh \"{}\" hiện không thể thực thi trong trạng thái hiện tại của Revit.".format(item.Name),
                        title=u"Command Palette"
                    )
            except Exception as ex:
                forms.alert(u"Lỗi khi thực thi lệnh: {}".format(ex), title=u"Command Palette")

        # 3. Mở View hoặc Bản vẽ Sheet tức thì
        elif item.ActionType in ("view", "sheet"):
            try:
                uidoc = uiapp.ActiveUIDocument
                if uidoc and item.Payload:
                    uidoc.ActiveView = item.Payload
                    record_usage(item, palette.recent_list, palette.counts_dict)
            except Exception as ex:
                forms.alert(u"Không thể mở View/Sheet: {}".format(ex), title=u"Command Palette")

        # 4. Family type: mở Family Editor để sửa
        elif item.ActionType == "family_type":
            try:
                uidoc = uiapp.ActiveUIDocument
                if uidoc:
                    doc = uidoc.Document
                    from Autodesk.Revit.DB import FamilySymbol
                    fs_elem = doc.GetElement(item.Payload)
                    if fs_elem is None:
                        forms.alert(u"Family type không còn tồn tại.", title=u"Command Palette")
                    elif fs_elem.Family is not None and fs_elem.Family.IsInPlace:
                        forms.alert(u"Family in-place không mở Family Editor được.", title=u"Command Palette")
                    else:
                        doc.EditFamily(fs_elem.Family)
                        record_usage(item, palette.recent_list, palette.counts_dict)
            except Exception as ex:
                forms.alert(u"Không mở được Family Editor: {}".format(ex), title=u"Command Palette")


if __name__ == '__main__':
    try:
        main()
    except Exception as ex:
        err_detail = to_unicode(traceback.format_exc())
        log_error(err_detail)
        try:
            forms.alert(
                u"Lỗi trong Command Palette:\n\n{}".format(err_detail),
                title=u"Command Palette Error"
            )
        except Exception:
            try:
                from pyrevit.framework.Windows import MessageBox
                MessageBox.Show(err_detail, "Command Palette Error")
            except Exception:
                pass
