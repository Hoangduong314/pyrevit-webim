# -*- coding: utf-8 -*-
"""Create a standalone legend from roof perimeter and grids of a plan view."""
from collections import Counter

from pyrevit import DB, forms, revit, script

__title__ = "Keyplan"
__author__ = "BVP"
__doc__ = u"Từ Site Plan, tạo Legend mới gồm đường bao mái và đường trục đang hiển thị. Cần ít nhất một Legend có sẵn."

DOC = revit.doc
SOURCE = revit.active_view
OUTPUT = script.get_output()
TOL = max(DOC.Application.ShortCurveTolerance, 0.0001)
KEY_TOL = 0.00001


def id_value(element_id):
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


def point_key(point):
    return (int(round(point[0] / KEY_TOL)),
            int(round(point[1] / KEY_TOL)))


def segment_key(segment):
    return tuple(sorted((point_key(segment[0]), point_key(segment[1]))))


def projected_point(point, transform):
    if transform is not None:
        point = transform.OfPoint(point)
    # Dot products preserve a rotated site's orientation, without its elevation.
    return (point.DotProduct(SOURCE.RightDirection),
            point.DotProduct(SOURCE.UpDirection))


def curve_segments(curve, transform=None):
    points = [projected_point(p, transform) for p in curve.Tessellate()]
    result = []
    for first, second in zip(points, points[1:]):
        dx, dy = second[0] - first[0], second[1] - first[1]
        if dx * dx + dy * dy > TOL * TOL:
            result.append((first, second))
    return result


def roof_outline(roof, transform):
    # Top-face edges shared by two facets are ridges/hips, not perimeter.
    # Count per roof (not globally), so coincident independent roofs survive.
    counts = Counter()
    segments = {}
    references = DB.HostObjectUtils.GetTopFaces(roof)
    if not references or references.Count == 0:
        raise ValueError(u"Không lấy được mặt trên của mái")
    for reference in references:
        face = roof.GetGeometryObjectFromReference(reference)
        if not isinstance(face, DB.Face):
            raise ValueError(u"Mặt trên mái không phải Face")
        for loop in face.EdgeLoops:
            for edge in loop:
                for segment in curve_segments(edge.AsCurve(), transform):
                    key = segment_key(segment)
                    counts[key] += 1
                    segments[key] = segment
    # Include inner courtyard/opening boundaries as well as outer eaves.
    result = [segments[key] for key, count in counts.items() if count == 1]
    if not result:
        raise ValueError(u"Không lấy được đường bao mái có chiều dài hợp lệ")
    return result


def visible_elements(document, link=None):
    if link is None:
        collector = DB.FilteredElementCollector(document, SOURCE.Id)
    else:
        # Revit 2024+: obey link visibility in the source host view.
        # Never fall back to all elements in a link, which would include hidden roofs.
        collector = DB.FilteredElementCollector(DOC, SOURCE.Id, link.Id)
    categories = DB.LogicalOrFilter(
        DB.ElementCategoryFilter(DB.BuiltInCategory.OST_Roofs),
        DB.ElementCategoryFilter(DB.BuiltInCategory.OST_Grids))
    return list(collector.WherePasses(categories).WhereElementIsNotElementType())


def collect_sources():
    elements = [(element, None, u"Model hiện tại")
                for element in visible_elements(DOC)]
    issues = []
    links = (DB.FilteredElementCollector(DOC, SOURCE.Id)
             .OfClass(DB.RevitLinkInstance).WhereElementIsNotElementType())
    for link in links:
        linked_doc = link.GetLinkDocument()
        if linked_doc is None:
            continue
        try:
            linked_elements = visible_elements(linked_doc, link)
            transform = link.GetTotalTransform()
            elements.extend((element, transform, link.Name)
                            for element in linked_elements)
        except Exception as error:
            issues.append(u"Link {0}: không đọc được phần đang hiển thị ({1}). "
                          u"Hỗ trợ tự động link cần Revit 2024 trở lên."
                          .format(link.Name, error))
    return elements, issues


def choose_style(title):
    category = DOC.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
    choices = {}
    for subcategory in category.SubCategories:
        style = subcategory.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
        if style is not None:
            choices[subcategory.Name] = style
    selected = forms.SelectFromList.show(sorted(choices), title=title,
                                          multiselect=False, button_name=u"Chọn")
    if selected is None:
        script.exit()
    return choices[selected]


def unique_name(base):
    existing = set(view.Name for view in DB.FilteredElementCollector(DOC)
                   .OfClass(DB.View))
    name = base
    index = 2
    while name in existing:
        name = u"{0} ({1})".format(base, index)
        index += 1
    return name


def main():
    if DOC.IsFamilyDocument or not isinstance(SOURCE, DB.ViewPlan) or SOURCE.IsTemplate:
        forms.alert(u"Hãy mở một Site Plan / Floor Plan trong project rồi chạy Keyplan.",
                    exitscript=True)
    if abs(abs(SOURCE.ViewDirection.Z) - 1.0) > 0.000001:
        forms.alert(u"View nguồn phải là mặt bằng nằm ngang.", exitscript=True)

    legends = [view for view in DB.FilteredElementCollector(DOC).OfClass(DB.View)
               if view.ViewType == DB.ViewType.Legend and not view.IsTemplate
               and view.CanViewBeDuplicated(DB.ViewDuplicateOption.WithDetailing)]
    if not legends:
        forms.alert(u"Bạn cần tạo mới 1 Legend view trước khi dùng công cụ.\n\n"
                    u"1. Vào View > Legends > Legend.\n"
                    u"2. Đặt tên KEYPLAN TEMPLATE (có thể để trống nội dung).\n"
                    u"3. Quay lại Site Plan và bấm Keyplan lần nữa.\n\n"
                    u"Công cụ sẽ nhân bản Legend này để tạo Keyplan mới; "
                    u"không thay đổi Legend gốc.", title=u"Keyplan - Cần tạo Legend view",
                    exitscript=True)
    if len(legends) == 1:
        template = legends[0]
    else:
        by_name = {view.Name: view for view in legends}
        selected = forms.SelectFromList.show(
            sorted(by_name), title=u"Chọn Legend làm nền (nội dung bản sao sẽ được xóa)",
            multiselect=False, button_name=u"Chọn")
        if selected is None:
            return
        template = by_name[selected]

    name = forms.ask_for_string(default=u"KEYPLAN - {0}".format(SOURCE.Name),
                                prompt=u"Tên Legend Keyplan mới", title="Keyplan")
    if not name or not name.strip():
        return
    name = unique_name(name.strip())
    scale_text = forms.ask_for_string(default=str(SOURCE.Scale),
                                      prompt=u"Mẫu số tỷ lệ (ví dụ 500 cho 1:500)",
                                      title=u"Tỷ lệ Legend")
    if scale_text is None:
        return
    try:
        scale = int(scale_text)
        if scale < 1 or scale > 24000:
            raise ValueError()
    except (ValueError, TypeError):
        forms.alert(u"Tỷ lệ phải là số nguyên từ 1 đến 24000.")
        return
    roof_style = choose_style(u"Kiểu nét đường bao mái")
    grid_style = choose_style(u"Kiểu nét đường trục")

    sources, issues = collect_sources()
    roof_segments, grid_segments = {}, {}
    roof_count, grid_count = 0, 0
    for element, transform, source_name in sources:
        try:
            if isinstance(element, DB.RoofBase):
                segments = roof_outline(element, transform)
                target = roof_segments
                roof_count += 1
            elif isinstance(element, DB.Grid):
                curves = []
                if transform is None:
                    try:
                        curves = list(element.GetCurvesInView(DB.DatumExtentType.ViewSpecific,
                                                              SOURCE))
                    except Exception:
                        curves = []
                if not curves:
                    curves = [element.Curve]
                segments = []
                for curve in curves:
                    segments.extend(curve_segments(curve, transform))
                target = grid_segments
                grid_count += 1
            else:
                issues.append(u"{0} | ID {1}: loại mái/trục chưa hỗ trợ ({2})"
                              .format(source_name, id_value(element.Id), element.GetType().Name))
                continue
            for segment in segments:
                target[segment_key(segment)] = segment
        except Exception as error:
            issues.append(u"{0} | ID {1}: {2}"
                          .format(source_name, id_value(element.Id), error))

    if issues:
        OUTPUT.print_md(u"### Đối tượng/link không xử lý được")
        for issue in issues:
            OUTPUT.print_md(u"- {0}".format(issue))
        if not forms.alert(u"Có {0} đối tượng/link không xử lý được; xem bảng Output. "
                           u"Tiếp tục với phần lấy được?".format(len(issues)),
                           yes=True, no=True):
            return
    if not roof_segments and not grid_segments:
        forms.alert(u"Không tìm thấy đường bao mái hoặc trục hợp lệ trong view này.")
        return

    # Remove exact coincident grid/roof lines too; roof style has priority.
    for key in roof_segments:
        grid_segments.pop(key, None)
    all_segments = list(roof_segments.values()) + list(grid_segments.values())
    points = [point for segment in all_segments for point in segment]
    center_x = (min(p[0] for p in points) + max(p[0] for p in points)) / 2.0
    center_y = (min(p[1] for p in points) + max(p[1] for p in points)) / 2.0
    transaction = DB.Transaction(DOC, "WeBIM - Create Keyplan Legend")
    legend = None
    counts = [0, 0]
    try:
        transaction.Start()
        legend = DOC.GetElement(template.Duplicate(DB.ViewDuplicateOption.WithDetailing))
        # Detach only the COPY from a view template so its scale/styles can change.
        legend.ViewTemplateId = DB.ElementId.InvalidElementId
        legend.Name = name
        owned = (DB.FilteredElementCollector(DOC).OwnedByView(legend.Id)
                 .WhereElementIsNotElementType().ToElementIds())
        if owned.Count:
            DOC.Delete(owned)
        legend.Scale = scale
        DOC.Regenerate()
        origin = legend.Origin
        right, up = legend.RightDirection, legend.UpDirection
        for index, pair in enumerate(((roof_segments, roof_style),
                                       (grid_segments, grid_style))):
            segments, style = pair
            for segment in segments.values():
                xyz = [origin.Add(right.Multiply(point[0] - center_x))
                       .Add(up.Multiply(point[1] - center_y)) for point in segment]
                line = DOC.Create.NewDetailCurve(legend, DB.Line.CreateBound(xyz[0], xyz[1]))
                line.LineStyle = style
                counts[index] += 1
        status = transaction.Commit()
        if status != DB.TransactionStatus.Committed:
            raise RuntimeError(u"Revit không commit transaction: {0}".format(status))
    except Exception as error:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        forms.alert(u"Không tạo được Keyplan. Transaction chưa commit được rollback.\n{0}"
                    .format(error))
        return
    finally:
        transaction.Dispose()

    OUTPUT.print_md(u"### Đã tạo Legend: {0}".format(legend.Name))
    OUTPUT.print_md(u"Nguồn: **{0}** | Tỷ lệ **1:{1}**".format(SOURCE.Name, scale))
    OUTPUT.print_md(u"{0} mái, {1} trục → **{2}** đoạn bao mái + **{3}** đoạn trục."
                    .format(roof_count, grid_count, counts[0], counts[1]))
    OUTPUT.print_md(u"Đường cong được chia đoạn; gồm cả bao lỗ mở. "
                    u"Không gộp boolean các mái chồng lấn; không tạo ký hiệu đầu trục. "
                    u"Chỉ xét đối tượng collector thấy trong view, không cắt đường theo crop.")
    try:
        revit.uidoc.ActiveView = legend
    except Exception:
        forms.alert(u"Đã tạo Legend '{0}'. Mở từ Project Browser > Legends."
                    .format(legend.Name))


if __name__ == "__main__":
    main()
