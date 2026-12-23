# -*- coding: utf-8 -*-
"""Rải family cọc theo đường bao (outline) trong file CAD đã Import/Link.

Cách sử dụng:
1. Chọn sẵn một Import CAD rồi chạy tool (hoặc chạy tool rồi chọn từ danh sách).
2. Pick một đường bất kỳ thuộc layer chứa đường bao cọc -> tool lấy tên layer đó.
3. Hộp thoại mở ra: chọn FAMILY cọc cho đường bao CHỮ NHẬT và cho đường bao TRÒN
   (chỉ chọn family, không chọn type), chọn tham số Width / Length / Đường kính,
   Level và mức làm tròn. Bảng phân loại cho phép bỏ tick những kích thước lạ
   nằm chung layer nhưng không phải cọc.
   Tick "Ghi nhớ Level này làm mặc định" để các lần chạy sau tự chọn sẵn Level đó;
   bỏ tick rồi bấm Rải cọc sẽ xóa mặc định, quay lại lấy Level của view hiện hành.
4. Tool tự tính kích thước từng đường bao và TẠO TYPE MỚI cho từng kích thước
   (Duplicate từ Type mẫu của family, đặt tên theo kích thước), rồi đặt cọc đúng tâm
   và đúng góc xoay của từng đường bao. Type sẵn có của family không bị sửa.

Ghi chú:
- Đường bao chữ nhật: dùng hình chữ nhật bao nhỏ nhất (min-area bounding rectangle) nên
  vẫn đúng khi polyline có đỉnh thừa hoặc nằm nghiêng.
- Đường bao tròn: nhận diện cả trường hợp vẽ bằng cung tròn (Circle/Arc) lẫn vẽ bằng
  polyline nhiều cạnh có các đỉnh cách đều tâm.
- Các chuỗi hở (không khép kín) và đường bao không phải chữ nhật/tròn sẽ bị bỏ qua,
  có báo lại số lượng ở bảng tổng kết.
"""

from __future__ import print_function, division

__title__ = 'CAD to\nPile'

import os
import math

from pyrevit import revit, DB, forms, script

from System.Collections.Generic import List
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException

doc = revit.doc
uidoc = revit.uidoc
active_view = doc.ActiveView
logger = script.get_logger()

# ------------------------------------------------------------------------------
# HẰNG SỐ (đơn vị nội bộ Revit = feet)
# ------------------------------------------------------------------------------
FEET_TO_MM = 304.8
MM_TO_FEET = 1.0 / 304.8

JOIN_TOLERANCE = 0.01        # dung sai nối đầu-cuối giữa các đoạn (~3 mm)
CLOSE_TOLERANCE = 0.02       # dung sai coi chuỗi là khép kín (~6 mm)
MIN_SEGMENT_LENGTH = 0.001   # bỏ qua đoạn quá ngắn (~0.3 mm)
CIRCLE_TOLERANCE = 0.01      # dung sai gom cung tròn cùng tâm / cùng bán kính
MIN_SIZE = 0.01              # bỏ qua đường bao nhỏ hơn ~3 mm
RECT_FILL_RATIO = 0.90       # diện tích thực / diện tích hình bao -> mới coi là chữ nhật
MIN_CIRCLE_SIDES = 12        # số đỉnh tối thiểu để coi polyline là hình tròn

WIDTH_KEYWORDS = ['width', 'chiều rộng', 'chieu rong', 'rộng', 'rong', 'w', 'b']
LENGTH_KEYWORDS = ['length', 'chiều dài', 'chieu dai', 'dài', 'dai', 'depth', 'l', 'h']
DIA_KEYWORDS = ['diameter', 'đường kính', 'duong kinh', 'dk', 'radius', 'bán kính', 'ban kinh', 'd']

ROUND_OPTIONS = [
    ('Không làm tròn', 0.0),
    ('1 mm', 1.0),
    ('5 mm', 5.0),
    ('10 mm', 10.0),
    ('25 mm', 25.0),
    ('50 mm', 50.0),
    ('100 mm', 100.0),
]

CIRC_MODES = [
    ('Đường kính (D)', 'diameter'),
    ('Bán kính (R)', 'radius'),
]

# Mục chọn trong combo Length khi family cọc vuông chỉ có duy nhất 1 thông số kích thước
NO_PARAM = u'— Không dùng (family chỉ có 1 thông số) —'


# ------------------------------------------------------------------------------
# TIỆN ÍCH
# ------------------------------------------------------------------------------
def to_id_list(ids):
    out = List[DB.ElementId]()
    for eid in ids:
        out.Add(eid)
    return out


def unwrap(x):
    if isinstance(x, forms.TemplateListItem):
        return x.item
    return x


def fmt_mm(value_ft):
    return "{:.0f}".format(value_ft * FEET_TO_MM)


def round_to(value_ft, step_mm):
    """Làm tròn một kích thước (feet) về bội số step_mm."""
    if step_mm <= 0:
        return value_ft
    step_ft = step_mm * MM_TO_FEET
    return round(value_ft / step_ft) * step_ft


def get_default_level_name():
    """Tên Level mặc định đã ghi nhớ từ lần chạy trước (None nếu chưa đặt)."""
    try:
        cfg = script.get_config()
        name = cfg.get_option('default_level_name', '')
        # pyRevit có thể trả về chuỗi 'None' khi giá trị đã bị xóa
        if not name or name == 'None':
            return None
        return name
    except Exception as e:
        logger.debug("Không đọc được config: {}".format(e))
        return None


def save_default_level_name(name):
    try:
        cfg = script.get_config()
        cfg.default_level_name = name or ''
        script.save_config()
        return True
    except Exception as e:
        logger.debug("Không lưu được config: {}".format(e))
        return False


def get_import_instances():
    return list(DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance).ToElements())


def import_display_name(inst):
    name = "Import CAD"
    try:
        cad_type = doc.GetElement(inst.GetTypeId())
        if cad_type:
            name = cad_type.Name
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
        return import_display_name(self.item)


class SingleElementFilter(ISelectionFilter):
    """Chỉ cho phép pick trên đúng ImportInstance đã chọn."""

    def __init__(self, element_id):
        self._id = element_id.IntegerValue

    def AllowElement(self, element):
        try:
            return element.Id.IntegerValue == self._id
        except Exception:
            return False

    def AllowReference(self, reference, point):
        return True


# ------------------------------------------------------------------------------
# BÓC TÁCH HÌNH HỌC + LAYER TỪ CAD
# ------------------------------------------------------------------------------
def geometry_options():
    opts = DB.Options()
    opts.ComputeReferences = True
    opts.IncludeNonVisibleObjects = True
    opts.DetailLevel = DB.ViewDetailLevel.Fine
    return opts


def layer_of(geom_obj):
    """Tên layer CAD của một đối tượng hình học (qua GraphicsStyle)."""
    try:
        gs_id = geom_obj.GraphicsStyleId
        if gs_id is None or gs_id == DB.ElementId.InvalidElementId:
            return None
        gs = doc.GetElement(gs_id)
        if gs is None or gs.GraphicsStyleCategory is None:
            return None
        return gs.GraphicsStyleCategory.Name
    except Exception:
        return None


def collect_geometry(geom_elem, out):
    """Thu thập mọi Curve / PolyLine (đã về tọa độ model) của Import CAD."""
    if geom_elem is None:
        return
    for obj in geom_elem:
        if isinstance(obj, DB.GeometryInstance):
            collect_geometry(obj.GetInstanceGeometry(), out)
        elif isinstance(obj, DB.Curve) or isinstance(obj, DB.PolyLine):
            out.append(obj)


def available_layers(geom_objects):
    names = set()
    for obj in geom_objects:
        name = layer_of(obj)
        if name:
            names.add(name)
    return sorted(names)


# ------------------------------------------------------------------------------
# CHUYỂN HÌNH HỌC CAD THÀNH CÁC ĐOẠN CƠ BẢN
# ------------------------------------------------------------------------------
def _line(a, b):
    if a.DistanceTo(b) < MIN_SEGMENT_LENGTH:
        return None
    try:
        return DB.Line.CreateBound(a, b)
    except Exception:
        return None


def to_basic_curves(geom_obj):
    """Trả về list Line / Arc từ một đối tượng hình học CAD."""
    out = []

    if isinstance(geom_obj, DB.PolyLine):
        pts = geom_obj.GetCoordinates()
        for i in range(len(pts) - 1):
            ln = _line(pts[i], pts[i + 1])
            if ln is not None:
                out.append(ln)
        return out

    if isinstance(geom_obj, DB.Line):
        ln = _line(geom_obj.GetEndPoint(0), geom_obj.GetEndPoint(1))
        return [ln] if ln is not None else []

    if isinstance(geom_obj, DB.Arc):
        return [geom_obj]

    # Spline / Ellipse / NurbSpline... -> tessellate thành đoạn thẳng
    try:
        pts = geom_obj.Tessellate()
    except Exception:
        return out
    for i in range(len(pts) - 1):
        ln = _line(pts[i], pts[i + 1])
        if ln is not None:
            out.append(ln)
    return out


def curve_points(curve):
    """Danh sách điểm (XYZ) mô tả curve, dùng để dựng hình bao."""
    if isinstance(curve, DB.Line):
        return [curve.GetEndPoint(0), curve.GetEndPoint(1)]
    try:
        return list(curve.Tessellate())
    except Exception:
        return [curve.GetEndPoint(0), curve.GetEndPoint(1)]


def is_full_circle(curve):
    """Cung tròn khép kín (hình tròn CAD) -> hai đầu trùng nhau."""
    if not isinstance(curve, DB.Arc):
        return False
    try:
        if not curve.IsBound:
            return True
        return curve.GetEndPoint(0).DistanceTo(curve.GetEndPoint(1)) < JOIN_TOLERANCE
    except Exception:
        return False


# ------------------------------------------------------------------------------
# NỐI CÁC ĐOẠN THÀNH CHUỖI (so khớp đầu-cuối theo mặt bằng XY)
# ------------------------------------------------------------------------------
def dist2d(a, b):
    return math.sqrt((a.X - b.X) ** 2 + (a.Y - b.Y) ** 2)


def build_chains(curves, tol):
    segs = [[c.GetEndPoint(0), c.GetEndPoint(1), c, False] for c in curves]
    chains = []

    def find_next(pt, from_end, skip_index):
        for j in range(len(segs)):
            if segs[j][3] or j == skip_index:
                continue
            if dist2d(segs[j][from_end], pt) < tol:
                return j, False
            if dist2d(segs[j][1 - from_end], pt) < tol:
                return j, True
        return None

    for i in range(len(segs)):
        if segs[i][3]:
            continue
        segs[i][3] = True
        chain = [segs[i][2]]
        head = segs[i][0]
        tail = segs[i][1]

        if dist2d(tail, head) < tol:      # bản thân đoạn đã khép kín
            chains.append(chain)
            continue

        while True:                       # nối tiếp về phía trước
            hit = find_next(tail, 0, i)
            if hit is None:
                break
            j, rev = hit
            segs[j][3] = True
            c = segs[j][2]
            if rev:
                c = c.CreateReversed()
            chain.append(c)
            tail = c.GetEndPoint(1)
            if dist2d(tail, head) < tol:  # đã khép kín
                break

        if dist2d(tail, head) >= tol:
            while True:                   # nối tiếp về phía sau
                hit = find_next(head, 1, i)
                if hit is None:
                    break
                j, rev = hit
                segs[j][3] = True
                c = segs[j][2]
                if rev:
                    c = c.CreateReversed()
                chain.insert(0, c)
                head = c.GetEndPoint(0)
                if dist2d(tail, head) < tol:
                    break

        chains.append(chain)
    return chains


def chain_is_closed(chain):
    if len(chain) == 1 and is_full_circle(chain[0]):
        return True
    head = chain[0].GetEndPoint(0)
    tail = chain[-1].GetEndPoint(1)
    return dist2d(head, tail) < CLOSE_TOLERANCE


# ------------------------------------------------------------------------------
# NHẬN DIỆN HÌNH DẠNG ĐƯỜNG BAO
# ------------------------------------------------------------------------------
def as_circle(chain):
    """Nếu chuỗi là hình tròn -> (center XYZ, radius). Ngược lại None."""
    if not chain:
        return None
    centers = []
    radii = []
    for c in chain:
        if not isinstance(c, DB.Arc):
            return None
        try:
            centers.append(c.Center)
            radii.append(c.Radius)
        except Exception:
            return None

    c0 = centers[0]
    r0 = radii[0]
    for c, r in zip(centers, radii):
        if dist2d(c, c0) > CIRCLE_TOLERANCE:
            return None
        if abs(r - r0) > CIRCLE_TOLERANCE:
            return None

    # Cung hở (không phải hình tròn đầy đủ) thì bỏ qua
    if len(chain) == 1 and not is_full_circle(chain[0]):
        return None

    return c0, r0


def as_polyline_circle(chain):
    """Hình tròn được vẽ bằng polyline nhiều cạnh -> (center XYZ, radius). Ngược lại None."""
    pts = []
    z_values = []
    for c in chain:
        if not isinstance(c, DB.Line):
            return None
        p = c.GetEndPoint(0)
        pts.append((p.X, p.Y))
        z_values.append(p.Z)

    if len(pts) < MIN_CIRCLE_SIDES:
        return None

    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    radii = [math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2) for p in pts]
    mean_r = sum(radii) / len(radii)
    if mean_r < MIN_SIZE:
        return None

    # Mọi đỉnh phải gần như cách đều tâm
    tol = max(CIRCLE_TOLERANCE, mean_r * 0.02)
    for r in radii:
        if abs(r - mean_r) > tol:
            return None

    # Đỉnh polyline nằm trên đường tròn -> bán kính trung bình chính là bán kính cọc
    z = sum(z_values) / len(z_values)
    return DB.XYZ(cx, cy, z), mean_r


def convex_hull(points):
    """Andrew monotone chain. points = list (x, y). Trả về hull ngược chiều kim đồng hồ."""
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)

    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)

    return lower[:-1] + upper[:-1]


def min_area_rect(points):
    """Hình chữ nhật bao nhỏ nhất (rotating calipers).

    Trả về (cx, cy, du, dv, angle_u) với du là cạnh theo hướng angle_u.
    """
    hull = convex_hull(points)
    if len(hull) < 3:
        return None

    best = None
    n = len(hull)
    for i in range(n):
        x1, y1 = hull[i]
        x2, y2 = hull[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        edge_len = math.sqrt(dx * dx + dy * dy)
        if edge_len < 1e-9:
            continue
        ux, uy = dx / edge_len, dy / edge_len
        vx, vy = -uy, ux

        us = [p[0] * ux + p[1] * uy for p in hull]
        vs = [p[0] * vx + p[1] * vy for p in hull]
        umin, umax = min(us), max(us)
        vmin, vmax = min(vs), max(vs)
        area = (umax - umin) * (vmax - vmin)

        if best is None or area < best[0]:
            cu = (umin + umax) / 2.0
            cv = (vmin + vmax) / 2.0
            cx = cu * ux + cv * vx
            cy = cu * uy + cv * vy
            best = (area, cx, cy, umax - umin, vmax - vmin, math.atan2(uy, ux))

    if best is None:
        return None
    return best[1], best[2], best[3], best[4], best[5]


def polygon_area(points):
    """Diện tích đa giác kín (công thức shoelace), luôn dương."""
    n = len(points)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def as_rectangle(chain):
    """Hình chữ nhật bao của chuỗi -> (center XYZ, width, length, angle).

    width  = cạnh ngắn, nằm theo hướng `angle`
    length = cạnh dài,  nằm vuông góc với `angle`

    Trả về None nếu đường bao không thực sự là chữ nhật (hình L, đa giác...).
    """
    pts2d = []
    z_values = []
    for c in chain:
        for p in curve_points(c):
            pts2d.append((p.X, p.Y))
            z_values.append(p.Z)

    rect = min_area_rect(pts2d)
    if rect is None:
        return None

    cx, cy, du, dv, angle_u = rect

    # Đường bao chỉ được coi là chữ nhật khi diện tích thực lấp gần kín hình bao
    box_area = du * dv
    if box_area <= 0:
        return None
    if polygon_area(pts2d) / box_area < RECT_FILL_RATIO:
        return None

    if du <= dv:
        width, length, angle = du, dv, angle_u
    else:
        width, length, angle = dv, du, angle_u + math.pi / 2.0

    # Đưa góc về [0, pi) cho gọn
    while angle < 0:
        angle += math.pi
    while angle >= math.pi:
        angle -= math.pi

    z = sum(z_values) / len(z_values) if z_values else 0.0
    return DB.XYZ(cx, cy, z), width, length, angle


# ------------------------------------------------------------------------------
# FAMILY / THAM SỐ
# ------------------------------------------------------------------------------
def get_families():
    """Danh sách Family (không phải Type), kèm Type mẫu dùng để nhân bản.

    Trả về list (label, base_symbol) với label dạng 'Category : Family'.
    Type mẫu là Type đầu tiên theo thứ tự tên — mọi Type cọc sẽ được Duplicate từ nó,
    nên các tham số khác (vật liệu, chiều sâu cọc, thép...) được kế thừa từ Type này.
    """
    symbols = DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).ToElements()
    by_family = {}
    for sym in symbols:
        try:
            fam = sym.Family
            if fam is None or fam.IsInPlace:
                continue
            cat = sym.Category
            cat_name = cat.Name if cat is not None else "?"
            label = "{} : {}".format(cat_name, fam.Name)
            by_family.setdefault(label, []).append(sym)
        except Exception:
            continue

    out = []
    for label in sorted(by_family):
        syms = sorted(by_family[label], key=lambda s: DB.Element.Name.GetValue(s))
        out.append((label, syms[0]))
    return out


def base_type_name(symbol):
    try:
        return DB.Element.Name.GetValue(symbol)
    except Exception:
        return "?"


def double_param_names(symbol):
    """Tên các tham số kiểu Double (kích thước) của Type và của Instance cùng family."""
    names = set()

    for p in symbol.Parameters:
        try:
            if p.StorageType == DB.StorageType.Double and not p.IsReadOnly:
                names.add(p.Definition.Name)
        except Exception:
            continue

    # Lấy thêm tham số Instance từ một instance sẵn có của family (nếu có)
    try:
        collector = DB.FilteredElementCollector(doc) \
            .OfClass(DB.FamilyInstance) \
            .WhereElementIsNotElementType()
        for inst in collector:
            if inst.GetTypeId() != symbol.Id:
                continue
            for p in inst.Parameters:
                try:
                    if p.StorageType == DB.StorageType.Double and not p.IsReadOnly:
                        names.add(p.Definition.Name)
                except Exception:
                    continue
            break
    except Exception:
        pass

    return sorted(names)


def guess_param(names, keywords):
    """Đoán tên tham số theo từ khóa (ưu tiên khớp chính xác, rồi khớp chứa)."""
    lowered = [(n, n.strip().lower()) for n in names]
    for kw in keywords:
        for original, low in lowered:
            if low == kw:
                return original
    for kw in keywords:
        if len(kw) <= 2:
            continue
        for original, low in lowered:
            if kw in low:
                return original
    return None


def symbol_has_param(symbol, name):
    try:
        return symbol.LookupParameter(name) is not None
    except Exception:
        return False


def set_length_param(element, name, value_ft):
    """Gán giá trị (feet) cho tham số độ dài. Trả về True nếu thành công."""
    if not name:
        return False
    try:
        p = element.LookupParameter(name)
        if p is None or p.IsReadOnly or p.StorageType != DB.StorageType.Double:
            return False
        p.Set(value_ft)
        return True
    except Exception as e:
        logger.debug("Không gán được tham số {}: {}".format(name, e))
        return False


def param_value(element, name):
    try:
        p = element.LookupParameter(name)
        if p is None or p.StorageType != DB.StorageType.Double:
            return None
        return p.AsDouble()
    except Exception:
        return None


def unique_type_name(family, base_name):
    existing = set()
    try:
        for sid in family.GetFamilySymbolIds():
            sym = doc.GetElement(sid)
            if sym is not None:
                existing.add(DB.Element.Name.GetValue(sym))
    except Exception:
        pass
    if base_name not in existing:
        return base_name
    for i in range(1, 200):
        candidate = "{} ({})".format(base_name, i)
        if candidate not in existing:
            return candidate
    return "{} ({})".format(base_name, id(family))


class SymbolResolver(object):
    """Tìm/nhân bản FamilySymbol khớp với bộ kích thước yêu cầu.

    - Tham số là Type Parameter -> mỗi kích thước trong CAD sinh ra một Type riêng,
      Duplicate từ Type mẫu của family và đặt tên theo kích thước.
      Nếu family đã sẵn có Type đúng kích thước đó thì dùng lại, không tạo trùng.
    - Tham số là Instance Parameter -> dùng Type mẫu, gán kích thước trên từng instance.
    """

    def __init__(self, base_symbol, param_names, name_pattern):
        self.base_symbol = base_symbol
        self.param_names = [n for n in param_names if n]
        self.name_pattern = name_pattern
        self.type_driven = all(symbol_has_param(base_symbol, n) for n in self.param_names) \
            and len(self.param_names) > 0
        self._cache = {}
        self.created_types = []
        self.reused_types = []
        self.failed_types = []

    def _matches(self, symbol, values):
        for name, value in zip(self.param_names, values):
            current = param_value(symbol, name)
            if current is None:
                return False
            if abs(current - value) > 1e-6:
                return False
        return True

    def resolve(self, values):
        """values = list giá trị (feet) theo thứ tự param_names -> FamilySymbol."""
        if not self.type_driven:
            return self.base_symbol

        key = tuple(round(v, 8) for v in values)
        if key in self._cache:
            return self._cache[key]

        family = self.base_symbol.Family

        # 1. Family đã sẵn có Type đúng kích thước này thì dùng lại, không tạo trùng
        try:
            for sid in family.GetFamilySymbolIds():
                sym = doc.GetElement(sid)
                if sym is not None and self._matches(sym, values):
                    self._cache[key] = sym
                    self.reused_types.append(base_type_name(sym))
                    return sym
        except Exception:
            pass

        # 2. Nhân bản Type mới theo đúng kích thước đọc từ CAD
        label = self.name_pattern.format(*[fmt_mm(v) for v in values])
        new_name = unique_type_name(family, "{} {}".format(family.Name, label))
        try:
            new_sym = self.base_symbol.Duplicate(new_name)
        except Exception as e:
            logger.debug("Không Duplicate được Type: {}".format(e))
            self.failed_types.append(new_name)
            self._cache[key] = self.base_symbol
            return self.base_symbol

        for name, value in zip(self.param_names, values):
            if not set_length_param(new_sym, name, value):
                self.failed_types.append(u"{} (không gán được '{}')".format(new_name, name))

        self.created_types.append(new_name)
        self._cache[key] = new_sym
        return new_sym


def structural_type_of(symbol):
    from Autodesk.Revit.DB.Structure import StructuralType
    try:
        bic = symbol.Category.Id.IntegerValue
    except Exception:
        return StructuralType.NonStructural
    if bic == int(DB.BuiltInCategory.OST_StructuralFoundation):
        return StructuralType.Footing
    if bic == int(DB.BuiltInCategory.OST_StructuralColumns):
        return StructuralType.Column
    if bic == int(DB.BuiltInCategory.OST_StructuralFraming):
        return StructuralType.Beam
    return StructuralType.NonStructural


def place_instance(symbol, point, level):
    """Đặt family theo điểm, thử lần lượt các overload phù hợp."""
    from Autodesk.Revit.DB.Structure import StructuralType

    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()

    stype = structural_type_of(symbol)
    pt = DB.XYZ(point.X, point.Y, level.Elevation if level else point.Z)

    attempts = []
    if level is not None:
        attempts.append(lambda: doc.Create.NewFamilyInstance(pt, symbol, level, stype))
    attempts.append(lambda: doc.Create.NewFamilyInstance(pt, symbol, stype))
    if level is not None:
        attempts.append(
            lambda: doc.Create.NewFamilyInstance(pt, symbol, level, StructuralType.NonStructural))

    last_error = None
    for attempt in attempts:
        try:
            inst = attempt()
            if inst is not None:
                return inst
        except Exception as e:
            last_error = e
    if last_error is not None:
        logger.debug("Không đặt được family: {}".format(last_error))
    return None


def visibility_warnings(instances, level):
    """Lý do khiến cọc đã tạo nhưng không nhìn thấy trong view hiện hành."""
    notes = []
    if not instances or active_view is None:
        return notes

    # 1. Category của family có đang bị tắt trong view không?
    seen_cats = {}
    for inst in instances:
        try:
            cat = inst.Category
            if cat is not None:
                seen_cats[cat.Id.IntegerValue] = cat
        except Exception:
            continue

    for cat in seen_cats.values():
        try:
            if active_view.GetCategoryHidden(cat.Id):
                notes.append(
                    u"Category \"{}\" đang bị TẮT trong view \"{}\" "
                    u"(Visibility/Graphics) nên cọc không hiện.".format(
                        cat.Name, active_view.Name))
        except Exception:
            continue

    # 2. View đang xem có phải mặt bằng của Level khác không?
    try:
        view_level = active_view.GenLevel
        if level is not None and view_level is not None and view_level.Id != level.Id:
            notes.append(
                u"View hiện hành \"{}\" thuộc Level \"{}\", trong khi cọc được đặt ở "
                u"Level \"{}\" — hãy mở mặt bằng đúng Level hoặc chỉnh View Range.".format(
                    active_view.Name, view_level.Name, level.Name))
    except Exception:
        pass

    # 3. Discipline của view có che khuất cấu kiện kết cấu không?
    try:
        if active_view.Discipline == DB.ViewDiscipline.Architectural:
            structural = any(
                c.Id.IntegerValue in (int(DB.BuiltInCategory.OST_StructuralFoundation),
                                      int(DB.BuiltInCategory.OST_StructuralColumns),
                                      int(DB.BuiltInCategory.OST_StructuralFraming))
                for c in seen_cats.values())
            if structural:
                notes.append(
                    u"View đang để Discipline = Architectural; cấu kiện kết cấu nằm dưới "
                    u"cao độ cắt có thể bị ẩn. Thử đổi sang Structural hoặc Coordination.")
    except Exception:
        pass

    return notes


def rotate_instance(instance, point, angle):
    if abs(angle) < 1e-9:
        return
    try:
        base = DB.XYZ(point.X, point.Y, point.Z)
        axis = DB.Line.CreateBound(base, base + DB.XYZ.BasisZ)
        DB.ElementTransformUtils.RotateElement(doc, instance.Id, axis, angle)
    except Exception as e:
        logger.debug("Không xoay được family: {}".format(e))


# ------------------------------------------------------------------------------
# PHÂN LOẠI ĐƯỜNG BAO THEO KÍCH THƯỚC
# ------------------------------------------------------------------------------
class SizeGroup(forms.Reactive):
    """Một nhóm đường bao cùng kích thước, hiển thị một dòng trong bảng phân loại."""

    def __init__(self, kind, size_text, items):
        super(SizeGroup, self).__init__()
        self.kind = kind            # 'rect' | 'circle'
        self.items = items          # list dữ liệu hình học của nhóm
        self._size_text = size_text
        self._note = ""
        self._checked = True

    @forms.reactive
    def checked(self):
        return self._checked

    @checked.setter
    def checked(self, value):
        self._checked = bool(value)

    @property
    def kind_text(self):
        return u"Chữ nhật" if self.kind == 'rect' else u"Tròn"

    @property
    def size_text(self):
        return self._size_text

    @property
    def count(self):
        return len(self.items)

    @property
    def note_text(self):
        return self._note

    def set_note(self, text):
        self._note = text


def build_size_groups(analysis):
    """Gom đường bao thành các nhóm cùng kích thước (làm tròn 1 mm) để người dùng soát lại."""
    rect_map = {}
    for center, width, length, angle in analysis['rectangles']:
        key = (int(round(width * FEET_TO_MM)), int(round(length * FEET_TO_MM)))
        rect_map.setdefault(key, []).append((center, width, length, angle))

    circle_map = {}
    for center, radius in analysis['circles']:
        key = int(round(radius * 2.0 * FEET_TO_MM))
        circle_map.setdefault(key, []).append((center, radius))

    groups = []
    for key in sorted(rect_map, key=lambda k: (-len(rect_map[k]), k)):
        groups.append(SizeGroup('rect', u"{} x {}".format(key[0], key[1]), rect_map[key]))
    for key in sorted(circle_map, key=lambda k: (-len(circle_map[k]), k)):
        groups.append(SizeGroup('circle', u"D {}".format(key), circle_map[key]))

    # Đánh dấu nhóm nghi ngờ: số lượng rất ít so với nhóm phổ biến nhất
    if groups:
        max_count = max(g.count for g in groups)
        for g in groups:
            if max_count >= 5 and g.count <= max(1, int(max_count * 0.05)):
                g.set_note(u"⚠ Kiểm tra lại")

    return groups


# ------------------------------------------------------------------------------
# HỘP THOẠI
# ------------------------------------------------------------------------------
class PileOptionsWindow(forms.WPFWindow):
    def __init__(self, xaml_file, info_text, families, levels, groups,
                 default_level_name=None):
        forms.WPFWindow.__init__(self, xaml_file)
        self.ok = False
        self.groups = groups
        rect_count = sum(g.count for g in groups if g.kind == 'rect')
        circle_count = sum(g.count for g in groups if g.kind == 'circle')
        self.families = families                    # list (label, base_symbol)
        self.symbol_map = dict(families)
        self.levels = levels                        # list (label, level)
        self.level_map = dict(levels)

        self.tbInfo.Text = info_text
        self.lvGroups.ItemsSource = groups
        self._update_group_total()

        labels = [lbl for lbl, _ in families]
        self.cbRectSym.ItemsSource = labels
        self.cbCircSym.ItemsSource = labels

        self.cbRound.ItemsSource = [lbl for lbl, _ in ROUND_OPTIONS]
        self.cbRound.SelectedIndex = 1              # mặc định 1 mm

        self.cbCircMode.ItemsSource = [lbl for lbl, _ in CIRC_MODES]
        self.cbCircMode.SelectedIndex = 0

        self.cbLevel.ItemsSource = [lbl for lbl, _ in levels]
        if levels:
            # Ưu tiên Level mặc định đã ghi nhớ; không có thì lấy mục đầu danh sách
            # (đã được step_options đưa Level của view hiện hành lên trước).
            index = 0
            if default_level_name:
                for i, (_, lvl) in enumerate(levels):
                    if lvl.Name == default_level_name:
                        index = i
                        self.chkDefaultLevel.IsChecked = True
                        break
            self.cbLevel.SelectedIndex = index

        self.gbRect.IsEnabled = rect_count > 0
        self.gbCirc.IsEnabled = circle_count > 0

        if labels:
            self._preselect(self.cbRectSym, ['coc', 'cọc', 'pile', 'foundation', 'móng'])
            self._preselect(self.cbCircSym, ['tròn', 'tron', 'circ', 'round', 'khoan nhồi'])

    def _preselect(self, combo, keywords):
        labels = list(combo.ItemsSource)
        for kw in keywords:
            for i, lbl in enumerate(labels):
                if kw in lbl.lower():
                    combo.SelectedIndex = i
                    return
        combo.SelectedIndex = 0

    # -- sự kiện ---------------------------------------------------------------
    def _fill_param_combos(self, symbol_combo, base_label, combos_and_keywords):
        label = symbol_combo.SelectedItem
        if not label:
            return
        symbol = self.symbol_map.get(label)
        if symbol is None:
            return

        base_label.Text = u"Type mẫu để nhân bản: \"{}\" — các tham số khác " \
                          u"(vật liệu, chiều sâu cọc...) sẽ kế thừa từ Type này.".format(
                              base_type_name(symbol))

        names = double_param_names(symbol)
        for combo, keywords in combos_and_keywords:
            # Combo Length cho phép bỏ trống -> family cọc vuông chỉ có 1 thông số
            optional = (combo is self.cbRectL)
            combo.ItemsSource = ([NO_PARAM] + names) if optional else names
            guess = guess_param(names, keywords)
            if guess is not None:
                combo.SelectedItem = guess
            elif optional:
                combo.SelectedItem = NO_PARAM
            elif names:
                combo.SelectedIndex = 0

    def on_rect_sym_changed(self, sender, args):
        self._fill_param_combos(
            self.cbRectSym, self.tbRectBase,
            [(self.cbRectW, WIDTH_KEYWORDS), (self.cbRectL, LENGTH_KEYWORDS)])

    def on_circ_sym_changed(self, sender, args):
        self._fill_param_combos(
            self.cbCircSym, self.tbCircBase, [(self.cbCircD, DIA_KEYWORDS)])

    def _update_group_total(self):
        picked = [g for g in self.groups if g.checked]
        self.tbGroupTotal.Text = u"Sẽ rải {} cọc / tổng {} đường bao ({} loại kích thước)".format(
            sum(g.count for g in picked),
            sum(g.count for g in self.groups),
            len(picked))

    def _set_all_checked(self, state):
        for g in self.groups:
            g.checked = state
        self.lvGroups.Items.Refresh()
        self._update_group_total()

    def on_check_all(self, sender, args):
        self._set_all_checked(True)

    def on_uncheck_all(self, sender, args):
        self._set_all_checked(False)

    def on_cancel(self, sender, args):
        self.ok = False
        self.Close()

    def on_ok(self, sender, args):
        picked = [g for g in self.groups if g.checked]
        if not picked:
            forms.alert(u"Chưa tick loại kích thước nào trong bảng phân loại.",
                        title="Thiếu thông tin")
            return
        if any(g.kind == 'rect' for g in picked):
            if not self.cbRectSym.SelectedItem:
                forms.alert("Chưa chọn family cho đường bao chữ nhật.", title="Thiếu thông tin")
                return
            if not self.cbRectW.SelectedItem:
                forms.alert(u"Chưa chọn tham số Width cho cọc chữ nhật.",
                            title="Thiếu thông tin")
                return
        if any(g.kind == 'circle' for g in picked):
            if not self.cbCircSym.SelectedItem:
                forms.alert("Chưa chọn family cho đường bao tròn.", title="Thiếu thông tin")
                return
            if not self.cbCircD.SelectedItem:
                forms.alert(u"Chưa chọn tham số kích thước cho cọc tròn.",
                            title="Thiếu thông tin")
                return
        if not self.cbLevel.SelectedItem:
            forms.alert("Chưa chọn Level đặt cọc.", title="Thiếu thông tin")
            return
        self.ok = True
        self.Close()

    # -- kết quả ---------------------------------------------------------------
    def result(self):
        rect_sym = self.symbol_map.get(self.cbRectSym.SelectedItem) \
            if self.gbRect.IsEnabled else None
        circ_sym = self.symbol_map.get(self.cbCircSym.SelectedItem) \
            if self.gbCirc.IsEnabled else None

        round_mm = 0.0
        idx = self.cbRound.SelectedIndex
        if 0 <= idx < len(ROUND_OPTIONS):
            round_mm = ROUND_OPTIONS[idx][1]

        circ_mode = 'diameter'
        idx = self.cbCircMode.SelectedIndex
        if 0 <= idx < len(CIRC_MODES):
            circ_mode = CIRC_MODES[idx][1]

        # Family cọc vuông chỉ có 1 thông số: Length bỏ trống, hoặc chọn trùng tên với Width
        length_param = self.cbRectL.SelectedItem
        if length_param == NO_PARAM or length_param == self.cbRectW.SelectedItem:
            length_param = None

        return {
            'rect_symbol': rect_sym,
            'rect_width_param': self.cbRectW.SelectedItem,
            'rect_length_param': length_param,
            'swap_axes': bool(self.chkSwap.IsChecked),
            'circle_symbol': circ_sym,
            'circle_param': self.cbCircD.SelectedItem,
            'circle_mode': circ_mode,
            'level': self.level_map.get(self.cbLevel.SelectedItem),
            'round_mm': round_mm,
            'rotate': bool(self.chkRotate.IsChecked),
            'select_result': bool(self.chkSelect.IsChecked),
            'remember_level': bool(self.chkDefaultLevel.IsChecked),
            'groups': [g for g in self.groups if g.checked],
            'skipped_groups': [g for g in self.groups if not g.checked],
        }


# ------------------------------------------------------------------------------
# CÁC BƯỚC CHÍNH
# ------------------------------------------------------------------------------
def step_pick_import():
    """1. Lấy Import CAD từ selection sẵn có, hoặc cho người dùng chọn."""
    for eid in uidoc.Selection.GetElementIds():
        el = doc.GetElement(eid)
        if isinstance(el, DB.ImportInstance):
            return el

    all_insts = get_import_instances()
    if not all_insts:
        forms.alert(
            "Không tìm thấy Import CAD (DWG/DXF) nào trong dự án.\n\n"
            "Hãy Import hoặc Link một file CAD vào Revit trước khi chạy tool.",
            exitscript=True)
    if len(all_insts) == 1:
        return all_insts[0]

    chosen = forms.SelectFromList.show(
        [CadImportItem(i) for i in all_insts],
        title="Chọn file CAD chứa đường bao cọc",
        button_name="Chọn",
        multiselect=False)
    if not chosen:
        script.exit()
    return unwrap(chosen)


def step_pick_layer(cad_inst, geom_objects):
    """2. Pick một đường trên CAD để lấy tên layer đường bao."""
    layers = available_layers(geom_objects)

    try:
        ref = uidoc.Selection.PickObject(
            ObjectType.PointOnElement,
            SingleElementFilter(cad_inst.Id),
            "Pick MỘT đường bất kỳ thuộc layer đường bao cọc (ESC để chọn layer từ danh sách)")
    except OperationCanceledException:
        ref = None
    except Exception as e:
        logger.debug("PickObject lỗi: {}".format(e))
        ref = None

    if ref is not None:
        try:
            geom_obj = cad_inst.GetGeometryObjectFromReference(ref)
            name = layer_of(geom_obj)
            if name:
                return name
        except Exception as e:
            logger.debug("Không đọc được layer từ đối tượng đã pick: {}".format(e))
        forms.alert("Không xác định được layer của đường vừa pick.\n"
                    "Hãy chọn layer từ danh sách sau.", title="Chọn layer")

    if not layers:
        forms.alert("File CAD này không có layer nào chứa đường (Line/Arc/Polyline).",
                    exitscript=True)

    picked = forms.SelectFromList.show(
        layers,
        title="Chọn layer chứa đường bao cọc",
        button_name="Chọn layer",
        multiselect=False)
    if not picked:
        script.exit()
    return picked


def step_analyze(geom_objects, layer_name):
    """Gom đường trên layer thành các đường bao, phân loại tròn / chữ nhật."""
    basic = []
    for obj in geom_objects:
        if layer_of(obj) != layer_name:
            continue
        basic.extend(to_basic_curves(obj))

    if not basic:
        forms.alert(
            "Layer \"{}\" không chứa đường nào tạo được đường bao.".format(layer_name),
            exitscript=True)

    circles = []      # (center, radius)
    rectangles = []   # (center, width, length, angle)
    open_chains = 0
    too_small = 0
    unrecognized = 0

    # Hình tròn CAD vào Revit là một Arc khép kín -> tách riêng trước khi nối chuỗi,
    # tránh bị ghép nhầm với đường khác đi qua điểm nối của cung.
    chains = []
    remaining = []
    for curve in basic:
        if is_full_circle(curve):
            chains.append([curve])
        else:
            remaining.append(curve)
    chains.extend(build_chains(remaining, JOIN_TOLERANCE))

    for chain in chains:
        if not chain_is_closed(chain):
            open_chains += 1
            continue

        circle = as_circle(chain) or as_polyline_circle(chain)
        if circle is not None:
            center, radius = circle
            if radius * 2.0 < MIN_SIZE:
                too_small += 1
                continue
            circles.append((center, radius))
            continue

        rect = as_rectangle(chain)
        if rect is None:
            unrecognized += 1
            continue
        center, width, length, angle = rect
        if width < MIN_SIZE or length < MIN_SIZE:
            too_small += 1
            continue
        rectangles.append((center, width, length, angle))

    return {
        'circles': circles,
        'rectangles': rectangles,
        'open_chains': open_chains,
        'too_small': too_small,
        'unrecognized': unrecognized,
        'curve_count': len(basic),
    }


def step_options(analysis, layer_name, cad_inst):
    """3. Hộp thoại chọn family / tham số."""
    families = get_families()
    if not families:
        forms.alert("Dự án chưa có family nào để đặt. Hãy Load family cọc trước.",
                    exitscript=True)

    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
    levels.sort(key=lambda l: l.Elevation)
    level_items = [("{}  ({:.3f} m)".format(l.Name, l.Elevation * 0.3048), l) for l in levels]
    if not level_items:
        forms.alert("Dự án chưa có Level nào.", exitscript=True)

    # Ưu tiên Level của view hiện hành
    try:
        gen_level = active_view.GenLevel
        if gen_level is not None:
            for i, (_, lvl) in enumerate(level_items):
                if lvl.Id == gen_level.Id:
                    level_items.insert(0, level_items.pop(i))
                    break
    except Exception:
        pass

    rects = analysis['rectangles']
    circs = analysis['circles']

    groups = build_size_groups(analysis)

    info = (
        u"File CAD: {cad}\n"
        u"Layer đường bao: {layer}\n\n"
        u"Đường bao CHỮ NHẬT: {nr} cái — {ngr} loại kích thước\n"
        u"Đường bao TRÒN: {nc} cái — {ngc} loại đường kính\n"
        u"Chuỗi hở / không nhận dạng được (đã bỏ qua): {op}"
    ).format(
        cad=import_display_name(cad_inst),
        layer=layer_name,
        nr=len(rects),
        ngr=len([g for g in groups if g.kind == 'rect']),
        nc=len(circs),
        ngc=len([g for g in groups if g.kind == 'circle']),
        op=analysis['open_chains'] + analysis['too_small'] + analysis['unrecognized'],
    )

    xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")
    window = PileOptionsWindow(xaml_path, info, families, level_items, groups,
                               default_level_name=get_default_level_name())
    window.ShowDialog()
    if not window.ok:
        script.exit()

    opts = window.result()

    # Ghi nhớ / xóa Level mặc định theo lựa chọn trong hộp thoại
    if opts['remember_level'] and opts['level'] is not None:
        save_default_level_name(opts['level'].Name)
    elif not opts['remember_level'] and get_default_level_name():
        save_default_level_name(None)

    return opts


def step_place(analysis, opts):
    """4. Tạo Type theo kích thước và đặt cọc."""
    level = opts['level']
    round_mm = opts['round_mm']
    rotate = opts['rotate']

    # Family cọc vuông chỉ có 1 thông số kích thước -> chỉ gán một giá trị
    rect_single = opts['rect_length_param'] is None

    rect_resolver = None
    if opts['rect_symbol'] is not None:
        if rect_single:
            rect_resolver = SymbolResolver(
                opts['rect_symbol'], [opts['rect_width_param']], "{}")
        else:
            rect_resolver = SymbolResolver(
                opts['rect_symbol'],
                [opts['rect_width_param'], opts['rect_length_param']], "{}x{}")

    circ_resolver = None
    if opts['circle_symbol'] is not None:
        circ_resolver = SymbolResolver(opts['circle_symbol'], [opts['circle_param']], "D{}")

    created = []
    failed = 0
    param_failed = 0
    non_square = 0
    non_square_tol = max(round_mm, 1.0) * MM_TO_FEET

    rect_items = []
    circle_items = []
    for group in opts['groups']:
        if group.kind == 'rect':
            rect_items.extend(group.items)
        else:
            circle_items.extend(group.items)

    with revit.Transaction("Rải cọc theo CAD"):
        # --- đường bao chữ nhật ---
        if rect_resolver is not None:
            for center, width, length, angle in rect_items:
                w = round_to(width, round_mm)
                l = round_to(length, round_mm)
                if opts['swap_axes']:
                    # family dựng Width theo phương Y -> xoay thêm 90 độ
                    place_angle = angle + math.pi / 2.0
                else:
                    place_angle = angle

                if rect_single:
                    # Chỉ một thông số: lấy cạnh lớn hơn để cọc phủ kín đường bao
                    size = max(w, l)
                    if abs(w - l) > non_square_tol:
                        non_square += 1
                    values = [size]
                else:
                    values = [w, l]

                symbol = rect_resolver.resolve(values)
                inst = place_instance(symbol, center, level)
                if inst is None:
                    failed += 1
                    continue

                if not rect_resolver.type_driven:
                    ok = set_length_param(inst, opts['rect_width_param'], values[0])
                    if not rect_single:
                        ok = set_length_param(inst, opts['rect_length_param'], l) and ok
                    if not ok:
                        param_failed += 1

                created.append((inst, center, place_angle if rotate else 0.0))

        # --- đường bao tròn ---
        if circ_resolver is not None:
            for center, radius in circle_items:
                d = round_to(radius * 2.0, round_mm)
                value = d if opts['circle_mode'] == 'diameter' else d / 2.0

                symbol = circ_resolver.resolve([value])
                inst = place_instance(symbol, center, level)
                if inst is None:
                    failed += 1
                    continue

                if not circ_resolver.type_driven:
                    if not set_length_param(inst, opts['circle_param'], value):
                        param_failed += 1

                created.append((inst, center, 0.0))

        doc.Regenerate()

        for inst, center, angle in created:
            if angle:
                rotate_instance(inst, center, angle)

    new_types = []
    reused_types = []
    failed_types = []
    for resolver in (rect_resolver, circ_resolver):
        if resolver is not None:
            new_types.extend(resolver.created_types)
            reused_types.extend(resolver.reused_types)
            failed_types.extend(resolver.failed_types)

    return {
        'created': [i for i, _, _ in created],
        'failed': failed,
        'param_failed': param_failed,
        'new_types': new_types,
        'reused_types': sorted(set(reused_types)),
        'failed_types': failed_types,
        # chỉ báo cáo khi thực sự có rải cọc chữ nhật
        'rect_single': rect_single and bool(rect_items) and rect_resolver is not None,
        'non_square': non_square,
        'rect_type_driven': rect_resolver.type_driven if rect_resolver else None,
        'circ_type_driven': circ_resolver.type_driven if circ_resolver else None,
    }


# ------------------------------------------------------------------------------
# MAIN
# ------------------------------------------------------------------------------
def main():
    # 1. Import CAD
    cad_inst = step_pick_import()

    geom_objects = []
    collect_geometry(cad_inst.get_Geometry(geometry_options()), geom_objects)
    if not geom_objects:
        forms.alert(
            "Không bóc tách được hình học từ Import CAD đã chọn.\n\n"
            "Kiểm tra lại: file CAD phải chứa Line / Polyline / Circle (không phải Hatch thuần).",
            exitscript=True)

    # 2. Layer đường bao
    layer_name = step_pick_layer(cad_inst, geom_objects)

    # Phân tích đường bao
    analysis = step_analyze(geom_objects, layer_name)
    if not analysis['rectangles'] and not analysis['circles']:
        forms.alert(
            u"Layer \"{}\" không có đường bao khép kín nào.\n\n"
            u"Đã đọc {} đoạn đường, nhưng {} chuỗi bị hở.\n"
            u"Hãy kiểm tra lại các polyline trong CAD (Close / nối kín đường bao).".format(
                layer_name, analysis['curve_count'], analysis['open_chains']),
            exitscript=True)

    # 3. Hộp thoại tùy chọn
    opts = step_options(analysis, layer_name, cad_inst)

    # 4. Rải cọc
    result = step_place(analysis, opts)

    if not result['created']:
        forms.alert("Không đặt được cọc nào. Kiểm tra lại family đã chọn (loại placement) "
                    "và Level.", exitscript=True)

    id_list = to_id_list([i.Id for i in result['created']])
    if opts['select_result']:
        try:
            uidoc.Selection.SetElementIds(id_list)
            # Đưa view về đúng chỗ vừa rải, tránh trường hợp cọc đã tạo nhưng
            # đang nằm ngoài vùng nhìn của view hiện hành.
            uidoc.ShowElements(id_list)
        except Exception as e:
            logger.debug("Không chọn / zoom được kết quả: {}".format(e))

    # Báo cáo
    lines = [
        u"Layer đường bao: {}".format(layer_name),
        u"",
        u"• Đường bao chữ nhật: {}".format(len(analysis['rectangles'])),
        u"• Đường bao tròn: {}".format(len(analysis['circles'])),
        u"• Cọc đặt thành công: {}".format(len(result['created'])),
        u"• Cọc đặt lỗi: {}".format(result['failed']),
        u"• Level: {} ({:.3f} m)".format(opts['level'].Name,
                                        opts['level'].Elevation * 0.3048),
    ]
    try:
        first = result['created'][0]
        pt = first.Location.Point
        lines.append(u"• Vị trí cọc đầu tiên: X = {:.3f} m, Y = {:.3f} m, Z = {:.3f} m".format(
            pt.X * 0.3048, pt.Y * 0.3048, pt.Z * 0.3048))
        if first.Category is not None:
            lines.append(u"• Category: {}".format(first.Category.Name))
    except Exception:
        pass
    if result['param_failed']:
        lines.append(u"• Không gán được kích thước cho: {} cọc".format(result['param_failed']))

    if result['rect_single']:
        lines.append(u"• Family cọc chữ nhật chỉ dùng 1 thông số \"{}\" — mỗi cọc gán "
                     u"theo cạnh LỚN HƠN của đường bao.".format(opts['rect_width_param']))
        if result['non_square']:
            lines.append(u"  ⚠ Có {} đường bao KHÔNG vuông: cọc bị phình ra so với đường bao "
                         u"vì family không có thông số cạnh thứ hai.".format(
                             result['non_square']))
    if analysis['open_chains']:
        lines.append(u"• Chuỗi hở bị bỏ qua: {}".format(analysis['open_chains']))
    if analysis['unrecognized']:
        lines.append(u"• Đường bao khép kín nhưng không phải chữ nhật/tròn: {}".format(
            analysis['unrecognized']))
    if analysis['too_small']:
        lines.append(u"• Đường bao quá nhỏ bị bỏ qua: {}".format(analysis['too_small']))

    skipped = opts.get('skipped_groups') or []
    if skipped:
        lines.append(u"")
        lines.append(u"Loại kích thước bạn đã bỏ tick, KHÔNG rải ({} đường bao):".format(
            sum(g.count for g in skipped)))
        for g in skipped:
            lines.append(u"   - {} {} mm: {} cái".format(g.kind_text, g.size_text, g.count))

    if result['new_types']:
        lines.append(u"")
        lines.append(u"Type mới được tạo ({}):".format(len(result['new_types'])))
        for name in result['new_types'][:15]:
            lines.append(u"   - {}".format(name))
        if len(result['new_types']) > 15:
            lines.append(u"   - ... và {} type khác".format(len(result['new_types']) - 15))

    if result['reused_types']:
        lines.append(u"")
        lines.append(u"Type sẵn có của family đã đúng kích thước nên dùng lại ({}):".format(
            len(result['reused_types'])))
        for name in result['reused_types'][:10]:
            lines.append(u"   - {}".format(name))

    if result['failed_types']:
        lines.append(u"")
        lines.append(u"⚠ Type KHÔNG tạo/gán được kích thước ({}):".format(
            len(result['failed_types'])))
        for name in result['failed_types'][:10]:
            lines.append(u"   - {}".format(name))
        lines.append(u"Kiểm tra lại tên tham số Width/Length/Đường kính đã chọn có đúng "
                     u"tham số điều khiển kích thước của family không.")

    if result['rect_type_driven'] is False or result['circ_type_driven'] is False:
        lines.append(u"")
        lines.append(u"Ghi chú: tham số kích thước là Instance Parameter nên tool gán "
                     u"trực tiếp trên từng cọc, không tạo Type mới.")

    notes = visibility_warnings(result['created'], opts['level'])
    if notes:
        lines.append(u"")
        lines.append(u"⚠ Cọc ĐÃ được tạo nhưng có thể không nhìn thấy vì:")
        for note in notes:
            lines.append(u"   - {}".format(note))
        lines.append(u"Mẹo: các cọc vừa tạo đang được select — bấm Modify > Zoom > "
                     u"Zoom To Fit, hoặc mở view 3D để kiểm chứng.")

    forms.alert(u"\n".join(lines), title="Hoàn tất rải cọc")


if __name__ == '__main__':
    main()
