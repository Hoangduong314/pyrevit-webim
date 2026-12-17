# -*- coding: utf-8 -*-
"""Synchronize viewport positions on sheets to match a selected reference view."""

__title__ = "Sync View\nPosition"
__author__ = "WeBIM"
__doc__ = u"Đồng bộ vị trí của các View trên Sheet theo 1 View chuẩn được chọn. Hỗ trợ chọn hàng loạt View/Sheet từ Project Browser hoặc trong Sheet."

import os
import re
from pyrevit import revit, DB, UI, forms

doc = revit.doc
uidoc = revit.uidoc

FEET_TO_MM = 304.8

VIEW_TYPE_NAMES = {
    DB.ViewType.FloorPlan: u"Floor Plan",
    DB.ViewType.CeilingPlan: u"Ceiling Plan",
    DB.ViewType.Elevation: u"Elevation",
    DB.ViewType.Section: u"Section",
    DB.ViewType.Detail: u"Detail View",
    DB.ViewType.EngineeringPlan: u"Structural Plan",
    DB.ViewType.AreaPlan: u"Area Plan",
    DB.ViewType.ThreeD: u"3D View",
    DB.ViewType.DraftingView: u"Drafting View",
    DB.ViewType.Legend: u"Legend",
    DB.ViewType.Rendering: u"Rendering",
}

NON_MODEL_VIEW_TYPES = set([
    DB.ViewType.DraftingView,
    DB.ViewType.Legend,
    DB.ViewType.Rendering,
    DB.ViewType.DrawingSheet,
    DB.ViewType.Schedule,
])


def get_id_val(element_id):
    """Returns integer value of an ElementId across all Revit versions."""
    if element_id is None:
        return -1
    try:
        return int(element_id.Value)
    except AttributeError:
        return int(element_id.IntegerValue)


def natural_sort_key(text):
    """Natural sort key for sheet numbers and view names."""
    if not text:
        return []
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r'(\d+)', text)]


class ViewportSelectionFilter(UI.Selection.ISelectionFilter):
    """Allows picking only Viewport elements on a Sheet."""
    def AllowElement(self, elem):
        return isinstance(elem, DB.Viewport)

    def AllowReference(self, reference, position):
        return False


class PlacedViewportItem(object):
    """Represents a single placed Viewport on a Sheet."""
    def __init__(self, viewport, view, sheet, is_preselected=False):
        self.viewport = viewport
        self.view = view
        self.sheet = sheet
        self.vp_id = get_id_val(viewport.Id)
        self.view_id = get_id_val(view.Id)
        self.sheet_id = get_id_val(sheet.Id)

        self._sheet_number = sheet.SheetNumber or ""
        self._sheet_name = sheet.Name or ""

        detail_param = viewport.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
        self._detail_number = (detail_param.AsString() if detail_param else "") or ""

        self._view_name = view.Name or ""
        self._view_type = view.ViewType
        self._view_type_name = VIEW_TYPE_NAMES.get(view.ViewType, str(view.ViewType))

        try:
            self._scale = int(view.Scale) if view.Scale else 1
        except Exception:
            self._scale = 1

        self.is_preselected = bool(is_preselected)
        self._is_selected = bool(is_preselected)
        self.on_select_changed = None
        self.refresh_position_cache()

    def refresh_position_cache(self):
        try:
            center = self.viewport.GetBoxCenter()
            self._center_x_mm = round(center.X * FEET_TO_MM, 1)
            self._center_y_mm = round(center.Y * FEET_TO_MM, 1)
        except Exception:
            self._center_x_mm = 0.0
            self._center_y_mm = 0.0

    @property
    def IsSelected(self):
        return self._is_selected

    @IsSelected.setter
    def IsSelected(self, value):
        self._is_selected = bool(value)
        if self.on_select_changed is not None:
            try:
                self.on_select_changed()
            except Exception:
                pass

    @property
    def SheetNumber(self):
        return self._sheet_number

    @property
    def SheetName(self):
        return self._sheet_name

    @property
    def DetailNumber(self):
        return self._detail_number

    @property
    def ViewName(self):
        return self._view_name

    @property
    def ViewTypeName(self):
        return self._view_type_name

    @property
    def ScaleDisplay(self):
        if self._view_type == DB.ViewType.Rendering:
            return "-"
        return u"1:{}".format(self._scale)

    @property
    def CenterMmDisplay(self):
        return u"({:.1f}, {:.1f})".format(self._center_x_mm, self._center_y_mm)

    @property
    def NoteDisplay(self):
        return u"Đã chọn trước" if self.is_preselected else u""

    @property
    def FullLabel(self):
        det = u" [Det {}]".format(self._detail_number) if self._detail_number else u""
        return u"[{} - {}]{}  {}  ({} | {})".format(
            self._sheet_number,
            self._sheet_name,
            det,
            self._view_name,
            self._view_type_name,
            self.ScaleDisplay
        )

    @property
    def SearchText(self):
        return u"{} {} {} {} {}".format(
            self._sheet_number,
            self._sheet_name,
            self._detail_number,
            self._view_name,
            self._view_type_name
        ).lower()


def collect_preselected_viewport_ids():
    """Resolves current Revit selection (Viewports, Views, or Sheets in Project Browser) to Viewport IDs."""
    selected_ids = list(uidoc.Selection.GetElementIds())
    preselected_vp_ids = set()
    explicit_first_vp_id = None

    if not selected_ids:
        return preselected_vp_ids, explicit_first_vp_id

    # Map view_id -> list of viewport_ids for fast lookup when views are selected in Project Browser
    all_vps = DB.FilteredElementCollector(doc).OfClass(DB.Viewport).ToElements()
    view_to_vp_ids = {}
    for vp in all_vps:
        vid = get_id_val(vp.ViewId)
        view_to_vp_ids.setdefault(vid, []).append(get_id_val(vp.Id))

    for eid in selected_ids:
        elem = doc.GetElement(eid)
        if elem is None:
            continue

        if isinstance(elem, DB.Viewport):
            vp_id = get_id_val(elem.Id)
            preselected_vp_ids.add(vp_id)
            if explicit_first_vp_id is None:
                explicit_first_vp_id = vp_id

        elif isinstance(elem, DB.ViewSheet):
            for vp_eid in elem.GetAllViewports():
                vp_id = get_id_val(vp_eid)
                preselected_vp_ids.add(vp_id)
                if explicit_first_vp_id is None:
                    explicit_first_vp_id = vp_id

        elif isinstance(elem, DB.View) and not elem.IsTemplate:
            vid = get_id_val(elem.Id)
            # Also check if primary view or dependent views are selected
            matched_vp_ids = view_to_vp_ids.get(vid, [])
            for vp_id in matched_vp_ids:
                preselected_vp_ids.add(vp_id)
                if explicit_first_vp_id is None:
                    explicit_first_vp_id = vp_id

    return preselected_vp_ids, explicit_first_vp_id


def collect_all_placed_viewports(preselected_vp_ids):
    """Collects all valid placed Viewports on Sheets in the project."""
    all_vps = DB.FilteredElementCollector(doc).OfClass(DB.Viewport).ToElements()
    items = []

    for vp in all_vps:
        if vp.SheetId == DB.ElementId.InvalidElementId or vp.ViewId == DB.ElementId.InvalidElementId:
            continue
        sheet = doc.GetElement(vp.SheetId)
        view = doc.GetElement(vp.ViewId)
        if not sheet or not view or view.IsTemplate:
            continue

        vp_id = get_id_val(vp.Id)
        is_pre = vp_id in preselected_vp_ids
        items.append(PlacedViewportItem(vp, view, sheet, is_preselected=is_pre))

    items.sort(key=lambda x: (
        natural_sort_key(x.SheetNumber),
        natural_sort_key(x.DetailNumber),
        natural_sort_key(x.ViewName)
    ))
    return items


def can_align_by_model(ref_view, target_view):
    """Checks if two views can be aligned using 3D Model Origin coordinates."""
    if ref_view.ViewType in NON_MODEL_VIEW_TYPES or target_view.ViewType in NON_MODEL_VIEW_TYPES:
        return False
    try:
        # Views must have parallel projection planes (same RightDirection and UpDirection)
        dot_right = ref_view.RightDirection.DotProduct(target_view.RightDirection)
        dot_up = ref_view.UpDirection.DotProduct(target_view.UpDirection)
        return dot_right > 0.999 and dot_up > 0.999
    except Exception:
        return False


def get_model_origin_on_sheet(vp, view):
    """Computes the exact 2D position on the Sheet (in feet) corresponding to Model Origin (0,0,0)."""
    # Method 1: Revit 2022+ exact ProjectionToSheetTransform
    if hasattr(vp, "GetProjectionToSheetTransform") and hasattr(view, "GetModelToProjectionTransforms"):
        try:
            transforms = view.GetModelToProjectionTransforms()
            if transforms and transforms.Count == 1:
                m2p = transforms[0].GetModelToProjectionTransform()
                p2s = vp.GetProjectionToSheetTransform()
                if m2p is not None and p2s is not None:
                    proj_pt = m2p.OfPoint(DB.XYZ.Zero)
                    sheet_pt = p2s.OfPoint(proj_pt)
                    return DB.XYZ(sheet_pt.X, sheet_pt.Y, 0.0)
        except Exception:
            pass

    # Method 2: Universal calculation via View.Origin, RightDirection, UpDirection, Scale, and Outline
    scale = float(max(view.Scale, 1))
    vec = DB.XYZ.Zero - view.Origin
    u0 = vec.DotProduct(view.RightDirection) / scale
    v0 = vec.DotProduct(view.UpDirection) / scale

    outline = view.Outline
    uc = 0.5 * (outline.Min.U + outline.Max.U)
    vc = 0.5 * (outline.Min.V + outline.Max.V)

    center = vp.GetBoxCenter()
    return DB.XYZ(center.X + (u0 - uc), center.Y + (v0 - vc), 0.0)


def compute_desired_box_center(ref_item, target_item, mode_model):
    """Calculates the new BoxCenter for target_item's viewport and returns (new_center, used_method_str)."""
    ref_vp = ref_item.viewport
    ref_view = ref_item.view
    target_vp = target_item.viewport
    target_view = target_item.view

    if mode_model and can_align_by_model(ref_view, target_view):
        try:
            ref_origin_sheet = get_model_origin_on_sheet(ref_vp, ref_view)
            target_origin_sheet = get_model_origin_on_sheet(target_vp, target_view)
            delta = ref_origin_sheet - target_origin_sheet
            cur_center = target_vp.GetBoxCenter()
            return DB.XYZ(cur_center.X + delta.X, cur_center.Y + delta.Y, cur_center.Z), u"Theo Hệ trục/Model"
        except Exception:
            pass

    ref_center = ref_vp.GetBoxCenter()
    cur_center = target_vp.GetBoxCenter()
    return DB.XYZ(ref_center.X, ref_center.Y, cur_center.Z), u"Theo Tâm khung nhìn"


class SyncViewPositionWindow(forms.WPFWindow):
    """WPF Dialog for synchronizing viewport positions across sheets."""
    def __init__(self, xaml_path, all_items, initial_ref_item=None):
        self._initialized = False
        self.all_items = all_items
        self.filtered_ref_items = list(all_items)
        self.visible_target_items = []
        self.action = None
        self.selected_ref_item = initial_ref_item or (all_items[0] if all_items else None)

        super(SyncViewPositionWindow, self).__init__(xaml_path)

        for item in self.all_items:
            item.on_select_changed = self.update_status_count

        # Populate Reference View ComboBox
        self.cmb_ref_view.ItemsSource = self.filtered_ref_items
        if self.selected_ref_item in self.filtered_ref_items:
            self.cmb_ref_view.SelectedItem = self.selected_ref_item
        elif self.filtered_ref_items:
            self.cmb_ref_view.SelectedIndex = 0
            self.selected_ref_item = self.filtered_ref_items[0]

        # Check if LabelOffset is supported in this Revit version
        sample_vp = all_items[0].viewport if all_items else None
        has_label_api = sample_vp is not None and hasattr(sample_vp, "LabelOffset")
        if not has_label_api:
            self.chk_sync_title.IsChecked = False
            self.chk_sync_title.IsEnabled = False
            self.cmb_title_mode.IsEnabled = False
            self.chk_sync_title_line.IsChecked = False
            self.chk_sync_title_line.IsEnabled = False

        self._initialized = True
        self.update_ref_info()
        self.refresh_target_list()

    def update_ref_info(self):
        ref = self.cmb_ref_view.SelectedItem
        if not ref:
            self.lbl_ref_info.Text = u"Chưa chọn View chuẩn."
            return
        self.selected_ref_item = ref
        self.lbl_ref_info.Text = (
            u"Sheet: {} - {}   |   View: {} ({})   |   Tỷ lệ: {}   |   Tâm trên Sheet: {} mm"
            .format(ref.SheetNumber, ref.SheetName, ref.ViewName, ref.ViewTypeName,
                    ref.ScaleDisplay, ref.CenterMmDisplay)
        )

    def on_ref_search_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        keyword = (self.txt_ref_search.Text or "").strip().lower()
        current_ref = self.selected_ref_item

        if not keyword:
            self.filtered_ref_items = list(self.all_items)
        else:
            self.filtered_ref_items = [
                item for item in self.all_items if keyword in item.SearchText
            ]

        self._initialized = False
        self.cmb_ref_view.ItemsSource = self.filtered_ref_items
        if current_ref in self.filtered_ref_items:
            self.cmb_ref_view.SelectedItem = current_ref
        elif self.filtered_ref_items:
            self.cmb_ref_view.SelectedIndex = 0
            self.selected_ref_item = self.filtered_ref_items[0]
        self._initialized = True

        self.update_ref_info()
        self.refresh_target_list()

    def on_ref_view_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.update_ref_info()
        self.refresh_target_list()

    def on_title_opt_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        enabled = bool(self.chk_sync_title.IsChecked)
        self.cmb_title_mode.IsEnabled = enabled
        self.chk_sync_title_line.IsEnabled = enabled

    def on_target_filter_changed(self, sender, e):
        if not getattr(self, "_initialized", False):
            return
        self.refresh_target_list()

    def refresh_target_list(self):
        ref = self.selected_ref_item
        ref_vp_id = ref.vp_id if ref else -1
        keyword = (self.txt_target_filter.Text or "").strip().lower()
        same_type_only = bool(self.chk_same_type.IsChecked)
        preselected_only = bool(self.chk_only_preselected.IsChecked)

        filtered = []
        for item in self.all_items:
            # Exclude the reference viewport itself
            if item.vp_id == ref_vp_id:
                continue
            if same_type_only and ref and item.view.ViewType != ref.view.ViewType:
                continue
            if preselected_only and not item.is_preselected:
                continue
            if keyword and keyword not in item.SearchText:
                continue
            filtered.append(item)

        self.visible_target_items = filtered
        self.dg_targets.ItemsSource = self.visible_target_items
        self.dg_targets.Items.Refresh()
        self.update_status_count()

    def update_status_count(self):
        ref_vp_id = self.selected_ref_item.vp_id if self.selected_ref_item else -1
        total_checked = sum(
            1 for item in self.all_items
            if item.IsSelected and item.vp_id != ref_vp_id
        )
        visible_checked = sum(1 for item in self.visible_target_items if item.IsSelected)
        self.lbl_status.Text = u"Đã tick chọn: {} View đích (Đang hiển thị: {}/{})".format(
            total_checked, visible_checked, len(self.visible_target_items)
        )

    def dg_targets_preview_keydown(self, sender, e):
        # Allow pressing Spacebar to toggle checkboxes for all highlighted rows
        try:
            from System.Windows.Input import Key
            if e.Key == Key.Space:
                selected_rows = list(self.dg_targets.SelectedItems)
                if selected_rows:
                    should_check = not all(row.IsSelected for row in selected_rows)
                    for row in selected_rows:
                        row.IsSelected = should_check
                    self.dg_targets.Items.Refresh()
                    self.update_status_count()
                    e.Handled = True
        except Exception:
            pass

    def check_highlighted_click(self, sender, e):
        selected_rows = list(self.dg_targets.SelectedItems)
        if not selected_rows:
            forms.alert(u"Hãy bôi đen (Click hoặc giữ Shift/Ctrl + Click) các dòng trong bảng trước.", title=u"Thông báo")
            return
        should_check = not all(row.IsSelected for row in selected_rows)
        for row in selected_rows:
            row.IsSelected = should_check
        self.dg_targets.Items.Refresh()
        self.update_status_count()

    def select_all_click(self, sender, e):
        for item in self.visible_target_items:
            item.IsSelected = True
        self.dg_targets.Items.Refresh()
        self.update_status_count()

    def select_none_click(self, sender, e):
        for item in self.visible_target_items:
            item.IsSelected = False
        self.dg_targets.Items.Refresh()
        self.update_status_count()

    def pick_ref_click(self, sender, e):
        if not isinstance(doc.ActiveView, DB.ViewSheet):
            forms.alert(
                u"Để Pick trực tiếp trên màn hình, vui lòng mở một Sheet trước.\n"
                u"Nếu đang ở View thường, bạn có thể gõ tìm và chọn View chuẩn trong ô danh sách.",
                title=u"Thông báo"
            )
            return
        self.action = "PICK_REF"
        self.Close()

    def cancel_click(self, sender, e):
        self.action = None
        self.Close()

    def sync_click(self, sender, e):
        if not self.selected_ref_item:
            forms.alert(u"Vui lòng chọn 1 View chuẩn (Reference View).", title=u"Thông báo")
            return

        targets = self.get_checked_targets()
        if not targets:
            forms.alert(u"Vui lòng tick chọn ít nhất 1 View đích trong danh sách để đồng bộ.", title=u"Thông báo")
            return

        self.action = "SYNC"
        self.Close()

    def get_checked_targets(self):
        ref_vp_id = self.selected_ref_item.vp_id if self.selected_ref_item else -1
        return [
            item for item in self.all_items
            if item.IsSelected and item.vp_id != ref_vp_id
        ]


def pick_viewport_on_active_sheet(all_items):
    """Prompts the user to pick a Viewport on the active Sheet and returns the matching PlacedViewportItem."""
    try:
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            ViewportSelectionFilter(),
            u"Click chọn 1 Viewport trên Sheet để làm View chuẩn (Reference View)..."
        )
        if ref:
            picked_id = get_id_val(ref.ElementId)
            for item in all_items:
                if item.vp_id == picked_id:
                    return item
    except Exception:
        # User pressed ESC
        pass
    return None


def determine_initial_reference_item(all_items, preselected_vp_ids, explicit_first_vp_id):
    """Determines the smart default Reference Viewport when opening the tool."""
    if not all_items:
        return None

    by_vp_id = {item.vp_id: item for item in all_items}

    # 1. If user explicitly selected a viewport/view/sheet, use the first one as default reference if only 1 was selected
    if explicit_first_vp_id in by_vp_id and len(preselected_vp_ids) == 1:
        return by_vp_id[explicit_first_vp_id]

    # 2. If active view is a Sheet with viewports, prefer the first viewport on the active sheet
    active_view = doc.ActiveView
    if active_view:
        active_id = get_id_val(active_view.Id)
        if isinstance(active_view, DB.ViewSheet):
            for item in all_items:
                if item.sheet_id == active_id:
                    return item
        else:
            # Active view is a regular view placed on a sheet
            for item in all_items:
                if item.view_id == active_id:
                    return item

    # 3. If user selected multiple items, default to the first preselected item
    if explicit_first_vp_id in by_vp_id:
        return by_vp_id[explicit_first_vp_id]

    return all_items[0]


def sync_viewports(ref_item, target_items, mode_model, axis_mode, sync_title, title_mode_abs, sync_title_line):
    """Executes the transaction to synchronize target viewports to match ref_item."""
    ref_vp = ref_item.viewport
    sync_x = axis_mode in ("XY", "X")
    sync_y = axis_mode in ("XY", "Y")

    # Pre-read reference label properties
    has_label_api = hasattr(ref_vp, "LabelOffset")
    ref_label_offset = None
    ref_label_abs = None
    ref_label_line_len = None

    if has_label_api and sync_title:
        try:
            ref_label_offset = ref_vp.LabelOffset
            ref_min_pt = ref_vp.GetBoxOutline().MinimumPoint
            ref_label_abs = DB.XYZ(
                ref_min_pt.X + ref_label_offset.X,
                ref_min_pt.Y + ref_label_offset.Y,
                0.0
            )
            if sync_title_line and hasattr(ref_vp, "LabelLineLength"):
                ref_label_line_len = ref_vp.LabelLineLength
        except Exception:
            has_label_api = False

    succeeded = []
    errors = []

    t = DB.Transaction(doc, u"WeBIM - Đồng bộ vị trí View trên Sheet")
    t.Start()
    try:
        for item in target_items:
            vp = item.viewport
            was_pinned = False
            try:
                if vp.Pinned:
                    was_pinned = True
                    vp.Pinned = False

                cur_center = vp.GetBoxCenter()
                desired_center, method_used = compute_desired_box_center(ref_item, item, mode_model)

                new_x = desired_center.X if sync_x else cur_center.X
                new_y = desired_center.Y if sync_y else cur_center.Y
                new_center = DB.XYZ(new_x, new_y, cur_center.Z)

                vp.SetBoxCenter(new_center)

                # Sync View Title (LabelOffset & LabelLineLength)
                if has_label_api and sync_title and ref_label_offset is not None:
                    try:
                        if title_mode_abs and ref_label_abs is not None:
                            target_min = vp.GetBoxOutline().MinimumPoint
                            cur_offset = vp.LabelOffset
                            cur_abs_x = target_min.X + cur_offset.X
                            cur_abs_y = target_min.Y + cur_offset.Y

                            final_abs_x = ref_label_abs.X if sync_x else cur_abs_x
                            final_abs_y = ref_label_abs.Y if sync_y else cur_abs_y

                            vp.LabelOffset = DB.XYZ(
                                final_abs_x - target_min.X,
                                final_abs_y - target_min.Y,
                                0.0
                            )
                        else:
                            cur_offset = vp.LabelOffset
                            off_x = ref_label_offset.X if sync_x else cur_offset.X
                            off_y = ref_label_offset.Y if sync_y else cur_offset.Y
                            vp.LabelOffset = DB.XYZ(off_x, off_y, 0.0)

                        if sync_title_line and ref_label_line_len is not None:
                            vp.LabelLineLength = ref_label_line_len
                    except Exception:
                        pass

                if was_pinned:
                    vp.Pinned = True

                item.refresh_position_cache()
                succeeded.append((item, method_used))

            except Exception as ex:
                if was_pinned:
                    try:
                        vp.Pinned = True
                    except Exception:
                        pass
                errors.append((item, str(ex)))

        t.Commit()
    except Exception as ex:
        if t.GetStatus() == DB.TransactionStatus.Started:
            t.RollBack()
        forms.alert(u"Lỗi khi thực thi Transaction:\n{}".format(ex), title=u"Lỗi")
        return

    # Summary dialog
    lines = []
    lines.append(u"VIEW CHUẨN (REFERENCE):")
    lines.append(u"  • [{} - {}] {} ({})".format(
        ref_item.SheetNumber, ref_item.SheetName, ref_item.ViewName, ref_item.CenterMmDisplay
    ))
    lines.append(u"")

    if succeeded:
        lines.append(u"ĐÃ ĐỒNG BỘ THÀNH CÔNG ({} Views):".format(len(succeeded)))
        for item, method_used in succeeded[:25]:
            lines.append(u"  • [{}] {}  ->  {} ({})".format(
                item.SheetNumber, item.ViewName, item.CenterMmDisplay, method_used
            ))
        if len(succeeded) > 25:
            lines.append(u"  ... và {} View khác.".format(len(succeeded) - 25))

    if errors:
        lines.append(u"")
        lines.append(u"LỖI ({} Views):".format(len(errors)))
        for item, err in errors[:10]:
            lines.append(u"  • [{}] {}: {}".format(item.SheetNumber, item.ViewName, err))

    forms.alert(u"\n".join(lines), title=u"Kết quả đồng bộ vị trí View")


def main():
    if doc.IsFamilyDocument:
        forms.alert(u"Công cụ này chỉ hoạt động trong môi trường Project.", exitscript=True)

    preselected_vp_ids, explicit_first_vp_id = collect_preselected_viewport_ids()
    all_items = collect_all_placed_viewports(preselected_vp_ids)

    if len(all_items) < 2:
        forms.alert(
            u"Cần có ít nhất 2 View đã được đặt lên Sheet trong dự án để đồng bộ vị trí.",
            title=u"Thông báo"
        )
        return

    current_ref = determine_initial_reference_item(all_items, preselected_vp_ids, explicit_first_vp_id)
    xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")

    while True:
        window = SyncViewPositionWindow(xaml_path, all_items, initial_ref_item=current_ref)
        window.show_dialog()

        if window.action == "PICK_REF":
            picked = pick_viewport_on_active_sheet(all_items)
            if picked is not None:
                current_ref = picked
            else:
                current_ref = window.selected_ref_item
            continue

        elif window.action == "SYNC":
            ref_item = window.selected_ref_item
            targets = window.get_checked_targets()
            mode_model = bool(window.rb_mode_model.IsChecked)

            if window.rb_axis_x.IsChecked:
                axis_mode = "X"
            elif window.rb_axis_y.IsChecked:
                axis_mode = "Y"
            else:
                axis_mode = "XY"

            sync_title = bool(window.chk_sync_title.IsChecked)
            title_mode_abs = (window.cmb_title_mode.SelectedIndex == 0)
            sync_title_line = bool(window.chk_sync_title_line.IsChecked)

            sync_viewports(
                ref_item,
                targets,
                mode_model=mode_model,
                axis_mode=axis_mode,
                sync_title=sync_title,
                title_mode_abs=title_mode_abs,
                sync_title_line=sync_title_line
            )
            break
        else:
            break


if __name__ == "__main__":
    main()
