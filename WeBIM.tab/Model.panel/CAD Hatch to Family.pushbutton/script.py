# -*- coding: utf-8 -*-
"""Convert CAD Hatches (from an existing ImportInstance or a DWG/DXF file) into Extrusions in a single Family, with Materials matching Hatch colors."""

__title__ = "CAD Hatch\nto Family"
__doc__ = u"""Chuyển đổi Hatch từ file CAD (DWG/DXF) thành các khối Extrusion gom vào 1 Family duy nhất, vật liệu của từng khối tự động lấy theo màu của Hatch.

Hỗ trợ 2 tùy chọn:
1. Chọn file CAD đã Import sẵn trong dự án.
2. Chọn file CAD (.dwg / .dxf) trực tiếp từ máy tính."""

import os
import re
import clr
import sys
import uuid
import tempfile

try:
    unicode
except NameError:
    unicode = str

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
except Exception as e:
    sys.stdout.write("Error importing libraries:\n" + str(e) + "\n")
    sys.stdout.flush()
    raise


uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document

MM_TO_FEET = 1.0 / 304.8


def elem_id_int(eid):
    if eid is None:
        return -1
    try:
        return int(eid.Value)
    except AttributeError:
        return int(eid.IntegerValue)


def alert(message, title=u"CAD Hatch to Family"):
    TaskDialog.Show(title, message)


class FamilyOption(IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        return True, True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        return True, source, True


class CadImportSelectionFilter(ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, (ImportInstance, FilledRegion))

    def AllowReference(self, reference, point):
        return False


# ---------------------------------------------------------------------------
# UI DIALOG
# ---------------------------------------------------------------------------

class CadHatchDialog(WinForms.Form):
    def __init__(self, has_preselected_cad, default_name):
        WinForms.Form.__init__(self)
        self.Text = u"CAD Hatch to Family"
        self.Size = Drawing.Size(520, 410)
        self.FormBorderStyle = WinForms.FormBorderStyle.FixedDialog
        self.StartPosition = WinForms.FormStartPosition.CenterScreen
        self.MaximizeBox = False
        self.MinimizeBox = False
        self.Font = Drawing.Font("Segoe UI", 9.5)

        self.result_data = None
        y = 16

        # 1. Source selection
        grp_src = WinForms.GroupBox()
        grp_src.Text = u"Nguồn file CAD"
        grp_src.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        grp_src.Location = Drawing.Point(16, y)
        grp_src.Size = Drawing.Size(472, 136)
        self.Controls.Add(grp_src)

        self.rb_existing = WinForms.RadioButton()
        self.rb_existing.Text = u"Chọn file CAD có sẵn trong dự án (ImportInstance / FilledRegion)"
        self.rb_existing.Font = Drawing.Font("Segoe UI", 9.5)
        self.rb_existing.Location = Drawing.Point(14, 26)
        self.rb_existing.Size = Drawing.Size(445, 24)
        self.rb_existing.Checked = has_preselected_cad
        grp_src.Controls.Add(self.rb_existing)

        self.rb_file = WinForms.RadioButton()
        self.rb_file.Text = u"Chọn file CAD từ máy tính (.dwg / .dxf)"
        self.rb_file.Font = Drawing.Font("Segoe UI", 9.5)
        self.rb_file.Location = Drawing.Point(14, 54)
        self.rb_file.Size = Drawing.Size(445, 24)
        self.rb_file.Checked = not has_preselected_cad
        grp_src.Controls.Add(self.rb_file)

        self.txt_filepath = WinForms.TextBox()
        self.txt_filepath.Font = Drawing.Font("Segoe UI", 9.0)
        self.txt_filepath.Location = Drawing.Point(32, 86)
        self.txt_filepath.Size = Drawing.Size(330, 26)
        grp_src.Controls.Add(self.txt_filepath)

        self.btn_browse = WinForms.Button()
        self.btn_browse.Text = u"Chọn file..."
        self.btn_browse.Font = Drawing.Font("Segoe UI", 9.0)
        self.btn_browse.Location = Drawing.Point(370, 85)
        self.btn_browse.Size = Drawing.Size(88, 28)
        self.btn_browse.Click += self._on_browse
        grp_src.Controls.Add(self.btn_browse)

        self.rb_existing.CheckedChanged += self._on_mode_changed
        self.rb_file.CheckedChanged += self._on_mode_changed
        y += 148

        # 2. Family Name
        lbl_name = WinForms.Label()
        lbl_name.Text = u"Tên Family:"
        lbl_name.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        lbl_name.Location = Drawing.Point(16, y)
        lbl_name.Size = Drawing.Size(135, 24)
        self.Controls.Add(lbl_name)

        self.txt_name = WinForms.TextBox()
        self.txt_name.Text = default_name
        self.txt_name.Location = Drawing.Point(160, y)
        self.txt_name.Size = Drawing.Size(328, 26)
        self.Controls.Add(self.txt_name)
        y += 36

        # 3. Extrusion Height
        lbl_h = WinForms.Label()
        lbl_h.Text = u"Chiều cao đùn (mm):"
        lbl_h.Font = Drawing.Font("Segoe UI", 9.5, Drawing.FontStyle.Bold)
        lbl_h.Location = Drawing.Point(16, y)
        lbl_h.Size = Drawing.Size(140, 24)
        self.Controls.Add(lbl_h)

        self.txt_height = WinForms.TextBox()
        self.txt_height.Text = "50"
        self.txt_height.Location = Drawing.Point(160, y)
        self.txt_height.Size = Drawing.Size(120, 26)
        self.Controls.Add(self.txt_height)
        y += 38

        # 4. Options
        self.chk_place_origin = WinForms.CheckBox()
        self.chk_place_origin.Text = u"Đặt Family tại gốc tọa độ (0,0,0) (bỏ chọn để click chọn vị trí)"
        self.chk_place_origin.Location = Drawing.Point(16, y)
        self.chk_place_origin.Size = Drawing.Size(472, 24)
        self.chk_place_origin.Checked = False
        self.Controls.Add(self.chk_place_origin)
        y += 28

        self.chk_delete_cad = WinForms.CheckBox()
        self.chk_delete_cad.Text = u"Xóa đối tượng CAD gốc sau khi chuyển đổi"
        self.chk_delete_cad.Location = Drawing.Point(16, y)
        self.chk_delete_cad.Size = Drawing.Size(472, 24)
        self.chk_delete_cad.Checked = False
        self.Controls.Add(self.chk_delete_cad)
        y += 42

        # 5. Buttons
        btn_ok = WinForms.Button()
        btn_ok.Text = u"Tiếp tục"
        btn_ok.Location = Drawing.Point(302, y)
        btn_ok.Size = Drawing.Size(90, 30)
        btn_ok.Click += self._on_ok
        self.Controls.Add(btn_ok)

        btn_cancel = WinForms.Button()
        btn_cancel.Text = u"Hủy"
        btn_cancel.Location = Drawing.Point(398, y)
        btn_cancel.Size = Drawing.Size(90, 30)
        btn_cancel.Click += self._on_cancel
        self.Controls.Add(btn_cancel)

        self.AcceptButton = btn_ok
        self.CancelButton = btn_cancel
        self._on_mode_changed(None, None)

    def _on_mode_changed(self, sender, args):
        is_file = self.rb_file.Checked
        self.txt_filepath.Enabled = is_file
        self.btn_browse.Enabled = is_file
        self.chk_place_origin.Enabled = is_file
        self.chk_delete_cad.Enabled = not is_file

    def _on_browse(self, sender, args):
        ofd = WinForms.OpenFileDialog()
        ofd.Title = u"Chọn file CAD (.dwg / .dxf)"
        ofd.Filter = "CAD Files (*.dwg;*.dxf)|*.dwg;*.dxf|DWG (*.dwg)|*.dwg|DXF (*.dxf)|*.dxf"
        if ofd.ShowDialog() == WinForms.DialogResult.OK:
            self.txt_filepath.Text = ofd.FileName
            if self.txt_name.Text.strip() in (u"", u"CAD_Hatch_Model"):
                base = os.path.splitext(os.path.basename(ofd.FileName))[0]
                clean = re.sub(r'[\\/*?:"<>|]', u"", base)
                if clean:
                    self.txt_name.Text = clean

    def _on_ok(self, sender, args):
        filepath = self.txt_filepath.Text.strip()
        if self.rb_file.Checked:
            if not filepath or not os.path.exists(filepath):
                WinForms.MessageBox.Show(u"Vui lòng chọn đường dẫn file CAD (.dwg / .dxf) hợp lệ.", u"Thiếu file CAD")
                return

        fam_name = re.sub(r'[\\/*?:"<>|]', u"", self.txt_name.Text.strip())
        if not fam_name:
            WinForms.MessageBox.Show(u"Vui lòng nhập tên Family hợp lệ.", u"Thiếu thông tin")
            return
        try:
            height_mm = float(self.txt_height.Text.strip().replace(",", "."))
            if height_mm <= 0:
                raise ValueError()
        except Exception:
            WinForms.MessageBox.Show(u"Chiều cao đùn phải là số dương (mm).", u"Giá trị không hợp lệ")
            return

        self.result_data = {
            "mode": "file" if self.rb_file.Checked else "existing",
            "filepath": filepath,
            "family_name": fam_name,
            "height_mm": height_mm,
            "place_at_origin": self.chk_place_origin.Checked,
            "delete_cad": self.chk_delete_cad.Checked,
        }
        self.DialogResult = WinForms.DialogResult.OK
        self.Close()

    def _on_cancel(self, sender, args):
        self.DialogResult = WinForms.DialogResult.Cancel
        self.Close()


# ---------------------------------------------------------------------------
# TEMPLATE & FAMILY HELPERS
# ---------------------------------------------------------------------------

def find_generic_model_template(doc):
    program_data = os.environ.get("ProgramData", "C:\\ProgramData")
    try:
        program_data = unicode(program_data)
    except NameError:
        pass

    version = doc.Application.VersionNumber
    search_dirs = [os.path.join(program_data, u"Autodesk", u"RVT " + version, u"Family Templates")]
    for yr in [u"2027", u"2026", u"2025", u"2024", u"2023", u"2022", u"2021", u"2020"]:
        if yr != version:
            search_dirs.append(os.path.join(program_data, u"Autodesk", u"RVT " + yr, u"Family Templates"))

    templates = []
    for sdir in search_dirs:
        if os.path.exists(sdir):
            for root, dirs, files in os.walk(sdir):
                for fname_raw in files:
                    fname = fname_raw.lower()
                    if fname.endswith(".rft") and "generic model" in fname:
                        if not any(kw in fname for kw in ["adaptive", "pattern", "based", "mass", "face", "wall", "ceiling", "floor", "roof", "line", "two level"]):
                            templates.append(os.path.join(root, fname_raw))
            if templates:
                break

    if templates:
        for path in templates:
            if "metric" in path.lower():
                return path
        return templates[0]
    return None


def get_unique_family_name(doc, base_name):
    existing = {f.Name.lower() for f in FilteredElementCollector(doc).OfClass(Family)}
    name = base_name
    idx = 1
    while name.lower() in existing:
        name = u"{}_{}".format(base_name, idx)
        idx += 1
    return name


def find_ref_level_view(fam_doc):
    for v in FilteredElementCollector(fam_doc).OfClass(ViewPlan):
        if not v.IsTemplate:
            return v
    return None


def find_best_level(doc, target_z):
    levels = list(FilteredElementCollector(doc).OfClass(Level))
    if not levels:
        return None
    best = min(levels, key=lambda lv: abs(lv.Elevation - target_z))
    return best


def get_or_create_material_by_rgb(fam_doc, rgb, mat_cache):
    """Tạo hoặc tái sử dụng Material trong fam_doc theo mã màu (R, G, B)."""
    if rgb in mat_cache:
        return mat_cache[rgb]

    r, g, b = rgb
    mat_name = u"CAD_Hatch_{}_{}_{}".format(r, g, b)

    for m in FilteredElementCollector(fam_doc).OfClass(Material):
        if m.Name.lower() == mat_name.lower():
            mat_cache[rgb] = m.Id
            return m.Id

    mat_id = Material.Create(fam_doc, mat_name)
    mat = fam_doc.GetElement(mat_id)
    if mat:
        mat.Color = Color(r, g, b)
        mat.UseRenderAppearanceForShading = False
    mat_cache[rgb] = mat_id
    return mat_id


# ---------------------------------------------------------------------------
# GEOMETRY & HATCH EXTRACTION
# ---------------------------------------------------------------------------

def get_geom_rgb(source_doc, geom_obj, fallback_obj=None):
    """Lấy màu RGB từ Material hoặc GraphicsStyle (Layer) của Mesh / Face / Solid."""
    for target in (geom_obj, fallback_obj):
        if target is None:
            continue
        try:
            mid = target.MaterialElementId
            if mid and mid != ElementId.InvalidElementId:
                mat = source_doc.GetElement(mid)
                if isinstance(mat, Material) and mat.Color.IsValid:
                    return (int(mat.Color.Red), int(mat.Color.Green), int(mat.Color.Blue))
        except Exception:
            pass

        try:
            gs_id = target.GraphicsStyleId
            if gs_id and gs_id != ElementId.InvalidElementId:
                gs = source_doc.GetElement(gs_id)
                if isinstance(gs, GraphicsStyle) and gs.GraphicsStyleCategory:
                    cat = gs.GraphicsStyleCategory
                    if cat.Material and cat.Material.Color.IsValid:
                        c = cat.Material.Color
                        return (int(c.Red), int(c.Green), int(c.Blue))
                    if cat.LineColor and cat.LineColor.IsValid:
                        c = cat.LineColor
                        return (int(c.Red), int(c.Green), int(c.Blue))
        except Exception:
            pass

    return (160, 160, 160)


def collect_meshes_from_element(source_doc, elem, diag_counts=None):
    """Trích xuất toàn bộ Mesh / Face (Hatch) kèm màu RGB ở hệ tọa độ World, hỗ trợ cả Current View Only và FilledRegion."""
    if diag_counts is None:
        diag_counts = {}

    fr_rgb = None
    if isinstance(elem, FilledRegion):
        try:
            fr_type = source_doc.GetElement(elem.GetTypeId())
            if fr_type and fr_type.Color and fr_type.Color.IsValid:
                c = fr_type.Color
                fr_rgb = (int(c.Red), int(c.Green), int(c.Blue))
        except Exception:
            pass

    def _build_opts(use_view, include_non_vis):
        o = Options()
        o.IncludeNonVisibleObjects = include_non_vis
        if use_view:
            v = None
            try:
                if elem.OwnerViewId != ElementId.InvalidElementId:
                    v = source_doc.GetElement(elem.OwnerViewId)
            except Exception:
                pass
            if v is None:
                try:
                    v = source_doc.ActiveView
                except Exception:
                    v = None
            if v is not None:
                o.View = v
                return o
        o.DetailLevel = ViewDetailLevel.Fine
        return o

    is_view_specific = False
    try:
        is_view_specific = elem.ViewSpecific or (elem.OwnerViewId != ElementId.InvalidElementId)
    except Exception:
        pass

    # Thử các tổ hợp Options: ưu tiên View nếu ViewSpecific, sau đó fallback sang DetailLevel / IncludeNonVisibleObjects
    opt_candidates = [
        _build_opts(is_view_specific, False),
        _build_opts(not is_view_specific, False),
        _build_opts(True, True),
    ]

    results = []

    def walk(g_iter, parent_xform=None):
        for g_obj in g_iter:
            t_name = type(g_obj).__name__
            diag_counts[t_name] = diag_counts.get(t_name, 0) + 1

            if isinstance(g_obj, Mesh):
                if g_obj.NumTriangles > 0:
                    m_out = g_obj.get_Transformed(parent_xform) if parent_xform is not None else g_obj
                    rgb = fr_rgb if fr_rgb is not None else get_geom_rgb(source_doc, g_obj)
                    results.append((m_out, rgb))
            elif isinstance(g_obj, Solid):
                if g_obj.Faces.Size > 0:
                    s_out = SolidUtils.CreateTransformed(g_obj, parent_xform) if parent_xform is not None else g_obj
                    for face in s_out.Faces:
                        try:
                            f_mesh = face.Triangulate()
                            if f_mesh and f_mesh.NumTriangles > 0:
                                rgb = fr_rgb if fr_rgb is not None else get_geom_rgb(source_doc, face, g_obj)
                                results.append((f_mesh, rgb))
                        except Exception:
                            pass
            elif isinstance(g_obj, GeometryInstance):
                sub = g_obj.GetInstanceGeometry()
                if sub:
                    walk(sub, parent_xform)
                else:
                    sym = g_obj.GetSymbolGeometry()
                    if sym:
                        xf = g_obj.Transform
                        if parent_xform is not None:
                            xf = parent_xform.Multiply(xf)
                        walk(sym, xf)

    for opts in opt_candidates:
        geom_elem = elem.get_Geometry(opts)
        if geom_elem:
            walk(geom_elem)
        if results:
            break

    return results


def _pt_key(pt):
    return (round(pt.X, 4), round(pt.Y, 4), round(pt.Z, 4))


def _are_collinear_xy(p1, p2, p3, tol=1e-6):
    v1x, v1y = p2.X - p1.X, p2.Y - p1.Y
    v2x, v2y = p3.X - p2.X, p3.Y - p2.Y
    cross = abs(v1x * v2y - v1y * v2x)
    dot = v1x * v2x + v1y * v2y
    return cross <= tol * max(1.0, (v1x * v1x + v1y * v1y) ** 0.5 * (v2x * v2x + v2y * v2y) ** 0.5) and dot > 0


def extract_boundary_loops_from_mesh(mesh_obj, offset_vec, short_tol):
    """
    Trích xuất các vòng biên kín (CurveArray) từ Mesh phẳng của CAD Hatch.
    Trả về list các tuple (z_level, [CurveArray, ...]).
    """
    edge_counts = {}
    pts_map = {}

    for i in range(mesh_obj.NumTriangles):
        tri = mesh_obj.get_Triangle(i)
        v0 = tri.get_Vertex(0).Subtract(offset_vec)
        v1 = tri.get_Vertex(1).Subtract(offset_vec)
        v2 = tri.get_Vertex(2).Subtract(offset_vec)

        k0, k1, k2 = _pt_key(v0), _pt_key(v1), _pt_key(v2)
        if k0 == k1 or k1 == k2 or k2 == k0:
            continue

        pts_map[k0] = v0
        pts_map[k1] = v1
        pts_map[k2] = v2

        for a, b in ((k0, k1), (k1, k2), (k2, k0)):
            ekey = (a, b) if a < b else (b, a)
            edge_counts[ekey] = edge_counts.get(ekey, 0) + 1

    # Cạnh biên là cạnh chỉ thuộc 1 tam giác (hoặc số lẻ tam giác)
    boundary_edges = [ekey for ekey, cnt in edge_counts.items() if cnt % 2 == 1]
    if not boundary_edges:
        return []

    adj = {}
    for a, b in boundary_edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)

    used_edges = set()
    raw_loops = []

    for a, b in boundary_edges:
        ekey = (a, b) if a < b else (b, a)
        if ekey in used_edges:
            continue

        loop_keys = [a, b]
        used_edges.add(ekey)
        curr = b
        start = a

        while curr != start:
            nxt = None
            for cand in adj.get(curr, []):
                ckey = (curr, cand) if curr < cand else (cand, curr)
                if ckey not in used_edges:
                    nxt = cand
                    used_edges.add(ckey)
                    break
            if nxt is None:
                break
            if nxt == start:
                break
            loop_keys.append(nxt)
            curr = nxt

        if len(loop_keys) >= 3 and curr == start:
            raw_loops.append([pts_map[k] for k in loop_keys])

    if not raw_loops:
        return []

    # Nhóm theo cao độ Z để dựng SketchPlane tương ứng
    loops_by_z = {}
    for pts in raw_loops:
        # Lọc điểm quá gần nhau
        filtered = []
        for p in pts:
            if not filtered or p.DistanceTo(filtered[-1]) > short_tol:
                filtered.append(p)
        if len(filtered) >= 3 and filtered[0].DistanceTo(filtered[-1]) <= short_tol:
            filtered.pop()

        # Giảm các điểm thẳng hàng liên tiếp
        if len(filtered) >= 3:
            simplified = []
            n = len(filtered)
            for idx in range(n):
                p_prev = filtered[(idx - 1) % n]
                p_curr = filtered[idx]
                p_next = filtered[(idx + 1) % n]
                if not _are_collinear_xy(p_prev, p_curr, p_next):
                    simplified.append(p_curr)
            if len(simplified) >= 3:
                filtered = simplified

        if len(filtered) < 3:
            continue

        z_val = round(sum(p.Z for p in filtered) / len(filtered), 4)
        curve_arr = CurveArray()
        valid_loop = True
        for idx in range(len(filtered)):
            pa = filtered[idx]
            pb = filtered[(idx + 1) % len(filtered)]
            pa_flat = XYZ(pa.X, pa.Y, z_val)
            pb_flat = XYZ(pb.X, pb.Y, z_val)
            if pa_flat.DistanceTo(pb_flat) <= short_tol:
                valid_loop = False
                break
            curve_arr.Append(Line.CreateBound(pa_flat, pb_flat))

        if valid_loop and curve_arr.Size >= 3:
            loops_by_z.setdefault(z_val, []).append(curve_arr)

    return list(loops_by_z.items())


def create_extrusion_from_loops(fam_doc, loops_list, z_val, height_ft, mat_id):
    """Tạo Extrusion từ danh sách CurveArray trên cùng cao độ Z."""
    plane = Plane.CreateByNormalAndOrigin(XYZ.BasisZ, XYZ(0.0, 0.0, z_val))
    sketch_plane = SketchPlane.Create(fam_doc, plane)

    profile = CurveArrArray()
    for carr in loops_list:
        profile.Append(carr)

    ext = fam_doc.FamilyCreate.NewExtrusion(True, profile, sketch_plane, height_ft)
    if ext and mat_id and mat_id != ElementId.InvalidElementId:
        p = ext.get_Parameter(BuiltInParameter.MATERIAL_ID_PARAM)
        if p and not p.IsReadOnly:
            p.Set(mat_id)
    return ext


def create_directshape_fallback(fam_doc, mesh_obj, offset_vec, height_ft, mat_id):
    """Fallback nếu biên dạng Mesh quá phức tạp không thể NewExtrusion: tạo khối hoặc mặt từ TessellatedShapeBuilder."""
    builder = TessellatedShapeBuilder()
    builder.OpenConnectedFaceSet(False)

    for i in range(mesh_obj.NumTriangles):
        tri = mesh_obj.get_Triangle(i)
        v0 = tri.get_Vertex(0).Subtract(offset_vec)
        v1 = tri.get_Vertex(1).Subtract(offset_vec)
        v2 = tri.get_Vertex(2).Subtract(offset_vec)
        if v0.DistanceTo(v1) > 1e-4 and v1.DistanceTo(v2) > 1e-4 and v2.DistanceTo(v0) > 1e-4:
            pts = List[XYZ]([v0, v1, v2])
            builder.AddFace(TessellatedFace(pts, mat_id if mat_id else ElementId.InvalidElementId))

    builder.CloseConnectedFaceSet()
    builder.Target = TessellatedShapeBuilderTarget.AnyGeometry
    builder.Fallback = TessellatedShapeBuilderFallback.Mesh
    builder.Build()
    res = builder.GetBuildResult()

    cat_id = fam_doc.OwnerFamily.FamilyCategory.Id if fam_doc.OwnerFamily.FamilyCategory else ElementId(BuiltInCategory.OST_GenericModel)
    ds = DirectShape.CreateElement(fam_doc, cat_id)
    ds.SetShape(res.GetGeometricalObjects())
    return ds


# ---------------------------------------------------------------------------
# MAIN WORKFLOW
# ---------------------------------------------------------------------------

def compute_meshes_origin(meshes_with_rgb):
    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    has_pts = False

    for mesh_obj, _ in meshes_with_rgb:
        for v in mesh_obj.Vertices:
            has_pts = True
            if v.X < min_x: min_x = v.X
            if v.Y < min_y: min_y = v.Y
            if v.Z < min_z: min_z = v.Z
            if v.X > max_x: max_x = v.X
            if v.Y > max_y: max_y = v.Y
            if v.Z > max_z: max_z = v.Z

    if not has_pts:
        return XYZ.Zero
    return XYZ((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, min_z)


def main():
    preselected = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    preselected_targets = [el for el in preselected if isinstance(el, (ImportInstance, FilledRegion))]

    default_name = u"CAD_Hatch_Model"
    if preselected_targets:
        first_el = preselected_targets[0]
        if isinstance(first_el, ImportInstance):
            try:
                cad_type = doc.GetElement(first_el.GetTypeId())
                if cad_type:
                    raw_n = Element.Name.__get__(cad_type)
                    default_name = os.path.splitext(raw_n)[0]
            except Exception:
                pass

    dlg = CadHatchDialog(has_preselected_cad=bool(preselected_targets), default_name=default_name)
    if dlg.ShowDialog() != WinForms.DialogResult.OK or not dlg.result_data:
        return

    opts_data = dlg.result_data
    mode = opts_data["mode"]
    desired_name = opts_data["family_name"]
    height_ft = opts_data["height_mm"] * MM_TO_FEET
    place_at_origin = opts_data["place_at_origin"]
    delete_cad = opts_data["delete_cad"]

    cad_filepath = None
    existing_targets = []

    if mode == "existing":
        if preselected_targets:
            existing_targets = preselected_targets
        else:
            try:
                ref = uidoc.Selection.PickObject(
                    ObjectType.Element,
                    CadImportSelectionFilter(),
                    u"Chọn đối tượng CAD (ImportInstance) hoặc FilledRegion trong dự án"
                )
                picked_el = doc.GetElement(ref.ElementId)
                if picked_el is not None:
                    existing_targets = [picked_el]
            except OperationCanceledException:
                return
        if not existing_targets:
            alert(u"Không tìm thấy đối tượng CAD hoặc FilledRegion hợp lệ.")
            return
    else:
        cad_filepath = opts_data["filepath"]
        if not cad_filepath or not os.path.exists(cad_filepath):
            alert(u"Đường dẫn file CAD không tồn tại.")
            return
        if desired_name == u"CAD_Hatch_Model":
            desired_name = re.sub(r'[\\/*?:"<>|]', u"", os.path.splitext(os.path.basename(cad_filepath))[0]) or desired_name

    template_path = find_generic_model_template(doc)
    if not template_path:
        template_path = forms.pick_file(file_ext='rft', files_filter='Revit Family Template (*.rft)|*.rft')
        if not template_path:
            alert(u"Không tìm thấy Family Template (.rft), dừng thao tác.")
            return

    app = doc.Application
    short_tol = app.ShortCurveTolerance
    temp_filepath = os.path.join(tempfile.gettempdir(), u"{}_{}.rfa".format(desired_name, uuid.uuid4().hex[:6]))

    try:
        fam_doc = app.NewFamilyDocument(template_path)
    except Exception as e:
        alert(u"Không thể mở Family Template:\n{}".format(unicode(e)))
        return

    extrusion_count = 0
    fallback_count = 0
    world_origin = XYZ.Zero
    mat_cache = {}

    fam_tx = Transaction(fam_doc, "Create Extrusions from CAD Hatch")
    fam_tx.Start()
    try:
        temp_import_id = None
        diag_counts = {}
        if mode == "existing":
            meshes_with_rgb = []
            for target_el in existing_targets:
                meshes_with_rgb.extend(collect_meshes_from_element(doc, target_el, diag_counts))
        else:
            ref_view = find_ref_level_view(fam_doc)
            if not ref_view:
                raise Exception(u"Không tìm thấy View mặt bằng trong Family Template.")
            dwg_opts = DWGImportOptions()
            dwg_opts.ColorMode = ImportColorMode.Preserved
            dwg_opts.Placement = ImportPlacement.Origin
            dwg_opts.ThisViewOnly = False
            dwg_opts.Unit = ImportUnit.Default

            imp_id_ref = clr.Reference[ElementId]()
            ok = fam_doc.Import(cad_filepath, dwg_opts, ref_view, imp_id_ref)
            if not ok or imp_id_ref.Value == ElementId.InvalidElementId:
                raise Exception(u"Revit không thể Import file CAD đã chọn.")
            fam_doc.Regenerate()
            temp_import_id = imp_id_ref.Value
            temp_imp = fam_doc.GetElement(temp_import_id)
            meshes_with_rgb = collect_meshes_from_element(fam_doc, temp_imp, diag_counts)

        if not meshes_with_rgb:
            diag_str = u", ".join(u"{}: {}".format(k, v) for k, v in sorted(diag_counts.items())) or u"Không có hình học"
            raise Exception(
                u"Không tìm thấy đối tượng Solid Hatch (Mesh/Solid) nào trong file CAD.\n"
                u"Hình học Revit đọc được: {}".format(diag_str)
            )

        world_origin = compute_meshes_origin(meshes_with_rgb)

        for mesh_obj, rgb in meshes_with_rgb:
            mat_id = get_or_create_material_by_rgb(fam_doc, rgb, mat_cache)
            z_groups = extract_boundary_loops_from_mesh(mesh_obj, world_origin, short_tol)

            created_mesh_ext = False
            for z_val, loops_list in z_groups:
                try:
                    create_extrusion_from_loops(fam_doc, loops_list, z_val, height_ft, mat_id)
                    extrusion_count += 1
                    created_mesh_ext = True
                except Exception:
                    # Nếu gộp nhiều loop (ví dụ loop giao nhau) bị lỗi, thử tạo từng loop riêng
                    for single_loop in loops_list:
                        try:
                            create_extrusion_from_loops(fam_doc, [single_loop], z_val, height_ft, mat_id)
                            extrusion_count += 1
                            created_mesh_ext = True
                        except Exception:
                            pass

            if not created_mesh_ext:
                try:
                    create_directshape_fallback(fam_doc, mesh_obj, world_origin, height_ft, mat_id)
                    fallback_count += 1
                except Exception:
                    pass

        if temp_import_id and temp_import_id != ElementId.InvalidElementId:
            try:
                fam_doc.Delete(temp_import_id)
            except Exception:
                pass

        if extrusion_count == 0 and fallback_count == 0:
            raise Exception(u"Không thể tạo khối Extrusion nào từ các Hatch tìm thấy.")

        fam_tx.Commit()
    except Exception as e:
        fam_tx.RollBack()
        fam_doc.Close(False)
        alert(u"Lỗi khi xử lý CAD Hatch:\n{}".format(unicode(e)))
        return

    try:
        save_opts = SaveAsOptions()
        save_opts.OverwriteExistingFile = True
        fam_doc.SaveAs(temp_filepath, save_opts)
        fam_doc.Close(True)
    except Exception as e:
        try:
            fam_doc.Close(False)
        except Exception:
            pass
        alert(u"Không thể lưu file Family tạm:\n{}".format(unicode(e)))
        return

    symbol = None
    proj_tx = Transaction(doc, "Load CAD Hatch Family")
    proj_tx.Start()
    try:
        family_ref = clr.Reference[Family]()
        if not doc.LoadFamily(temp_filepath, FamilyOption(), family_ref):
            raise Exception(u"Không thể load Family vào dự án.")

        family = family_ref.Value
        try:
            family.Name = get_unique_family_name(doc, desired_name)
        except Exception:
            pass

        sym_ids = list(family.GetFamilySymbolIds())
        if not sym_ids:
            raise Exception(u"Family không có Type nào.")

        symbol = doc.GetElement(sym_ids[0])
        if not symbol.IsActive:
            symbol.Activate()
            doc.Regenerate()

        if mode == "existing" or place_at_origin:
            place_pt = world_origin if mode == "existing" else XYZ.Zero
            level = find_best_level(doc, place_pt.Z)
            if level and not doc.IsFamilyDocument:
                doc.Create.NewFamilyInstance(place_pt, symbol, level, StructuralType.NonStructural)
            else:
                doc.Create.NewFamilyInstance(place_pt, symbol, StructuralType.NonStructural)

        if mode == "existing" and delete_cad and existing_targets:
            for target_el in existing_targets:
                try:
                    if target_el.Pinned:
                        target_el.Pinned = False
                    doc.Delete(target_el.Id)
                except Exception:
                    pass

        proj_tx.Commit()
    except Exception as e:
        proj_tx.RollBack()
        alert(u"Lỗi khi load/đặt Family vào dự án:\n{}".format(unicode(e)))
        return
    finally:
        if temp_filepath and os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except Exception:
                pass

    if mode == "file" and not place_at_origin and symbol is not None:
        try:
            uidoc.PromptForFamilyInstancePlacement(symbol)
        except OperationCanceledException:
            pass
        except Exception:
            pass

    msg = u"Đã tạo Family '{}' thành công!\n- Số khối Extrusion: {}\n- Số màu Material đã tạo: {}".format(
        desired_name, extrusion_count, len(mat_cache)
    )
    if fallback_count > 0:
        msg += u"\n- Khối dự phòng (DirectShape): {}".format(fallback_count)
    alert(msg)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        TaskDialog.Show("Fatal Error", unicode(traceback.format_exc()))
