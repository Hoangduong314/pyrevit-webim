# -*- coding: utf-8 -*-
"""Height to Elevation: Tu dong nhan dien canh hoac mat phang (ho tro ca File Link) de can dinh tuong."""

import clr
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")

import Autodesk.Revit.DB as DB
import Autodesk.Revit.UI as UI
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException
from pyrevit import revit, forms


__title__ = "Height to\nElevation"
__doc__ = (
    u"Chọn các tường -> Click trực tiếp vào 1 cạnh hoặc mặt phẳng nằm ngang "
    u"(tự động nhận diện trên cả File chính và File Link) để căn chỉnh đỉnh tường tới cao độ đó."
)
__author__ = "WeBIM"


doc = revit.doc
uidoc = revit.uidoc

FT_TO_MM = 304.8
MM_TO_FT = 1.0 / 304.8


def get_id_value(elem_or_id):
    """Lấy giá trị số của ElementId, tương thích mọi phiên bản Revit (2018 - 2025+)."""
    if elem_or_id is None:
        return 0
    elem_id = elem_or_id.Id if hasattr(elem_or_id, "Id") else elem_or_id
    if hasattr(elem_id, "Value"):
        return elem_id.Value
    elif hasattr(elem_id, "IntegerValue"):
        return elem_id.IntegerValue
    return str(elem_id)


class WallSelectionFilter(ISelectionFilter):
    """Bộ lọc chỉ cho phép chọn Wall."""
    def AllowElement(self, element):
        return isinstance(element, DB.Wall)

    def AllowReference(self, reference, point):
        return False


def get_selected_walls():
    """Lấy danh sách các tường đã chọn trước, hoặc yêu cầu người dùng chọn."""
    selected_walls = []

    # 1. Kiểm tra pre-selection
    for elem_id in uidoc.Selection.GetElementIds():
        elem = doc.GetElement(elem_id)
        if isinstance(elem, DB.Wall):
            selected_walls.append(elem)

    if selected_walls:
        return selected_walls

    # 2. Nếu chưa chọn tường nào, yêu cầu người dùng pick
    try:
        picked_refs = uidoc.Selection.PickObjects(
            ObjectType.Element,
            WallSelectionFilter(),
            "Chọn các bức tường cần căn chỉnh cao độ đỉnh (nhấn Finish khi chọn xong)"
        )
    except OperationCanceledException:
        return []
    except Exception:
        return []

    return [
        doc.GetElement(ref.ElementId)
        for ref in picked_refs
        if isinstance(doc.GetElement(ref.ElementId), DB.Wall)
    ]


def extract_elevation_from_reference(doc, ref):
    """
    Trích xuất cao độ Z từ Reference được pick.
    TỰ ĐỘNG nhận diện:
      - Cạnh nằm ngang (Edge) trên File chính hoặc File Link
      - Mặt phẳng nằm ngang (PlanarFace) trên File chính hoặc File Link
      - Đường Model Line / Detail Line / Level
      - Điểm click trên bề mặt (GlobalPoint)
    Trả về: (elevation_ft: float, description: unicode)
    """
    if not ref:
        return None, None

    global_pt = ref.GlobalPoint
    elem = doc.GetElement(ref.ElementId)
    if not elem:
        return (global_pt.Z, u"Điểm click") if global_pt else (None, None)

    # =========================================================================
    # TRƯỜNG HỢP 1: ĐỐI TƯỢNG THUỘC FILE LINK (RevitLinkInstance)
    # =========================================================================
    if isinstance(elem, DB.RevitLinkInstance):
        link_instance = elem
        transform = link_instance.GetTotalTransform()
        link_doc = link_instance.GetLinkDocument()
        link_title = link_doc.Title if link_doc else link_instance.Name

        try:
            if link_doc and hasattr(ref, "LinkedElementId") and ref.LinkedElementId != DB.ElementId.InvalidElementId:
                linked_elem = link_doc.GetElement(ref.LinkedElementId)
                elem_label = linked_elem.Name if hasattr(linked_elem, "Name") else "Element"

                # Lấy reference trong link document
                link_ref = None
                if hasattr(ref, "CreateReferenceInLink"):
                    try:
                        link_ref = ref.CreateReferenceInLink()
                    except Exception:
                        link_ref = None

                geo_obj = None
                if link_ref:
                    try:
                        geo_obj = linked_elem.GetGeometryObjectFromReference(link_ref)
                    except Exception:
                        pass

                if geo_obj is None:
                    try:
                        geo_obj = linked_elem.GetGeometryObjectFromReference(ref)
                    except Exception:
                        pass

                # Nhận diện PlanarFace trong Link
                if isinstance(geo_obj, DB.PlanarFace):
                    normal_in_host = transform.OfVector(geo_obj.FaceNormal)
                    origin_in_host = transform.OfPoint(geo_obj.Origin)

                    if abs(abs(normal_in_host.Z) - 1.0) < 0.05:
                        return origin_in_host.Z, u"Mặt phẳng nằm ngang trong Link '{}' ({})".format(link_title, elem_label)
                    else:
                        return global_pt.Z, u"Mặt phẳng trong Link '{}' ({})".format(link_title, elem_label)

                # Nhận diện Edge trong Link
                elif isinstance(geo_obj, DB.Edge):
                    curve = geo_obj.AsCurve()
                    pt0 = transform.OfPoint(curve.GetEndPoint(0))
                    pt1 = transform.OfPoint(curve.GetEndPoint(1))
                    if abs(pt0.Z - pt1.Z) < 0.003:
                        return pt0.Z, u"Cạnh nằm ngang trong Link '{}' ({})".format(link_title, elem_label)
                    else:
                        return global_pt.Z, u"Cạnh trong Link '{}' ({})".format(link_title, elem_label)

                # Nhận diện CurveElement trong Link
                elif isinstance(linked_elem, DB.CurveElement):
                    curve = linked_elem.GeometryCurve
                    pt0 = transform.OfPoint(curve.GetEndPoint(0))
                    pt1 = transform.OfPoint(curve.GetEndPoint(1))
                    if abs(pt0.Z - pt1.Z) < 0.003:
                        return pt0.Z, u"Đường Line trong Link '{}'".format(link_title)
                    else:
                        return (pt0.Z + pt1.Z) / 2.0, u"Đường Line trong Link '{}'".format(link_title)

                # Nhận diện Level trong Link
                elif isinstance(linked_elem, DB.Level):
                    pt_level = transform.OfPoint(DB.XYZ(0, 0, linked_elem.Elevation))
                    return pt_level.Z, u"Level trong Link '{}': {}".format(link_title, linked_elem.Name)

        except Exception:
            pass

        # Fallback cho Link: dùng global_pt.Z (chuẩn tọa độ trong Host Document)
        if global_pt:
            return global_pt.Z, u"Điểm trên đối tượng trong Link '{}'".format(link_title)

    # =========================================================================
    # TRƯỜNG HỢP 2: ĐỐI TƯỢNG TRONG FILE CHÍNH (Host Document)
    # =========================================================================
    elem_label = elem.Name if hasattr(elem, "Name") else "Element"

    try:
        geo_obj = elem.GetGeometryObjectFromReference(ref)
    except Exception:
        geo_obj = None

    if isinstance(geo_obj, DB.PlanarFace):
        normal = geo_obj.FaceNormal
        if abs(abs(normal.Z) - 1.0) < 0.05:
            return geo_obj.Origin.Z, u"Mặt phẳng nằm ngang ({})".format(elem_label)
        else:
            return (global_pt.Z if global_pt else geo_obj.Origin.Z), u"Mặt phẳng ({})".format(elem_label)

    elif isinstance(geo_obj, DB.Edge):
        curve = geo_obj.AsCurve()
        pt0 = curve.GetEndPoint(0)
        pt1 = curve.GetEndPoint(1)
        if abs(pt0.Z - pt1.Z) < 0.003:
            return pt0.Z, u"Cạnh nằm ngang ({})".format(elem_label)
        else:
            return (global_pt.Z if global_pt else pt0.Z), u"Cạnh ({})".format(elem_label)

    elif isinstance(elem, DB.CurveElement):
        curve = elem.GeometryCurve
        pt0 = curve.GetEndPoint(0)
        pt1 = curve.GetEndPoint(1)
        if abs(pt0.Z - pt1.Z) < 0.003:
            return pt0.Z, u"Đường Line nằm ngang"
        else:
            return (pt0.Z + pt1.Z) / 2.0, u"Đường Line"

    elif isinstance(elem, DB.Level):
        return elem.Elevation, u"Level: {}".format(elem.Name)

    elif isinstance(elem, DB.ReferencePlane):
        plane = elem.GetPlane()
        return plane.Origin.Z, u"Reference Plane: {}".format(elem.Name)

    # Fallback cho Host: dùng global_pt.Z
    if global_pt:
        return global_pt.Z, u"Điểm trên đối tượng ({})".format(elem_label)

    return None, None


def pick_target_elevation():
    """
    Cho phép người dùng click trực tiếp 1 lần vào cạnh hoặc mặt phẳng.
    Tự động nhận diện trên cả File chính lẫn File Link mà KHÔNG cần chọn trước.
    """
    try:
        prompt_msg = (
            "Click chọn 1 cạnh hoặc mặt phẳng nằm ngang để lấy cao độ Z "
            "(hỗ trợ cả File chính và File Link)"
        )
        picked_ref = uidoc.Selection.PickObject(ObjectType.PointOnElement, prompt_msg)
    except OperationCanceledException:
        return None, None
    except Exception:
        return None, None

    return extract_elevation_from_reference(doc, picked_ref)


def update_wall_top(wall, target_z):
    """
    Cập nhật Top Offset hoặc Unconnected Height của tường để đỉnh tường đạt target_z.
    Trả về: (success: bool, message: str, is_attached: bool)
    """
    wall_id_val = get_id_value(wall)
    wall_name = wall.Name if hasattr(wall, "Name") else "Wall"
    label = u"Wall ID {} ({})".format(wall_id_val, wall_name)

    # 1. Lấy Base Constraint & Base Offset
    base_level_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT)
    base_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET)

    base_level_id = (
        base_level_param.AsElementId()
        if base_level_param and base_level_param.HasValue
        else wall.LevelId
    )

    if not base_level_id or base_level_id == DB.ElementId.InvalidElementId:
        return False, u"{}: Không tìm thấy Base Constraint.".format(label), False

    base_level = doc.GetElement(base_level_id)
    if not isinstance(base_level, DB.Level):
        return False, u"{}: Base Constraint không hợp lệ.".format(label), False

    base_offset = base_offset_param.AsDouble() if base_offset_param else 0.0
    base_z = base_level.Elevation + base_offset

    # Kiểm tra chiều cao tường tối thiểu (đỉnh phải cao hơn chân ít nhất ~1.5 mm = 0.005 ft)
    min_height_ft = 0.005
    required_height = target_z - base_z
    if required_height <= min_height_ft:
        base_z_mm = int(round(base_z * FT_TO_MM))
        target_z_mm = int(round(target_z * FT_TO_MM))
        return (
            False,
            u"{}: Cao độ đỉnh đích ({} mm) <= chân tường ({} mm). Chiều cao tường phải > 0.".format(
                label, target_z_mm, base_z_mm
            ),
            False,
        )

    # Kiểm tra tường có bị Attach Top vào sàn/mái không
    is_attached = False
    try:
        top_attached_param = wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_IS_ATTACHED)
        if top_attached_param and top_attached_param.AsInteger() == 1:
            is_attached = True
    except Exception:
        pass

    # 2. Xử lý Top Constraint
    top_constraint_param = wall.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE)
    top_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET)
    unconnected_height_param = wall.get_Parameter(DB.BuiltInParameter.WALL_USER_HEIGHT_PARAM)

    top_level_id = (
        top_constraint_param.AsElementId()
        if top_constraint_param and top_constraint_param.HasValue
        else DB.ElementId.InvalidElementId
    )

    # TRƯỜNG HỢP A: Tường CÓ Top Constraint
    if top_level_id != DB.ElementId.InvalidElementId:
        top_level = doc.GetElement(top_level_id)
        if not isinstance(top_level, DB.Level):
            return False, u"{}: Top Constraint ID không hợp lệ.".format(label), is_attached

        if not top_offset_param or top_offset_param.IsReadOnly:
            return False, u"{}: Tham số Top Offset bị khóa hoặc chỉ đọc.".format(label), is_attached

        # new_top_offset = target_z - top_level.Elevation
        new_top_offset = target_z - top_level.Elevation
        top_offset_param.Set(new_top_offset)

        new_offset_mm = int(round(new_top_offset * FT_TO_MM))
        return (
            True,
            u"{}: Top Offset = {} mm (Top Level: {})".format(label, new_offset_mm, top_level.Name),
            is_attached,
        )

    # TRƯỜNG HỢP B: Tường KHÔNG CÓ Top Constraint (Unconnected)
    else:
        if not unconnected_height_param or unconnected_height_param.IsReadOnly:
            return False, u"{}: Tham số Unconnected Height bị khóa hoặc chỉ đọc.".format(label), is_attached

        # new_height = target_z - base_z
        new_height = target_z - base_z
        unconnected_height_param.Set(new_height)

        new_height_mm = int(round(new_height * FT_TO_MM))
        return (
            True,
            u"{}: Unconnected Height = {} mm".format(label, new_height_mm),
            is_attached,
        )


def main():
    # 1. Lấy danh sách tường (chọn trước hoặc chọn ngay trên màn hình)
    walls = get_selected_walls()
    if not walls:
        return

    # 2. Pick trực tiếp 1 lần: Tự động nhận diện cạnh hoặc mặt phẳng trên cả File chính và Link
    target_z, source_desc = pick_target_elevation()
    if target_z is None:
        return

    target_z_mm = int(round(target_z * FT_TO_MM))

    # 3. Cập nhật tường trong Transaction
    updated_count = 0
    attached_count = 0
    skipped_messages = []

    with revit.Transaction("Height to Elevation"):
        for wall in walls:
            try:
                success, msg, is_attached = update_wall_top(wall, target_z)
                if success:
                    updated_count += 1
                    if is_attached:
                        attached_count += 1
                else:
                    skipped_messages.append(msg)
            except Exception as ex:
                skipped_messages.append(
                    u"Wall ID {}: {}".format(get_id_value(wall), str(ex).strip() or type(ex).__name__)
                )

    # 4. Hiển thị thông báo kết quả
    summary = [
        u"✔ Đã cập nhật thành công: {} / {} tường".format(updated_count, len(walls)),
        u"🎯 Cao độ đích (Z): {} mm ({})".format(target_z_mm, source_desc or u"Được chọn"),
    ]

    if attached_count > 0:
        summary.append(
            u"\n⚠ Lưu ý: Có {} tường đang bị Attach Top vào sàn/mái. "
            u"Giá trị tham số đã được cập nhật, nhưng hình học thực tế có thể vẫn theo đối tượng được Attach.".format(
                attached_count
            )
        )

    if skipped_messages:
        summary.append(u"\n✖ Bỏ qua {} tường không hợp lệ:".format(len(skipped_messages)))
        max_show = 6
        for msg in skipped_messages[:max_show]:
            summary.append(u" - " + msg)
        if len(skipped_messages) > max_show:
            summary.append(u" ... và {} tường khác.".format(len(skipped_messages) - max_show))

    forms.alert("\n".join(summary), title="Height to Elevation - Hoàn thành")


if __name__ == "__main__":
    main()
