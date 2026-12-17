# -*- coding: utf-8 -*-
"""Find and hide overlapping section markers or create View Filters by View Template."""

__title__ = "Hide\nSection"
__author__ = "WeBIM"
__doc__ = (
    u"Tìm và ẩn các ký hiệu mặt cắt (Section) bị trùng vị trí trong View hiện hành "
    u"(hoặc các View/Viewport đang chọn). Hỗ trợ tạo nhanh View Filter để ẩn Section "
    u"lọc bằng View Template của View hoặc View Template hiện tại."
)

import math
import os
import re
from System.Collections.Generic import List
from pyrevit import revit, DB, forms

doc = revit.doc
uidoc = revit.uidoc

FEET_TO_MM = 304.8
ANGLE_COS_TOL = 0.996  # ~5 degrees parallel tolerance
MIN_SEGMENT_OVERLAP_FT = 50.0 / FEET_TO_MM  # 50 mm minimum segment overlap


def get_id_val(element_id):
    """Returns integer value of an ElementId across all Revit versions."""
    if element_id is None or element_id == DB.ElementId.InvalidElementId:
        return -1
    try:
        return int(element_id.Value)
    except AttributeError:
        return int(element_id.IntegerValue)


def make_element_id(int_val):
    """Creates an ElementId from integer across Revit versions."""
    try:
        return DB.ElementId(int(int_val))
    except Exception:
        from System import Int64
        return DB.ElementId(Int64(int_val))


def natural_sort_key(text):
    """Natural sort key for numbers and names."""
    if not text:
        return []
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r'(\d+)', text)
    ]


def sanitize_revit_name(raw_name):
    """Cleans forbidden Revit characters from a filter name."""
    cleaned = re.sub(r'[\\:{}\[\]|;<>?\'~]', '_', raw_name)
    return cleaned[:250].strip()


def is_valid_host_view(view):
    """Checks if a view can host visible section markers."""
    if not view or not isinstance(view, DB.View) or view.IsTemplate:
        return False
    valid_types = set([
        DB.ViewType.FloorPlan,
        DB.ViewType.CeilingPlan,
        DB.ViewType.EngineeringPlan,
        DB.ViewType.AreaPlan,
        DB.ViewType.Section,
        DB.ViewType.Elevation,
        DB.ViewType.Detail,
    ])
    return view.ViewType in valid_types


def get_target_host_views():
    """Resolves active view or preselected views/viewports/sheets to target host views."""
    selected_ids = list(uidoc.Selection.GetElementIds())
    views = []
    seen_ids = set()

    def add_view(v):
        if is_valid_host_view(v):
            vid = get_id_val(v.Id)
            if vid not in seen_ids:
                seen_ids.add(vid)
                views.append(v)

    for eid in selected_ids:
        elem = doc.GetElement(eid)
        if elem is None:
            continue
        if isinstance(elem, DB.Viewport):
            v = doc.GetElement(elem.ViewId)
            add_view(v)
        elif isinstance(elem, DB.ViewSheet):
            for vp_id in elem.GetAllViewports():
                vp = doc.GetElement(vp_id)
                if vp:
                    add_view(doc.GetElement(vp.ViewId))
        elif isinstance(elem, DB.View):
            add_view(elem)

    if not views:
        active = doc.ActiveView
        if isinstance(active, DB.ViewSheet):
            for vp_id in active.GetAllViewports():
                vp = doc.GetElement(vp_id)
                if vp:
                    add_view(doc.GetElement(vp.ViewId))
        else:
            add_view(active)

    return views


def collect_section_views_and_placement_map():
    """Builds fast lookup maps for all Section/Detail views, View Templates, and Sheet placements."""
    all_views = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.View)
        .WhereElementIsNotElementType()
        .ToElements()
    )

    by_id = {}
    by_name = {}
    template_names = {}
    template_elements = {}

    for v in all_views:
        vid = get_id_val(v.Id)
        if v.IsTemplate:
            t_name = v.Name or u""
            template_names[vid] = t_name
            template_elements[vid] = v
            continue
        if v.ViewType in (DB.ViewType.Section, DB.ViewType.Detail):
            by_id[vid] = v
            if v.Name:
                by_name[v.Name] = v

    # Map view_id -> list of (detail_number, sheet_number, sheet_name)
    all_vps = DB.FilteredElementCollector(doc).OfClass(DB.Viewport).ToElements()
    view_placements = {}
    for vp in all_vps:
        if vp.SheetId == DB.ElementId.InvalidElementId or vp.ViewId == DB.ElementId.InvalidElementId:
            continue
        sheet = doc.GetElement(vp.SheetId)
        if not sheet:
            continue
        vid = get_id_val(vp.ViewId)
        det_param = vp.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
        det_num = (det_param.AsString() if det_param else u"") or u""
        sheet_num = sheet.SheetNumber or u""
        sheet_name = sheet.Name or u""
        view_placements.setdefault(vid, []).append((det_num, sheet_num, sheet_name))

    return by_id, by_name, template_names, template_elements, view_placements


def resolve_referenced_section_view(marker_elem, views_by_id, views_by_name):
    """Finds the ViewSection corresponding to a viewer/section marker element."""
    marker_id = get_id_val(marker_elem.Id)

    # 1. Often viewer_id + 1 is the ViewSection created right after the viewer
    candidate = views_by_id.get(marker_id + 1)
    if candidate and candidate.Name == marker_elem.Name:
        return candidate

    # 2. Match by VIEW_NAME parameter or element Name
    name_param = marker_elem.get_Parameter(DB.BuiltInParameter.VIEW_NAME)
    v_name = (name_param.AsString() if name_param else None) or getattr(marker_elem, "Name", None)
    if v_name and v_name in views_by_name:
        return views_by_name[v_name]

    # 3. Try GetDependentElements for ViewSection
    if hasattr(marker_elem, "GetDependentElements"):
        try:
            dep_ids = marker_elem.GetDependentElements(DB.ElementClassFilter(DB.ViewSection))
            for did in dep_ids:
                dv = views_by_id.get(get_id_val(did))
                if dv:
                    return dv
        except Exception:
            pass

    return None


def extract_section_segment_in_host_view(host_view, marker_elem, section_view):
    """
    Computes the 2D cut line segment ((x1, y1), (x2, y2)) of the section marker
    projected into the host_view's coordinate plane (RightDirection, UpDirection).
    """
    h_origin = host_view.Origin
    h_right = host_view.RightDirection
    h_up = host_view.UpDirection

    def project_pt(pt):
        rel = pt - h_origin
        return (rel.DotProduct(h_right), rel.DotProduct(h_up))

    # Method 1: Exact calculation from ViewSection CropBox along its cut plane
    if section_view is not None:
        try:
            cb = section_view.CropBox
            if cb is not None:
                tr = cb.Transform
                b_min = cb.Min
                b_max = cb.Max
                cut_face_pts = [
                    tr.OfPoint(DB.XYZ(b_min.X, b_min.Y, 0.0)),
                    tr.OfPoint(DB.XYZ(b_max.X, b_min.Y, 0.0)),
                    tr.OfPoint(DB.XYZ(b_min.X, b_max.Y, 0.0)),
                    tr.OfPoint(DB.XYZ(b_max.X, b_max.Y, 0.0)),
                ]
                proj_pts = [project_pt(p) for p in cut_face_pts]
                best_pair = None
                max_d2 = -1.0
                for i in range(len(proj_pts)):
                    for j in range(i + 1, len(proj_pts)):
                        dx = proj_pts[j][0] - proj_pts[i][0]
                        dy = proj_pts[j][1] - proj_pts[i][1]
                        d2 = dx * dx + dy * dy
                        if d2 > max_d2:
                            max_d2 = d2
                            best_pair = (proj_pts[i], proj_pts[j])
                if best_pair and max_d2 > 1e-8:
                    return best_pair
        except Exception:
            pass

    # Method 2: Fallback to BoundingBox of marker_elem in host_view
    try:
        bb = marker_elem.get_BoundingBox(host_view)
        if bb is not None:
            tr = bb.Transform
            p1 = project_pt(tr.OfPoint(bb.Min))
            p2 = project_pt(tr.OfPoint(bb.Max))
            return (p1, p2)
    except Exception:
        pass

    return None


def segments_overlap(seg_a, seg_b, tol_ft, require_interval_overlap=True):
    """
    Determines whether two 2D segments seg_a and seg_b are collinear and overlapping
    within perpendicular distance tolerance tol_ft.
    """
    if seg_a is None or seg_b is None:
        return False

    (ax1, ay1), (ax2, ay2) = seg_a
    (bx1, by1), (by2_x, by2_y) = seg_b[0], seg_b[1]

    vax = ax2 - ax1
    vay = ay2 - ay1
    len_a = math.hypot(vax, vay)

    vbx = by2_x - bx1
    vby = by2_y - by1
    len_b = math.hypot(vbx, vby)

    if len_a < 1e-6 or len_b < 1e-6:
        dist = math.hypot(ax1 - bx1, ay1 - by1)
        return dist <= tol_ft

    uax, uay = vax / len_a, vay / len_a
    ubx, uby = vbx / len_b, vby / len_b

    # 1. Check parallel / anti-parallel direction
    dot_dir = abs(uax * ubx + uay * uby)
    if dot_dir < ANGLE_COS_TOL:
        return False

    # 2. Check perpendicular distance from segment B's midpoint to line A
    nx, ny = -uay, uax
    mid_bx = 0.5 * (bx1 + by2_x)
    mid_by = 0.5 * (by1 + by2_y)
    perp_dist = abs((mid_bx - ax1) * nx + (mid_by - ay1) * ny)
    if perp_dist > tol_ft:
        return False

    # 3. Check longitudinal projection interval overlap along uax, uay
    if require_interval_overlap:
        ta1 = 0.0
        ta2 = len_a
        tb1 = (bx1 - ax1) * uax + (by1 - ay1) * uay
        tb2 = (by2_x - ax1) * uax + (by2_y - ay1) * uay

        min_a, max_a = min(ta1, ta2), max(ta1, ta2)
        min_b, max_b = min(tb1, tb2), max(tb1, tb2)

        overlap_len = min(max_a, max_b) - max(min_a, min_b)
        min_required = min(MIN_SEGMENT_OVERLAP_FT, 0.25 * min(len_a, len_b))
        if overlap_len < -tol_ft or overlap_len < min_required:
            return False

    return True


class FilterTemplateOption(object):
    """Represents a selectable View Template option for creating a Section View Filter."""
    def __init__(self, template_id_elem, template_name, tag_note=u""):
        self.template_id = template_id_elem  # ElementId (or InvalidElementId for <None>)
        self.template_id_int = get_id_val(template_id_elem)
        self.template_name = template_name or u"<None>"
        self.tag_note = tag_note or u""

    @property
    def DisplayLabel(self):
        if self.tag_note:
            return u"{}  {}".format(self.template_name, self.tag_note)
        return self.template_name


class SectionMarkerItem(object):
    """Represents a visible Section Marker inside a Host View."""
    def __init__(self, host_view, marker_elem, section_view, template_names, view_placements):
        self.host_view = host_view
        self.host_view_id = get_id_val(host_view.Id)
        self.host_view_name = host_view.Name or u""

        self.marker_elem = marker_elem
        self.marker_id = get_id_val(marker_elem.Id)
        self.section_view = section_view
        self.section_view_id = get_id_val(section_view.Id) if section_view else -1

        # Section Name
        if section_view and section_view.Name:
            self._section_name = section_view.Name
        else:
            name_param = marker_elem.get_Parameter(DB.BuiltInParameter.VIEW_NAME)
            self._section_name = (
                (name_param.AsString() if name_param else None)
                or getattr(marker_elem, "Name", None)
                or u"Section ID {}".format(self.marker_id)
            )

        # View Template
        self._template_name = u"<None>"
        self.template_id_elem = DB.ElementId.InvalidElementId
        if section_view is not None and section_view.ViewTemplateId != DB.ElementId.InvalidElementId:
            self.template_id_elem = section_view.ViewTemplateId
            tid = get_id_val(self.template_id_elem)
            if tid in template_names:
                self._template_name = template_names[tid]
            else:
                t_elem = doc.GetElement(self.template_id_elem)
                if t_elem and t_elem.Name:
                    self._template_name = t_elem.Name

        # Detail Number & Sheet Number
        self._detail_number = u""
        self._sheet_number = u""
        self._sheet_name = u""

        placements = view_placements.get(self.section_view_id, [])
        if placements:
            det_nums = [p[0] for p in placements if p[0]]
            sht_nums = [p[1] for p in placements if p[1]]
            sht_names = [p[2] for p in placements if p[2]]
            self._detail_number = u", ".join(det_nums)
            self._sheet_number = u", ".join(sht_nums)
            self._sheet_name = u", ".join(sht_names)
        else:
            for elem in (section_view, marker_elem):
                if elem is None:
                    continue
                if not self._detail_number:
                    p_det = elem.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
                    if p_det and p_det.AsString():
                        self._detail_number = p_det.AsString().strip()
                if not self._sheet_number:
                    p_sht = elem.get_Parameter(DB.BuiltInParameter.VIEWPORT_SHEET_NUMBER)
                    if p_sht and p_sht.AsString():
                        self._sheet_number = p_sht.AsString().strip()

        # Scale
        self._scale = 100
        if section_view is not None:
            try:
                self._scale = int(section_view.Scale) if section_view.Scale else 1
            except Exception:
                self._scale = 1

        # Segment geometry in host view
        self.segment_2d = extract_section_segment_in_host_view(
            host_view, marker_elem, section_view
        )

        # Overlap group state
        self.group_index = 0
        self.group_size = 1
        self._is_selected_to_hide = False
        self.on_select_changed = None

    @property
    def IsOverlapping(self):
        return self.group_index > 0 and self.group_size > 1

    @property
    def GroupLabel(self):
        if self.IsOverlapping:
            return u"Nhóm #{:02d} ({})".format(self.group_index, self.group_size)
        return u"Không trùng"

    @property
    def HasDetailNumber(self):
        return bool(self._detail_number and self._detail_number != u"-")

    @property
    def DetailNumberDisplay(self):
        return self._detail_number if self._detail_number else u"-"

    @property
    def SheetNumberDisplay(self):
        return self._sheet_number if self._sheet_number else u"Chưa đặt Sheet"

    @property
    def SectionName(self):
        return self._section_name

    @property
    def ViewTemplateName(self):
        return self._template_name

    @property
    def ScaleDisplay(self):
        return u"1:{}".format(self._scale) if self._scale else u"-"

    @property
    def HostViewName(self):
        return self.host_view_name

    @property
    def IsSelectedToHide(self):
        return self._is_selected_to_hide

    @IsSelectedToHide.setter
    def IsSelectedToHide(self, value):
        self._is_selected_to_hide = bool(value)
        if self.on_select_changed is not None:
            try:
                self.on_select_changed()
            except Exception:
                pass

    @property
    def ActionStatusDisplay(self):
        if self._is_selected_to_hide:
            return u"Sẽ ẨN"
        if self.IsOverlapping:
            return u"Giữ lại (Hiện)"
        return u"Hiện"

    @property
    def SearchText(self):
        return u"{} {} {} {} {} {} {}".format(
            self.GroupLabel,
            self.DetailNumberDisplay,
            self.SheetNumberDisplay,
            self._sheet_name,
            self._section_name,
            self._template_name,
            self.host_view_name,
        ).lower()


def collect_visible_section_items(host_views):
    """Collects all visible section markers across the target host views."""
    views_by_id, views_by_name, template_names, template_elements, view_placements = (
        collect_section_views_and_placement_map()
    )

    items = []
    for host_view in host_views:
        collector = (
            DB.FilteredElementCollector(doc, host_view.Id)
            .OfCategory(DB.BuiltInCategory.OST_Viewers)
            .WhereElementIsNotElementType()
        )
        for marker in collector:
            try:
                if marker.IsHidden(host_view):
                    continue
                if not marker.CanBeHidden(host_view):
                    continue
            except Exception:
                pass

            sec_view = resolve_referenced_section_view(marker, views_by_id, views_by_name)
            if sec_view is not None:
                if sec_view.ViewType not in (DB.ViewType.Section, DB.ViewType.Detail):
                    continue
            else:
                type_id = marker.GetTypeId()
                type_elem = doc.GetElement(type_id) if type_id != DB.ElementId.InvalidElementId else None
                if type_elem:
                    fam_param = type_elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_FAMILY_NAME)
                    fam_name = (fam_param.AsString() if fam_param else u"").lower()
                    if "elevation" in fam_name:
                        continue

            item = SectionMarkerItem(
                host_view, marker, sec_view, template_names, view_placements
            )
            items.append(item)

    return items, template_elements


def cluster_overlapping_sections(items, tolerance_mm=50.0, require_interval_overlap=True):
    """
    Groups section items within each host view into connected components of overlapping cut lines.
    Updates item.group_index and item.group_size in place, and returns the list of overlap groups.
    """
    tol_ft = max(float(tolerance_mm), 0.1) / FEET_TO_MM

    for item in items:
        item.group_index = 0
        item.group_size = 1

    by_host = {}
    for item in items:
        by_host.setdefault(item.host_view_id, []).append(item)

    overlap_groups = []
    global_group_idx = 1

    for host_id, host_items in by_host.items():
        n = len(host_items)
        adj = {i: [] for i in range(n)}
        for i in range(n):
            for j in range(i + 1, n):
                if segments_overlap(
                    host_items[i].segment_2d,
                    host_items[j].segment_2d,
                    tol_ft,
                    require_interval_overlap=require_interval_overlap,
                ):
                    adj[i].append(j)
                    adj[j].append(i)

        visited = set()
        for i in range(n):
            if i in visited or not adj[i]:
                continue
            comp_indices = []
            queue = [i]
            visited.add(i)
            while queue:
                curr = queue.pop(0)
                comp_indices.append(curr)
                for nxt in adj[curr]:
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append(nxt)

            if len(comp_indices) > 1:
                comp_items = [host_items[idx] for idx in comp_indices]
                comp_items.sort(
                    key=lambda x: (
                        0 if x.HasDetailNumber else 1,
                        natural_sort_key(x.DetailNumberDisplay),
                        natural_sort_key(x.SheetNumberDisplay),
                        natural_sort_key(x.SectionName),
                    )
                )
                for it in comp_items:
                    it.group_index = global_group_idx
                    it.group_size = len(comp_items)
                overlap_groups.append(comp_items)
                global_group_idx += 1

    items.sort(
        key=lambda x: (
            0 if x.IsOverlapping else 1,
            x.group_index if x.IsOverlapping else 999999,
            0 if x.HasDetailNumber else 1,
            natural_sort_key(x.DetailNumberDisplay),
            natural_sort_key(x.SectionName),
        )
    )
    return overlap_groups


def apply_auto_hide_suggestions(overlap_groups, rule_index=0, preferred_template=None):
    """
    For each overlapping group of sections, picks 1 best section to KEEP (IsSelectedToHide = False)
    and marks the remaining sections in that group to HIDE (IsSelectedToHide = True).
    """
    for group in overlap_groups:
        if not group:
            continue

        def score_item_to_keep(item):
            matches_pref_template = (
                preferred_template
                and preferred_template != u"<Tất cả / Không phân biệt>"
                and item.ViewTemplateName == preferred_template
            )
            has_detail = item.HasDetailNumber
            has_any_template = item.ViewTemplateName != u"<None>"

            if rule_index == 0:
                return (
                    0 if has_detail else 1,
                    0 if matches_pref_template else 1,
                    0 if has_any_template else 1,
                    natural_sort_key(item.DetailNumberDisplay),
                    natural_sort_key(item.SectionName),
                )
            elif rule_index == 1:
                return (
                    0 if matches_pref_template else 1,
                    0 if has_detail else 1,
                    natural_sort_key(item.DetailNumberDisplay),
                    natural_sort_key(item.SectionName),
                )
            else:
                return (
                    natural_sort_key(item.DetailNumberDisplay),
                    natural_sort_key(item.SectionName),
                )

        best_to_keep = min(group, key=score_item_to_keep)
        for item in group:
            item._is_selected_to_hide = (item is not best_to_keep)


def create_view_template_filter_rule(template_id_elem, is_equals):
    """
    Creates a FilterRule on BuiltInParameter.VIEW_TEMPLATE (Category: OST_Viewers / Sections)
    comparing against template_id_elem (ElementId or InvalidElementId).
    Includes fallback to String rule if needed.
    """
    param_id = DB.ElementId(DB.BuiltInParameter.VIEW_TEMPLATE)
    if is_equals:
        return DB.ParameterFilterRuleFactory.CreateEqualsRule(param_id, template_id_elem)
    else:
        return DB.ParameterFilterRuleFactory.CreateNotEqualsRule(param_id, template_id_elem)


def create_and_apply_section_view_filter(host_views, template_option, is_equals, apply_target_mode):
    """
    Creates or updates a ParameterFilterElement for Category 'Sections' (OST_Viewers)
    filtering by View Template, adds it to the target View(s) or their View Template(s),
    and sets Filter Visibility = False (hides matching sections).

    apply_target_mode:
      0 = Auto (apply to Host View's View Template if assigned and filters are controlled, else Host View)
      1 = Apply directly to Host View(s) (detaching or warning if View Template locks Filters)
      2 = Apply only to Host View's View Template(s)
    """
    tmpl_name = template_option.template_name
    tmpl_id_elem = template_option.template_id

    op_prefix = u"EQ" if is_equals else u"NEQ"
    op_desc_vi = u"cùng" if is_equals else u"khác"
    raw_filter_name = u"WeBIM_HideSection_VT_{}_{}".format(op_prefix, tmpl_name)
    filter_name = sanitize_revit_name(raw_filter_name)

    # Resolve target Views / View Templates to receive the Filter
    targets_to_apply = []
    seen_target_ids = set()
    skipped_notes = []

    for hv in host_views:
        hv_tmpl_id = hv.ViewTemplateId
        has_hv_tmpl = hv_tmpl_id is not None and hv_tmpl_id != DB.ElementId.InvalidElementId
        hv_tmpl = doc.GetElement(hv_tmpl_id) if has_hv_tmpl else None

        chosen_target = None
        if apply_target_mode == 0:
            # Auto: if host view has a template that blocks filter overrides on the view, apply to template
            if hv_tmpl is not None and not hv.AreGraphicsOverridesAllowed():
                chosen_target = hv_tmpl
            elif hv_tmpl is not None:
                # Even if not locked, check if VIEW_GRAPHICS_FILTERS is controlled by template
                chosen_target = hv_tmpl
            else:
                chosen_target = hv
        elif apply_target_mode == 1:
            if not hv.AreGraphicsOverridesAllowed() and hv_tmpl is not None:
                res = forms.alert(
                    u"View '{}' đang bị khóa mục Filters bởi View Template '{}'.\n"
                    u"Bạn có muốn gán Filter này vào View Template '{}' luôn không?".format(
                        hv.Name, hv_tmpl.Name, hv_tmpl.Name
                    ),
                    title=u"View đang dùng View Template",
                    yes=True,
                    no=True,
                )
                if res:
                    chosen_target = hv_tmpl
                else:
                    skipped_notes.append(
                        u"{}: Bỏ qua vì bị khóa bởi View Template '{}'".format(hv.Name, hv_tmpl.Name)
                    )
                    continue
            else:
                chosen_target = hv
        else:
            # Mode 2: Only apply to View Template of Host View
            if hv_tmpl is not None:
                chosen_target = hv_tmpl
            else:
                skipped_notes.append(
                    u"{}: View này hiện chưa gán View Template nên được chuyển sang gán trực tiếp vào View".format(
                        hv.Name
                    )
                )
                chosen_target = hv

        if chosen_target is not None:
            tid = get_id_val(chosen_target.Id)
            if tid not in seen_target_ids:
                seen_target_ids.add(tid)
                targets_to_apply.append(chosen_target)

    if not targets_to_apply:
        forms.alert(
            u"Không có View hoặc View Template hợp lệ nào để gán Filter.\n" + u"\n".join(skipped_notes),
            title=u"Thông báo",
        )
        return False

    cat_list = List[DB.ElementId]()
    cat_list.Add(DB.ElementId(DB.BuiltInCategory.OST_Viewers))

    t = DB.Transaction(doc, u"WeBIM - Tạo Filter ẩn Section theo View Template")
    t.Start()
    try:
        # 1. Build FilterRule & ElementParameterFilter
        rule = create_view_template_filter_rule(tmpl_id_elem, is_equals)
        elem_param_filter = DB.ElementParameterFilter(rule)

        # 2. Find existing ParameterFilterElement by name or create a new one
        existing_filters = (
            DB.FilteredElementCollector(doc)
            .OfClass(DB.ParameterFilterElement)
            .ToElements()
        )
        filter_elem = None
        for ef in existing_filters:
            if ef.Name == filter_name:
                filter_elem = ef
                break

        if filter_elem is not None:
            filter_elem.SetCategories(cat_list)
            try:
                filter_elem.SetElementFilter(elem_param_filter)
            except AttributeError:
                rules_list = List[DB.FilterRule]()
                rules_list.Add(rule)
                filter_elem.SetRules(rules_list)
        else:
            try:
                filter_elem = DB.ParameterFilterElement.Create(
                    doc, filter_name, cat_list, elem_param_filter
                )
            except TypeError:
                rules_list = List[DB.FilterRule]()
                rules_list.Add(rule)
                filter_elem = DB.ParameterFilterElement.Create(
                    doc, filter_name, cat_list, rules_list
                )

        # 3. Add filter to target view(s) / template(s) and set Visibility = False (Unchecked)
        applied_names = []
        for target in targets_to_apply:
            if not target.IsFilterApplied(filter_elem.Id):
                target.AddFilter(filter_elem.Id)
            target.SetFilterVisibility(filter_elem.Id, False)
            if hasattr(target, "SetIsFilterEnabled"):
                try:
                    target.SetIsFilterEnabled(filter_elem.Id, True)
                except Exception:
                    pass
            target_type_label = u"View Template" if target.IsTemplate else u"View"
            applied_names.append(u"  • {}: {}".format(target_type_label, target.Name))

        t.Commit()
    except Exception as ex:
        if t.GetStatus() == DB.TransactionStatus.Started:
            t.RollBack()
        forms.alert(
            u"Lỗi khi tạo hoặc gán View Filter:\n{}".format(ex),
            title=u"Lỗi tạo Filter",
        )
        return False

    summary = [
        u"ĐÃ TẠO & ÁP DỤNG VIEW FILTER ẨN SECTION THÀNH CÔNG!",
        u"",
        u"• Tên Filter: {}".format(filter_name),
        u"• Category: Sections (OST_Viewers)",
        u"• Điều kiện ẩn: View Template {} '{}' (Visibility = Off)".format(op_desc_vi, tmpl_name),
        u"",
        u"Đã gán vào ({}):".format(len(applied_names)),
    ] + applied_names

    if skipped_notes:
        summary.append(u"")
        summary.append(u"Lưu ý:")
        for note in skipped_notes:
            summary.append(u"  - {}".format(note))

    forms.alert(u"\n".join(summary), title=u"Kết quả tạo Filter ẩn Section")
    return True


class HideSectionWindow(forms.WPFWindow):
    """Interactive WPF dialog for inspecting/hiding overlapping sections and creating View Filters."""
    ALL_TEMPLATES_OPTION = u"<Tất cả View Template>"
    NO_PREF_TEMPLATE_OPTION = u"<Tất cả / Không phân biệt>"

    def __init__(self, xaml_path, host_views, all_items, template_elements):
        self._initialized = False
        self.host_views = host_views
        self.all_items = all_items
        self.template_elements = template_elements
        self.overlap_groups = []
        self.visible_items = []
        self.result_hide_items = None
        self.filter_action_request = None

        super(HideSectionWindow, self).__init__(xaml_path)

        for item in self.all_items:
            item.on_select_changed = self.on_item_check_changed

        # Header summary of host views
        view_names = [v.Name for v in self.host_views]
        if len(view_names) == 1:
            self.lbl_target_views.Text = u"View đang xử lý: {} (Tổng số Section đang hiển thị: {})".format(
                view_names[0], len(self.all_items)
            )
        else:
            self.lbl_target_views.Text = u"Đang xử lý {} Views: {} (Tổng số Section: {})".format(
                len(view_names), u", ".join(view_names[:4]), len(self.all_items)
            )

        # Populate View Template dropdowns for Section 1 & Section 2
        unique_templates = sorted(
            set(item.ViewTemplateName for item in self.all_items),
            key=natural_sort_key,
        )

        pref_options = [self.NO_PREF_TEMPLATE_OPTION] + unique_templates
        self.cmb_preferred_template.ItemsSource = pref_options
        self.cmb_preferred_template.SelectedIndex = 0

        filter_options = [self.ALL_TEMPLATES_OPTION] + unique_templates
        self.cmb_filter_template.ItemsSource = filter_options
        self.cmb_filter_template.SelectedIndex = 0

        # Populate Section 4: View Filter creation options
        self.populate_view_filter_template_options()

        self._initialized = True
        self.run_clustering_and_suggest(auto_suggest=True)

    def populate_view_filter_template_options(self):
        """Builds the list of View Templates for creating a Revit View Filter."""
        # Collect host view's current View Template(s)
        host_template_ids = set()
        host_template_names = []
        for hv in self.host_views:
            if hv.ViewTemplateId and hv.ViewTemplateId != DB.ElementId.InvalidElementId:
                tid = get_id_val(hv.ViewTemplateId)
                host_template_ids.add(tid)
                t_elem = self.template_elements.get(tid) or doc.GetElement(hv.ViewTemplateId)
                if t_elem and t_elem.Name and t_elem.Name not in host_template_names:
                    host_template_names.append(t_elem.Name)

        if host_template_names:
            self.lbl_host_template_info.Text = u"  (View Template hiện tại của View: {})".format(
                u", ".join(host_template_names)
            )
        else:
            self.lbl_host_template_info.Text = u"  (View hiện tại chưa gán View Template)"

        # Collect template IDs used by visible sections in host view
        section_template_counts = {}
        for item in self.all_items:
            tid = get_id_val(item.template_id_elem)
            section_template_counts[tid] = section_template_counts.get(tid, 0) + 1

        vf_options = []
        added_ids = set()

        # 1. Host View's own View Template(s) first (if any)
        for tid in sorted(host_template_ids):
            t_elem = self.template_elements.get(tid)
            if t_elem:
                cnt = section_template_counts.get(tid, 0)
                note = u"[View Template hiện tại của View" + (
                    u" - có {} Section]".format(cnt) if cnt else u"]"
                )
                vf_options.append(FilterTemplateOption(t_elem.Id, t_elem.Name, note))
                added_ids.add(tid)

        # 2. View Templates currently assigned to visible Sections in the View
        sec_tids_sorted = sorted(
            [tid for tid in section_template_counts.keys() if tid != -1 and tid not in added_ids],
            key=lambda k: natural_sort_key(
                self.template_elements[k].Name if k in self.template_elements else ""
            ),
        )
        for tid in sec_tids_sorted:
            t_elem = self.template_elements.get(tid)
            if t_elem:
                cnt = section_template_counts.get(tid, 0)
                note = u"[Có {} Section trong View]".format(cnt)
                vf_options.append(FilterTemplateOption(t_elem.Id, t_elem.Name, note))
                added_ids.add(tid)

        # 3. Option for <None> (Sections without a View Template)
        none_cnt = section_template_counts.get(-1, 0)
        none_note = u"[Có {} Section chưa gán Template]".format(none_cnt) if none_cnt else u"[Section không có Template]"
        vf_options.append(
            FilterTemplateOption(DB.ElementId.InvalidElementId, u"<None>", none_note)
        )
        added_ids.add(-1)

        # 4. All other View Templates in the project (Section/Detail/Plan templates)
        other_tids = sorted(
            [tid for tid in self.template_elements.keys() if tid not in added_ids],
            key=lambda k: natural_sort_key(self.template_elements[k].Name),
        )
        for tid in other_tids:
            t_elem = self.template_elements[tid]
            vf_options.append(FilterTemplateOption(t_elem.Id, t_elem.Name, u""))

        self.cmb_vf_template.ItemsSource = vf_options
        if vf_options:
            self.cmb_vf_template.SelectedIndex = 0

    def get_tolerance_mm(self):
        raw = (self.txt_tolerance_mm.Text or "50").strip()
        try:
            val = float(raw)
            return max(val, 0.1)
        except ValueError:
            self.txt_tolerance_mm.Text = "50"
            return 50.0

    def run_clustering_and_suggest(self, auto_suggest=True):
        tol_mm = self.get_tolerance_mm()
        req_overlap = bool(self.chk_require_segment_overlap.IsChecked)

        self.overlap_groups = cluster_overlapping_sections(
            self.all_items,
            tolerance_mm=tol_mm,
            require_interval_overlap=req_overlap,
        )

        if not self.overlap_groups and self.chk_only_overlapping.IsChecked:
            self._initialized = False
            self.chk_only_overlapping.IsChecked = False
            self._initialized = True

        if auto_suggest:
            for item in self.all_items:
                item._is_selected_to_hide = False
            rule_idx = self.cmb_keep_rule.SelectedIndex
            pref_tmpl = self.cmb_preferred_template.SelectedItem
            apply_auto_hide_suggestions(self.overlap_groups, rule_idx, pref_tmpl)

        self.refresh_grid()

    def refresh_grid(self):
        if not getattr(self, "_initialized", False):
            return

        keyword = (self.txt_search.Text or "").strip().lower()
        selected_tmpl = self.cmb_filter_template.SelectedItem
        only_overlapping = bool(self.chk_only_overlapping.IsChecked)

        filtered = []
        for item in self.all_items:
            if only_overlapping and not item.IsOverlapping:
                continue
            if (
                selected_tmpl
                and selected_tmpl != self.ALL_TEMPLATES_OPTION
                and item.ViewTemplateName != selected_tmpl
            ):
                continue
            if keyword and keyword not in item.SearchText:
                continue
            filtered.append(item)

        self.visible_items = filtered
        self.dg_sections.ItemsSource = self.visible_items
        self.dg_sections.Items.Refresh()
        self.update_status_bar()

    def on_item_check_changed(self):
        if not getattr(self, "_initialized", False):
            return
        self.dg_sections.Items.Refresh()
        self.update_status_bar()

    def update_status_bar(self):
        total_checked = sum(1 for item in self.all_items if item.IsSelectedToHide)
        overlap_count = sum(len(g) for g in self.overlap_groups)
        group_count = len(self.overlap_groups)
        self.lbl_status.Text = (
            u"Phát hiện: {} nhóm trùng ({} Section)   |   Đã tick ẨN: {} Section   |   Đang hiển thị: {}"
            .format(group_count, overlap_count, total_checked, len(self.visible_items))
        )

    def reanalyze_click(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.run_clustering_and_suggest(auto_suggest=True)

    def on_detection_rule_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.run_clustering_and_suggest(auto_suggest=True)

    def on_keep_rule_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.apply_suggestion_click(sender, e)

    def on_preferred_template_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.apply_suggestion_click(sender, e)

    def apply_suggestion_click(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        rule_idx = self.cmb_keep_rule.SelectedIndex
        pref_tmpl = self.cmb_preferred_template.SelectedItem
        apply_auto_hide_suggestions(self.overlap_groups, rule_idx, pref_tmpl)
        self.dg_sections.Items.Refresh()
        self.update_status_bar()

    def on_filter_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.refresh_grid()

    def dg_sections_preview_keydown(self, sender, e):
        try:
            from System.Windows.Input import Key
            if e.Key == Key.Space:
                selected_rows = list(self.dg_sections.SelectedItems)
                if selected_rows:
                    should_check = not all(row.IsSelectedToHide for row in selected_rows)
                    for row in selected_rows:
                        row._is_selected_to_hide = should_check
                    self.dg_sections.Items.Refresh()
                    self.update_status_bar()
                    e.Handled = True
        except Exception:
            pass

    def dg_sections_double_click(self, sender, e):
        self.zoom_to_selected_rows(show_alert_if_empty=False)

    def zoom_to_click(self, sender, e):
        self.zoom_to_selected_rows(show_alert_if_empty=True)

    def zoom_to_selected_rows(self, show_alert_if_empty=True):
        selected_rows = list(self.dg_sections.SelectedItems)
        if not selected_rows:
            if show_alert_if_empty:
                forms.alert(
                    u"Hãy click chọn (bôi đen) ít nhất 1 dòng trong danh sách để chọn và phóng tới trong Revit.",
                    title=u"Thông báo",
                )
            return

        elem_ids = List[DB.ElementId]()
        for row in selected_rows:
            elem_ids.Add(row.marker_elem.Id)

        try:
            uidoc.Selection.SetElementIds(elem_ids)
            uidoc.ShowElements(elem_ids)
        except Exception:
            pass

    def check_highlighted_click(self, sender, e):
        selected_rows = list(self.dg_sections.SelectedItems)
        if not selected_rows:
            forms.alert(
                u"Hãy bôi đen (Click hoặc giữ Shift/Ctrl + Click) các dòng trong bảng trước.",
                title=u"Thông báo",
            )
            return
        should_check = not all(row.IsSelectedToHide for row in selected_rows)
        for row in selected_rows:
            row._is_selected_to_hide = should_check
        self.dg_sections.Items.Refresh()
        self.update_status_bar()

    def select_all_click(self, sender, e):
        for item in self.visible_items:
            item._is_selected_to_hide = True
        self.dg_sections.Items.Refresh()
        self.update_status_bar()

    def select_none_click(self, sender, e):
        for item in self.visible_items:
            item._is_selected_to_hide = False
        self.dg_sections.Items.Refresh()
        self.update_status_bar()

    def create_view_filter_click(self, sender, e):
        selected_opt = self.cmb_vf_template.SelectedItem
        if not selected_opt:
            forms.alert(u"Vui lòng chọn 1 View Template trong ô 'View Template lọc'.", title=u"Thông báo")
            return

        # Operator index: 0 = Does not equal (hide sections NOT matching template), 1 = Equals (hide sections matching template)
        is_equals = (self.cmb_vf_operator.SelectedIndex == 1)
        apply_target_mode = self.cmb_vf_apply_target.SelectedIndex

        self.filter_action_request = (selected_opt, is_equals, apply_target_mode)
        self.Close()

    def cancel_click(self, sender, e):
        self.result_hide_items = None
        self.filter_action_request = None
        self.Close()

    def hide_click(self, sender, e):
        checked = [item for item in self.all_items if item.IsSelectedToHide]
        if not checked:
            forms.alert(
                u"Vui lòng tick chọn ít nhất 1 Section trong cột 'Ẩn' để thực hiện ẩn khỏi View.",
                title=u"Thông báo",
            )
            return

        warned_groups = []
        for group in self.overlap_groups:
            if all(it.IsSelectedToHide for it in group):
                warned_groups.append(group[0].GroupLabel)

        if warned_groups:
            confirm = forms.alert(
                u"Cảnh báo: Bạn đang tick ẩn TẤT CẢ các Section trong {} ({}).\n"
                u"Nếu tiếp tục, vị trí mặt cắt đó sẽ không còn Section nào hiển thị trên View.\n\n"
                u"Bạn có chắc chắn muốn ẩn tất cả các Section đã chọn không?".format(
                    len(warned_groups), u", ".join(warned_groups[:5])
                ),
                title=u"Xác nhận ẩn toàn bộ nhóm trùng",
                yes=True,
                no=True,
            )
            if not confirm:
                return

        self.result_hide_items = checked
        self.Close()


def hide_selected_sections(items_to_hide):
    """Hides the selected section marker elements in their respective host views."""
    by_host = {}
    for item in items_to_hide:
        by_host.setdefault(item.host_view_id, []).append(item)

    hidden_items = []
    errors = []

    t = DB.Transaction(doc, u"WeBIM - Ẩn Section bị trùng trong View")
    t.Start()
    try:
        for host_id, host_items in by_host.items():
            host_view = host_items[0].host_view
            id_collection = List[DB.ElementId]()
            valid_batch = []

            for item in host_items:
                try:
                    if item.marker_elem.CanBeHidden(host_view) and not item.marker_elem.IsHidden(host_view):
                        id_collection.Add(item.marker_elem.Id)
                        valid_batch.append(item)
                    else:
                        errors.append((item, u"Không thể ẩn hoặc đã bị ẩn trước đó"))
                except Exception as ex:
                    errors.append((item, str(ex)))

            if id_collection.Count > 0:
                try:
                    host_view.HideElements(id_collection)
                    hidden_items.extend(valid_batch)
                except Exception as ex:
                    for item in valid_batch:
                        errors.append((item, str(ex)))

        t.Commit()
    except Exception as ex:
        if t.GetStatus() == DB.TransactionStatus.Started:
            t.RollBack()
        forms.alert(u"Lỗi khi thực thi Transaction:\n{}".format(ex), title=u"Lỗi")
        return

    lines = []
    if hidden_items:
        lines.append(u"ĐÃ ẨN THÀNH CÔNG ({} Section):".format(len(hidden_items)))
        for item in hidden_items[:25]:
            lines.append(
                u"  • [{}] Number: {} | Sheet: {} | {} (Template: {})".format(
                    item.GroupLabel,
                    item.DetailNumberDisplay,
                    item.SheetNumberDisplay,
                    item.SectionName,
                    item.ViewTemplateName,
                )
            )
        if len(hidden_items) > 25:
            lines.append(u"  ... và {} Section khác.".format(len(hidden_items) - 25))

    if errors:
        if lines:
            lines.append(u"")
        lines.append(u"KHÔNG THỂ ẨN ({} Section):".format(len(errors)))
        for item, err in errors[:10]:
            lines.append(u"  • {}: {}".format(item.SectionName, err))

    if lines:
        forms.alert(u"\n".join(lines), title=u"Kết quả ẩn Section")


def main():
    if doc.IsFamilyDocument:
        forms.alert(u"Công cụ này chỉ hoạt động trong môi trường Project.", exitscript=True)

    host_views = get_target_host_views()
    if not host_views:
        forms.alert(
            u"Vui lòng mở một View (Mặt bằng, Mặt cắt, Mặt đứng...) hoặc chọn các Viewport trên Sheet trước khi chạy lệnh.",
            title=u"Thông báo",
        )
        return

    all_items, template_elements = collect_visible_section_items(host_views)
    if not all_items and not template_elements:
        forms.alert(
            u"Không tìm thấy ký hiệu mặt cắt (Section) nào đang hiển thị trong View hiện hành.",
            title=u"Thông báo",
        )
        return

    xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")
    window = HideSectionWindow(xaml_path, host_views, all_items, template_elements)
    window.show_dialog()

    if window.filter_action_request is not None:
        selected_opt, is_equals, apply_target_mode = window.filter_action_request
        create_and_apply_section_view_filter(
            host_views, selected_opt, is_equals, apply_target_mode
        )
    elif window.result_hide_items:
        hide_selected_sections(window.result_hide_items)


if __name__ == "__main__":
    main()
