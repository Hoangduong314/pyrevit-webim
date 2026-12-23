# -*- coding: utf-8 -*-
__title__ = "Auto Add\nFilters"
__doc__ = "Thêm nhanh các filter vào view hiện hành với màu random và pattern solid."

import random
from pyrevit import revit, DB, forms

doc = revit.doc
view = doc.ActiveView

target_view = view
if view.ViewTemplateId != DB.ElementId.InvalidElementId:
    target_view = doc.GetElement(view.ViewTemplateId)

def get_solid_pattern_id(doc):
    try:
        return DB.FillPatternElement.GetSolidPatternId()
    except AttributeError:
        patterns = DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement).ToElements()
        for p in patterns:
            if p.GetFillPattern().IsSolidFill:
                return p.Id
        return DB.ElementId.InvalidElementId

def generate_random_color():
    r = random.randint(0, 255)
    g = random.randint(0, 255)
    b = random.randint(0, 255)
    return DB.Color(r, g, b)

# Main script
if not target_view.AreGraphicsOverridesAllowed():
    forms.alert("View hoặc View Template hiện tại không cho phép ghi đè đồ họa (Graphics Overrides).", exitscript=True)

# Lấy tất cả Rule-based Filters trong dự án
all_filters = DB.FilteredElementCollector(doc).OfClass(DB.ParameterFilterElement).ToElements()
all_filters = sorted(all_filters, key=lambda f: f.Name)

if not all_filters:
    forms.alert("Không tìm thấy Filter nào trong dự án.", exitscript=True)

class AutoFilterWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.lbFilters.ItemsSource = all_filters
        
    def txtSearch_TextChanged(self, sender, e):
        search_text = self.txtSearch.Text.lower()
        if not search_text:
            self.lbFilters.ItemsSource = all_filters
        else:
            filtered = [f for f in all_filters if search_text in f.Name.lower()]
            self.lbFilters.ItemsSource = filtered

    def btnApply_Click(self, sender, e):
        selected = self.lbFilters.SelectedItems
        if not selected:
            forms.alert("Vui lòng chọn ít nhất 1 filter.")
            return
            
        self.selected_filters = list(selected)
        self.Close()
        
    def btnClose_Click(self, sender, e):
        self.Close()

ui = AutoFilterWindow('ui.xaml')
ui.ShowDialog()

if hasattr(ui, 'selected_filters') and ui.selected_filters:
    solid_pattern_id = get_solid_pattern_id(doc)
    
    with revit.Transaction("Auto Add Filters"):
        count = 0
        for filter_elem in ui.selected_filters:
            # Thêm filter vào view/template nếu chưa có
            if not target_view.IsFilterApplied(filter_elem.Id):
                target_view.AddFilter(filter_elem.Id)
            
            color = generate_random_color()
            override = target_view.GetFilterOverrides(filter_elem.Id)
            
            # Xử lý tương thích phiên bản Revit
            if hasattr(override, "SetSurfaceForegroundPatternId"):
                # Revit 2019+
                if solid_pattern_id != DB.ElementId.InvalidElementId:
                    override.SetSurfaceForegroundPatternId(solid_pattern_id)
                    override.SetCutForegroundPatternId(solid_pattern_id)
                override.SetSurfaceForegroundPatternColor(color)
                override.SetCutForegroundPatternColor(color)
            else:
                # Revit 2018 trở xuống
                if solid_pattern_id != DB.ElementId.InvalidElementId:
                    override.SetProjectionFillPatternId(solid_pattern_id)
                    override.SetCutFillPatternId(solid_pattern_id)
                override.SetProjectionFillColor(color)
                override.SetCutFillColor(color)
                
            target_view.SetFilterOverrides(filter_elem.Id, override)
            count += 1
            
    if target_view.Id == view.Id:
        print("Đã thêm {} filter vào view: {}".format(count, target_view.Name))
    else:
        print("Đã thêm {} filter vào View Template: {}".format(count, target_view.Name))
