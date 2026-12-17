# -*- coding: utf-8 -*-
"""Two-way converter between Model Group / In-Place Component and Loadable Family."""

__title__ = "Group / Family"
__doc__ = u"""Chuyển đổi giữa Model Group / In-Place Component và Loadable Family.

Tool tự động nhận diện đối tượng đang chọn:
- Chọn In-Place Component -> chuyển thành Loadable Family (.rfa) với tùy chọn loại Family (Un-hosted, Face-based, Ceiling-based, Wall-based, Floor-based, Roof-based...), giữ nguyên Category & Material và thay thế trực tiếp tại vị trí cũ.
- Chọn Model Group        -> chuyển thành Loadable Family (.rfa) với tùy chọn loại Family và thay thế trực tiếp trong dự án.
- Chọn Family Instance    -> chuyển thành Model Group (có tùy chọn áp dụng cho tất cả instance cùng Type)."""

import os
import re
import clr
import sys
import math
import tempfile
import uuid

try:
    unicode
except NameError:
    unicode = str

# Try loading Revit API references and .NET UI libraries
try:
    clr.AddReference('RevitAPI')
    clr.AddReference('RevitAPIUI')
    clr.AddReference('System.Windows.Forms')
    clr.AddReference('System.Drawing')

    from Autodesk.Revit.DB import *
    from Autodesk.Revit.DB.Structure import StructuralType
    from Autodesk.Revit.UI import *
    from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
    from Autodesk.Revit.Exceptions import OperationCanceledException

    import System.Windows.Forms as WinForms
    import System.Drawing as Drawing
    from System.Collections.Generic import List

    from pyrevit import forms
    from pyrevit import script
except Exception as e:
    import traceback
    sys.stdout.write("Error importing libraries:\n" + str(e) + "\n")
    sys.stdout.flush()
    raise

# Get current Revit document safely
try:
    uidoc = __revit__.ActiveUIDocument
    doc = uidoc.Document
except Exception as e:
    import traceback
    TaskDialog.Show("Error", u"Không thể lấy document hiện tại của Revit:\n" + unicode(traceback.format_exc()))
    raise


# ---------------------------------------------------------------------------
# HELPER CLASSES & BASIC UI
# ---------------------------------------------------------------------------

def elem_id_int(eid):
    if eid is None:
        return -1
    try:
        return int(eid.Value)
    except AttributeError:
        return int(eid.IntegerValue)


class FamilyOption(IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        return True, True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        return True, source, True


def alert(message, title=u"Thông báo"):
    TaskDialog.Show(title, message)


def confirm(message, title=u"Xác nhận"):
    dialog = TaskDialog(title)
    dialog.MainInstruction = message
    dialog.CommonButtons = TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No
    dialog.DefaultButton = TaskDialogResult.Yes
    result = dialog.Show()
    return result == TaskDialogResult.Yes


def is_inplace_instance(elem):
    """Kiểm tra xem một FamilyInstance có phải là In-Place Component không."""
    if not isinstance(elem, FamilyInstance):
        return False
    try:
        symbol = elem.Symbol
        if symbol and symbol.Family and symbol.Family.IsInPlace:
            return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# SELECTION FILTERS FOR PICKING HOST ELEMENT / FACE
# ---------------------------------------------------------------------------

class NonSelfFaceSelectionFilter(ISelectionFilter):
    """Cho phép chọn mọi mặt phẳng (Face) ngoại trừ chính đối tượng đang được chuyển đổi."""
    def __init__(self, excluded_ids):
        self.excluded_ints = set(elem_id_int(eid) for eid in excluded_ids)

    def AllowElement(self, elem):
        if elem is None:
            return False
        return elem_id_int(elem.Id) not in self.excluded_ints

    def AllowReference(self, reference, point):
        if reference is None:
            return False
        return elem_id_int(reference.ElementId) not in self.excluded_ints


class HostCategorySelectionFilter(ISelectionFilter):
    """Cho phép chọn đối tượng thuộc đúng Category làm Host (Ceiling, Wall, Floor, Roof)."""
    def __init__(self, target_bic_int, excluded_ids):
        self.target_bic_int = target_bic_int
        self.excluded_ints = set(elem_id_int(eid) for eid in excluded_ids)

    def AllowElement(self, elem):
        if elem is None or elem.Category is None:
            return False
        if elem_id_int(elem.Id) in self.excluded_ints:
            return False
        return elem_id_int(elem.Category.Id) == self.target_bic_int

    def AllowReference(self, reference, point):
        return True


# ---------------------------------------------------------------------------
# OPTIONS DIALOG (WINFORMS - COMPATIBLE WITH IRONPYTHON & CPYTHON)
# ---------------------------------------------------------------------------

HOST_TYPE_OPTIONS = [
    ("unhosted", u"Un-hosted / Level-based (Mặc định - Đặt tự do theo Level)"),
    ("face",     u"Face-based (Gắn theo Mặt phẳng bất kỳ: Trần, Tường, Sàn, Dầm...)"),
    ("ceiling",  u"Ceiling-based (Gắn vào Trần - Ceiling)"),
    ("wall",     u"Wall-based (Gắn vào Tường - Wall)"),
    ("floor",    u"Floor-based (Gắn vào Sàn - Floor)"),
    ("roof",     u"Roof-based (Gắn vào Mái - Roof)"),
    ("custom",   u"Chọn file Family Template (.rft) thủ công..."),
]


class ConvertToFamilyDialog(WinForms.Form):
    def __init__(self, default_name, source_label, orig_category_name=None, default_host_mode="unhosted"):
        WinForms.Form.__init__(self)
        self.Text = u"Chuyển đổi {} thành Family".format(source_label)
        self.Size = Drawing.Size(540, 490)
        self.FormBorderStyle = WinForms.FormBorderStyle.FixedDialog
        self.StartPosition = WinForms.FormStartPosition.CenterScreen
        self.MaximizeBox = False
        self.MinimizeBox = False
        self.Font = Drawing.Font("Segoe UI", 9.5)

        self.result_data = None
        self.radio_buttons = []

        y = 16

        # 1. Family Name
        lbl_name = WinForms.Label()
        lbl_name.Text = u"Tên Family mới:"
        lbl_name.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        lbl_name.Location = Drawing.Point(16, y)
        lbl_name.Size = Drawing.Size(200, 22)
        self.Controls.Add(lbl_name)
        y += 24

        self.txt_name = WinForms.TextBox()
        self.txt_name.Text = default_name
        self.txt_name.Location = Drawing.Point(16, y)
        self.txt_name.Size = Drawing.Size(490, 26)
        self.Controls.Add(self.txt_name)
        y += 36

        # 2. Hosting Type GroupBox
        grp_host = WinForms.GroupBox()
        grp_host.Text = u"Chọn loại Family (Family Hosting Type)"
        grp_host.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        grp_host.Location = Drawing.Point(16, y)
        grp_host.Size = Drawing.Size(490, 220)
        self.Controls.Add(grp_host)

        ry = 24
        for mode_key, mode_label in HOST_TYPE_OPTIONS:
            rb = WinForms.RadioButton()
            rb.Text = mode_label
            rb.Tag = mode_key
            rb.Font = Drawing.Font("Segoe UI", 9.25, Drawing.FontStyle.Regular)
            rb.Location = Drawing.Point(14, ry)
            rb.Size = Drawing.Size(465, 24)
            if mode_key == default_host_mode:
                rb.Checked = True
            grp_host.Controls.Add(rb)
            self.radio_buttons.append(rb)
            ry += 26

        y += 230

        # 3. Category & Placement Options GroupBox
        grp_opts = WinForms.GroupBox()
        grp_opts.Text = u"Tùy chọn Category & Đặt đối tượng"
        grp_opts.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        grp_opts.Location = Drawing.Point(16, y)
        grp_opts.Size = Drawing.Size(490, 95)
        self.Controls.Add(grp_opts)

        self.chk_sync_category = WinForms.CheckBox()
        if orig_category_name:
            self.chk_sync_category.Text = u"Đồng bộ theo Category gốc ({}) và giữ nguyên Material".format(orig_category_name)
            self.chk_sync_category.Checked = True
        else:
            self.chk_sync_category.Text = u"Giữ nguyên Category mặc định của Template (Generic Models)"
            self.chk_sync_category.Checked = False
            self.chk_sync_category.Enabled = False
        self.chk_sync_category.Font = Drawing.Font("Segoe UI", 9.25, Drawing.FontStyle.Regular)
        self.chk_sync_category.Location = Drawing.Point(14, 26)
        self.chk_sync_category.Size = Drawing.Size(465, 24)
        grp_opts.Controls.Add(self.chk_sync_category)

        self.chk_replace = WinForms.CheckBox()
        self.chk_replace.Text = u"Đặt Family mới vào đúng vị trí cũ và xóa đối tượng gốc ({})".format(source_label)
        self.chk_replace.Font = Drawing.Font("Segoe UI", 9.25, Drawing.FontStyle.Regular)
        self.chk_replace.Checked = True
        self.chk_replace.Location = Drawing.Point(14, 56)
        self.chk_replace.Size = Drawing.Size(465, 24)
        grp_opts.Controls.Add(self.chk_replace)

        y += 108

        # 4. Action Buttons
        btn_ok = WinForms.Button()
        btn_ok.Text = u"Tạo Family"
        btn_ok.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        btn_ok.Size = Drawing.Size(130, 34)
        btn_ok.Location = Drawing.Point(235, y)
        btn_ok.Click += self.on_ok_click
        self.Controls.Add(btn_ok)

        btn_cancel = WinForms.Button()
        btn_cancel.Text = u"Hủy"
        btn_cancel.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Regular)
        btn_cancel.Size = Drawing.Size(120, 34)
        btn_cancel.Location = Drawing.Point(385, y)
        btn_cancel.Click += self.on_cancel_click
        self.Controls.Add(btn_cancel)

        self.AcceptButton = btn_ok
        self.CancelButton = btn_cancel

    def on_ok_click(self, sender, args):
        fam_name = self.txt_name.Text.strip()
        fam_name = re.sub(r'[\\/*?:"<>|]', u"", fam_name).strip()
        if not fam_name:
            WinForms.MessageBox.Show(u"Vui lòng nhập tên Family hợp lệ.", u"Thiếu tên Family")
            return

        selected_mode = "unhosted"
        for rb in self.radio_buttons:
            if rb.Checked:
                selected_mode = str(rb.Tag)
                break

        self.result_data = {
            "family_name": fam_name,
            "host_mode": selected_mode,
            "sync_category": bool(self.chk_sync_category.Checked),
            "replace_original": bool(self.chk_replace.Checked),
        }
        self.DialogResult = WinForms.DialogResult.OK
        self.Close()

    def on_cancel_click(self, sender, args):
        self.DialogResult = WinForms.DialogResult.Cancel
        self.Close()


def show_convert_dialog(default_name, source_label, orig_category_name=None, default_host_mode="unhosted"):
    dlg = ConvertToFamilyDialog(default_name, source_label, orig_category_name, default_host_mode)
    res = dlg.ShowDialog()
    if res == WinForms.DialogResult.OK and dlg.result_data:
        return dlg.result_data
    return None


# ---------------------------------------------------------------------------
# TEMPLATE DISCOVERY
# ---------------------------------------------------------------------------

def find_family_template(doc, host_mode="unhosted"):
    """Tìm file .rft tương ứng với loại Family (unhosted, face, ceiling, wall, floor, roof)."""
    if host_mode == "custom":
        return pick_rft_file()

    program_data = os.environ.get("ProgramData", "C:\\ProgramData")
    try:
        program_data = unicode(program_data)
    except Exception:
        pass

    version = str(doc.Application.VersionNumber)
    search_dirs = []

    # 1. Đường dẫn FamilyTemplatePath cấu hình trong Revit
    try:
        app_tpl_path = doc.Application.FamilyTemplatePath
        if app_tpl_path and os.path.exists(app_tpl_path):
            search_dirs.append(app_tpl_path)
    except Exception:
        pass

    # 2. Thư mục RVT của phiên bản hiện tại, sau đó đến các phiên bản cũ hơn (để tránh lỗi mở file version cao hơn)
    all_years = [u"2027", u"2026", u"2025", u"2024", u"2023", u"2022", u"2021", u"2020"]
    try:
        ver_int = int(version)
        older_or_equal = [y for y in all_years if int(y) <= ver_int]
        newer = [y for y in all_years if int(y) > ver_int]
        ordered_years = [unicode(version)] + [y for y in older_or_equal if y != unicode(version)] + newer
    except Exception:
        ordered_years = [unicode(version)] + [y for y in all_years if y != unicode(version)]

    for yr in ordered_years:
        rvt_dir = os.path.join(program_data, u"Autodesk", u"RVT " + yr, u"Family Templates")
        if rvt_dir not in search_dirs:
            search_dirs.append(rvt_dir)
        interop_dir = os.path.join(program_data, u"Autodesk", u"Revit Interoperability " + yr, u"Family Templates")
        if interop_dir not in search_dirs:
            search_dirs.append(interop_dir)

    def matches_mode(fname_lower):
        if not fname_lower.endswith(".rft"):
            return False
        if "generic model" not in fname_lower and "generic_model" not in fname_lower:
            return False
        if host_mode == "unhosted":
            exclude = ["adaptive", "pattern", "based", "mass", "ceiling", "wall", "floor", "roof", "face", "line", "level"]
            return not any(kw in fname_lower for kw in exclude)
        elif host_mode == "face":
            return "face" in fname_lower and "based" in fname_lower
        elif host_mode == "ceiling":
            return "ceiling" in fname_lower and "based" in fname_lower
        elif host_mode == "wall":
            return "wall" in fname_lower and "based" in fname_lower
        elif host_mode == "floor":
            return "floor" in fname_lower and "based" in fname_lower
        elif host_mode == "roof":
            return "roof" in fname_lower and "based" in fname_lower
        return False

    def score_template_path(full_path):
        p_lower = full_path.lower()
        fname = os.path.basename(p_lower)
        score = 0
        if "english" in p_lower and "imperial" not in p_lower:
            score += 100
        if "metric" in fname or "metric" in p_lower:
            score += 50
        if "-enu" in fname:
            score += 30
        return score

    for sdir in search_dirs:
        if not os.path.exists(sdir):
            continue
        candidates = []
        for root, dirs, files in os.walk(sdir):
            for f in files:
                if matches_mode(f.lower()):
                    candidates.append(os.path.join(root, f))
        if candidates:
            candidates.sort(key=score_template_path, reverse=True)
            return candidates[0]

    return None


def pick_rft_file():
    try:
        path = forms.pick_file(file_ext='rft', files_filter='Revit Family Template (*.rft)|*.rft')
        if path:
            return path
    except Exception:
        pass

    dlg = WinForms.OpenFileDialog()
    dlg.Filter = "Revit Family Template (*.rft)|*.rft|All files (*.*)|*.*"
    dlg.Title = u"Chọn file Family Template (.rft)"
    if dlg.ShowDialog() == WinForms.DialogResult.OK:
        return dlg.FileName
    return None


def get_unique_family_name(doc, base_name, ignore_family_id=None):
    existing_families = FilteredElementCollector(doc).OfClass(Family)
    ignore_int = elem_id_int(ignore_family_id) if ignore_family_id else -1
    existing_names = set()
    for f in existing_families:
        if elem_id_int(f.Id) == ignore_int:
            continue
        existing_names.add(f.Name.lower())

    name = base_name
    counter = 1
    while name.lower() in existing_names:
        name = u"{}_{}".format(base_name, counter)
        counter += 1
    return name


# ---------------------------------------------------------------------------
# GEOMETRY EXTRACTION & BOUNDING BOX HELPERS
# ---------------------------------------------------------------------------

def extract_element_geometry_items(doc, elem):
    """Trích xuất danh sách các khối Solid và Mesh (ở hệ tọa độ Project World) kèm Material từ một đối tượng."""
    items = []
    opts = Options()
    opts.DetailLevel = ViewDetailLevel.Fine
    opts.ComputeReferences = True
    opts.IncludeNonVisibleObjects = False

    geom_elem = elem.get_Geometry(opts)
    if not geom_elem:
        return items

    def process_geom(g_iterable):
        for g_obj in g_iterable:
            if isinstance(g_obj, Solid):
                if g_obj.Faces.Size > 0 and g_obj.Volume > 1e-9:
                    items.append(extract_solid_info(doc, g_obj, elem))
            elif isinstance(g_obj, GeometryInstance):
                inst_geom = g_obj.GetInstanceGeometry()
                if inst_geom:
                    process_geom(inst_geom)
            elif isinstance(g_obj, Mesh):
                if g_obj.NumTriangles > 0:
                    items.append({
                        "type": "mesh",
                        "geom": g_obj,
                        "primary_mat_id": get_fallback_material_id(elem),
                        "face_materials": [],
                        "subcategory_name": None
                    })

    process_geom(geom_elem)
    return items


def get_fallback_material_id(elem):
    try:
        p = elem.get_Parameter(BuiltInParameter.STRUCTURAL_MATERIAL_PARAM)
        if p and p.HasValue and p.AsElementId() != ElementId.InvalidElementId:
            return p.AsElementId()
    except Exception:
        pass
    try:
        p = elem.get_Parameter(BuiltInParameter.MATERIAL_ID_PARAM)
        if p and p.HasValue and p.AsElementId() != ElementId.InvalidElementId:
            return p.AsElementId()
    except Exception:
        pass
    return ElementId.InvalidElementId


def extract_solid_info(doc, solid, source_elem):
    """Lấy thông tin Solid cùng Material chính, Material từng mặt và Subcategory."""
    mat_counts = {}
    face_materials = []

    for face in solid.Faces:
        mid = face.MaterialElementId
        if mid and mid != ElementId.InvalidElementId:
            m_int = elem_id_int(mid)
            area = 1.0
            try:
                area = max(face.Area, 1e-4)
            except Exception:
                pass
            mat_counts[m_int] = (mat_counts.get(m_int, (0.0, mid))[0] + area, mid)
            try:
                uv_box = face.GetBoundingBox()
                uv_mid = (uv_box.Min + uv_box.Max) / 2.0
                pt = face.Evaluate(uv_mid)
                norm = face.ComputeNormal(uv_mid)
                face_materials.append((pt, norm, mid))
            except Exception:
                pass

    primary_mat_id = ElementId.InvalidElementId
    if mat_counts:
        best_area = -1.0
        for m_int, (tot_area, mid_obj) in mat_counts.items():
            if tot_area > best_area:
                best_area = tot_area
                primary_mat_id = mid_obj
    else:
        primary_mat_id = get_fallback_material_id(source_elem)

    subcat_name = None
    try:
        gs_id = solid.GraphicsStyleId
        if gs_id and gs_id != ElementId.InvalidElementId:
            gs = doc.GetElement(gs_id)
            if isinstance(gs, GraphicsStyle) and gs.GraphicsStyleCategory:
                cat = gs.GraphicsStyleCategory
                if cat.Parent is not None:
                    subcat_name = cat.Name
    except Exception:
        pass

    return {
        "type": "solid",
        "geom": solid,
        "primary_mat_id": primary_mat_id,
        "face_materials": face_materials,
        "subcategory_name": subcat_name
    }


def compute_tight_bbox(elem, geom_items=None):
    """Tính BoundingBox chính xác của đối tượng trong hệ tọa độ Project."""
    min_x = min_y = min_z = float('inf')
    max_x = max_y = max_z = float('-inf')
    found = False

    if geom_items:
        for item in geom_items:
            g = item["geom"]
            if isinstance(g, Solid):
                try:
                    for edge in g.Edges:
                        for pt in edge.Tessellate():
                            if pt.X < min_x: min_x = pt.X
                            if pt.Y < min_y: min_y = pt.Y
                            if pt.Z < min_z: min_z = pt.Z
                            if pt.X > max_x: max_x = pt.X
                            if pt.Y > max_y: max_y = pt.Y
                            if pt.Z > max_z: max_z = pt.Z
                            found = True
                except Exception:
                    pass
            elif isinstance(g, Mesh):
                try:
                    for pt in g.Vertices:
                        if pt.X < min_x: min_x = pt.X
                        if pt.Y < min_y: min_y = pt.Y
                        if pt.Z < min_z: min_z = pt.Z
                        if pt.X > max_x: max_x = pt.X
                        if pt.Y > max_y: max_y = pt.Y
                        if pt.Z > max_z: max_z = pt.Z
                        found = True
                except Exception:
                    pass

    if found:
        bbox = BoundingBoxXYZ()
        bbox.Min = XYZ(min_x, min_y, min_z)
        bbox.Max = XYZ(max_x, max_y, max_z)
        return bbox

    bbox = elem.get_BoundingBox(None)
    if not bbox and uidoc.ActiveView:
        bbox = elem.get_BoundingBox(uidoc.ActiveView)
    return bbox


# ---------------------------------------------------------------------------
# HOST AUTO-DETECTION & PICKING + COORDINATE TRANSFORMS
# ---------------------------------------------------------------------------

def get_element_planar_faces(elem):
    """Lấy danh sách các PlanarFace của một đối tượng Host kèm Reference."""
    faces = []
    opts = Options()
    opts.ComputeReferences = True
    opts.DetailLevel = ViewDetailLevel.Fine
    opts.IncludeNonVisibleObjects = False
    geom = elem.get_Geometry(opts)
    if not geom:
        return faces

    for g_obj in geom:
        if isinstance(g_obj, Solid) and g_obj.Faces.Size > 0:
            for f in g_obj.Faces:
                if isinstance(f, PlanarFace) and f.Reference is not None:
                    faces.append(f)
    return faces


def auto_detect_host_face(doc, bbox, excluded_ids):
    """Tự động tìm mặt phẳng (PlanarFace) tiếp xúc hoặc gần nhất với BoundingBox của đối tượng."""
    excluded_ints = set(elem_id_int(eid) for eid in excluded_ids)
    center = (bbox.Min + bbox.Max) / 2.0
    tol = 1.0  # ~300mm search expansion around bbox

    outline = Outline(
        XYZ(bbox.Min.X - tol, bbox.Min.Y - tol, bbox.Min.Z - tol),
        XYZ(bbox.Max.X + tol, bbox.Max.Y + tol, bbox.Max.Z + tol)
    )
    bb_filter = BoundingBoxIntersectsFilter(outline)

    host_cats = List[BuiltInCategory]([
        BuiltInCategory.OST_Ceilings,
        BuiltInCategory.OST_Walls,
        BuiltInCategory.OST_Floors,
        BuiltInCategory.OST_Roofs,
        BuiltInCategory.OST_StructuralFraming,
        BuiltInCategory.OST_StructuralColumns,
        BuiltInCategory.OST_Columns,
        BuiltInCategory.OST_GenericModel,
    ])
    cat_filter = ElementMulticategoryFilter(host_cats)

    candidates = FilteredElementCollector(doc)\
        .WhereElementIsNotElementType()\
        .WherePasses(cat_filter)\
        .WherePasses(bb_filter)\
        .ToElements()

    best_face = None
    best_elem = None
    best_score = float('inf')

    # 6 điểm đặc trưng trên các mặt của BoundingBox
    sample_points = [
        XYZ(center.X, center.Y, bbox.Max.Z),  # Top (Ceiling/Beam bottom)
        XYZ(center.X, center.Y, bbox.Min.Z),  # Bottom (Floor/Slab top)
        XYZ(bbox.Min.X, center.Y, center.Z),  # West
        XYZ(bbox.Max.X, center.Y, center.Z),  # East
        XYZ(center.X, bbox.Min.Y, center.Z),  # South
        XYZ(center.X, bbox.Max.Y, center.Z),  # North
        center
    ]

    for cand in candidates:
        if elem_id_int(cand.Id) in excluded_ints:
            continue
        for pface in get_element_planar_faces(cand):
            try:
                proj = pface.Project(center)
                if proj is not None:
                    # Khoảng cách từ các mặt của bbox tới mặt phẳng này
                    min_dist = proj.Distance
                    for sp in sample_points:
                        plane_dist = abs((sp - pface.Origin).DotProduct(pface.FaceNormal))
                        if plane_dist < min_dist:
                            min_dist = plane_dist
                    if min_dist < best_score:
                        best_score = min_dist
                        best_face = pface
                        best_elem = cand
            except Exception:
                pass

    if best_face is not None and best_score <= 1.5:
        return best_elem, best_face, best_face.Reference
    return None, None, None


def auto_detect_host_element(doc, bbox, target_bic, excluded_ids):
    """Tự động tìm đối tượng Host (Ceiling, Wall, Floor, Roof) tiếp xúc với BoundingBox."""
    excluded_ints = set(elem_id_int(eid) for eid in excluded_ids)
    center = (bbox.Min + bbox.Max) / 2.0
    tol = 1.0  # ~300mm

    outline = Outline(
        XYZ(bbox.Min.X - tol, bbox.Min.Y - tol, bbox.Min.Z - tol),
        XYZ(bbox.Max.X + tol, bbox.Max.Y + tol, bbox.Max.Z + tol)
    )
    bb_filter = BoundingBoxIntersectsFilter(outline)

    candidates = FilteredElementCollector(doc)\
        .OfCategory(target_bic)\
        .WhereElementIsNotElementType()\
        .WherePasses(bb_filter)\
        .ToElements()

    valid_cands = [c for c in candidates if elem_id_int(c.Id) not in excluded_ints]
    if len(valid_cands) == 1:
        return valid_cands[0]

    # Nếu có nhiều ứng viên, chọn ứng viên có mặt phẳng gần nhất với bbox
    best_cand = None
    best_dist = float('inf')
    for cand in valid_cands:
        for pface in get_element_planar_faces(cand):
            try:
                if target_bic == BuiltInCategory.OST_Ceilings:
                    ref_pt = XYZ(center.X, center.Y, bbox.Max.Z)
                elif target_bic in (BuiltInCategory.OST_Floors, BuiltInCategory.OST_Roofs):
                    ref_pt = XYZ(center.X, center.Y, bbox.Min.Z)
                else:
                    ref_pt = center
                d = abs((ref_pt - pface.Origin).DotProduct(pface.FaceNormal))
                if d < best_dist:
                    best_dist = d
                    best_cand = cand
            except Exception:
                pass

    if best_cand is not None and best_dist <= 0.5:
        return best_cand
    return None


def compute_face_basis_and_origin(face, bbox):
    """Tính tọa độ gốc trên mặt phẳng (origin) và hệ trục (x_axis, y_axis, z_axis) cho Face-based Family."""
    center = (bbox.Min + bbox.Max) / 2.0
    proj = face.Project(center)

    if isinstance(face, PlanarFace):
        normal = face.FaceNormal.Normalize()
        if proj is not None:
            origin = proj.XYZPoint
        else:
            dist = (center - face.Origin).DotProduct(normal)
            origin = center - dist * normal
    else:
        if proj is not None:
            origin = proj.XYZPoint
            normal = face.ComputeNormal(proj.UVPoint).Normalize()
        else:
            origin = center
            normal = XYZ.BasisZ

    # Chọn trục X (referenceDirection) nằm trên mặt phẳng
    if abs(normal.Z) > 0.9:
        # Mặt nằm ngang (Sàn, Trần): ưu tiên trục X dọc theo BasisX của dự án
        raw_x = XYZ.BasisX - (XYZ.BasisX.DotProduct(normal)) * normal
        if raw_x.GetLength() < 1e-5:
            raw_x = XYZ.BasisY - (XYZ.BasisY.DotProduct(normal)) * normal
        x_axis = raw_x.Normalize()
    else:
        # Mặt đứng hoặc nghiêng (Tường, Mái dốc): chọn trục X nằm ngang trên mặt phẳng
        horiz = XYZ.BasisZ.CrossProduct(normal)
        if horiz.GetLength() < 1e-5:
            horiz = XYZ.BasisX
        x_axis = horiz.Normalize()

    z_axis = normal
    y_axis = z_axis.CrossProduct(x_axis).Normalize()
    # Đảm bảo trực chuẩn tuyệt đối
    x_axis = y_axis.CrossProduct(z_axis).Normalize()

    t_fam_to_world = Transform.Identity
    t_fam_to_world.Origin = origin
    t_fam_to_world.BasisX = x_axis
    t_fam_to_world.BasisY = y_axis
    t_fam_to_world.BasisZ = z_axis

    t_world_to_fam = t_fam_to_world.Inverse
    return origin, x_axis, y_axis, z_axis, t_world_to_fam


def resolve_host_and_transform(doc, source_elem, bbox, host_mode, replace_original, excluded_ids, default_origin=None, default_rotation=0.0):
    """Xác định Host, điểm đặt (origin), góc xoay và Transform từ Project vào Family Editor."""
    center = (bbox.Min + bbox.Max) / 2.0

    # 1. UNHOSTED / CUSTOM
    if host_mode in ("unhosted", "custom"):
        if default_origin is not None:
            origin = default_origin
            rot = default_rotation
        else:
            origin = XYZ(center.X, center.Y, bbox.Min.Z)
            rot = 0.0

        t_trans = Transform.CreateTranslation(-origin)
        t_rot = Transform.CreateRotation(XYZ.BasisZ, -rot)
        t_world_to_fam = t_rot.Multiply(t_trans)
        return {
            "host_mode": host_mode,
            "origin": origin,
            "rotation": rot,
            "ref_dir": XYZ.BasisX,
            "host_elem": None,
            "face_ref": None,
            "t_world_to_fam": t_world_to_fam,
            "is_3d_rotated": False
        }

    # 2. FACE-BASED
    if host_mode == "face":
        face_ref = None
        face_obj = None
        host_elem = None

        if replace_original:
            try:
                face_ref = uidoc.Selection.PickObject(
                    ObjectType.Face,
                    NonSelfFaceSelectionFilter(excluded_ids),
                    u"Click chọn Mặt phẳng (Face) làm Host cho Family (Nhấn ESC để tự động nhận diện mặt tiếp xúc)"
                )
                if face_ref:
                    host_elem = doc.GetElement(face_ref.ElementId)
                    if host_elem:
                        face_obj = host_elem.GetGeometryObjectFromReference(face_ref)
            except OperationCanceledException:
                host_elem, face_obj, face_ref = auto_detect_host_face(doc, bbox, excluded_ids)
            except Exception:
                host_elem, face_obj, face_ref = auto_detect_host_face(doc, bbox, excluded_ids)

        if face_obj is not None and face_ref is not None:
            origin, x_axis, y_axis, z_axis, t_world_to_fam = compute_face_basis_and_origin(face_obj, bbox)
            is_3d_rotated = abs(z_axis.Z - 1.0) > 1e-4
            return {
                "host_mode": "face",
                "origin": origin,
                "rotation": 0.0,
                "ref_dir": x_axis,
                "host_elem": host_elem,
                "face_ref": face_ref,
                "t_world_to_fam": t_world_to_fam,
                "is_3d_rotated": is_3d_rotated
            }
        else:
            # Không chọn/tìm thấy Face -> vẫn tạo Family Face-based với gốc tại đáy/tâm bbox
            origin = XYZ(center.X, center.Y, bbox.Min.Z)
            t_world_to_fam = Transform.CreateTranslation(-origin)
            return {
                "host_mode": "face",
                "origin": origin,
                "rotation": 0.0,
                "ref_dir": XYZ.BasisX,
                "host_elem": None,
                "face_ref": None,
                "t_world_to_fam": t_world_to_fam,
                "is_3d_rotated": False
            }

    # 3. CEILING / FLOOR / ROOF / WALL BASED
    bic_map = {
        "ceiling": (BuiltInCategory.OST_Ceilings, u"Trần (Ceiling)"),
        "wall":    (BuiltInCategory.OST_Walls,    u"Tường (Wall)"),
        "floor":   (BuiltInCategory.OST_Floors,   u"Sàn (Floor)"),
        "roof":    (BuiltInCategory.OST_Roofs,    u"Mái (Roof)"),
    }
    target_bic, label_vn = bic_map[host_mode]
    host_elem = None

    if replace_original:
        host_elem = auto_detect_host_element(doc, bbox, target_bic, excluded_ids)
        if host_elem is None:
            try:
                picked_ref = uidoc.Selection.PickObject(
                    ObjectType.Element,
                    HostCategorySelectionFilter(elem_id_int(ElementId(target_bic)), excluded_ids),
                    u"Click chọn đối tượng {} làm Host cho Family (Nhấn ESC để bỏ qua đặt tự động)".format(label_vn)
                )
                if picked_ref:
                    host_elem = doc.GetElement(picked_ref.ElementId)
            except OperationCanceledException:
                host_elem = None
            except Exception:
                host_elem = None

    # Tính origin phù hợp với từng loại Host
    if host_mode == "ceiling":
        # Trong Ceiling-based template, Z = 0 là mặt đáy của Trần; phần nhô xuống phòng có Z <= 0
        host_z = bbox.Max.Z
        face_ref = None
        if host_elem:
            best_d = float('inf')
            for pf in get_element_planar_faces(host_elem):
                if pf.FaceNormal.Z < -0.5:
                    d = abs(pf.Origin.Z - bbox.Max.Z)
                    if d < best_d:
                        best_d = d
                        host_z = pf.Origin.Z
                        face_ref = pf.Reference
        origin = XYZ(center.X, center.Y, host_z)
        t_world_to_fam = Transform.CreateTranslation(-origin)
        return {
            "host_mode": host_mode,
            "origin": origin,
            "rotation": 0.0,
            "ref_dir": XYZ.BasisX,
            "host_elem": host_elem,
            "face_ref": face_ref,
            "t_world_to_fam": t_world_to_fam,
            "is_3d_rotated": False
        }

    elif host_mode in ("floor", "roof"):
        host_z = bbox.Min.Z
        face_ref = None
        if host_elem:
            best_d = float('inf')
            for pf in get_element_planar_faces(host_elem):
                if pf.FaceNormal.Z > 0.5:
                    d = abs(pf.Origin.Z - bbox.Min.Z)
                    if d < best_d:
                        best_d = d
                        host_z = pf.Origin.Z
                        face_ref = pf.Reference
        origin = XYZ(center.X, center.Y, host_z)
        t_world_to_fam = Transform.CreateTranslation(-origin)
        return {
            "host_mode": host_mode,
            "origin": origin,
            "rotation": 0.0,
            "ref_dir": XYZ.BasisX,
            "host_elem": host_elem,
            "face_ref": face_ref,
            "t_world_to_fam": t_world_to_fam,
            "is_3d_rotated": False
        }

    elif host_mode == "wall":
        origin = XYZ(center.X, center.Y, bbox.Min.Z)
        rot = 0.0
        face_ref = None
        if host_elem and isinstance(host_elem, Wall) and isinstance(host_elem.Location, LocationCurve):
            curve = host_elem.Location.Curve
            proj = curve.Project(center)
            if proj:
                c_pt = proj.XYZPoint
                origin = XYZ(c_pt.X, c_pt.Y, bbox.Min.Z)
                # Vector từ tim tường ra phía đối tượng (Placement Side là -Y trong Wall-based template)
                to_obj = XYZ(center.X - c_pt.X, center.Y - c_pt.Y, 0.0)
                if to_obj.GetLength() > 1e-4:
                    # Trong Wall-based template: +Y hướng từ Placement Side vào tường
                    fam_y = (-to_obj).Normalize()
                    fam_x = fam_y.CrossProduct(XYZ.BasisZ).Normalize()
                    rot = math.atan2(fam_x.Y, fam_x.X)
                else:
                    wall_dir = (curve.GetEndPoint(1) - curve.GetEndPoint(0)).Normalize()
                    rot = math.atan2(wall_dir.Y, wall_dir.X)

        t_trans = Transform.CreateTranslation(-origin)
        t_rot = Transform.CreateRotation(XYZ.BasisZ, -rot)
        t_world_to_fam = t_rot.Multiply(t_trans)
        return {
            "host_mode": host_mode,
            "origin": origin,
            "rotation": rot,
            "ref_dir": XYZ.BasisX,
            "host_elem": host_elem,
            "face_ref": face_ref,
            "t_world_to_fam": t_world_to_fam,
            "is_3d_rotated": False
        }


# ---------------------------------------------------------------------------
# FAMILY DOCUMENT POPULATION (MATERIALS, CATEGORY, GEOMETRY)
# ---------------------------------------------------------------------------

def sync_family_category(fam_doc, orig_category):
    """Đồng bộ FamilyCategory của fam_doc theo Category gốc (nếu hợp lệ trong môi trường Family)."""
    if orig_category is None:
        return
    try:
        target_id_int = elem_id_int(orig_category.Id)
        target_cat = None
        for cat in fam_doc.Settings.Categories:
            if elem_id_int(cat.Id) == target_id_int:
                target_cat = cat
                break
        if target_cat is None:
            try:
                target_cat = fam_doc.Settings.Categories.get_Item(orig_category.Name)
            except Exception:
                target_cat = None

        if target_cat is not None and elem_id_int(fam_doc.OwnerFamily.FamilyCategory.Id) != elem_id_int(target_cat.Id):
            fam_doc.OwnerFamily.FamilyCategory = target_cat
    except Exception:
        # Một số Category hệ thống (Walls, Floors, Ceilings, Roofs) không thể gán cho Loadable Family -> giữ Generic Models
        pass


def copy_materials_to_family_doc(doc, fam_doc, mat_ids):
    """Copy các Material từ dự án sang fam_doc và trả về dict {doc_mat_id_int: fam_mat_ElementId}."""
    mapping = {}
    valid_ids = []
    seen = set()

    for mid in mat_ids:
        if mid is None or mid == ElementId.InvalidElementId:
            continue
        m_int = elem_id_int(mid)
        if m_int not in seen:
            seen.add(m_int)
            valid_ids.append(mid)

    if not valid_ids:
        return mapping

    existing_by_name = {}
    for m in FilteredElementCollector(fam_doc).OfClass(Material):
        existing_by_name[m.Name.lower()] = m.Id

    ids_to_copy = List[ElementId]()
    for mid in valid_ids:
        doc_mat = doc.GetElement(mid)
        if not isinstance(doc_mat, Material):
            continue
        m_name_lower = doc_mat.Name.lower()
        if m_name_lower in existing_by_name:
            mapping[elem_id_int(mid)] = existing_by_name[m_name_lower]
        else:
            ids_to_copy.Add(mid)

    if ids_to_copy.Count > 0:
        try:
            ElementTransformUtils.CopyElements(doc, ids_to_copy, fam_doc, Transform.Identity, CopyPasteOptions())
        except Exception:
            # Copy từng material nếu một số material đặc biệt bị lỗi
            for single_id in ids_to_copy:
                try:
                    ElementTransformUtils.CopyElements(
                        doc, List[ElementId]([single_id]), fam_doc, Transform.Identity, CopyPasteOptions()
                    )
                except Exception:
                    pass

        # Cập nhật lại bảng ánh xạ theo tên sau khi copy
        existing_by_name = {}
        for m in FilteredElementCollector(fam_doc).OfClass(Material):
            existing_by_name[m.Name.lower()] = m.Id

        for mid in valid_ids:
            m_int = elem_id_int(mid)
            if m_int not in mapping:
                doc_mat = doc.GetElement(mid)
                if isinstance(doc_mat, Material) and doc_mat.Name.lower() in existing_by_name:
                    mapping[m_int] = existing_by_name[doc_mat.Name.lower()]

    return mapping


def get_or_create_subcategory(fam_doc, subcat_name):
    if not subcat_name:
        return None
    try:
        fam_cat = fam_doc.OwnerFamily.FamilyCategory
        if not fam_cat:
            return None
        subcats = fam_cat.SubCategories
        if subcats.Contains(subcat_name):
            return subcats.get_Item(subcat_name)
        return fam_doc.Settings.Categories.NewSubcategory(fam_cat, subcat_name)
    except Exception:
        return None


def create_geometry_items_in_family_doc(doc, fam_doc, geom_items, t_world_to_fam):
    """Tạo các khối FreeFormElement (hoặc DirectShape dự phòng) trong fam_doc kèm đầy đủ Material."""
    all_mat_ids = []
    for item in geom_items:
        if item["primary_mat_id"] and item["primary_mat_id"] != ElementId.InvalidElementId:
            all_mat_ids.append(item["primary_mat_id"])
        for _, _, f_mid in item.get("face_materials", []):
            if f_mid and f_mid != ElementId.InvalidElementId:
                all_mat_ids.append(f_mid)

    mat_map = copy_materials_to_family_doc(doc, fam_doc, all_mat_ids)
    created_count = 0

    for item in geom_items:
        g_type = item["type"]
        geom_obj = item["geom"]
        primary_mid = item["primary_mat_id"]
        fam_primary_mid = mat_map.get(elem_id_int(primary_mid), ElementId.InvalidElementId)

        if g_type == "solid":
            try:
                trans_solid = SolidUtils.CreateTransformed(geom_obj, t_world_to_fam)
            except Exception:
                continue

            created_ff = None
            try:
                created_ff = FreeFormElement.Create(fam_doc, trans_solid)
            except Exception:
                created_ff = None

            if created_ff is not None:
                created_count += 1
                # Gán Material chính cho FreeFormElement
                if fam_primary_mid != ElementId.InvalidElementId:
                    try:
                        mat_param = created_ff.get_Parameter(BuiltInParameter.MATERIAL_ID_PARAM)
                        if mat_param and not mat_param.IsReadOnly:
                            mat_param.Set(fam_primary_mid)
                    except Exception:
                        pass

                # Gán Subcategory nếu có
                subcat_name = item.get("subcategory_name")
                if subcat_name:
                    subcat = get_or_create_subcategory(fam_doc, subcat_name)
                    if subcat:
                        try:
                            created_ff.Subcategory = subcat
                        except Exception:
                            pass

                # Nếu các mặt trên khối có Material khác nhau (được Paint riêng), Paint lại các mặt đó
                face_mats = item.get("face_materials", [])
                distinct_mats = set(elem_id_int(m) for _, _, m in face_mats if m != ElementId.InvalidElementId)
                if len(distinct_mats) > 1:
                    try:
                        fam_doc.Regenerate()
                        ff_opts = Options()
                        ff_opts.ComputeReferences = True
                        ff_geom = created_ff.get_Geometry(ff_opts)
                        if ff_geom:
                            for fg in ff_geom:
                                if isinstance(fg, Solid):
                                    for ff_face in fg.Faces:
                                        uv_b = ff_face.GetBoundingBox()
                                        uv_c = (uv_b.Min + uv_b.Max) / 2.0
                                        f_pt = ff_face.Evaluate(uv_c)
                                        best_m = None
                                        best_d = 0.05
                                        for orig_pt, _, orig_mid in face_mats:
                                            t_pt = t_world_to_fam.OfPoint(orig_pt)
                                            d = f_pt.DistanceTo(t_pt)
                                            if d < best_d:
                                                best_d = d
                                                best_m = orig_mid
                                        if best_m is not None:
                                            fam_m = mat_map.get(elem_id_int(best_m), ElementId.InvalidElementId)
                                            if fam_m != ElementId.InvalidElementId and fam_m != fam_primary_mid:
                                                try:
                                                    fam_doc.Paint(created_ff.Id, ff_face, fam_m)
                                                except Exception:
                                                    pass
                    except Exception:
                        pass
            else:
                # Fallback sang DirectShape nếu FreeFormElement không nhận khối
                try:
                    cat_id = fam_doc.OwnerFamily.FamilyCategory.Id if fam_doc.OwnerFamily.FamilyCategory else ElementId(BuiltInCategory.OST_GenericModel)
                    ds = DirectShape.CreateElement(fam_doc, cat_id)
                    ds.SetShape(List[GeometryObject]([trans_solid]))
                    created_count += 1
                except Exception:
                    pass

        elif g_type == "mesh":
            try:
                trans_mesh = geom_obj.get_Transformed(t_world_to_fam)
                cat_id = fam_doc.OwnerFamily.FamilyCategory.Id if fam_doc.OwnerFamily.FamilyCategory else ElementId(BuiltInCategory.OST_GenericModel)
                ds = DirectShape.CreateElement(fam_doc, cat_id)
                ds.SetShape(List[GeometryObject]([trans_mesh]))
                created_count += 1
            except Exception:
                pass

    return created_count


# ---------------------------------------------------------------------------
# PLACEMENT & ALIGNMENT IN PROJECT
# ---------------------------------------------------------------------------

def find_best_level(doc, source_elem, target_z):
    """Tìm Level phù hợp nhất cho đối tượng mới."""
    try:
        lvl_id = source_elem.LevelId
        if lvl_id and lvl_id != ElementId.InvalidElementId:
            lvl = doc.GetElement(lvl_id)
            if isinstance(lvl, Level):
                return lvl
    except Exception:
        pass

    for bip in (BuiltInParameter.FAMILY_LEVEL_PARAM, BuiltInParameter.SCHEDULE_LEVEL_PARAM, BuiltInParameter.GROUP_LEVEL):
        try:
            p = source_elem.get_Parameter(bip)
            if p and p.HasValue and p.AsElementId() != ElementId.InvalidElementId:
                lvl = doc.GetElement(p.AsElementId())
                if isinstance(lvl, Level):
                    return lvl
        except Exception:
            pass

    try:
        if uidoc.ActiveView and uidoc.ActiveView.GenLevel:
            return uidoc.ActiveView.GenLevel
    except Exception:
        pass

    levels = list(FilteredElementCollector(doc).OfClass(Level).ToElements())
    if not levels:
        return None
    levels.sort(key=lambda l: abs(l.Elevation - target_z))
    return levels[0]


def place_family_instance_in_project(doc, symbol, host_info, source_elem, orig_bbox):
    """Đặt FamilyInstance mới vào dự án tương ứng với từng loại Host và tự động căn chỉnh vị trí."""
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()

    creation_doc = doc.FamilyCreate if doc.IsFamilyDocument else doc.Create
    host_mode = host_info["host_mode"]
    origin = host_info["origin"]
    rotation = host_info["rotation"]
    ref_dir = host_info["ref_dir"]
    host_elem = host_info["host_elem"]
    face_ref = host_info["face_ref"]
    level = find_best_level(doc, source_elem, origin.Z)

    new_inst = None

    # 1. FACE-BASED PLACEMENT
    if host_mode == "face":
        if face_ref is not None:
            try:
                new_inst = creation_doc.NewFamilyInstance(face_ref, origin, ref_dir, symbol)
            except Exception:
                new_inst = None
        if new_inst is None and host_elem is not None:
            try:
                new_inst = creation_doc.NewFamilyInstance(origin, symbol, host_elem, StructuralType.NonStructural)
            except Exception:
                new_inst = None
        if new_inst is None:
            # Nếu không có Face/Host nào được chọn, đặt tại Level hoặc thông báo đã Load
            try:
                if level and not doc.IsFamilyDocument:
                    new_inst = creation_doc.NewFamilyInstance(origin, symbol, level, StructuralType.NonStructural)
                else:
                    new_inst = creation_doc.NewFamilyInstance(origin, symbol, StructuralType.NonStructural)
            except Exception:
                new_inst = None
        return new_inst

    # 2. CEILING / WALL / FLOOR / ROOF HOSTED PLACEMENT
    if host_mode in ("ceiling", "wall", "floor", "roof"):
        if host_elem is not None:
            overloads = []
            if host_mode == "wall" and level is not None:
                overloads.append(lambda: creation_doc.NewFamilyInstance(origin, symbol, host_elem, level, StructuralType.NonStructural))
            overloads.append(lambda: creation_doc.NewFamilyInstance(origin, symbol, host_elem, StructuralType.NonStructural))
            if level is not None:
                overloads.append(lambda: creation_doc.NewFamilyInstance(origin, symbol, host_elem, level, StructuralType.NonStructural))
            overloads.append(lambda: creation_doc.NewFamilyInstance(origin, symbol, ref_dir, host_elem, StructuralType.NonStructural))
            if face_ref is not None:
                overloads.append(lambda: creation_doc.NewFamilyInstance(face_ref, origin, ref_dir, symbol))

            for fn in overloads:
                try:
                    new_inst = fn()
                    if new_inst is not None:
                        break
                except Exception:
                    continue

        if new_inst is not None:
            align_placed_instance_to_bbox(doc, new_inst, orig_bbox, host_mode)
        return new_inst

    # 3. UNHOSTED / LEVEL-BASED PLACEMENT
    if level is not None and not doc.IsFamilyDocument:
        try:
            new_inst = creation_doc.NewFamilyInstance(origin, symbol, level, StructuralType.NonStructural)
        except Exception:
            new_inst = None
    if new_inst is None:
        try:
            new_inst = creation_doc.NewFamilyInstance(origin, symbol, StructuralType.NonStructural)
        except Exception:
            new_inst = None

    if new_inst is not None:
        if abs(rotation) > 1e-5:
            try:
                axis = Line.CreateBound(origin, XYZ(origin.X, origin.Y, origin.Z + 1.0))
                ElementTransformUtils.RotateElement(doc, new_inst.Id, axis, rotation)
            except Exception:
                pass
        align_placed_instance_to_bbox(doc, new_inst, orig_bbox, host_mode)

    return new_inst


def align_placed_instance_to_bbox(doc, new_inst, orig_bbox, host_mode):
    """Kiểm tra và hiệu chỉnh vị trí/cao độ của FamilyInstance vừa đặt để khớp chính xác với BoundingBox gốc."""
    if orig_bbox is None or new_inst is None:
        return
    try:
        doc.Regenerate()
        new_bbox = new_inst.get_BoundingBox(None)
        if not new_bbox:
            return

        orig_center = (orig_bbox.Min + orig_bbox.Max) / 2.0
        new_center = (new_bbox.Min + new_bbox.Max) / 2.0

        # Nếu là Wall-based và bị ngược phía tường (FacingFlipped), thử lật lại
        if host_mode == "wall":
            dist_xy_before = math.hypot(orig_center.X - new_center.X, orig_center.Y - new_center.Y)
            if dist_xy_before > 0.05 and new_inst.CanFlipFacing:
                new_inst.flipFacing()
                doc.Regenerate()
                flipped_bbox = new_inst.get_BoundingBox(None)
                if flipped_bbox:
                    flipped_center = (flipped_bbox.Min + flipped_bbox.Max) / 2.0
                    dist_xy_after = math.hypot(orig_center.X - flipped_center.X, orig_center.Y - flipped_center.Y)
                    if dist_xy_after <= dist_xy_before:
                        new_bbox = flipped_bbox
                        new_center = flipped_center
                    else:
                        new_inst.flipFacing()
                        doc.Regenerate()

        # Hiệu chỉnh chênh lệch cao độ Z (do Offset from Host / Level)
        dz = orig_center.Z - new_center.Z
        if abs(dz) > 1e-4:
            adjusted_z = False
            for bip in (
                BuiltInParameter.INSTANCE_FREE_HOST_OFFSET_PARAM,
                BuiltInParameter.INSTANCE_ELEVATION_PARAM,
                BuiltInParameter.FAMILY_BASE_LEVEL_OFFSET_PARAM,
            ):
                try:
                    p = new_inst.get_Parameter(bip)
                    if p and not p.IsReadOnly:
                        p.Set(p.AsDouble() + dz)
                        doc.Regenerate()
                        check_bbox = new_inst.get_BoundingBox(None)
                        if check_bbox:
                            check_c = (check_bbox.Min + check_bbox.Max) / 2.0
                            if abs(orig_center.Z - check_c.Z) < abs(dz):
                                adjusted_z = True
                                new_bbox = check_bbox
                                new_center = check_c
                                break
                except Exception:
                    pass

            if not adjusted_z:
                try:
                    ElementTransformUtils.MoveElement(doc, new_inst.Id, XYZ(0.0, 0.0, dz))
                    doc.Regenerate()
                    new_bbox = new_inst.get_BoundingBox(None)
                    if new_bbox:
                        new_center = (new_bbox.Min + new_bbox.Max) / 2.0
                except Exception:
                    pass

        # Hiệu chỉnh chênh lệch ngang XY nếu còn sai số nhỏ
        dx = orig_center.X - new_center.X
        dy = orig_center.Y - new_center.Y
        if math.hypot(dx, dy) > 1e-4:
            try:
                ElementTransformUtils.MoveElement(doc, new_inst.Id, XYZ(dx, dy, 0.0))
            except Exception:
                pass
    except Exception:
        pass


def copy_basic_instance_params(source_elem, target_inst):
    """Sao chép các tham số cơ bản (Comments, Mark, Phase) từ đối tượng gốc sang Family Instance mới."""
    if source_elem is None or target_inst is None:
        return
    for bip in (BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS, BuiltInParameter.ALL_MODEL_MARK):
        try:
            p_src = source_elem.get_Parameter(bip)
            p_dst = target_inst.get_Parameter(bip)
            if p_src and p_dst and not p_dst.IsReadOnly and p_src.HasValue:
                val = p_src.AsString()
                if val:
                    p_dst.Set(val)
        except Exception:
            pass
    try:
        if source_elem.CreatedPhaseId != ElementId.InvalidElementId:
            target_inst.CreatedPhaseId = source_elem.CreatedPhaseId
        if source_elem.DemolishedPhaseId != ElementId.InvalidElementId:
            target_inst.DemolishedPhaseId = source_elem.DemolishedPhaseId
    except Exception:
        pass


# ---------------------------------------------------------------------------
# IN-PLACE COMPONENT  ->  LOADABLE FAMILY
# ---------------------------------------------------------------------------

def inplace_to_family(inplace_inst):
    geom_items = extract_element_geometry_items(doc, inplace_inst)
    if not geom_items:
        alert(
            u"Không tìm thấy khối hình học 3D (Solid/Mesh) hợp lệ trong In-Place Component được chọn.",
            title=u"In-Place rỗng"
        )
        return

    orig_bbox = compute_tight_bbox(inplace_inst, geom_items)
    if not orig_bbox:
        alert(u"Không thể xác định BoundingBox của In-Place Component.", title=u"Lỗi hình học")
        return

    inplace_family = inplace_inst.Symbol.Family
    raw_name = inplace_family.Name if inplace_family else inplace_inst.Name
    raw_name = re.sub(r'[\\/*?:"<>|]', u"", raw_name).strip() or u"InPlace_Family"
    default_name = get_unique_family_name(doc, raw_name, ignore_family_id=inplace_family.Id if inplace_family else None)

    orig_cat = inplace_inst.Category
    orig_cat_name = orig_cat.Name if orig_cat else None

    user_opts = show_convert_dialog(
        default_name=default_name,
        source_label=u"In-Place Component",
        orig_category_name=orig_cat_name,
        default_host_mode="unhosted"
    )
    if not user_opts:
        return

    family_name = user_opts["family_name"]
    host_mode = user_opts["host_mode"]
    sync_category = user_opts["sync_category"]
    replace_original = user_opts["replace_original"]

    # 1. Tìm Family Template (.rft)
    template_path = find_family_template(doc, host_mode)
    if not template_path:
        alert(
            u"Không tìm thấy sẵn file Family Template cho loại '{}' trong thư mục ProgramData.\n"
            u"Vui lòng chọn file template (.rft) thủ công ở bước tiếp theo.".format(host_mode),
            title=u"Chọn Family Template"
        )
        template_path = pick_rft_file()
        if not template_path:
            return

    # 2. Xác định Host (nếu chọn loại có Host) và ma trận chuyển hệ tọa độ
    host_info = resolve_host_and_transform(
        doc=doc,
        source_elem=inplace_inst,
        bbox=orig_bbox,
        host_mode=host_mode,
        replace_original=replace_original,
        excluded_ids=[inplace_inst.Id]
    )

    # 3. Tạo Family Document và chuyển hình học + Material + Category vào Family
    temp_dir = tempfile.gettempdir()
    temp_filepath = os.path.join(temp_dir, u"{}_{}.rfa".format(family_name, uuid.uuid4().hex[:6]))

    app = doc.Application
    try:
        fam_doc = app.NewFamilyDocument(template_path)
    except Exception as e:
        alert(u"Không thể mở Family Template:\n{}".format(unicode(e)), title=u"Lỗi mở Template")
        return

    fam_tx = Transaction(fam_doc, "Build Family from In-Place Component")
    fam_tx.Start()
    try:
        if sync_category and orig_cat is not None:
            sync_family_category(fam_doc, orig_cat)

        created_count = create_geometry_items_in_family_doc(
            doc, fam_doc, geom_items, host_info["t_world_to_fam"]
        )
        if created_count == 0:
            fam_tx.RollBack()
            fam_doc.Close(False)
            alert(u"Không thể chuyển các khối hình học của In-Place Component vào Family.", title=u"Lỗi tạo hình học")
            return

        fam_tx.Commit()
    except Exception as e:
        fam_tx.RollBack()
        fam_doc.Close(False)
        alert(u"Lỗi khi xây dựng Family từ In-Place Component:\n{}".format(unicode(e)), title=u"Lỗi chuyển đổi")
        return

    try:
        save_options = SaveAsOptions()
        save_options.OverwriteExistingFile = True
        fam_doc.SaveAs(temp_filepath, save_options)
        fam_doc.Close(True)
    except Exception as e:
        if fam_doc:
            fam_doc.Close(False)
        alert(u"Không thể lưu file Family tạm thời:\n{}".format(unicode(e)), title=u"Lỗi lưu file")
        return

    # 4. Load Family vào dự án và thay thế In-Place Component
    finish_load_and_replace(
        doc=doc,
        temp_filepath=temp_filepath,
        desired_family_name=family_name,
        host_info=host_info,
        source_elem=inplace_inst,
        orig_bbox=orig_bbox,
        replace_original=replace_original,
        source_is_inplace=True
    )


# ---------------------------------------------------------------------------
# MODEL GROUP  ->  LOADABLE FAMILY
# ---------------------------------------------------------------------------

def group_to_family(group):
    member_ids = list(group.GetMemberIds())
    if not member_ids:
        alert(u"Group được chọn không chứa đối tượng nào.", title=u"Group rỗng")
        return

    group_type = group.GroupType
    if not group_type:
        alert(u"Không tìm thấy GroupType của Group này.", title=u"Lỗi Group Type")
        return

    raw_name = Element.Name.__get__(group_type)
    raw_name = re.sub(r'[\\/*?:"<>|]', u"", raw_name).strip() or u"Group_Family"
    default_name = get_unique_family_name(doc, raw_name)

    categories = set()
    single_cat = None
    valid_members = []
    for eid in member_ids:
        el = doc.GetElement(eid)
        if el is None or el.ViewSpecific or isinstance(el, (Level, Grid, Group)):
            continue
        valid_members.append(el)
        if el.Category:
            categories.add(el.Category.Name)
            single_cat = el.Category

    if not valid_members:
        alert(u"Group không chứa đối tượng model 3D nào hợp lệ để chuyển thành Family.", title=u"Lỗi đối tượng")
        return

    orig_cat_to_sync = single_cat if len(categories) == 1 else None
    orig_cat_name = single_cat.Name if orig_cat_to_sync else None

    user_opts = show_convert_dialog(
        default_name=default_name,
        source_label=u"Model Group",
        orig_category_name=orig_cat_name,
        default_host_mode="unhosted"
    )
    if not user_opts:
        return

    family_name = user_opts["family_name"]
    host_mode = user_opts["host_mode"]
    sync_category = user_opts["sync_category"]
    replace_original = user_opts["replace_original"]

    template_path = find_family_template(doc, host_mode)
    if not template_path:
        alert(
            u"Không tìm thấy sẵn file Family Template cho loại '{}' trong thư mục ProgramData.\n"
            u"Vui lòng chọn file template (.rft) thủ công ở bước tiếp theo.".format(host_mode),
            title=u"Chọn Family Template"
        )
        template_path = pick_rft_file()
        if not template_path:
            return

    orig_bbox = group.get_BoundingBox(None)
    if not orig_bbox and uidoc.ActiveView:
        orig_bbox = group.get_BoundingBox(uidoc.ActiveView)
    if not orig_bbox:
        orig_bbox = BoundingBoxXYZ()
        orig_bbox.Min = XYZ.Zero
        orig_bbox.Max = XYZ(1, 1, 1)

    group_origin = None
    group_rotation = 0.0
    if group.Location and isinstance(group.Location, LocationPoint):
        group_origin = group.Location.Point
        try:
            group_rotation = group.Location.Rotation
        except Exception:
            pass
    if not group_origin:
        group_origin = (orig_bbox.Min + orig_bbox.Max) / 2.0

    excluded_ids = [group.Id] + [el.Id for el in valid_members]
    host_info = resolve_host_and_transform(
        doc=doc,
        source_elem=group,
        bbox=orig_bbox,
        host_mode=host_mode,
        replace_original=replace_original,
        excluded_ids=excluded_ids,
        default_origin=group_origin if host_mode in ("unhosted", "custom") else None,
        default_rotation=group_rotation if host_mode in ("unhosted", "custom") else 0.0
    )

    temp_dir = tempfile.gettempdir()
    temp_filepath = os.path.join(temp_dir, u"{}_{}.rfa".format(family_name, uuid.uuid4().hex[:6]))

    app = doc.Application
    try:
        fam_doc = app.NewFamilyDocument(template_path)
    except Exception as e:
        alert(u"Không thể mở Family Template:\n{}".format(unicode(e)), title=u"Lỗi mở Template")
        return

    t_world_to_fam = host_info["t_world_to_fam"]
    is_3d_rotated = host_info["is_3d_rotated"]

    fam_tx = Transaction(fam_doc, "Copy Group Elements to Family")
    fam_tx.Start()
    try:
        if sync_category and orig_cat_to_sync is not None:
            sync_family_category(fam_doc, orig_cat_to_sync)

        copied_any = False
        fallback_elements = []

        if not is_3d_rotated:
            # Thử copy trực tiếp toàn bộ phần tử hợp lệ trước
            direct_copy_ids = List[ElementId]()
            for el in valid_members:
                if is_inplace_instance(el):
                    fallback_elements.append(el)
                else:
                    direct_copy_ids.Add(el.Id)

            if direct_copy_ids.Count > 0:
                try:
                    ElementTransformUtils.CopyElements(doc, direct_copy_ids, fam_doc, t_world_to_fam, CopyPasteOptions())
                    copied_any = True
                except Exception:
                    # Nếu có phần tử hệ thống trong Group gây lỗi, thử copy từng phần tử và trích xuất Solid cho phần tử không copy được
                    for eid in direct_copy_ids:
                        try:
                            ElementTransformUtils.CopyElements(
                                doc, List[ElementId]([eid]), fam_doc, t_world_to_fam, CopyPasteOptions()
                            )
                            copied_any = True
                        except Exception:
                            el_obj = doc.GetElement(eid)
                            if el_obj:
                                fallback_elements.append(el_obj)
        else:
            # Khi xoay 3D lên mặt đứng/nghiêng (Face-based trên Tường/Trần), trích xuất Solid để xoay 3D chính xác
            fallback_elements = list(valid_members)

        if fallback_elements:
            all_geom_items = []
            for fb_el in fallback_elements:
                all_geom_items.extend(extract_element_geometry_items(doc, fb_el))
            if all_geom_items:
                cnt = create_geometry_items_in_family_doc(doc, fam_doc, all_geom_items, t_world_to_fam)
                if cnt > 0:
                    copied_any = True

        if not copied_any:
            fam_tx.RollBack()
            fam_doc.Close(False)
            cat_str = u", ".join(list(categories))
            alert(
                u"Không thể copy hoặc trích xuất hình học từ các đối tượng trong Group.\n"
                u"Các category trong Group: {}".format(cat_str),
                title=u"Lỗi chuyển đổi"
            )
            return

        fam_tx.Commit()
    except Exception as e:
        fam_tx.RollBack()
        fam_doc.Close(False)
        alert(u"Lỗi khi tạo Family từ Group:\n{}".format(unicode(e)), title=u"Lỗi chuyển đổi")
        return

    try:
        save_options = SaveAsOptions()
        save_options.OverwriteExistingFile = True
        fam_doc.SaveAs(temp_filepath, save_options)
        fam_doc.Close(True)
    except Exception as e:
        if fam_doc:
            fam_doc.Close(False)
        alert(u"Không thể lưu file Family tạm thời:\n{}".format(unicode(e)), title=u"Lỗi lưu file")
        return

    finish_load_and_replace(
        doc=doc,
        temp_filepath=temp_filepath,
        desired_family_name=family_name,
        host_info=host_info,
        source_elem=group,
        orig_bbox=orig_bbox,
        replace_original=replace_original,
        source_is_inplace=False
    )


def finish_load_and_replace(doc, temp_filepath, desired_family_name, host_info, source_elem, orig_bbox, replace_original, source_is_inplace):
    """Load Family mới vào dự án, đặt tại vị trí cũ và xóa đối tượng gốc nếu được yêu cầu."""
    try:
        proj_tx = Transaction(doc, "Load and Place Converted Family")
        proj_tx.Start()
        try:
            old_inplace_family_id = None
            if source_is_inplace and replace_original:
                try:
                    old_fam = source_elem.Symbol.Family
                    if old_fam and old_fam.IsInPlace:
                        old_inplace_family_id = old_fam.Id
                        if old_fam.Name.lower() == desired_family_name.lower():
                            old_fam.Name = u"{}_old_{}".format(old_fam.Name, uuid.uuid4().hex[:4])
                except Exception:
                    pass

            family_ref = clr.Reference[Family]()
            load_success = doc.LoadFamily(temp_filepath, FamilyOption(), family_ref)
            if not load_success or family_ref.Value is None:
                proj_tx.RollBack()
                alert(u"Không thể load Family vào dự án.", title=u"Lỗi Load Family")
                return

            family = family_ref.Value
            final_name = get_unique_family_name(doc, desired_family_name, ignore_family_id=family.Id)
            try:
                family.Name = final_name
            except Exception:
                pass

            symbol_ids = list(family.GetFamilySymbolIds())
            if not symbol_ids:
                proj_tx.RollBack()
                alert(u"Family được load không chứa bất kỳ Type nào.", title=u"Lỗi Family Type")
                return

            symbol = doc.GetElement(symbol_ids[0])
            try:
                symbol.Name = final_name
            except Exception:
                pass
            if not symbol.IsActive:
                symbol.Activate()
                doc.Regenerate()

            new_inst = None
            if replace_original:
                new_inst = place_family_instance_in_project(doc, symbol, host_info, source_elem, orig_bbox)

            if new_inst is not None:
                copy_basic_instance_params(source_elem, new_inst)
                if replace_original:
                    try:
                        doc.Delete(source_elem.Id)
                    except Exception:
                        pass
                    if old_inplace_family_id is not None:
                        try:
                            if doc.GetElement(old_inplace_family_id) is not None:
                                doc.Delete(old_inplace_family_id)
                        except Exception:
                            pass

                proj_tx.Commit()
                try:
                    uidoc.Selection.SetElementIds(List[ElementId]([new_inst.Id]))
                except Exception:
                    pass
                alert(
                    u"Đã chuyển đổi thành Family '{}' và đặt vào dự án thành công!".format(family.Name),
                    title=u"Hoàn tất"
                )
            else:
                # Nếu chỉ Load hoặc chưa có Host để đặt tự động
                proj_tx.Commit()
                if replace_original:
                    alert(
                        u"Đã tạo và Load Family '{}' vào dự án!\n\n"
                        u"Do chưa chọn đối tượng Host phù hợp để đặt tự động nên đối tượng gốc được giữ nguyên.\n"
                        u"Bạn có thể đặt Family '{}' trực tiếp từ mục Component (CM).".format(family.Name, family.Name),
                        title=u"Đã Load Family"
                    )
                else:
                    alert(
                        u"Đã tạo và Load Family '{}' vào dự án thành công!".format(family.Name),
                        title=u"Hoàn tất"
                    )
        except Exception as e:
            proj_tx.RollBack()
            alert(u"Có lỗi xảy ra khi Load và đặt Family vào dự án:\n{}".format(unicode(e)), title=u"Lỗi đặt Family")
    finally:
        if temp_filepath and os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# LOADABLE FAMILY  ->  MODEL GROUP
# ---------------------------------------------------------------------------

def family_to_group(selected_elem):
    if selected_elem.GroupId != ElementId.InvalidElementId:
        alert(u"Family này đã nằm trong một Group (This family is already in a group).", title=u"Lỗi")
        return

    if not isinstance(selected_elem.Location, LocationPoint):
        alert(u"Chỉ hỗ trợ family chèn theo điểm (Only point-based families are supported).", title=u"Lỗi")
        return

    family_symbol = selected_elem.Symbol

    convert_all = confirm(
        u"Bạn có muốn convert TẤT CẢ các family cùng loại (cùng Type) thành Group giống nhau không?\n\n"
        u"(Do you want to convert ALL instances of this type to the identical group?)",
        title=u"Convert Family to Group"
    )

    instances_to_replace = []
    skipped_mirrored = 0
    if convert_all:
        collector = FilteredElementCollector(doc)\
                      .OfClass(FamilyInstance)\
                      .WhereElementIsNotElementType()
        for inst in collector:
            if inst.Symbol.Id == family_symbol.Id and inst.Id != selected_elem.Id:
                if inst.GroupId == ElementId.InvalidElementId:
                    if isinstance(inst.Location, LocationPoint):
                        if inst.FacingFlipped != selected_elem.FacingFlipped or inst.HandFlipped != selected_elem.HandFlipped:
                            skipped_mirrored += 1
                            continue
                        instances_to_replace.append(inst)

    tx = Transaction(doc, "Convert Family to Group")
    tx.Start()
    try:
        p1 = selected_elem.Location.Point
        r1 = selected_elem.Location.Rotation

        ids = List[ElementId]()
        ids.Add(selected_elem.Id)

        first_group = doc.Create.NewGroup(ids)
        group_type = first_group.GroupType

        try:
            group_name = u"{} - {}".format(family_symbol.Family.Name, family_symbol.Name)
            group_type.Name = group_name
        except Exception:
            pass

        if convert_all and instances_to_replace:
            g1 = first_group.Location.Point

            for inst in instances_to_replace:
                p2 = inst.Location.Point
                r2 = inst.Location.Rotation

                doc.Delete(inst.Id)

                g2 = g1.Add(p2.Subtract(p1))
                new_group = doc.Create.PlaceGroup(g2, group_type)

                angle_diff = r2 - r1
                if abs(angle_diff) > 1e-5:
                    axis = Line.CreateBound(p2, p2.Add(XYZ.BasisZ))
                    ElementTransformUtils.RotateElement(doc, new_group.Id, axis, angle_diff)

        tx.Commit()
    except Exception as e:
        tx.RollBack()
        alert(u"Có lỗi xảy ra khi chuyển Family thành Group:\n{}".format(unicode(e)), title=u"Lỗi chuyển đổi")
        return

    if skipped_mirrored > 0:
        alert(
            u"Đã chuyển đổi xong.\n\n"
            u"Đã bỏ qua {} family bị mirror (Skipped {} mirrored instances because groups cannot be mirrored)."
            .format(skipped_mirrored, skipped_mirrored),
            title=u"Hoàn tất"
        )
    else:
        alert(u"Đã chuyển đổi Family thành Group thành công!", title=u"Hoàn tất")


# ---------------------------------------------------------------------------
# AUTO-DETECT DISPATCHER
# ---------------------------------------------------------------------------

def main():
    selection = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    selection = [el for el in selection if el is not None]

    if not selection:
        alert(
            u"Vui lòng chọn 1 đối tượng trước khi chạy tool:\n\n"
            u"- Chọn In-Place Component -> chuyển thành Family (Un-hosted, Face-based, Ceiling-based, Wall-based...)\n"
            u"- Chọn Model Group        -> chuyển thành Family\n"
            u"- Chọn Family Instance    -> chuyển thành Model Group",
            title=u"Chưa chọn đối tượng"
        )
        return

    groups = [el for el in selection if isinstance(el, Group)]
    inplace_instances = [el for el in selection if is_inplace_instance(el)]
    loadable_instances = [el for el in selection if isinstance(el, FamilyInstance) and not is_inplace_instance(el)]

    if inplace_instances:
        inplace_to_family(inplace_instances[0])
        return

    if groups and loadable_instances:
        if confirm(
            u"Bạn đang chọn cả Group và Family.\n\n"
            u"Chọn [Yes] để chuyển Group -> Family.\n"
            u"Chọn [No] để chuyển Family -> Group.",
            title=u"Chọn hướng chuyển đổi"
        ):
            group_to_family(groups[0])
        else:
            family_to_group(loadable_instances[0])
        return

    if groups:
        group_to_family(groups[0])
        return

    if loadable_instances:
        if len(loadable_instances) > 1:
            alert(
                u"Vui lòng chọn chính xác 1 Family Instance (Please select exactly one Family Instance).",
                title=u"Chọn quá nhiều Family"
            )
            return
        family_to_group(loadable_instances[0])
        return

    alert(
        u"Đối tượng đang chọn không phải In-Place Component, Model Group hay Family Instance.\n\n"
        u"Vui lòng chọn:\n"
        u"- 1 In-Place Component (để chuyển thành Loadable Family)\n"
        u"- 1 Model Group (để chuyển thành Loadable Family)\n"
        u"- 1 Family Instance (để chuyển thành Model Group)",
        title=u"Đối tượng không hợp lệ"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        TaskDialog.Show("Fatal Error", u"Đã xảy ra lỗi nghiêm trọng:\n" + unicode(traceback.format_exc()) + u"\n\nVui lòng báo lại người phát triển.")
