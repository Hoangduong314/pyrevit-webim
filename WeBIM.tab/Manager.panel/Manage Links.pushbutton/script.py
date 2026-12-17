# -*- coding: utf-8 -*-
# Cửa sổ chạy modeless + bám sự kiện của Revit nên engine phải sống tiếp sau khi
# script kết thúc. Thiếu dòng này pyRevit dọn engine và mọi biến toàn cục biến mất
# (triệu chứng: "name 'uiapp' is not defined" khi sự kiện bắn về sau).
__persistentengine__ = True

__title__ = "Quản lý\nFile Link"
__doc__ = ("Quản lý toàn bộ file link (Revit + CAD) trong dự án:\n"
           "- Xem tên, trạng thái, số instance, đường dẫn\n"
           "- Reload / Unload link Revit (Reload tự Load lại link đang Unloaded)\n"
           "- Mở file gốc: link Revit mở ngay trong Revit, link CAD mở bằng phần mềm mặc định\n"
           "- Mở thư mục chứa file gốc\n"
           "- Kiểm tra & Relink: nạp lại link, tự phát hiện link lỗi đường dẫn rồi hỏi có "
           "quét thư mục/ổ đĩa tìm file trùng tên để relink hàng loạt không")

import os
import time

from pyrevit import revit, DB, UI, forms

try:
    from System.Windows.Data import PropertyGroupDescription
except Exception:
    PropertyGroupDescription = None
try:
    from System.Windows.Input import Key
except Exception:
    Key = None
try:
    from System import EventHandler
    from System.Collections.Generic import List
except Exception:
    EventHandler = None
    List = None
try:
    from Autodesk.Revit.UI.Events import IdlingEventArgs
except Exception:
    IdlingEventArgs = None
try:
    # Revit 2024+ có sự kiện lựa chọn riêng, chính xác hơn Idling
    from Autodesk.Revit.UI.Events import SelectionChangedEventArgs
except Exception:
    SelectionChangedEventArgs = None

uiapp = __revit__
doc = revit.doc
uidoc = revit.uidoc


def use_document(new_uiapp=None):
    """Bám theo document đang active (cửa sổ chạy modeless nên doc có thể đổi)."""
    global doc, uidoc
    host = new_uiapp or uiapp
    try:
        active_uidoc = host.ActiveUIDocument
    except Exception:
        return doc
    if active_uidoc is not None:
        uidoc = active_uidoc
        doc = active_uidoc.Document
    return doc


# ---------------------------------------------------------------------------
# ExternalEvent: cửa sổ chạy song song với Revit (modeless) nên mọi thao tác
# đụng tới model phải được đưa về "valid API context" qua ExternalEvent.
# ---------------------------------------------------------------------------

class ApiCallHandler(UI.IExternalEventHandler):
    """Chạy các hàm đang xếp hàng trong ngữ cảnh API hợp lệ của Revit."""

    def __init__(self):
        self.queue = []

    def Execute(self, executing_uiapp):
        while self.queue:
            action = self.queue.pop(0)
            try:
                action(executing_uiapp)
            except Exception as e:
                forms.alert("Lỗi khi thực thi lệnh:\n{}".format(str(e)))

    def GetName(self):
        return "WeBIM - Quản lý file Link"


API_HANDLER = ApiCallHandler()
API_EVENT = UI.ExternalEvent.Create(API_HANDLER)


def run_in_revit(action):
    """Xếp hàng 1 hàm nhận tham số uiapp và nhờ Revit chạy khi rảnh."""
    API_HANDLER.queue.append(action)
    API_EVENT.Raise()

KIND_REVIT = "Revit"
KIND_CAD = "CAD"

# Tên nhóm hiển thị trong bảng (ngăn cách các loại file)
GROUP_NAMES = {
    KIND_REVIT: "LINK REVIT (.rvt)",
    KIND_CAD: "LINK CAD (.dwg / .dxf / .dgn ...)",
}


def get_id_value(element_id):
    """ElementId.Value (Revit 2024+) hoặc IntegerValue (bản cũ)."""
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue


def get_link_path(link_type):
    """Lấy đường dẫn người dùng nhìn thấy được của 1 link type."""
    try:
        ext_ref = link_type.GetExternalFileReference()
    except Exception:
        return None
    if not ext_ref:
        return None

    model_path = None
    for getter in ("GetAbsolutePath", "GetPath"):
        try:
            model_path = getattr(ext_ref, getter)()
            if model_path:
                break
        except Exception:
            model_path = None
    if not model_path:
        return None

    try:
        path = DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(model_path)
    except Exception:
        return None
    return path or None


def get_revit_link_status(link_type):
    try:
        status = link_type.GetLinkedFileStatus()
    except Exception:
        return "Không rõ"

    mapping = [
        (DB.LinkedFileStatus.Loaded, "Loaded"),
        (DB.LinkedFileStatus.Unloaded, "Unloaded"),
        (DB.LinkedFileStatus.NotFound, "Not Found"),
        (DB.LinkedFileStatus.Invalid, "Invalid"),
    ]
    for key, text in mapping:
        if status == key:
            return text
    return str(status)


# ---------------------------------------------------------------------------
# Quét thư mục / ổ đĩa để tìm file trùng tên phục vụ relink hàng loạt
# ---------------------------------------------------------------------------

SKIP_DIR_SUFFIXES = ("_backup", "_bak", ".rvt_backup")
SKIP_DIR_NAMES = ("$recycle.bin", "system volume information", "windows",
                  "program files", "program files (x86)", "appdata")


def _should_skip_dir(dir_name):
    low = dir_name.lower()
    if low.startswith(".") or low in SKIP_DIR_NAMES:
        return True
    return any(low.endswith(suffix) for suffix in SKIP_DIR_SUFFIXES)


def scan_for_names(root, wanted_names):
    """Quét đệ quy `root`, trả về {tên file (lower): [đường dẫn đầy đủ, ...]}."""
    found = {}
    for dir_path, dir_names, file_names in os.walk(root):
        # Sửa tại chỗ để os.walk không đi vào các thư mục bị loại
        dir_names[:] = [d for d in dir_names if not _should_skip_dir(d)]
        for file_name in file_names:
            low = file_name.lower()
            if low in wanted_names:
                found.setdefault(low, []).append(os.path.join(dir_path, file_name))
    return found


def _path_score(path):
    """Ưu tiên đường dẫn nông hơn, rồi ngắn hơn."""
    return (path.count(os.sep), len(path))


def pick_best_folder(candidate_map):
    """Thư mục xuất hiện ở nhiều file nhất -> coi là 'ổ/thư mục gốc' của bộ link."""
    folder_hits = {}
    for candidates in candidate_map.values():
        # mỗi file chỉ tính 1 lần cho mỗi thư mục
        for folder in set(os.path.dirname(c).lower() for c in candidates):
            folder_hits[folder] = folder_hits.get(folder, 0) + 1
    if not folder_hits:
        return None
    return sorted(folder_hits.items(), key=lambda kv: (-kv[1], _path_score(kv[0])))[0][0]


def choose_candidate(candidates, preferred_folder):
    """Chọn 1 file trong nhóm trùng tên: ưu tiên file nằm ở thư mục 'gốc' chung."""
    if preferred_folder:
        same_folder = [c for c in candidates
                       if os.path.dirname(c).lower() == preferred_folder]
        if same_folder:
            return sorted(same_folder, key=_path_score)[0]
    return sorted(candidates, key=_path_score)[0]


BROKEN_STATUSES = ("Not Found", "Invalid")


def format_broken_names(broken_items, limit=15):
    """Danh sách tên file lỗi để hiện trong hộp thoại (cắt bớt nếu quá dài)."""
    names = "\n".join(" - {}".format(i.FileName) for i in broken_items[:limit])
    if len(broken_items) > limit:
        names += "\n - ... và {} link nữa".format(len(broken_items) - limit)
    return names


def reload_or_load(item):
    """Nạp lại 1 link. Trả về None nếu xong, hoặc chuỗi mô tả lỗi."""
    link_type = item.LinkType
    # Link Revit đang Unloaded phải dùng Load(), Reload() không đưa nó về được
    if item.is_revit and item.Status == "Unloaded":
        if hasattr(link_type, "Load"):
            link_type.Load()
            return None
        return "bản Revit này không hỗ trợ Load"
    if hasattr(link_type, "Reload"):
        link_type.Reload()
        return None
    return "bản Revit này không hỗ trợ Reload"


def relink_item(item, new_path):
    """Trỏ 1 link sang file mới. Trả về (thành công, thông báo lỗi)."""
    model_path = DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(new_path)

    if item.is_revit:
        try:
            item.LinkType.LoadFrom(model_path, DB.WorksetConfiguration())
            return True, None
        except Exception as e:
            return False, str(e)

    # CAD link: chỉ một số bản Revit hỗ trợ đổi đường dẫn qua API
    for method_name in ("LoadFrom", "Reload"):
        method = getattr(item.LinkType, method_name, None)
        if method is None:
            continue
        try:
            method(model_path)
            return True, None
        except Exception:
            continue
    return False, ("bản Revit này không cho đổi đường dẫn CAD link qua API, "
                   "hãy dùng Manage Links của Revit")


# ---------------------------------------------------------------------------
# Link file mới (hàng loạt) - các tuỳ chọn giống lệnh Link mặc định của Revit
# ---------------------------------------------------------------------------

REVIT_EXTS = (".rvt",)
CAD_EXTS = (".dwg", ".dxf", ".dgn")

# (nhãn hiển thị, tên thành viên trong enum)
PLACEMENT_CHOICES = [
    ("Auto - Origin to Origin", "Origin"),
    ("Auto - Center to Center", "Centered"),
    ("Auto - By Shared Coordinates", "Shared"),
    ("Auto - Project Base Point to Project Base Point", "ProjectBasePoint"),
    ("Auto - Internal Origin to Internal Origin", "InternalOrigin"),
]

UNIT_CHOICES = [
    ("Auto - Detect", "Default"),
    ("Foot", "Foot"),
    ("Inch", "Inch"),
    ("Meter", "Meter"),
    ("Decimeter", "Decimeter"),
    ("Centimeter", "Centimeter"),
    ("Millimeter", "Millimeter"),
]

COLOR_CHOICES = [
    ("Preserved (giữ nguyên)", "Preserved"),
    ("Inverted (đảo màu)", "Inverted"),
    ("Black and White", "BlackAndWhite"),
]

REFTYPE_CHOICES = [
    ("Overlay", "Overlay"),
    ("Attachment", "Attachment"),
]

WORKSET_CHOICES = [
    ("Mặc định", None),
    ("Mở toàn bộ workset", "OpenAllWorksets"),
    ("Đóng toàn bộ workset", "CloseAllWorksets"),
]


def build_enum_choices(enum_type, choices):
    """Chỉ giữ các lựa chọn mà bản Revit hiện tại thực sự có."""
    result = []
    for label, member in choices:
        value = getattr(enum_type, member, None)
        if value is not None:
            result.append((label, value))
    return result


def classify_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in REVIT_EXTS:
        return KIND_REVIT
    if ext in CAD_EXTS:
        return KIND_CAD
    return None


def link_revit_file(path, opts):
    """Tạo RevitLinkType + RevitLinkInstance. Trả về (thành công, lỗi)."""
    model_path = DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(path)

    try:
        workset_config = None
        if opts["rvt_workset"] is not None:
            workset_config = DB.WorksetConfiguration(opts["rvt_workset"])
        if workset_config is not None:
            link_options = DB.RevitLinkOptions(opts["rvt_relative"], workset_config)
        else:
            link_options = DB.RevitLinkOptions(opts["rvt_relative"])
    except Exception:
        link_options = DB.RevitLinkOptions(opts["rvt_relative"])

    try:
        load_result = DB.RevitLinkType.Create(doc, model_path, link_options)
    except Exception as e:
        return False, str(e)

    link_type_id = load_result.ElementId
    if link_type_id is None or link_type_id == DB.ElementId.InvalidElementId:
        reason = ""
        try:
            reason = " ({})".format(load_result.LoadResult)
        except Exception:
            pass
        return False, ("Revit không tạo được RevitLinkType, kiểm tra đường dẫn / "
                       "phiên bản file{}.".format(reason))

    # Reference type: Overlay / Attachment
    link_type = doc.GetElement(link_type_id)
    if link_type is not None and opts["rvt_reftype"] is not None:
        try:
            link_type.AttachmentType = opts["rvt_reftype"]
        except Exception:
            pass  # một số bản Revit không cho set qua API

    try:
        DB.RevitLinkInstance.Create(doc, link_type_id, opts["rvt_placement"])
    except Exception:
        try:
            DB.RevitLinkInstance.Create(doc, link_type_id)
        except Exception as e:
            return False, "Đã tạo link type nhưng không đặt được instance: {}".format(str(e))
    return True, None


def link_cad_file(path, opts, view):
    """Link 1 file CAD bằng Document.Link. Trả về (thành công, lỗi)."""
    ext = os.path.splitext(path)[1].lower()

    try:
        if ext == ".dgn":
            import_options = DB.DGNImportOptions()
        else:
            import_options = DB.DWGImportOptions()
    except Exception as e:
        return False, "Không tạo được import options: {}".format(str(e))

    # Mỗi thuộc tính set riêng: bản Revit cũ có thể thiếu một vài thuộc tính
    for attr, value in (("Placement", opts["cad_placement"]),
                        ("ColorMode", opts["cad_color"]),
                        ("ThisViewOnly", opts["cad_thisview"]),
                        ("Unit", opts["cad_unit"]),
                        ("OrientToView", opts["cad_orient"]),
                        ("AutoCorrectAlmostVBLines", opts["cad_correct"])):
        if value is None or not hasattr(import_options, attr):
            continue
        try:
            setattr(import_options, attr, value)
        except Exception:
            pass

    try:
        result = doc.Link(path, import_options, view)
    except Exception as e:
        return False, str(e)

    # IronPython/PythonNet trả out-param thành tuple (bool, ElementId)
    if isinstance(result, tuple):
        success = bool(result[0])
    else:
        success = bool(result)
    if not success:
        return False, "Revit từ chối link file này."
    return True, None


class PendingFile(object):
    """1 dòng trong danh sách file sắp được link."""

    def __init__(self, path, kind):
        self.Path = path
        self.Kind = kind
        self.GroupName = GROUP_NAMES.get(kind, kind)


class LinkOptionsWindow(forms.WPFWindow):
    """Hộp thoại tuỳ chọn trước khi link hàng loạt."""

    def __init__(self, xaml_file_name, file_paths):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.result = None
        self.file_paths = file_paths

        revit_files = [p for p in file_paths if classify_file(p) == KIND_REVIT]
        cad_files = [p for p in file_paths if classify_file(p) == KIND_CAD]
        self.lbl_files.Text = "Sẽ link {} file: {} Revit, {} CAD".format(
            len(file_paths), len(revit_files), len(cad_files))
        # Chia nhóm Revit / CAD ngay trong danh sách file sắp link
        self.file_listbox.ItemsSource = [PendingFile(p, classify_file(p))
                                         for p in file_paths]
        if PropertyGroupDescription is not None:
            try:
                self.file_listbox.Items.GroupDescriptions.Add(
                    PropertyGroupDescription("GroupName"))
            except Exception:
                pass

        # Nạp các lựa chọn theo enum có thật trong bản Revit đang chạy
        self._placements = build_enum_choices(DB.ImportPlacement, PLACEMENT_CHOICES)
        self._units = build_enum_choices(DB.ImportUnit, UNIT_CHOICES)
        self._colors = build_enum_choices(DB.ImportColorMode, COLOR_CHOICES)
        self._reftypes = build_enum_choices(DB.AttachmentType, REFTYPE_CHOICES)
        self._worksets = [(label, member) for label, member in WORKSET_CHOICES
                          if member is None
                          or getattr(DB.WorksetConfigurationOption, member, None) is not None]

        self._fill(self.cb_rvt_placement, self._placements, "Auto - Origin to Origin")
        self._fill(self.cb_cad_placement, self._placements, "Auto - Origin to Origin")
        self._fill(self.cb_cad_unit, self._units, "Auto - Detect")
        self._fill(self.cb_cad_color, self._colors, "Preserved (giữ nguyên)")
        self._fill(self.cb_rvt_reftype, self._reftypes, "Overlay")
        self._fill(self.cb_rvt_workset, self._worksets, "Mặc định")

        # Danh sách level cho file CAD
        self._levels = [("View hiện tại", None)]
        for level in DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements():
            self._levels.append((level.Name, level))
        self._fill(self.cb_cad_level, self._levels, "View hiện tại")

        # Ẩn bớt nhóm không dùng đến
        if not revit_files:
            self.cb_rvt_placement.IsEnabled = False
            self.cb_rvt_reftype.IsEnabled = False
            self.cb_rvt_workset.IsEnabled = False
            self.chk_rvt_relative.IsEnabled = False
        if not cad_files:
            for control in (self.cb_cad_placement, self.cb_cad_unit, self.cb_cad_color,
                            self.cb_cad_level, self.chk_cad_thisview,
                            self.chk_cad_orient, self.chk_cad_correct):
                control.IsEnabled = False

    def _fill(self, combo, choices, default_label):
        combo.ItemsSource = [label for label, _ in choices]
        labels = [label for label, _ in choices]
        combo.SelectedIndex = labels.index(default_label) if default_label in labels else 0

    @staticmethod
    def _value_of(combo, choices):
        index = combo.SelectedIndex
        if index < 0 or index >= len(choices):
            return choices[0][1] if choices else None
        return choices[index][1]

    def btn_cancel_Click(self, sender, args):
        self.result = None
        self.Close()

    def btn_ok_Click(self, sender, args):
        workset_member = self._value_of(self.cb_rvt_workset, self._worksets)
        self.result = {
            "rvt_placement": self._value_of(self.cb_rvt_placement, self._placements),
            "rvt_reftype": self._value_of(self.cb_rvt_reftype, self._reftypes),
            "rvt_relative": bool(self.chk_rvt_relative.IsChecked),
            "rvt_workset": (getattr(DB.WorksetConfigurationOption, workset_member)
                            if workset_member else None),
            "cad_placement": self._value_of(self.cb_cad_placement, self._placements),
            "cad_unit": self._value_of(self.cb_cad_unit, self._units),
            "cad_color": self._value_of(self.cb_cad_color, self._colors),
            "cad_level": self._value_of(self.cb_cad_level, self._levels),
            "cad_thisview": bool(self.chk_cad_thisview.IsChecked),
            "cad_orient": bool(self.chk_cad_orient.IsChecked),
            "cad_correct": bool(self.chk_cad_correct.IsChecked),
        }
        self.Close()


class LinkItem(object):
    """Một dòng trong bảng."""

    def __init__(self, link_type, kind, file_path, instance_ids, is_checked):
        self.LinkType = link_type
        self.Kind = kind
        self.GroupName = GROUP_NAMES.get(kind, kind)
        self.FilePath = file_path or "(không xác định)"
        self.FileName = os.path.basename(file_path) if file_path else str(link_type.Name)
        self.InstanceIds = list(instance_ids)
        self.InstanceCount = len(self.InstanceIds)
        self.IsChecked = is_checked
        self.Status = ""
        self.refresh_status()

    @property
    def is_revit(self):
        return self.Kind == KIND_REVIT

    def refresh_status(self):
        if self.is_revit:
            self.Status = get_revit_link_status(self.LinkType)
        elif os.path.exists(self.FilePath):
            self.Status = "Loaded"
        else:
            self.Status = "Not Found"


def collect_items():
    """Quét dự án, trả về danh sách LinkItem (Revit link + CAD link)."""
    # Các link type đang được chọn trên view -> tick sẵn
    selected_type_ids = set()
    for element in revit.get_selection():
        if isinstance(element, (DB.RevitLinkInstance, DB.ImportInstance)):
            selected_type_ids.add(get_id_value(element.GetTypeId()))

    # Gom ElementId của từng link type (dùng để chọn ngược sang Revit)
    instance_ids = {}
    for cls in (DB.RevitLinkInstance, DB.ImportInstance):
        for inst in DB.FilteredElementCollector(doc).OfClass(cls).ToElements():
            try:
                key = get_id_value(inst.GetTypeId())
            except Exception:
                continue
            instance_ids.setdefault(key, []).append(inst.Id)

    items = []
    for cls, kind in ((DB.RevitLinkType, KIND_REVIT), (DB.CADLinkType, KIND_CAD)):
        for link_type in DB.FilteredElementCollector(doc).OfClass(cls).ToElements():
            try:
                # Bỏ qua CAD import (không phải link)
                if kind == KIND_CAD and not link_type.IsExternalFileReference():
                    continue
                type_id_value = get_id_value(link_type.Id)
                items.append(LinkItem(
                    link_type,
                    kind,
                    get_link_path(link_type),
                    instance_ids.get(type_id_value, []),
                    type_id_value in selected_type_ids,
                ))
            except Exception:
                continue

    items.sort(key=lambda i: (i.Kind, i.FileName.lower()))
    return items


class ManageLinksWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name, items):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.items = items
        self.doc_title = doc.Title
        self._last_sync = 0.0
        self._last_selection = None
        self._idling_handler = None
        self._selection_handler = None
        self.sync_source = None
        self._suspend_push = 0
        self._last_pushed = None
        self._asked_broken = set()
        # Giữ thẳng trên instance: callback chạy sau khi script kết thúc
        # không nên phụ thuộc vào biến toàn cục của module
        self.uiapp = uiapp
        self.api_event = API_EVENT
        self.api_handler = API_HANDLER
        self.link_listview.ItemsSource = self.items
        self._apply_view_settings()
        self._hook_idling()
        self._update_info()
        self.Title = "Quản lý file Link - {}".format(self.doc_title)

    # ---------- chạy song song với Revit ----------

    def _hook_idling(self):
        """Bám sự kiện của Revit để theo dõi lựa chọn.

        Ưu tiên UIApplication.SelectionChanged (Revit 2024+), không có thì
        rơi về Idling (bản cũ). Nguồn đang dùng được hiện ở dòng thông tin.
        """
        self.sync_source = None
        if EventHandler is None:
            self._disable_sync("thiếu System.EventHandler")
            return

        if SelectionChangedEventArgs is not None:
            try:
                self._selection_handler = EventHandler[SelectionChangedEventArgs](
                    self._on_selection_changed)
                self.uiapp.SelectionChanged += self._selection_handler
                self.sync_source = "SelectionChanged"
                return
            except Exception:
                self._selection_handler = None

        if IdlingEventArgs is not None:
            try:
                self._idling_handler = EventHandler[IdlingEventArgs](self._on_idling)
                self.uiapp.Idling += self._idling_handler
                self.sync_source = "Idling"
                return
            except Exception:
                self._idling_handler = None

        self._disable_sync("Revit không cho bám sự kiện lựa chọn")

    def _disable_sync(self, reason):
        self.sync_source = None
        self.chk_sync.IsEnabled = False
        self.chk_sync.IsChecked = False
        self.chk_sync.Content = "Đồng bộ tự động: không dùng được ({})".format(reason)

    def window_Closing(self, sender, args):
        if self._idling_handler is not None:
            try:
                self.uiapp.Idling -= self._idling_handler
            except Exception:
                pass
            self._idling_handler = None
        if self._selection_handler is not None:
            try:
                self.uiapp.SelectionChanged -= self._selection_handler
            except Exception:
                pass
            self._selection_handler = None

    def _on_selection_changed(self, sender, args):
        """Revit 2024+: bắn ngay khi người dùng đổi lựa chọn."""
        try:
            self._sync_from_selection()
        except Exception as e:
            self._show_warning("Lỗi đồng bộ lựa chọn: {}".format(str(e)))

    def _on_idling(self, sender, args):
        """Revit gọi liên tục khi rảnh -> dùng để soi lựa chọn hiện hành."""
        now = time.time()
        if now - self._last_sync < 0.3:
            return
        self._last_sync = now
        try:
            self._sync_from_selection()
        except Exception as e:
            # Không để lỗi rò ra sự kiện của Revit, nhưng phải cho người dùng thấy
            self._show_warning("Lỗi đồng bộ lựa chọn: {}".format(str(e)))

    def _sync_from_selection(self, manual=False):
        """Đọc lựa chọn hiện hành trong Revit rồi tick + bôi sáng dòng tương ứng."""
        active_uidoc = self.uiapp.ActiveUIDocument
        if active_uidoc is None:
            return

        # Đổi sang document khác thì danh sách hiện tại không còn đúng
        if active_uidoc.Document.Title != self.doc_title:
            self._show_warning(
                "Bạn đang ở file '{}' - danh sách này thuộc file '{}'. "
                "Bấm 'Làm mới' để nạp lại theo file đang mở.".format(
                    active_uidoc.Document.Title, self.doc_title))
            return
        self._show_warning(None)

        if not manual and not self.chk_sync.IsChecked:
            return

        element_ids = list(active_uidoc.Selection.GetElementIds())
        signature = tuple(sorted(get_id_value(i) for i in element_ids))
        if not manual and signature == self._last_selection:
            return
        self._last_selection = signature

        if not element_ids:
            if manual:
                forms.alert("Chưa chọn gì trong Revit.")
            return  # bỏ chọn trong Revit thì giữ nguyên tick đang có

        active_doc = active_uidoc.Document
        type_ids = set()
        for element_id in element_ids:
            element = active_doc.GetElement(element_id)
            if isinstance(element, (DB.RevitLinkInstance, DB.ImportInstance)):
                type_ids.add(get_id_value(element.GetTypeId()))

        if not type_ids:
            if manual:
                forms.alert("Đang chọn {} đối tượng trong Revit nhưng không có "
                            "link model / CAD nào.".format(len(element_ids)))
            return

        self._sync_checks(type_ids)

    def btn_sync_Click(self, sender, args):
        """Đồng bộ thủ công - dùng khi sự kiện tự động không chạy."""
        run_in_revit(lambda executing_uiapp: self._sync_from_selection(manual=True))

    def _sync_checks(self, type_ids):
        """Tick + bôi sáng đúng các dòng ứng với link đang chọn trong Revit."""
        matched = [i for i in self.items
                   if get_id_value(i.LinkType.Id) in type_ids]
        if not matched:
            # Link vừa chọn không có trong bảng -> danh sách đã cũ, đừng xoá tick
            self._show_warning("Link đang chọn trong Revit không có trong danh sách - "
                               "bấm 'Làm mới' để nạp lại.")
            return

        changed = False
        for item in self.items:
            wanted = item in matched
            if item.IsChecked != wanted:
                item.IsChecked = wanted
                changed = True

        if changed:
            # vẽ lại để checkbox cập nhật, đồng thời bôi sáng luôn các dòng khớp
            self._rebind(select_items=matched)
            self._update_info()
        else:
            self._select_rows(matched)

        if matched:
            try:
                self.link_listview.ScrollIntoView(matched[0])
            except Exception:
                pass

    def _select_rows(self, items):
        """Bôi sáng đúng danh sách dòng truyền vào (không đẩy ngược sang Revit)."""
        list_view = self.link_listview
        self._suspend_push += 1
        try:
            list_view.SelectedItems.Clear()
            for item in items:
                list_view.SelectedItems.Add(item)
        except Exception:
            pass
        finally:
            self._suspend_push -= 1

    # ---------- chiều ngược: bảng -> Revit ----------

    def link_listview_SelectionChanged(self, sender, args):
        """Bôi chọn dòng trong bảng thì chọn luôn các instance bên Revit."""
        if self._suspend_push:
            return  # đang do chính công cụ đặt lại selection, không đẩy ngược
        if not self.chk_push.IsChecked:
            return

        element_ids = []
        for item in self.link_listview.SelectedItems:
            element_ids.extend(item.InstanceIds)
        if not element_ids:
            return  # không có instance nào -> giữ nguyên lựa chọn hiện có của Revit

        signature = tuple(sorted(get_id_value(i) for i in element_ids))
        if signature == self._last_pushed:
            return  # đúng bằng lần đẩy trước, khỏi làm phiền Revit
        self._last_pushed = signature

        run_in_revit(lambda executing_uiapp: self._push_selection(element_ids))

    def btn_zoom_Click(self, sender, args):
        """Chọn + zoom tới các instance của link đang bôi chọn (hoặc đang tick)."""
        items = list(self.link_listview.SelectedItems)
        if not items:
            items = [i for i in self.items if i.IsChecked]
        if not items:
            forms.alert("Hãy bôi chọn (hoặc tick) ít nhất 1 link để zoom tới.")
            return

        element_ids = []
        for item in items:
            element_ids.extend(item.InstanceIds)
        if not element_ids:
            forms.alert("Các link đã chọn không có instance nào trong model để zoom tới.")
            return

        if not self._check_document():
            return
        run_in_revit(lambda executing_uiapp: self._zoom_to(element_ids))

    def _zoom_to(self, element_ids):
        """Zoom view hiện tại vào vùng bao của các instance đã chọn."""
        self._push_selection(element_ids)

        active_uidoc = self.uiapp.ActiveUIDocument
        if active_uidoc is None:
            return
        active_doc = active_uidoc.Document
        active_view = active_uidoc.ActiveView

        # Gộp bounding box của tất cả instance
        min_pt = None
        max_pt = None
        for element_id in element_ids:
            element = active_doc.GetElement(element_id)
            if element is None:
                continue
            box = None
            for view_arg in (active_view, None):
                try:
                    box = element.get_BoundingBox(view_arg)
                except Exception:
                    box = None
                if box is not None:
                    break
            if box is None:
                continue
            if min_pt is None:
                min_pt, max_pt = box.Min, box.Max
            else:
                min_pt = DB.XYZ(min(min_pt.X, box.Min.X),
                                min(min_pt.Y, box.Min.Y),
                                min(min_pt.Z, box.Min.Z))
                max_pt = DB.XYZ(max(max_pt.X, box.Max.X),
                                max(max_pt.Y, box.Max.Y),
                                max(max_pt.Z, box.Max.Z))

        if min_pt is not None:
            # Nới ra một chút cho dễ nhìn
            margin = max((max_pt.X - min_pt.X), (max_pt.Y - min_pt.Y)) * 0.05 + 1.0
            corner_min = DB.XYZ(min_pt.X - margin, min_pt.Y - margin, min_pt.Z)
            corner_max = DB.XYZ(max_pt.X + margin, max_pt.Y + margin, max_pt.Z)
            for ui_view in active_uidoc.GetOpenUIViews():
                if ui_view.ViewId == active_view.Id:
                    try:
                        # Gọi 2 lần: lần đầu Revit thường chỉ dời tâm khung nhìn,
                        # lần sau mới thực sự khớp tỉ lệ vào vùng chữ nhật.
                        ui_view.ZoomAndCenterRectangle(corner_min, corner_max)
                        active_uidoc.RefreshActiveView()
                        ui_view.ZoomAndCenterRectangle(corner_min, corner_max)
                        active_uidoc.RefreshActiveView()
                        return
                    except Exception:
                        break

        # Không lấy được vùng bao (link bị unload / ẩn trong view) -> để Revit tự lo
        try:
            id_collection = List[DB.ElementId]()
            for element_id in element_ids:
                id_collection.Add(element_id)
            active_uidoc.ShowElements(id_collection)
        except Exception as e:
            self._show_warning("Không zoom tới được: {}".format(str(e)))

    def _push_selection(self, element_ids):
        """Đặt lựa chọn bên Revit theo các dòng đang bôi chọn trong bảng."""
        active_uidoc = self.uiapp.ActiveUIDocument
        if active_uidoc is None:
            return
        if active_uidoc.Document.Title != self.doc_title:
            return  # đang ở file khác thì không đụng vào lựa chọn của họ

        if List is None:
            self._show_warning("Không dùng được System.Collections.Generic.List - "
                               "không chọn ngược sang Revit được.")
            return

        try:
            id_collection = List[DB.ElementId]()
            for element_id in element_ids:
                id_collection.Add(element_id)
            # Chặn vòng lặp: ghi sẵn chữ ký để sự kiện dội về không xử lý lại
            self._last_selection = tuple(sorted(get_id_value(i) for i in element_ids))
            active_uidoc.Selection.SetElementIds(id_collection)
            active_uidoc.RefreshActiveView()
        except Exception as e:
            self._show_warning("Không chọn được bên Revit: {}".format(str(e)))

    def _show_warning(self, message):
        if message:
            self.lbl_warning.Text = message
            self.show_element(self.lbl_warning)
        else:
            self.hide_element(self.lbl_warning)

    def _check_document(self):
        """Chặn thao tác khi người dùng đã chuyển sang file khác."""
        use_document(self.uiapp)
        if doc.Title != self.doc_title:
            forms.alert("Bạn đang mở file '{}' nhưng danh sách thuộc file '{}'.\n\n"
                        "Hãy bấm 'Làm mới' để nạp lại danh sách trước khi thao tác."
                        .format(doc.Title, self.doc_title))
            return False
        return True

    def btn_refresh_Click(self, sender, args):
        run_in_revit(self._do_refresh)

    def _do_refresh(self, executing_uiapp):
        use_document(executing_uiapp)
        self.doc_title = doc.Title
        self.Title = "Quản lý file Link - {}".format(self.doc_title)
        self.items = collect_items()
        self._last_selection = None
        self._refresh()
        self._show_warning(None)
        self.prompt_broken_links()

    # ---------- tiện ích ----------

    def _filter_item(self, obj):
        keyword = (self.txt_search.Text or "").strip().lower()
        if not keyword:
            return True
        return keyword in obj.FileName.lower() or keyword in obj.FilePath.lower()

    def _apply_view_settings(self):
        """Gắn lại bộ lọc tìm kiếm + chia nhóm theo loại file."""
        items_view = self.link_listview.Items
        items_view.Filter = self._filter_item
        if PropertyGroupDescription is not None:
            try:
                items_view.GroupDescriptions.Clear()
                items_view.GroupDescriptions.Add(PropertyGroupDescription("GroupName"))
            except Exception:
                pass  # bản .NET/WPF không chia nhóm được thì vẫn hiện danh sách phẳng

    def _rebind(self, select_items=None):
        """Vẽ lại bảng, giữ nguyên (hoặc đặt lại) các dòng đang được bôi sáng."""
        if select_items is None:
            selected = list(self.link_listview.SelectedItems)
        else:
            selected = list(select_items)
        self._suspend_push += 1
        try:
            self.link_listview.ItemsSource = None
            self.link_listview.ItemsSource = self.items
            self._apply_view_settings()
        finally:
            self._suspend_push -= 1
        self._select_rows(selected)

    def _refresh(self):
        for item in self.items:
            item.refresh_status()
        self._rebind()
        self._update_info()

    def _update_info(self):
        revit_count = len([i for i in self.items if i.is_revit])
        cad_count = len(self.items) - revit_count
        checked = len([i for i in self.items if i.IsChecked])
        broken = len([i for i in self.items if i.Status in BROKEN_STATUSES])
        text = ("Tổng: {} link ({} Revit, {} CAD) - đang tick: {} - "
                "đồng bộ Revit: {}").format(
            len(self.items), revit_count, cad_count, checked,
            self.sync_source or "không chạy")
        if broken:
            text += "  |  {} link lỗi đường dẫn - dùng nút 'Kiểm tra & Relink'".format(broken)
        self.lbl_info.Text = text

    def _require_selection(self):
        selected = [i for i in self.items if i.IsChecked]
        if not selected:
            forms.alert("Hãy tick chọn ít nhất 1 file link.")
        return selected

    def _report(self, title, errors, ok_count):
        if errors:
            forms.alert("{}\n\nThành công: {}\nLỗi:\n{}".format(
                title, ok_count, "\n".join(errors)))
        else:
            forms.alert("{}\n\nThành công: {} file.".format(title, ok_count))

    # ---------- sự kiện giao diện ----------

    def txt_search_TextChanged(self, sender, args):
        if hasattr(self, "link_listview"):
            self.link_listview.Items.Filter = self._filter_item

    def _set_checked(self, items, state):
        for item in items:
            item.IsChecked = state
        self._rebind()
        self._update_info()

    def chk_row_Click(self, sender, args):
        """Tick 1 ô: nếu dòng đó nằm trong nhóm đang bôi chọn thì tick cả loạt."""
        clicked = sender.DataContext
        state = bool(sender.IsChecked)
        selected = [i for i in self.link_listview.SelectedItems]
        if clicked in selected and len(selected) > 1:
            self._set_checked(selected, state)
        else:
            clicked.IsChecked = state
            self._update_info()

    def link_listview_PreviewKeyDown(self, sender, args):
        """Bấm Space để tick/bỏ tick toàn bộ các dòng đang bôi chọn."""
        if Key is None or args.Key != Key.Space:
            return
        selected = [i for i in self.link_listview.SelectedItems]
        if not selected:
            return
        # Đảo trạng thái dựa trên dòng đầu tiên
        self._set_checked(selected, not selected[0].IsChecked)
        args.Handled = True

    def chk_all_Changed(self, sender, args):
        if not hasattr(self, "link_listview"):
            return
        state = bool(self.chk_all.IsChecked)
        # chỉ áp dụng cho các dòng đang hiển thị sau khi lọc
        self._set_checked([i for i in self.items if self._filter_item(i)], state)

    def _run_on_items(self, title, selected, operation, revit_only=False):
        """Chạy 1 thao tác trên các link đã tick, trong ngữ cảnh API của Revit."""

        def work(executing_uiapp):
            ok = 0
            errors = []
            for item in selected:
                if revit_only and not item.is_revit:
                    errors.append("{}: link CAD không hỗ trợ thao tác này"
                                  .format(item.FileName))
                    continue
                try:
                    error = operation(item)
                    if error:
                        errors.append("{}: {}".format(item.FileName, error))
                    else:
                        ok += 1
                except Exception as e:
                    errors.append("{}: {}".format(item.FileName, str(e)))
            self._refresh()
            self._report(title, errors, ok)

        run_in_revit(work)

    def btn_reload_Click(self, sender, args):
        """Nạp lại link: đang Unloaded thì Load về, đang Loaded thì đọc lại từ ổ đĩa."""
        selected = self._require_selection()
        if not selected or not self._check_document():
            return
        self._run_on_items("Nạp lại link", selected, reload_or_load)

    def btn_unload_Click(self, sender, args):
        selected = self._require_selection()
        if not selected or not self._check_document():
            return

        def unload_one(item):
            item.LinkType.Unload(None)
            return None

        self._run_on_items("Unload link", selected, unload_one, revit_only=True)


    def btn_folder_Click(self, sender, args):
        selected = self._require_selection()
        if not selected:
            return
        opened = set()
        for item in selected:
            folder = os.path.dirname(item.FilePath)
            if folder and os.path.isdir(folder) and folder not in opened:
                opened.add(folder)
                os.startfile(folder)
        if not opened:
            forms.alert("Không tìm thấy thư mục chứa file đã chọn.")

    def _view_for_level(self, level):
        """View để đặt file CAD: view hiện tại, hoặc 1 plan view của level đã chọn."""
        if level is not None:
            for view in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan).ToElements():
                if view.IsTemplate:
                    continue
                gen_level = view.GenLevel
                if gen_level is not None and gen_level.Id == level.Id:
                    return view
        return uidoc.ActiveView

    def btn_add_Click(self, sender, args):
        """Chọn nhiều file Revit/CAD và link hàng loạt với tuỳ chọn giống lệnh Link gốc."""
        files_filter = ("Revit & CAD (*.rvt;*.dwg;*.dxf;*.dgn)|*.rvt;*.dwg;*.dxf;*.dgn|"
                        "Revit (*.rvt)|*.rvt|"
                        "CAD (*.dwg;*.dxf;*.dgn)|*.dwg;*.dxf;*.dgn")
        paths = forms.pick_file(files_filter=files_filter, multi_file=True,
                                title="Chọn các file cần link")
        if not paths:
            return
        if isinstance(paths, str):
            paths = [paths]

        if not self._check_document():
            return

        paths = [p for p in paths if classify_file(p)]
        if not paths:
            forms.alert("Chỉ hỗ trợ link file .rvt, .dwg, .dxf, .dgn.")
            return

        options_window = LinkOptionsWindow('link_options.xaml', paths)
        options_window.show_dialog()
        opts = options_window.result
        if not opts:
            return

        def work(executing_uiapp):
            use_document(executing_uiapp)
            cad_view = self._view_for_level(opts["cad_level"])
            ok = 0
            errors = []

            transaction = DB.Transaction(doc, "WeBIM - Link file mới")
            transaction.Start()
            try:
                for path in paths:
                    name = os.path.basename(path)
                    if not os.path.exists(path):
                        errors.append("{}: không tìm thấy file".format(name))
                        continue
                    try:
                        if classify_file(path) == KIND_REVIT:
                            success, error = link_revit_file(path, opts)
                        else:
                            success, error = link_cad_file(path, opts, cad_view)
                    except Exception as e:
                        success, error = False, str(e)
                    if success:
                        ok += 1
                    else:
                        errors.append("{}: {}".format(name, error))
                transaction.Commit()
            except Exception as e:
                transaction.RollBack()
                errors.append("Huỷ toàn bộ do lỗi: {}".format(str(e)))
                ok = 0

            # Nạp lại toàn bộ danh sách để thấy các link vừa thêm
            self.items = collect_items()
            self._refresh()
            self._report("Link file mới", errors, ok)

        run_in_revit(work)

    def _default_scan_root(self):
        """Thư mục gợi ý để bắt đầu quét: thư mục file hiện tại, hoặc ổ chứa link."""
        if doc.PathName:
            folder = os.path.dirname(doc.PathName)
            if os.path.isdir(folder):
                return folder
        for item in self.items:
            folder = os.path.dirname(item.FilePath)
            if os.path.isdir(folder):
                return folder
        return None

    def prompt_broken_links(self):
        """Tự phát hiện link lỗi đường dẫn và hỏi có relink hàng loạt không."""
        broken = [i for i in self.items if i.Status in BROKEN_STATUSES]
        fresh = [i for i in broken
                 if get_id_value(i.LinkType.Id) not in self._asked_broken]
        if not fresh:
            return  # đã hỏi rồi thì không hỏi lại nữa
        for item in broken:
            self._asked_broken.add(get_id_value(item.LinkType.Id))

        names = format_broken_names(broken)
        if forms.alert(
                "Phát hiện {} link không tìm thấy file:\n{}\n\n"
                "Quét thư mục / ổ đĩa để tìm file trùng tên và relink hàng loạt?"
                .format(len(broken), names), yes=True, no=True):
            self._start_relink(broken)

    def btn_relink_Click(self, sender, args):
        """Reload các link đã chọn -> tự phát hiện link lỗi -> hỏi relink hàng loạt."""
        targets = [i for i in self.items if i.IsChecked]
        if not targets:
            targets = list(self.items)  # không tick gì thì kiểm tra toàn bộ
        if not targets or not self._check_document():
            return

        def work(executing_uiapp):
            ok = 0
            errors = []
            for item in targets:
                try:
                    error = reload_or_load(item)
                    if error:
                        errors.append("{}: {}".format(item.FileName, error))
                    else:
                        ok += 1
                except Exception as e:
                    errors.append("{}: {}".format(item.FileName, str(e)))
            self._refresh()

            # Sau khi nạp lại mới biết chắc link nào hỏng đường dẫn
            broken = [i for i in targets if i.Status in BROKEN_STATUSES]
            if not broken:
                self._report("Kiểm tra & nạp lại link", errors, ok)
                return

            names = format_broken_names(broken)
            if forms.alert(
                    "Đã nạp lại {} link.\n\n"
                    "Phát hiện {} link không tìm thấy file:\n{}\n\n"
                    "Quét thư mục / ổ đĩa để tìm file trùng tên và relink hàng loạt?"
                    .format(ok, len(broken), names), yes=True, no=True):
                self._start_relink(broken)
            elif errors:
                self._report("Kiểm tra & nạp lại link", errors, ok)

        run_in_revit(work)

    def _start_relink(self, targets):
        """Quét 1 thư mục/ổ đĩa, tìm file trùng tên và relink hàng loạt."""
        hint = self._default_scan_root()
        title = "Chọn thư mục / ổ đĩa chứa các file link (quét cả thư mục con)"
        if hint:
            title += " - gợi ý: {}".format(hint)
        root = forms.pick_folder(title=title)
        if not root:
            return

        if len(root.rstrip("\\/")) <= 2:
            if not forms.alert(
                    "Bạn đang chọn quét cả ổ đĩa {}.\n\n"
                    "Việc này có thể mất vài phút. Tiếp tục?".format(root),
                    yes=True, no=True):
                return

        wanted_names = set(i.FileName.lower() for i in targets)
        try:
            found = scan_for_names(root, wanted_names)
        except Exception as e:
            forms.alert("Lỗi khi quét thư mục:\n{}".format(str(e)))
            return

        if not found:
            forms.alert("Không tìm thấy file nào trùng tên với các link đã chọn trong:\n{}"
                        .format(root))
            return

        # Thư mục chứa nhiều file trùng tên nhất -> coi là nơi gốc của cả bộ link
        best_folder = pick_best_folder(found)

        # Dựng danh sách đề xuất
        suggestions = []       # (item, new_path, so_ban_trung_ten)
        duplicate_names = 0
        for item in targets:
            candidates = found.get(item.FileName.lower())
            if not candidates:
                continue
            if len(candidates) > 1:
                duplicate_names += 1
            new_path = choose_candidate(candidates, best_folder)
            if os.path.normcase(new_path) == os.path.normcase(item.FilePath):
                continue  # đã trỏ đúng file này rồi
            suggestions.append((item, new_path, len(candidates)))

        if not suggestions:
            forms.alert("Tất cả link đã chọn đều đang trỏ đúng file trong:\n{}".format(root))
            return

        # Bảng xác nhận: bỏ tick dòng nào thì dòng đó không relink
        options = []
        option_map = {}
        for index, (item, new_path, count) in enumerate(suggestions):
            label = "[{}] {}  ->  {}{}".format(
                item.Kind, item.FileName, new_path,
                "   (có {} file trùng tên)".format(count) if count > 1 else "")
            # thêm số thứ tự để nhãn luôn duy nhất
            label = "{}. {}".format(index + 1, label)
            options.append(label)
            option_map[label] = (item, new_path)

        header = "Tìm thấy {} file thay thế trong: {}".format(len(suggestions), root)
        if best_folder:
            header += "\nThư mục gốc đề xuất: {}".format(best_folder)
        if duplicate_names:
            header += "\nCó {} link bị trùng tên ở nhiều nơi - đã ưu tiên bản nằm cùng thư mục gốc.".format(
                duplicate_names)

        forms.alert(header + "\n\nỞ bước sau, bỏ tick những dòng bạn không muốn relink.")

        try:
            chosen = forms.SelectFromList.show(
                options,
                title="Xác nhận relink hàng loạt",
                multiselect=True,
                button_name="Relink",
                width=1000,
                height=500,
                checked_by_default=True)
        except TypeError:
            # Phòng khi bản pyRevit cũ không có đủ tham số ở trên
            chosen = forms.SelectFromList.show(
                options,
                title="Xác nhận relink hàng loạt",
                multiselect=True,
                button_name="Relink")
        if not chosen:
            return

        def work(executing_uiapp):
            ok = 0
            errors = []
            for label in chosen:
                item, new_path = option_map[label]
                success, error = relink_item(item, new_path)
                if success:
                    ok += 1
                    item.FilePath = get_link_path(item.LinkType) or new_path
                    item.FileName = os.path.basename(item.FilePath)
                else:
                    errors.append("{}: {}".format(item.FileName, error))
            self._refresh()
            self._report("Relink hàng loạt", errors, ok)

        run_in_revit(work)

    def btn_open_Click(self, sender, args):
        """Mở file gốc: CAD bằng app mặc định, Revit mở ngay trong phiên Revit."""
        selected = self._require_selection()
        if not selected:
            return

        revit_items = [i for i in selected if i.is_revit]
        cad_items = [i for i in selected if not i.is_revit]

        if len(revit_items) > 1:
            if not forms.alert(
                    "Bạn đang chọn {} file link Revit. Các link này sẽ được unload khỏi "
                    "model hiện tại rồi mở lần lượt trong cùng phiên Revit.\n\nTiếp tục?"
                    .format(len(revit_items)),
                    yes=True, no=True):
                return

        messages = []

        # 1. Mở các file CAD bằng phần mềm mặc định (AutoCAD...) - không cần API Revit
        for item in cad_items:
            try:
                if os.path.exists(item.FilePath):
                    os.startfile(item.FilePath)
                    messages.append("[CAD] Đã mở: {}".format(item.FileName))
                else:
                    messages.append("[CAD] Không tìm thấy file: {}".format(item.FilePath))
            except Exception as e:
                messages.append("[CAD] Lỗi khi mở {}: {}".format(item.FileName, str(e)))

        if not revit_items:
            if messages:
                forms.alert("Kết quả mở file gốc:\n\n" + "\n".join(messages))
            return

        if not self._check_document():
            return

        # 2. Mở các file Revit link trong cùng phiên Revit (cần valid API context)
        def work(executing_uiapp):
            for item in revit_items:
                path = item.FilePath
                if not os.path.exists(path):
                    messages.append("[Revit] Không tìm thấy file: {}".format(path))
                    continue

                # Revit giữ link đã load như một document nội bộ, phải unload trước
                # thì mới mở được file đó ra cửa sổ trong cùng phiên làm việc.
                try:
                    item.LinkType.Unload(None)
                except Exception as e:
                    messages.append("[Revit] Không unload được {}: {}"
                                    .format(item.FileName, str(e)))
                    continue

                try:
                    new_uidoc = executing_uiapp.OpenAndActivateDocument(path)
                    opened_uidoc = new_uidoc or executing_uiapp.ActiveUIDocument
                    title = opened_uidoc.Document.Title if opened_uidoc else item.FileName
                    messages.append("[Revit] Đã unload khỏi model hiện tại và mở: {}"
                                    .format(title))
                except Exception as e:
                    messages.append("[Revit] Đã unload nhưng không mở được {}: {}"
                                    .format(item.FileName, str(e)))

            # Đã nhảy sang document khác -> danh sách hiện tại không còn dùng được
            self._show_warning("Đã chuyển sang file link. Bấm 'Làm mới' để quản lý "
                               "link của file đang mở.")
            forms.alert("Kết quả mở file gốc:\n\n" + "\n".join(messages))

        run_in_revit(work)


# Giữ tham chiếu ở cấp module để cửa sổ modeless không bị thu hồi
MANAGER_WINDOW = None


def main():
    global MANAGER_WINDOW
    items = collect_items()
    if not items:
        forms.alert("Không tìm thấy file link (Revit hoặc CAD) nào trong dự án.\n\n"
                    "Vẫn có thể dùng nút 'Link file mới' sau khi đóng thông báo này.")
    MANAGER_WINDOW = ManageLinksWindow('ui.xaml', items)
    # show() = modeless: vẫn thao tác được với Revit khi cửa sổ đang mở
    MANAGER_WINDOW.show()
    # Mở lên là báo ngay nếu có link hỏng đường dẫn
    MANAGER_WINDOW.prompt_broken_links()


if __name__ == '__main__':
    main()
