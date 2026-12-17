# -*- coding: utf-8 -*-
"""Change wall top constraint while preserving current top elevation."""

import clr

clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")

from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from pyrevit import revit, DB, forms


__title__ = "Wall Top"
__doc__ = (
    u"Chọn nhiều tường -> chọn Top Constraint mới -> "
    u"tự động tính lại Top Offset để giữ nguyên chiều cao đỉnh hiện tại."
)


doc = revit.doc
uidoc = revit.uidoc

FT_TO_M = 0.3048
FT_TO_MM = 304.8


class WallSelectionFilter(ISelectionFilter):
    def AllowElement(self, element):
        return isinstance(element, DB.Wall)

    def AllowReference(self, reference, point):
        return False


class LevelOption(object):
    def __init__(self, level):
        self.level = level
        self.name = self._build_name()

    def _build_name(self):
        elevation_mm = int(round(self.level.Elevation * FT_TO_MM))
        return u"{} (Cao độ: {} mm)".format(self.level.Name, elevation_mm)

    def __str__(self):
        return self.name


def get_selected_walls():
    selected_walls = []

    for element_id in uidoc.Selection.GetElementIds():
        element = doc.GetElement(element_id)
        if isinstance(element, DB.Wall):
            selected_walls.append(element)

    if selected_walls:
        return selected_walls

    try:
        picked_refs = uidoc.Selection.PickObjects(
            ObjectType.Element,
            WallSelectionFilter(),
            "Chon cac tuong can doi Top Constraint",
        )
    except Exception:
        return []

    return [doc.GetElement(ref.ElementId) for ref in picked_refs]


def get_level_from_param(element, built_in_parameter, fallback_id=None):
    parameter = element.get_Parameter(built_in_parameter)
    level_id = fallback_id

    if parameter and parameter.HasValue:
        level_id = parameter.AsElementId()

    if level_id and level_id != DB.ElementId.InvalidElementId:
        level = doc.GetElement(level_id)
        if isinstance(level, DB.Level):
            return level

    return None


def get_current_top_elevation(wall):
    base_level = get_level_from_param(
        wall,
        DB.BuiltInParameter.WALL_BASE_CONSTRAINT,
        wall.LevelId,
    )
    if base_level is None:
        return None

    base_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET)
    base_offset = base_offset_param.AsDouble() if base_offset_param else 0.0

    top_level = get_level_from_param(wall, DB.BuiltInParameter.WALL_HEIGHT_TYPE)
    if top_level is not None:
        top_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET)
        top_offset = top_offset_param.AsDouble() if top_offset_param else 0.0
        return top_level.Elevation + top_offset

    unconnected_height_param = wall.get_Parameter(
        DB.BuiltInParameter.WALL_USER_HEIGHT_PARAM
    )
    if unconnected_height_param and unconnected_height_param.HasValue:
        return (
            base_level.Elevation
            + base_offset
            + unconnected_height_param.AsDouble()
        )

    return None


def collect_levels():
    levels = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.Level)
        .WhereElementIsNotElementType()
        .ToElements()
    )
    return sorted(levels, key=lambda level: (level.Elevation, level.Name))


def main():
    walls = get_selected_walls()
    if not walls:
        forms.alert("Khong co tuong nao duoc chon.", exitscript=True)

    levels = collect_levels()
    if not levels:
        forms.alert("Project khong co Level nao de chon.", exitscript=True)

    level_options = [LevelOption(level) for level in levels]
    selected_option = forms.SelectFromList.show(
        level_options,
        title="Chon Top Constraint moi",
        button_name="Cap nhat tuong",
        multiselect=False,
        width=450,
        height=500,
    )

    if not selected_option:
        forms.alert("Ban chua chon Top Constraint moi.", exitscript=True)

    new_top_level = selected_option.level

    updated_count = 0
    skipped_messages = []

    with revit.Transaction("Change wall top constraint"):
        for wall in walls:
            wall_label = u"Wall ID {}".format(wall.Id.IntegerValue)

            top_constraint_param = wall.get_Parameter(
                DB.BuiltInParameter.WALL_HEIGHT_TYPE
            )
            top_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET)

            if top_constraint_param is None or top_offset_param is None:
                skipped_messages.append(
                    u"{}: khong tim thay tham so Top Constraint/Top Offset.".format(
                        wall_label
                    )
                )
                continue

            if top_constraint_param.IsReadOnly or top_offset_param.IsReadOnly:
                skipped_messages.append(
                    u"{}: tham so dang bi khoa hoac khong the sua.".format(
                        wall_label
                    )
                )
                continue

            current_top_elevation = get_current_top_elevation(wall)
            if current_top_elevation is None:
                skipped_messages.append(
                    u"{}: khong doc duoc cao do dinh hien tai.".format(wall_label)
                )
                continue

            try:
                new_top_offset = current_top_elevation - new_top_level.Elevation
                top_constraint_param.Set(new_top_level.Id)
                top_offset_param.Set(new_top_offset)
                updated_count += 1
            except Exception as ex:
                skipped_messages.append(
                    u"{}: {}".format(wall_label, str(ex).strip() or type(ex).__name__)
                )

    summary_lines = [
        u"Da cap nhat {} / {} tuong.".format(updated_count, len(walls)),
        u"Top Constraint moi: {}".format(selected_option.name),
    ]

    if skipped_messages:
        preview_count = min(10, len(skipped_messages))
        summary_lines.append(u"Bo qua {} tuong:".format(len(skipped_messages)))
        summary_lines.extend(skipped_messages[:preview_count])

        if len(skipped_messages) > preview_count:
            summary_lines.append(u"... va {} tuong khac.".format(len(skipped_messages) - preview_count))

    forms.alert("\n".join(summary_lines))


if __name__ == "__main__":
    main()
