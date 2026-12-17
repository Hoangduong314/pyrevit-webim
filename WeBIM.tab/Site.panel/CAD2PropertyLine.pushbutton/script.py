# -*- coding: utf-8 -*-
__title__ = 'CAD to\nLines'
__doc__ = """Chuyển các đường trong Import CAD thành Line của Revit (Model Line / Detail Line) và Group lại.

Kết quả dùng được cho: đường dẫn (path), đường profile, đường bao cấu kiện...

Cách sử dụng:
1. Chọn sẵn một hoặc nhiều Import CAD (DWG/DXF Import/Link) rồi chạy tool,
   hoặc chạy tool rồi chọn file CAD từ danh sách.
2. Chọn loại line (Model Line dùng cho 3D, Detail Line chỉ hiển thị trong view hiện tại).
3. Chọn cách xử lý cao độ: giữ nguyên 3D từ CAD, ép phẳng theo Level, hoặc ép phẳng theo cao độ CAD.
4. Chọn Line Style và cách Group (1 group tổng, mỗi chuỗi liên tục 1 group, hoặc không group).

Ghi chú:
- Các đường cong lạ (Spline, Ellipse...) được tessellate thành đoạn thẳng.
- Chuỗi liên tục = các đoạn nối đầu-cuối nhau trong dung sai ~3 mm.
"""

from pyrevit import revit, DB, forms, script

from System.Collections.Generic import List

doc = revit.doc
uidoc = revit.uidoc
active_view = doc.ActiveView
logger = script.get_logger()

# ------------------------------------------------------------------------------
# HẰNG SỐ (đơn vị nội bộ Revit = feet)
# ------------------------------------------------------------------------------
JOIN_TOLERANCE = 0.01        # dung sai nối điểm giữa các đoạn (~3 mm)
MIN_SEGMENT_LENGTH = 0.001   # bỏ qua đoạn quá ngắn (~0.3 mm)
FEET_TO_M = 0.3048


# ------------------------------------------------------------------------------
# HÀM TIỆN ÍCH
# ------------------------------------------------------------------------------
def median(values):
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def to_id_list(ids):
    out = List[DB.ElementId]()
    for eid in ids:
        out.Add(eid)
    return out


def unwrap(x):
    """SelectFromList có thể trả về TemplateListItem hoặc chính phần tử gốc tùy phiên bản."""
    if isinstance(x, forms.TemplateListItem):
        return x.item
    return x


def get_import_instances():
    return DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance).ToElements()


def display_name(inst):
    name = "Import CAD"
    try:
        cad_type = doc.GetElement(inst.GetTypeId())
        if cad_type:
            try:
                name = cad_type.Name
            except Exception:
                pass
    except Exception:
        pass

    view = "Model"
    try:
        if inst.OwnerViewId and inst.OwnerViewId != DB.ElementId.InvalidElementId:
            v = doc.GetElement(inst.OwnerViewId)
            if v:
                view = v.Name
    except Exception:
        pass
    return "{}  [{}]".format(name, view)


class CadImportItem(forms.TemplateListItem):
    def __init__(self, inst):
        super(CadImportItem, self).__init__(inst)

    @property
    def name(self):
        return display_name(self.item)


class Choice(forms.TemplateListItem):
    """Bọc một giá trị bất kỳ kèm nhãn hiển thị tiếng Việt."""
    def __init__(self, value, label):
        super(Choice, self).__init__(value)
        self.label = label

    @property
    def name(self):
        return self.label


def ask(choices, title, button="Tiếp tục"):
    picked = forms.SelectFromList.show(
        choices, title=title, button_name=button, multiselect=False)
    if not picked:
        script.exit()
    return unwrap(picked)


# ------------------------------------------------------------------------------
# BÓC TÁCH HÌNH HỌC TỪ CAD
# ------------------------------------------------------------------------------
def collect_raw_curves(geom_elem, out):
    if geom_elem is None:
        return
    for obj in geom_elem:
        if isinstance(obj, DB.GeometryInstance):
            collect_raw_curves(obj.GetInstanceGeometry(), out)
        elif isinstance(obj, DB.Curve):
            out.append(obj)
        elif isinstance(obj, DB.PolyLine):
            out.append(obj)


def _pt(p, z):
    """Trả về XYZ, ép Z nếu z không phải None."""
    if z is None:
        return p
    return DB.XYZ(p.X, p.Y, z)


def _line(a, b):
    if a.DistanceTo(b) < MIN_SEGMENT_LENGTH:
        return None
    try:
        return DB.Line.CreateBound(a, b)
    except Exception:
        return None


def _tessellate(curve, z):
    segs = []
    try:
        pts = curve.Tessellate()
    except Exception:
        return segs
    for i in range(len(pts) - 1):
        ln = _line(_pt(pts[i], z), _pt(pts[i + 1], z))
        if ln is not None:
            segs.append(ln)
    return segs


def explode_curve(curve, z):
    """Chuyển 1 đối tượng hình học CAD thành danh sách Curve tạo được trong Revit.

    z = None  -> giữ nguyên cao độ gốc (3D)
    z = số    -> ép phẳng về mặt phẳng ngang Z = z
    """
    # PolyLine: luôn tách thành các đoạn thẳng
    if isinstance(curve, DB.PolyLine):
        pts = curve.GetCoordinates()
        segs = []
        for i in range(len(pts) - 1):
            ln = _line(_pt(pts[i], z), _pt(pts[i + 1], z))
            if ln is not None:
                segs.append(ln)
        return segs

    if isinstance(curve, DB.Line):
        ln = _line(_pt(curve.GetEndPoint(0), z), _pt(curve.GetEndPoint(1), z))
        return [ln] if ln is not None else []

    if isinstance(curve, DB.Arc):
        a = _pt(curve.GetEndPoint(0), z)
        b = _pt(curve.GetEndPoint(1), z)
        try:
            m = _pt(curve.Evaluate(0.5, True), z)
            if a.DistanceTo(b) < MIN_SEGMENT_LENGTH:
                # cung tròn kín -> tách đôi
                if z is None:
                    return [curve]
                return _tessellate(curve, z)
            return [DB.Arc.Create(a, b, m)]
        except Exception:
            ln = _line(a, b)
            return [ln] if ln is not None else []

    # Giữ nguyên hình học gốc nếu không ép phẳng và Revit tạo trực tiếp được
    if z is None and isinstance(curve, DB.Curve):
        try:
            if curve.IsBound or curve.IsCyclic:
                return [curve]
        except Exception:
            pass

    return _tessellate(curve, z)


# ------------------------------------------------------------------------------
# NỐI CÁC ĐOẠN THÀNH CHUỖI LIÊN TỤC
# ------------------------------------------------------------------------------
def build_chains(curves, tol):
    segs = [[c.GetEndPoint(0), c.GetEndPoint(1), c, False] for c in curves]
    chains = []

    def find_next(pt, from_end):
        """from_end=0: tìm đoạn nối tiếp về phía trước; 1: về phía sau."""
        for j in range(len(segs)):
            if segs[j][3]:
                continue
            if segs[j][from_end].DistanceTo(pt) < tol:
                return j, False
            if segs[j][1 - from_end].DistanceTo(pt) < tol:
                return j, True
        return None

    for i in range(len(segs)):
        if segs[i][3]:
            continue
        segs[i][3] = True
        chain = [segs[i][2]]
        head = segs[i][0]
        tail = segs[i][1]

        while True:  # nối tiếp về phía trước
            hit = find_next(tail, 0)
            if hit is None:
                break
            j, rev = hit
            segs[j][3] = True
            c = segs[j][2]
            if rev:
                c = c.CreateReversed()
            chain.append(c)
            tail = c.GetEndPoint(1)

        while True:  # nối tiếp về phía sau
            hit = find_next(head, 1)
            if hit is None:
                break
            j, rev = hit
            segs[j][3] = True
            c = segs[j][2]
            if rev:
                c = c.CreateReversed()
            chain.insert(0, c)
            head = c.GetEndPoint(0)

        chains.append(chain)
    return chains


# ------------------------------------------------------------------------------
# SKETCH PLANE
# ------------------------------------------------------------------------------
_plane_cache = {}


def horizontal_sketch_plane(z):
    key = round(z, 9)
    if key in _plane_cache:
        return _plane_cache[key]
    for sp in DB.FilteredElementCollector(doc).OfClass(DB.SketchPlane).ToElements():
        try:
            plane = sp.GetPlane()
        except Exception:
            continue
        if plane is None:
            continue
        if plane.Normal.IsAlmostEqualTo(DB.XYZ.BasisZ) and abs(plane.Origin.Z - z) < 1e-6:
            _plane_cache[key] = sp
            return sp
    plane = DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ, DB.XYZ(0, 0, z))
    sp = DB.SketchPlane.Create(doc, plane)
    _plane_cache[key] = sp
    return sp


def sketch_plane_for_curve(curve):
    """Tạo SketchPlane chứa curve (dùng cho chế độ giữ nguyên 3D)."""
    # Cung tròn / đường cong có mặt phẳng riêng
    if isinstance(curve, DB.Arc):
        try:
            plane = DB.Plane.CreateByNormalAndOrigin(curve.Normal, curve.Center)
            return DB.SketchPlane.Create(doc, plane)
        except Exception:
            pass

    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    v = p1 - p0
    if v.GetLength() < MIN_SEGMENT_LENGTH:
        return horizontal_sketch_plane(p0.Z)

    v = v.Normalize()
    # Đường nằm ngang -> mặt phẳng ngang (giữ Z gốc)
    if abs(v.Z) < 1e-9:
        return horizontal_sketch_plane(p0.Z)

    ref = DB.XYZ.BasisZ
    if abs(v.DotProduct(ref)) > 0.999:
        ref = DB.XYZ.BasisX
    normal = v.CrossProduct(ref).Normalize()
    plane = DB.Plane.CreateByNormalAndOrigin(normal, p0)
    return DB.SketchPlane.Create(doc, plane)


# ------------------------------------------------------------------------------
# LINE STYLE
# ------------------------------------------------------------------------------
def get_line_styles():
    """Trả về list (tên, GraphicsStyle) của các Line Style trong dự án."""
    out = []
    lines_cat = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
    if lines_cat is None:
        return out
    for sub in lines_cat.SubCategories:
        try:
            gs = sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
        except Exception:
            gs = None
        if gs is not None:
            out.append((sub.Name, gs))
    out.sort(key=lambda x: x[0])
    return out


# ------------------------------------------------------------------------------
# TẠO LINE
# ------------------------------------------------------------------------------
def create_curve_element(curve, mode, flat_plane):
    """mode: 'detail' | 'model'. flat_plane = SketchPlane dùng chung (None nếu 3D)."""
    if mode == 'detail':
        return doc.Create.NewDetailCurve(active_view, curve)
    sp = flat_plane if flat_plane is not None else sketch_plane_for_curve(curve)
    return doc.Create.NewModelCurve(curve, sp)


# ------------------------------------------------------------------------------
# MAIN
# ------------------------------------------------------------------------------
def main():
    # --------------------------------------------------------------------------
    # 1. Xác định Import CAD cần xử lý
    # --------------------------------------------------------------------------
    selected = []
    for eid in uidoc.Selection.GetElementIds():
        el = doc.GetElement(eid)
        if isinstance(el, DB.ImportInstance):
            selected.append(el)

    if selected:
        targets = selected
    else:
        all_insts = list(get_import_instances())
        if not all_insts:
            forms.alert(
                "Không tìm thấy Import CAD (DWG/DXF) nào trong dự án.\n\n"
                "Hãy Import hoặc Link một file CAD vào Revit trước khi chạy tool.",
                exitscript=True)
            return
        chosen = forms.SelectFromList.show(
            [CadImportItem(i) for i in all_insts],
            title="Chọn Import CAD cần chuyển thành Line",
            button_name="Chọn",
            multiselect=True)
        if not chosen:
            script.exit()
        if not isinstance(chosen, list):
            chosen = [chosen]
        targets = [unwrap(c) for c in chosen]

    # --------------------------------------------------------------------------
    # 2. Bóc tách hình học
    # --------------------------------------------------------------------------
    opts = DB.Options()
    opts.ComputeReferences = False
    opts.IncludeNonVisibleObjects = True
    opts.DetailLevel = DB.ViewDetailLevel.Fine

    raw_curves = []
    for inst in targets:
        collect_raw_curves(inst.get_Geometry(opts), raw_curves)

    if not raw_curves:
        forms.alert(
            "Không bóc tách được đường nào (Line/PolyLine/Arc) từ CAD đã chọn.\n\n"
            "Lưu ý: file CAD phải chứa các đường Line hoặc Polyline (không phải Hatch thuần).",
            exitscript=True)
        return

    counts = {"Line": 0, "Arc": 0, "PolyLine": 0, "Khác": 0}
    z_values = []
    for c in raw_curves:
        if isinstance(c, DB.PolyLine):
            counts["PolyLine"] += 1
            for p in c.GetCoordinates():
                z_values.append(p.Z)
        elif isinstance(c, DB.Line):
            counts["Line"] += 1
            z_values.append(c.GetEndPoint(0).Z)
            z_values.append(c.GetEndPoint(1).Z)
        elif isinstance(c, DB.Arc):
            counts["Arc"] += 1
            z_values.append(c.GetEndPoint(0).Z)
            z_values.append(c.GetEndPoint(1).Z)
        else:
            counts["Khác"] += 1

    median_z = median(z_values)
    z_range = (max(z_values) - min(z_values)) if z_values else 0.0

    # --------------------------------------------------------------------------
    # 3. Loại line
    # --------------------------------------------------------------------------
    view_supports_detail = active_view is not None and not active_view.IsTemplate
    line_choices = [Choice('model', "Model Line — tồn tại trong không gian 3D (dùng làm path / profile)")]
    if view_supports_detail:
        line_choices.append(
            Choice('detail', "Detail Line — chỉ hiển thị trong view hiện tại: {}".format(active_view.Name)))
    line_mode = ask(line_choices, "Chọn loại Line cần tạo", "Tiếp tục")

    # --------------------------------------------------------------------------
    # 4. Cao độ
    # --------------------------------------------------------------------------
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
    levels.sort(key=lambda l: l.Elevation)

    if line_mode == 'detail':
        # Detail Line luôn nằm trên mặt phẳng của view
        flatten = True
        flat_z = 0.0
    else:
        z_choices = [
            Choice(('flat', median_z),
                   "Ép phẳng theo cao độ CAD (Z ≈ {:.3f} m)".format(median_z * FEET_TO_M)),
            Choice(('keep', None),
                   "Giữ nguyên 3D từ CAD (chênh cao {:.3f} m)".format(z_range * FEET_TO_M)),
        ]
        for lvl in levels:
            z_choices.append(Choice(('flat', lvl.Elevation),
                                    "Ép phẳng theo Level: {}  ({:.3f} m)".format(
                                        lvl.Name, lvl.Elevation * FEET_TO_M)))
        kind, value = ask(z_choices, "Cao độ (Z) cho các Line", "Tiếp tục")
        flatten = (kind == 'flat')
        flat_z = value if flatten else 0.0

    # --------------------------------------------------------------------------
    # 5. Line Style
    # --------------------------------------------------------------------------
    styles = get_line_styles()
    style_choices = [Choice(None, "Mặc định (không đổi Line Style)")]
    for name, gs in styles:
        style_choices.append(Choice(gs, name))
    line_style = ask(style_choices, "Chọn Line Style", "Tiếp tục")

    # --------------------------------------------------------------------------
    # 6. Cách group
    # --------------------------------------------------------------------------
    group_mode = ask([
        Choice('all', "Gộp tất cả thành 1 Group"),
        Choice('chain', "Mỗi chuỗi đường liên tục thành 1 Group"),
        Choice('none', "Không group — chỉ tạo Line rời"),
    ], "Cách Group kết quả", "Tạo Line")

    group_name = None
    if group_mode != 'none':
        group_name = forms.ask_for_string(
            default="CAD_Lines",
            prompt="Tên Group (sẽ tự thêm hậu tố nếu trùng tên):",
            title="Đặt tên Group")
        if not group_name:
            group_name = "CAD_Lines"

    # --------------------------------------------------------------------------
    # 7. Chuẩn bị hình học
    # --------------------------------------------------------------------------
    # Detail Line: giữ hình học gốc, Revit tự chiếu lên mặt phẳng của view.
    # Model Line: ép phẳng về Z đã chọn, hoặc None để giữ nguyên 3D.
    z_for_explode = None
    if line_mode == 'model' and flatten:
        z_for_explode = flat_z

    out_curves = []
    for c in raw_curves:
        out_curves.extend(explode_curve(c, z_for_explode))

    if not out_curves:
        forms.alert("Sau khi xử lý không còn đường hợp lệ để tạo Line.", exitscript=True)
        return

    chains = build_chains(out_curves, JOIN_TOLERANCE)

    # --------------------------------------------------------------------------
    # 8. Tạo Line
    # --------------------------------------------------------------------------
    created_ids = []
    chain_ids = []
    failed = 0

    with revit.Transaction("CAD to Lines"):
        flat_plane = None
        if line_mode == 'model' and flatten:
            flat_plane = horizontal_sketch_plane(flat_z)

        for chain in chains:
            ids_this_chain = []
            for curve in chain:
                try:
                    ce = create_curve_element(curve, line_mode, flat_plane)
                except Exception as e:
                    logger.debug("Không tạo được line: {}".format(e))
                    failed += 1
                    continue
                if ce is None:
                    failed += 1
                    continue
                if line_style is not None:
                    try:
                        ce.LineStyle = line_style
                    except Exception as e:
                        logger.debug("Không đặt được Line Style: {}".format(e))
                ids_this_chain.append(ce.Id)
                created_ids.append(ce.Id)
            if ids_this_chain:
                chain_ids.append(ids_this_chain)

    if not created_ids:
        forms.alert("Không tạo được Line nào. Kiểm tra lại view hiện tại và hình học CAD.",
                    exitscript=True)
        return

    # --------------------------------------------------------------------------
    # 9. Group
    # --------------------------------------------------------------------------
    groups_made = 0
    group_failed = 0
    if group_mode != 'none':
        batches = [created_ids] if group_mode == 'all' else chain_ids
        with revit.Transaction("Group CAD Lines"):
            for idx, batch in enumerate(batches):
                if not batch:
                    continue
                try:
                    grp = doc.Create.NewGroup(to_id_list(batch))
                except Exception as e:
                    logger.debug("Không group được: {}".format(e))
                    group_failed += 1
                    continue
                if grp is None:
                    group_failed += 1
                    continue
                groups_made += 1
                label = group_name if len(batches) == 1 else "{}_{:03d}".format(group_name, idx + 1)
                for attempt in range(20):
                    try:
                        grp.GroupType.Name = label if attempt == 0 else "{}_{}".format(label, attempt)
                        break
                    except Exception:
                        continue

    # --------------------------------------------------------------------------
    # 10. Chọn kết quả
    # --------------------------------------------------------------------------
    try:
        uidoc.Selection.SetElementIds(to_id_list(created_ids))
    except Exception as e:
        logger.debug("Không chọn được kết quả: {}".format(e))

    # --------------------------------------------------------------------------
    # 11. Báo cáo
    # --------------------------------------------------------------------------
    if line_mode == 'detail':
        z_text = "theo mặt phẳng view (Detail Line)"
    elif flatten:
        z_text = "ép phẳng tại Z = {:.3f} m".format(flat_z * FEET_TO_M)
    else:
        z_text = "giữ nguyên 3D từ CAD"

    summary = (
        "Kết quả chuyển đổi CAD → Lines:\n\n"
        "• Import CAD đã xử lý: {}\n"
        "• Đường thô bóc tách: Line = {}, Arc = {}, PolyLine = {}, Khác = {}\n"
        "• Đoạn sau xử lý: {}\n"
        "• Chuỗi liên tục: {}\n"
        "• Line tạo thành công: {} ({})\n"
        "• Line lỗi: {}\n"
        "• Group tạo được: {} (lỗi: {})\n\n"
        "Cao độ: {}"
    ).format(
        len(targets),
        counts["Line"], counts["Arc"], counts["PolyLine"], counts["Khác"],
        len(out_curves),
        len(chains),
        len(created_ids), "Detail Line" if line_mode == 'detail' else "Model Line",
        failed,
        groups_made, group_failed,
        z_text)

    forms.alert(summary, title="Hoàn tất")


if __name__ == '__main__':
    main()
