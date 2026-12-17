# -*- coding: utf-8 -*-
__title__ = "Rotate In Place"
__doc__ = "Xoay hàng loạt vật thể quanh tâm của chính nó (trục đứng) theo góc chỉ định. Góc dương = ngược chiều kim đồng hồ."

import math
from pyrevit import revit, DB, forms, script

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

# 1. Lấy danh sách chọn (nếu chưa chọn thì cho chọn)
elems = list(revit.get_selection().elements)
if not elems:
    try:
        refs = revit.pick_elements(message="Chọn các vật thể cần xoay")
        elems = list(refs) if refs else []
    except Exception:
        elems = []
if not elems:
    forms.alert("Chưa chọn vật thể nào.", exitscript=True)

# 2. Nhập góc
angle_str = forms.ask_for_string(
    default="90",
    prompt="Nhập góc xoay (độ). Dương = ngược chiều kim đồng hồ:",
    title="Rotate In Place")
if angle_str is None:
    script.exit()
try:
    angle_deg = float(angle_str.replace(",", "."))
except ValueError:
    forms.alert("Góc không hợp lệ: {}".format(angle_str), exitscript=True)
angle_rad = math.radians(angle_deg)


def get_center(el):
    """Tâm bounding box (ưu tiên model, fallback theo view hiện hành)."""
    bb = el.get_BoundingBox(None) or el.get_BoundingBox(doc.ActiveView)
    if bb is None:
        return None
    return (bb.Min + bb.Max) * 0.5


ok, skipped = 0, []
with revit.Transaction("Rotate In Place"):
    for el in elems:
        if el.Pinned:
            skipped.append((el.Id, "Bị ghim (pinned)"))
            continue
        center = get_center(el)
        if center is None:
            skipped.append((el.Id, "Không có bounding box"))
            continue
        axis = DB.Line.CreateBound(center, center + DB.XYZ.BasisZ)
        try:
            DB.ElementTransformUtils.RotateElement(doc, el.Id, axis, angle_rad)
            ok += 1
        except Exception as ex:
            skipped.append((el.Id, str(ex).split("\n")[0]))

# 3. Báo cáo
if skipped:
    output.print_md("### Đã xoay {} vật thể, bỏ qua {}".format(ok, len(skipped)))
    for eid, reason in skipped:
        output.print_md("- {} : {}".format(output.linkify(eid), reason))
else:
    forms.toast("Đã xoay {} vật thể {}°".format(ok, angle_deg))
