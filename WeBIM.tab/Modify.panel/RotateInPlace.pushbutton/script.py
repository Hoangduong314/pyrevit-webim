# -*- coding: utf-8 -*-
"""Rotate each selected element by the same angle about its own vertical axis."""
__title__ = "Rotate\nInPlace"
__doc__ = u"Xoay hàng loạt vật thể đã chọn một góc nhất định, mỗi vật thể tự xoay quanh trục thẳng đứng đi qua điểm đặt của chính nó."

import math
from pyrevit import DB, forms, revit, script
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()


class ElementFilter(ISelectionFilter):
    def AllowElement(self, element):
        return element is not None and not isinstance(element, DB.ElementType)

    def AllowReference(self, reference, point):
        return False


def id_value(element_id):
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


def pivot_point(element):
    """Own rotation center: location point > curve midpoint > bbox center."""
    loc = element.Location
    if isinstance(loc, DB.LocationPoint):
        return loc.Point
    if isinstance(loc, DB.LocationCurve):
        curve = loc.Curve
        return curve.Evaluate(0.5, True)
    bbox = element.get_BoundingBox(None)
    if bbox is not None:
        return (bbox.Min + bbox.Max) * 0.5
    return None


def get_elements():
    elements = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    elements = [e for e in elements if e is not None and not isinstance(e, DB.ElementType)]
    if elements:
        return elements
    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, ElementFilter(), u"Chọn các vật thể cần xoay, rồi bấm Finish")
    except OperationCanceledException:
        return []
    return [doc.GetElement(r) for r in refs]


def main():
    elements = get_elements()
    if not elements:
        return
    text = forms.ask_for_string(
        default="90",
        prompt=u"Góc xoay (độ). Dương = ngược chiều kim đồng hồ, âm = thuận chiều:",
        title="Rotate InPlace")
    if text is None:
        return
    try:
        angle = float(text.strip().replace(",", "."))
    except ValueError:
        forms.alert(u"Góc không hợp lệ: %s" % text)
        return
    radians = math.radians(angle)

    done, failed = 0, []
    with revit.Transaction("Rotate InPlace"):
        for el in elements:
            try:
                if el.Pinned:
                    raise Exception("pinned")
                p = pivot_point(el)
                if p is None:
                    raise Exception("no pivot")
                axis = DB.Line.CreateBound(p, p + DB.XYZ.BasisZ)
                DB.ElementTransformUtils.RotateElement(doc, el.Id, axis, radians)
                done += 1
            except Exception as ex:
                cat = el.Category.Name if el.Category else ""
                failed.append((id_value(el.Id), cat, str(ex)))

    if failed:
        output.print_md("**Đã xoay %d, bỏ qua %d:**" % (done, len(failed)))
        for eid, cat, reason in failed:
            output.print_md("- ID %s | %s | %s" % (eid, cat, reason))
    else:
        forms.toast(u"Đã xoay %d vật thể %s°" % (done, text.strip()))


main()
