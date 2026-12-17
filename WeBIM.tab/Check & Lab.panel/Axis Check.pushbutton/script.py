# -*- coding: utf-8 -*-
"""Bật / Tắt hiển thị TẠM THỜI hướng trục X (Đỏ), Y (Xanh lá), Z (Xanh dương) trong View hiện hành."""

__title__ = "Axis\nCheck"
__doc__ = u"""BẬT / TẮT hiển thị màu theo trục (TẠM THỜI) trong View hiện hành:
- Trục X: Đỏ  |  Trục Y: Xanh lá  |  Trục Z: Xanh dương
- Nét / cạnh lệch trục: không tô màu -> dễ nhận ra.

Bấm lần 1: BẬT.  Bấm lần 2: TẮT.
Chỉ là lớp hiển thị tạm (DirectContext3D): KHÔNG tạo đối tượng, KHÔNG Transaction,
KHÔNG ghi gì vào model. Tắt Revit / đóng file là tự mất."""

# Giữ engine sống để Revit còn gọi được server vẽ sau khi script kết thúc
__persistentengine__ = True

import math

from Autodesk.Revit.DB import (
    BooleanOperationsUtils,
    ColorWithTransparency,
    CurveElement,
    FilteredElementCollector,
    GeometryElement,
    GeometryInstance,
    Grid,
    Line,
    Options,
    Outline,
    PlanViewPlane,
    Plane,
    ReferencePlane,
    RevitLinkInstance,
    Solid,
    View,
    View3D,
    ViewPlan,
    ViewSection,
    XYZ,
)
from Autodesk.Revit.DB.ExternalService import ExternalServiceRegistry, ExternalServices
from Autodesk.Revit.DB.DirectContext3D import DrawContext
from System import Guid
from pyrevit import forms
from pyrevit.revit import dc3dserver

# ---------------- CẤU HÌNH ----------------
SERVER_GUID = Guid("6f1c2a3e-8b4d-4c55-9a7e-0e5b1d2c3a41")  # cố định -> nhận biết trạng thái BẬT/TẮT
FP_EPS = 1e-9             # CHỈ khử sai số số thực của máy (= 0.00000006°, lệch 0.001mm trên 1km), KHÔNG phải dung sai thiết kế
MAX_EDGES_PER_ELEM = 1500
OVERLAY_EPS = 0.003       # ft (~1mm), khoảng đặt lớp overlay trước mặt cắt / hình khối
COLORS = {
    "X": ColorWithTransparency(255, 25, 25, 0),    # Đỏ
    "Y": ColorWithTransparency(0, 190, 40, 0),     # Xanh lá
    "Z": ColorWithTransparency(0, 100, 255, 0),    # Xanh dương
}
# ------------------------------------------


def classify(direction):
    """Trả về 'X' / 'Y' / 'Z' nếu nét song song TUYỆT ĐỐI với trục, ngược lại None.
    So sánh trực tiếp thành phần vector (không quy đổi góc, không dung sai thiết kế):
    chỉ bỏ qua sai số làm tròn số thực của máy tính, ví dụ cos(90°) = 6e-17."""
    try:
        d = direction.Normalize()
    except Exception:
        return None
    x, y, z = abs(d.X), abs(d.Y), abs(d.Z)
    if y <= FP_EPS and z <= FP_EPS:
        return "X"
    if x <= FP_EPS and z <= FP_EPS:
        return "Y"
    if x <= FP_EPS and y <= FP_EPS:
        return "Z"
    return None


# ---------------- THU THẬP NÉT ----------------
def standalone_line(el):
    """Lines / Grids / Ref Planes -> (True, Line hoặc None). Đối tượng khác -> (False, None)."""
    try:
        if isinstance(el, CurveElement):
            c = el.GeometryCurve
            return True, (c if isinstance(c, Line) else None)
        if isinstance(el, Grid):
            c = el.Curve
            return True, (c if isinstance(c, Line) else None)
        if isinstance(el, ReferencePlane):
            p0, p1 = el.BubbleEnd, el.FreeEnd
            return True, (Line.CreateBound(p0, p1) if p0.DistanceTo(p1) > 0.001 else None)
    except Exception:
        return True, None
    return False, None


def clip_solid(solid, clip_plane):
    """Cắt khối tại mặt cắt của View, giữ phần NẰM SAU mặt cắt (phần nhìn thấy).
    Khối kết quả có mặt tại mặt cắt -> các cạnh của mặt đó chính là NÉT CẮT."""
    if clip_plane is None:
        return solid
    try:
        if solid.Volume <= 1e-9:
            return solid
        return BooleanOperationsUtils.CutWithHalfSpace(solid, clip_plane)  # None nếu nằm hết phía trước
    except Exception:
        return solid


def collect_geom_lines(geom, out, clip_plane=None):
    if geom is None:
        return
    for g in geom:
        if len(out) >= MAX_EDGES_PER_ELEM:
            return
        try:
            if isinstance(g, Solid):
                s = clip_solid(g, clip_plane)
                if s is None:
                    continue
                for edge in s.Edges:
                    c = edge.AsCurve()
                    if isinstance(c, Line) and c.Length > 0.003:
                        out.append(c)
            elif isinstance(g, Line):
                if g.Length > 0.003:
                    out.append(g)
            elif isinstance(g, GeometryInstance):
                collect_geom_lines(g.GetInstanceGeometry(), out, clip_plane)
            elif isinstance(g, GeometryElement):
                collect_geom_lines(g, out, clip_plane)
        except Exception:
            pass


def view_clip_plane(doc, view):
    """Mặt cắt của View (Cut Plane mặt bằng / mặt phẳng cắt của Section), pháp tuyến hướng vào phần nhìn thấy."""
    try:
        vd = view.ViewDirection.Normalize()
        if isinstance(view, ViewPlan):
            cz = plan_cut_z(doc, view)
            if cz is not None:
                return Plane.CreateByNormalAndOrigin(vd.Negate(), XYZ(0, 0, cz))
        elif isinstance(view, ViewSection):
            return Plane.CreateByNormalAndOrigin(vd.Negate(), view.Origin)
    except Exception:
        pass
    return None


def plan_cut_z(doc, view):
    try:
        vr = view.GetViewRange()
        return doc.GetElement(vr.GetLevelId(PlanViewPlane.CutPlane)).Elevation \
            + vr.GetOffset(PlanViewPlane.CutPlane)
    except Exception:
        try:
            return view.GenLevel.Elevation + 4.0
        except Exception:
            return None


def overlay_plane_offset(doc, view, vd, raw):
    """Tính mặt phẳng OVERLAY (vuông góc hướng nhìn, nằm TRƯỚC mọi hình khối) -> d = dot(P, vd).
    Mọi nét được chiếu thẳng lên mặt phẳng này nên luôn nổi lên trên, không bị khối che.
    Trả về None nếu không thể chiếu (View 3D phối cảnh / có Section Box)."""
    if isinstance(view, ViewPlan):
        cz = plan_cut_z(doc, view)
        if cz is None:
            return None
        # Ngay TRƯỚC Cut Plane (phía người nhìn) -> không bị mặt cắt (poché) của khối che nét cắt
        return XYZ(0, 0, cz).DotProduct(vd) + OVERLAY_EPS

    if not raw:
        return None
    max_dot = max(max(ln.GetEndPoint(0).DotProduct(vd), ln.GetEndPoint(1).DotProduct(vd))
                  for ln, _ in raw)

    if isinstance(view, ViewSection):
        # Ngay TRƯỚC mặt phẳng cắt -> nét cắt không bị mặt cắt của khối che
        return max(view.Origin.DotProduct(vd), max_dot) + OVERLAY_EPS

    if isinstance(view, View3D):
        if view.IsPerspective or view.IsSectionBoxActive:
            return None
        return max_dot + OVERLAY_EPS
    return None


def build_edges(doc, view):
    """Trả về list dc3dserver.Edge đã tô màu (dạng overlay) + thống kê số nét theo trục."""
    opts = Options()
    opts.View = view
    clip_plane = view_clip_plane(doc, view)

    raw = []  # (Line, axis)
    for el in FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType():
        if isinstance(el, (View, RevitLinkInstance)) or el.Category is None:
            continue
        is_line, crv = standalone_line(el)
        if is_line:
            if crv is not None and crv.Length > 0.001:
                ax = classify(crv.Direction)
                if ax:
                    raw.append((crv, ax))
            continue
        lines = []
        try:
            collect_geom_lines(el.get_Geometry(opts), lines, clip_plane)
        except Exception:
            continue
        for ln in lines:
            ax = classify(ln.Direction)
            if ax:
                raw.append((ln, ax))

    vd = view.ViewDirection.Normalize()   # hướng từ mô hình về phía người nhìn
    d = overlay_plane_offset(doc, view, vd, raw)

    if d is not None:
        def place(p):  # chiếu thẳng lên mặt phẳng overlay -> vị trí trên màn hình không đổi
            return p.Subtract(vd.Multiply(p.DotProduct(vd) - d))
    else:
        shift = vd.Multiply(0.003)  # 3D phối cảnh / Section Box: chỉ nổi nhẹ về phía camera

        def place(p):
            return p.Add(shift)

    edges, seen = [], set()
    counts = {"X": 0, "Y": 0, "Z": 0}
    for ln, ax in raw:
        try:
            p0, p1 = place(ln.GetEndPoint(0)), place(ln.GetEndPoint(1))
            if p0.DistanceTo(p1) <= 0.003:
                continue
            k0 = (round(p0.X, 3), round(p0.Y, 3), round(p0.Z, 3))
            k1 = (round(p1.X, 3), round(p1.Y, 3), round(p1.Z, 3))
            key = (k0, k1) if k0 <= k1 else (k1, k0)
            if key in seen:
                continue
            seen.add(key)
            edges.append(dc3dserver.Edge(p0, p1, COLORS[ax]))
            counts[ax] += 1
        except Exception:
            pass
    return edges, counts


# ---------------- SERVER VẼ TẠM ----------------
class AxisServer(dc3dserver.Server):
    """Chỉ vẽ nét màu, chỉ trong View đã bật, ở mọi kiểu hiển thị (kể cả Shaded)."""

    def __init__(self, uidoc, view, edges):
        self._doc = uidoc.Document
        self._view_id = view.Id
        self._outline = None
        dc3dserver.Server.__init__(
            self, guid=SERVER_GUID, uidoc=uidoc,
            name="WeBIM Axis Check", description="Temporary X/Y/Z axis display",
            vendor_id="WeBIM", register=False,
        )
        self.meshes = [dc3dserver.Mesh(edges, [])]
        pts = [e.a for e in edges] + [e.b for e in edges]
        if len(pts) > 1:
            self._outline = Outline(pts[0], pts[1])
            for p in pts[2:]:
                self._outline.AddPoint(p)
        self.add_server()

    def CanExecute(self, view):
        try:
            return view.Id == self._view_id and view.Document.Equals(self._doc)
        except Exception:
            return False

    def GetBoundingBox(self, view):
        return self._outline

    def UseInTransparentPass(self, view):
        return False

    def RenderScene(self, view, display_style):
        try:
            if DrawContext.IsTransparentPass() or not self.meshes:
                return
            if self._line_buffer is None or not self._line_buffer.is_valid(display_style):
                self._line_buffer = dc3dserver.Buffer.build_edge_buffer(display_style, self.meshes)
            if self._line_buffer is not None:
                self._line_buffer.flush()
        except Exception:
            pass


def get_service():
    return ExternalServiceRegistry.GetService(
        ExternalServices.BuiltInExternalServices.DirectContext3DService
    )


def main():
    uidoc = __revit__.ActiveUIDocument
    if uidoc is None:
        return
    doc = uidoc.Document
    view = doc.ActiveView

    # Đang BẬT -> TẮT
    service = get_service()
    if service.IsRegisteredServerId(SERVER_GUID):
        service.RemoveServer(SERVER_GUID)
        uidoc.RefreshActiveView()
        return

    # Đang TẮT -> BẬT
    if not isinstance(view, (ViewPlan, View3D, ViewSection)) or view.IsTemplate:
        forms.alert(u"Chỉ hỗ trợ Mặt bằng, Mặt cắt / Mặt đứng và View 3D.", title="Axis Check")
        return

    edges, counts = build_edges(doc, view)
    if not edges:
        forms.alert(u"Không tìm thấy nét / cạnh nào song song trục X, Y, Z trong View.",
                    title="Axis Check")
        return

    AxisServer(uidoc, view, edges)
    uidoc.RefreshActiveView()


if __name__ == "__main__":
    main()
