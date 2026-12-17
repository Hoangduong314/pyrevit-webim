# -*- coding: utf-8 -*-
"""Thư viện xử lý chung cho bộ công cụ Align / Distribute / Spacing theo hệ trục View hiện hành."""

from pyrevit import revit, DB, forms, script

TOLERANCE = 1e-6


def mm_to_ft(mm_val):
    return float(mm_val) / 304.8


def ft_to_mm(ft_val):
    return float(ft_val) * 304.8


def get_view_axes(view):
    """Lấy hệ trục Right (ngang) và Up (dọc) theo màn hình của View hiện hành."""
    try:
        right = view.RightDirection
        up = view.UpDirection
        if right and up and right.GetLength() > 1e-6 and up.GetLength() > 1e-6:
            return right.Normalize(), up.Normalize()
    except Exception:
        pass
    return DB.XYZ.BasisX, DB.XYZ.BasisY


def get_element_bounds(el, doc, view, right_dir, up_dir):
    """Tính biên (min_x, max_x, min_y, max_y) của vật thể chiếu lên hệ trục (right_dir, up_dir) của View."""
    # Ưu tiên lấy BoundingBox trong View hiện hành (hỗ trợ cả 2D Annotation, TextNote, Tag, Viewport, Detail Item và 3D Model)
    bb = None
    try:
        bb = el.get_BoundingBox(view)
    except Exception:
        pass
    if bb is None:
        try:
            bb = el.get_BoundingBox(None)
        except Exception:
            pass

    pts_world = []
    if bb is not None:
        bmin = bb.Min
        bmax = bb.Max
        trans = bb.Transform if bb.Transform is not None else DB.Transform.Identity
        for x in (bmin.X, bmax.X):
            for y in (bmin.Y, bmax.Y):
                for z in (bmin.Z, bmax.Z):
                    pts_world.append(trans.OfPoint(DB.XYZ(x, y, z)))
    else:
        # Fallback về Location nếu không có BoundingBox
        loc = getattr(el, "Location", None)
        if isinstance(loc, DB.LocationPoint):
            pts_world.append(loc.Point)
        elif isinstance(loc, DB.LocationCurve) and loc.Curve is not None:
            pts_world.append(loc.Curve.GetEndPoint(0))
            pts_world.append(loc.Curve.GetEndPoint(1))

    if not pts_world:
        return None

    xs = [pt.DotProduct(right_dir) for pt in pts_world]
    ys = [pt.DotProduct(up_dir) for pt in pts_world]

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    return {
        "element": el,
        "id": el.Id,
        "min_x": min_x,
        "max_x": max_x,
        "center_x": (min_x + max_x) * 0.5,
        "width": max_x - min_x,
        "min_y": min_y,
        "max_y": max_y,
        "center_y": (min_y + max_y) * 0.5,
        "height": max_y - min_y,
    }


def get_selected_elements(min_count=2, action_name=u"Align"):
    """Lấy danh sách đối tượng đang chọn hoặc yêu cầu người dùng quét chọn."""
    elems = list(revit.get_selection().elements)
    if len(elems) < min_count:
        try:
            refs = revit.pick_elements(
                message=u"Chọn ít nhất {} vật thể để thực hiện {}".format(min_count, action_name)
            )
            elems = list(refs) if refs else []
        except Exception:
            elems = []

    if len(elems) < min_count:
        forms.alert(
            u"Vui lòng chọn ít nhất {} vật thể để thực hiện {}.".format(min_count, action_name),
            title=action_name,
            exitscript=True
        )
    return elems


def prepare_items(elems, doc, view, right_dir, up_dir):
    """Phân loại đối tượng hợp lệ và đối tượng bị bỏ qua (Pinned hoặc không có BoundingBox)."""
    items = []
    skipped = []
    for el in elems:
        if el is None:
            continue
        if getattr(el, "Pinned", False):
            skipped.append((el.Id, u"Bị ghim (Pinned)"))
            continue
        bounds = get_element_bounds(el, doc, view, right_dir, up_dir)
        if bounds is None:
            skipped.append((el.Id, u"Không xác định được khung bao (BoundingBox)"))
            continue
        items.append(bounds)
    return items, skipped


def report_results(action_title, moved_count, unchanged_count, skipped):
    """Hiển thị thông báo kết quả thực thi."""
    output = script.get_output()
    if skipped:
        output.print_md(u"### {} — Đã di chuyển: {}, Giữ nguyên: {}, Bỏ qua: {}".format(
            action_title, moved_count, unchanged_count, len(skipped)
        ))
        for eid, reason in skipped:
            output.print_md(u"- {} : {}".format(output.linkify(eid), reason))
    else:
        forms.toast(
            u"Đã căn chỉnh {} vật thể ({} giữ nguyên)".format(moved_count, unchanged_count),
            title=action_title
        )


def run_align(mode):
    """
    Thực thi căn chỉnh (Align) theo mode:
    - 'left'   : Căn lề trái theo vật thể ngoài cùng bên trái (min_x nhỏ nhất)
    - 'right'  : Căn lề phải theo vật thể ngoài cùng bên phải (max_x lớn nhất)
    - 'center' : Căn giữa theo phương ngang (trung bình cộng biên trái và biên phải tổng thể)
    - 'top'    : Căn lề trên theo vật thể cao nhất (max_y lớn nhất)
    - 'bottom' : Căn lề dưới theo vật thể thấp nhất (min_y nhỏ nhất)
    - 'middle' : Căn giữa theo phương dọc (trung bình cộng biên trên và biên dưới tổng thể)
    """
    mode_titles = {
        "left": u"Align Left (Căn trái)",
        "right": u"Align Right (Căn phải)",
        "center": u"Align Center (Căn giữa ngang)",
        "top": u"Align Top (Căn trên)",
        "bottom": u"Align Bottom (Căn dưới)",
        "middle": u"Align Middle (Căn giữa dọc)",
    }
    action_title = mode_titles.get(mode, u"Align")

    doc = revit.doc
    view = doc.ActiveView
    elems = get_selected_elements(min_count=2, action_name=action_title)
    right_dir, up_dir = get_view_axes(view)
    items, skipped = prepare_items(elems, doc, view, right_dir, up_dir)

    if len(items) < 2:
        forms.alert(
            u"Cần ít nhất 2 vật thể hợp lệ (không bị Pinned và có BoundingBox) để căn chỉnh.",
            title=action_title,
            exitscript=True
        )

    if mode == "left":
        target = min(it["min_x"] for it in items)
    elif mode == "right":
        target = max(it["max_x"] for it in items)
    elif mode == "center":
        overall_min_x = min(it["min_x"] for it in items)
        overall_max_x = max(it["max_x"] for it in items)
        target = (overall_min_x + overall_max_x) * 0.5
    elif mode == "top":
        target = max(it["max_y"] for it in items)
    elif mode == "bottom":
        target = min(it["min_y"] for it in items)
    elif mode == "middle":
        overall_min_y = min(it["min_y"] for it in items)
        overall_max_y = max(it["max_y"] for it in items)
        target = (overall_min_y + overall_max_y) * 0.5
    else:
        return

    moved_count = 0
    unchanged_count = 0

    with revit.Transaction(action_title):
        for it in items:
            if mode == "left":
                delta = target - it["min_x"]
                vec = right_dir * delta
            elif mode == "right":
                delta = target - it["max_x"]
                vec = right_dir * delta
            elif mode == "center":
                delta = target - it["center_x"]
                vec = right_dir * delta
            elif mode == "top":
                delta = target - it["max_y"]
                vec = up_dir * delta
            elif mode == "bottom":
                delta = target - it["min_y"]
                vec = up_dir * delta
            elif mode == "middle":
                delta = target - it["center_y"]
                vec = up_dir * delta

            if abs(delta) <= TOLERANCE:
                unchanged_count += 1
                continue

            try:
                DB.ElementTransformUtils.MoveElement(doc, it["id"], vec)
                moved_count += 1
            except Exception as ex:
                skipped.append((it["id"], str(ex).split("\n")[0]))

    report_results(action_title, moved_count, unchanged_count, skipped)


def run_distribute(direction):
    """
    Phân bổ đều khoảng cách giữa các vật thể (Distribute):
    - direction = 'horizontal' : Phân bổ đều theo phương ngang (giữ nguyên vật thể đầu và cuối)
    - direction = 'vertical'   : Phân bổ đều theo phương dọc (giữ nguyên vật thể đầu và cuối)
    Nếu tổng kích thước các vật thể bằng hoặc lớn hơn khoảng phủ, tự động phân bổ đều theo tâm (Center-to-Center).
    Ngược lại, phân bổ đều khoảng hở (Equal Gap) giữa các vật thể.
    """
    is_horiz = (direction == "horizontal")
    action_title = u"Distribute Horizontally (Phân bổ đều ngang)" if is_horiz else u"Distribute Vertically (Phân bổ đều dọc)"

    doc = revit.doc
    view = doc.ActiveView
    elems = get_selected_elements(min_count=3, action_name=action_title)
    right_dir, up_dir = get_view_axes(view)
    items, skipped = prepare_items(elems, doc, view, right_dir, up_dir)

    if len(items) < 3:
        forms.alert(
            u"Cần ít nhất 3 vật thể hợp lệ (không bị Pinned) để phân bổ đều (Distribute).",
            title=action_title,
            exitscript=True
        )

    axis_vec = right_dir if is_horiz else up_dir
    c_key = "center_x" if is_horiz else "center_y"
    min_key = "min_x" if is_horiz else "min_y"
    max_key = "max_x" if is_horiz else "max_y"
    size_key = "width" if is_horiz else "height"

    items.sort(key=lambda it: (it[c_key], it[min_key]))

    n = len(items)
    overall_min = items[0][min_key]
    overall_max = items[-1][max_key]
    total_span = overall_max - overall_min
    total_sizes = sum(it[size_key] for it in items)

    # Nếu các vật thể có khoảng trống đủ để chia đều khe hở (Equal Gap) và 2 vật ngoài cùng định hình biên
    use_equal_gap = (total_span > total_sizes + TOLERANCE) and (items[-1][c_key] > items[0][c_key] + TOLERANCE)

    moved_count = 0
    unchanged_count = 0

    with revit.Transaction(action_title):
        if use_equal_gap:
            gap = (total_span - total_sizes) / float(n - 1)
            curr_min = items[0][min_key] + items[0][size_key] + gap
            unchanged_count += 2  # Vật đầu và vật cuối giữ nguyên
            for i in range(1, n - 1):
                it = items[i]
                delta = curr_min - it[min_key]
                curr_min += it[size_key] + gap
                if abs(delta) <= TOLERANCE:
                    unchanged_count += 1
                    continue
                try:
                    DB.ElementTransformUtils.MoveElement(doc, it["id"], axis_vec * delta)
                    moved_count += 1
                except Exception as ex:
                    skipped.append((it["id"], str(ex).split("\n")[0]))
        else:
            # Phân bổ đều theo tâm (Equal Center-to-Center)
            first_c = items[0][c_key]
            last_c = items[-1][c_key]
            step = (last_c - first_c) / float(n - 1)
            unchanged_count += 2
            for i in range(1, n - 1):
                it = items[i]
                target_c = first_c + step * i
                delta = target_c - it[c_key]
                if abs(delta) <= TOLERANCE:
                    unchanged_count += 1
                    continue
                try:
                    DB.ElementTransformUtils.MoveElement(doc, it["id"], axis_vec * delta)
                    moved_count += 1
                except Exception as ex:
                    skipped.append((it["id"], str(ex).split("\n")[0]))

    report_results(action_title, moved_count, unchanged_count, skipped)


def run_spacing(direction):
    """
    Đặt khoảng cách chính xác (mm) giữa các vật thể theo phương ngang hoặc dọc:
    - Cho phép chọn kiểu khoảng cách:
      1. Khoảng hở giữa các mép (Edge-to-Edge Gap)
      2. Khoảng cách từ tâm đến tâm (Center-to-Center)
    - Giữ cố định vật thể đầu tiên (bên trái nhất với phương ngang, hoặc dưới cùng với phương dọc).
    """
    is_horiz = (direction == "horizontal")
    action_title = u"Spacing Horizontally (Khoảng cách ngang)" if is_horiz else u"Spacing Vertically (Khoảng cách dọc)"

    doc = revit.doc
    view = doc.ActiveView
    elems = get_selected_elements(min_count=2, action_name=action_title)
    right_dir, up_dir = get_view_axes(view)
    items, skipped = prepare_items(elems, doc, view, right_dir, up_dir)

    if len(items) < 2:
        forms.alert(
            u"Cần ít nhất 2 vật thể hợp lệ (không bị Pinned) để đặt khoảng cách (Spacing).",
            title=action_title,
            exitscript=True
        )

    axis_vec = right_dir if is_horiz else up_dir
    c_key = "center_x" if is_horiz else "center_y"
    min_key = "min_x" if is_horiz else "min_y"
    max_key = "max_x" if is_horiz else "max_y"
    size_key = "width" if is_horiz else "height"

    # Sắp xếp từ Trái sang Phải (ngang) hoặc từ Dưới lên Trên (dọc)
    items.sort(key=lambda it: (it[c_key], it[min_key]))

    # Tính khoảng hở hiện tại giữa 2 vật đầu tiên để làm giá trị gợi ý mặc định
    current_gap_mm = round(ft_to_mm(items[1][min_key] - items[0][max_key]), 1)
    default_val = str(int(current_gap_mm)) if current_gap_mm.is_integer() else str(current_gap_mm)

    mode_options = [
        u"1. Khoảng hở mép - mép (Edge-to-Edge Gap)",
        u"2. Khoảng cách tâm - tâm (Center-to-Center)"
    ]
    selected_mode = forms.CommandSwitchWindow.show(
        mode_options,
        message=u"Chọn chế độ đặt khoảng cách ({}):".format(u"Trái -> Phải" if is_horiz else u"Dưới -> Trên")
    )
    if not selected_mode:
        script.exit()

    is_center_mode = selected_mode.startswith("2.")
    if is_center_mode:
        current_c2c_mm = round(ft_to_mm(items[1][c_key] - items[0][c_key]), 1)
        default_val = str(int(current_c2c_mm)) if current_c2c_mm.is_integer() else str(current_c2c_mm)

    dist_str = forms.ask_for_string(
        default=default_val,
        prompt=u"Nhập khoảng cách (mm) [{}]:".format(
            u"Tâm đến Tâm" if is_center_mode else u"Khe hở giữa 2 mép"
        ),
        title=action_title
    )
    if dist_str is None:
        script.exit()

    try:
        dist_mm = float(dist_str.strip().replace(",", "."))
    except ValueError:
        forms.alert(u"Giá trị khoảng cách không hợp lệ: {}".format(dist_str), title=action_title, exitscript=True)

    dist_ft = mm_to_ft(dist_mm)

    moved_count = 0
    unchanged_count = 1  # Vật thể đầu tiên làm chuẩn giữ nguyên

    with revit.Transaction(action_title):
        if is_center_mode:
            curr_c = items[0][c_key]
            for i in range(1, len(items)):
                it = items[i]
                curr_c += dist_ft
                delta = curr_c - it[c_key]
                if abs(delta) <= TOLERANCE:
                    unchanged_count += 1
                    continue
                try:
                    DB.ElementTransformUtils.MoveElement(doc, it["id"], axis_vec * delta)
                    moved_count += 1
                except Exception as ex:
                    skipped.append((it["id"], str(ex).split("\n")[0]))
        else:
            curr_max = items[0][max_key]
            for i in range(1, len(items)):
                it = items[i]
                target_min = curr_max + dist_ft
                delta = target_min - it[min_key]
                curr_max = target_min + it[size_key]
                if abs(delta) <= TOLERANCE:
                    unchanged_count += 1
                    continue
                try:
                    DB.ElementTransformUtils.MoveElement(doc, it["id"], axis_vec * delta)
                    moved_count += 1
                except Exception as ex:
                    skipped.append((it["id"], str(ex).split("\n")[0]))

    report_results(action_title, moved_count, unchanged_count, skipped)
