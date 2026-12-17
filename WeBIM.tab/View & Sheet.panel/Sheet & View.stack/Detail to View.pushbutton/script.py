# -*- coding: utf-8 -*-
"""Synchronize View Names with their Detail Numbers on Sheets."""

__title__ = "Detail to View"

import os
from pyrevit import revit, DB, forms

doc = revit.doc
uidoc = revit.uidoc


def clean_title(name):
    """Cleans the Title on Sheet name."""
    return name.strip()


class ViewRenameItem(object):
    """Data item representing a View to be renamed."""
    def __init__(self, view, viewport, sheet, original_name, detail_number):
        self.view = view
        self.viewport = viewport
        self.sheet = sheet
        self._sheet_number = sheet.SheetNumber if sheet else "No Sheet"
        self._detail_number = detail_number or "None"
        self._original_name = original_name
        self._new_name = original_name

    @property
    def SheetNumber(self):
        return self._sheet_number

    @property
    def DetailNumber(self):
        return self._detail_number

    @property
    def OriginalName(self):
        return self._original_name

    @property
    def NewName(self):
        return self._new_name

    @NewName.setter
    def NewName(self, value):
        self._new_name = value


class RenameWindow(forms.WPFWindow):
    """Interactive WPF Dialog for renaming views with live preview."""
    def __init__(self, xaml_file_path, items):
        self._initialized = False
        self.items = items
        self.result = False
        
        super(RenameWindow, self).__init__(xaml_file_path)
        
        # Set list view source
        self.lst_views.ItemsSource = self.items
        self.lbl_count.Text = str(len(self.items))
        
        self._initialized = True
        # Initial preview update
        self.update_previews()

    def on_settings_changed(self, sender, e):
        # Prevent updates before window is fully initialized
        if not getattr(self, '_initialized', False):
            return
        self.update_previews()

    def update_previews(self):
        prefix = self.txt_prefix.Text or ""
        suffix = self.txt_suffix.Text or ""
        
        for item in self.items:
            candidate_name = generate_new_name(item.OriginalName, item.DetailNumber, prefix, suffix)
            new_name = clean_title(candidate_name)
            
            if not new_name:
                item.NewName = "[Tên trống]"
                continue
                
            item.NewName = new_name
            
        self.lst_views.Items.Refresh()

    def cancel_click(self, sender, e):
        self.Close()

    def sync_click(self, sender, e):
        self.result = True
        self.Close()


def collect_placed_views_info():
    """Collects mapping of View ID -> Viewport and Sheet."""
    all_viewports = DB.FilteredElementCollector(doc).OfClass(DB.Viewport).ToElements()
    
    view_to_viewport = {}
    view_to_sheet = {}
    
    for vp in all_viewports:
        view_id = vp.ViewId
        view_to_viewport[view_id.IntegerValue] = vp
        
        sheet_id = vp.SheetId
        if sheet_id and sheet_id != DB.ElementId.InvalidElementId:
            sheet = doc.GetElement(sheet_id)
            if sheet:
                view_to_sheet[view_id.IntegerValue] = sheet
                
    return view_to_viewport, view_to_sheet


def get_selected_views_info(view_to_viewport, view_to_sheet):
    """Resolves selected elements (Views or Viewports) to View objects with viewport and sheet details."""
    selected_ids = uidoc.Selection.GetElementIds()
    resolved_views = []
    seen_view_ids = set()
    
    # Process explicit selection
    for element_id in selected_ids:
        element = doc.GetElement(element_id)
        if not element:
            continue
            
        view = None
        # If viewport is selected, get its view
        if isinstance(element, DB.Viewport):
            view = doc.GetElement(element.ViewId)
        # If view is selected
        elif isinstance(element, DB.View) and not element.IsTemplate:
            view = element
            
        if view and view.Id.IntegerValue not in seen_view_ids:
            seen_view_ids.add(view.Id.IntegerValue)
            vp = view_to_viewport.get(view.Id.IntegerValue)
            sheet = view_to_sheet.get(view.Id.IntegerValue)
            resolved_views.append((view, vp, sheet))
            
    # If selection is empty, prompt list selection
    if not resolved_views:
        # Collect all detail, section, drafting views that are placed on sheets
        all_views = DB.FilteredElementCollector(doc).OfClass(DB.View).WhereElementIsNotElementType().ToElements()
        placeable_types = [
            DB.ViewType.Detail, 
            DB.ViewType.Section, 
            DB.ViewType.DraftingView, 
            DB.ViewType.Elevation, 
            DB.ViewType.ThreeD, 
            DB.ViewType.FloorPlan, 
            DB.ViewType.CeilingPlan
        ]
        
        candidates = []
        for v in all_views:
            if v.IsTemplate:
                continue
            if v.ViewType not in placeable_types:
                continue
                
            v_id = v.Id.IntegerValue
            # Must be placed on a sheet (has a viewport)
            if v_id in view_to_viewport:
                vp = view_to_viewport[v_id]
                sheet = view_to_sheet.get(v_id)
                candidates.append((v, vp, sheet))
                
        # Return all candidates if no selection
        return candidates
                
    return resolved_views


def generate_new_name(original_name, detail_number, prefix, suffix):
    """Generates the new view name: <Prefix><Detail Number><Suffix>"""
    if not detail_number or detail_number == "None":
        detail_number = ""
        
    return "{}{}{}".format(prefix, detail_number, suffix)


def main():
    # 1. Collect viewports and sheets
    view_to_viewport, view_to_sheet = collect_placed_views_info()
    
    # 2. Get views to process
    views_info = get_selected_views_info(view_to_viewport, view_to_sheet)
    if not views_info:
        forms.alert("Không tìm thấy View nào được đặt trên Sheet trong dự án hiện tại.", title="Thông báo")
        return
        
    # 3. Filter views that have viewport and valid detail number
    items = []
    skipped = []
    
    for view, viewport, sheet in views_info:
        # Lấy Title on Sheet (VIEW_DESCRIPTION) nếu có, nếu không lấy View Name
        title_param = view.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
        title_on_sheet = title_param.AsString() if title_param else ""
        original_name = title_on_sheet if title_on_sheet else view.Name
        
        if not viewport:
            skipped.append((original_name, "Chưa được đặt trên Sheet (Không có Detail Number)"))
            continue
            
        detail_num_param = viewport.get_Parameter(DB.BuiltInParameter.VIEWPORT_DETAIL_NUMBER)
        detail_number = detail_num_param.AsString() if detail_num_param else None
        
        if not detail_number:
            skipped.append((original_name, "Detail Number trống"))
            continue
            
        items.append(ViewRenameItem(view, viewport, sheet, original_name, detail_number))
        
    if not items:
        # Show alert with details of skipped items
        skipped_msg = "\n".join("- {}: {}".format(orig, reason) for orig, reason in skipped)
        forms.alert(
            "Không có View hợp lệ nào được chọn để đồng bộ.\n\nChi tiết bỏ qua:\n" + skipped_msg,
            title="Thông báo"
        )
        return

    # 5. Open WPF Window
    xaml_path = os.path.join(os.path.dirname(__file__), 'ui.xaml')
    ui = RenameWindow(xaml_path, items)
    ui.show_dialog()
    
    if not ui.result:
        # User cancelled
        return
        
    # Track results
    successful = []
    errors = []
    
    # 6. Execute renaming within a transaction
    transaction = DB.Transaction(doc, "Đồng bộ Detail Number sang Title on Sheet")
    transaction.Start()
    
    try:
        for item in ui.items:
            view = item.view
            original_name = item.OriginalName
            final_name = item.NewName
            
            try:
                title_param = view.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
                if title_param:
                    current_title = title_param.AsString() or ""
                    if current_title != final_name:
                        title_param.Set(final_name)
                        successful.append((original_name, final_name))
                    else:
                        successful.append((original_name, original_name + " (Không đổi)"))
                else:
                    errors.append((original_name, "Không tìm thấy parameter Title on Sheet (VIEW_DESCRIPTION)"))
            except Exception as ex:
                errors.append((original_name, str(ex)))
                
        transaction.Commit()
    except Exception as ex:
        transaction.RollBack()
        forms.alert("Lỗi trong quá trình thực thi Transaction: {}".format(ex), title="Lỗi hệ thống")
        return
        
    # 7. Show summary report
    report = []
    if successful:
        report.append("ĐÃ ĐỒNG BỘ THÀNH CÔNG ({} views):".format(len(successful)))
        for orig, new in successful:
            report.append("- {} -> {}".format(orig, new))
            
    if skipped:
        if report:
            report.append("")
        report.append("ĐÃ BỎ QUA ({} views):".format(len(skipped)))
        for orig, reason in skipped:
            report.append("- {}: {}".format(orig, reason))
            
    if errors:
        if report:
            report.append("")
        report.append("LỖI ({} views):".format(len(errors)))
        for orig, err_msg in errors:
            report.append("- {}: {}".format(orig, err_msg))
            
    if report:
        forms.alert("\n".join(report), title="Kết quả đồng bộ")


if __name__ == "__main__":
    main()
