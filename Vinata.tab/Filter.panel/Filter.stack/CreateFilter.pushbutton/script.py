# -*- coding: utf-8 -*-
import sys
import os
import clr
clr.AddReference('System')
import System
from System.Collections.Generic import List
import random
import re
import json

from pyrevit import revit, DB
from pyrevit import forms
from Autodesk.Revit.UI import TaskDialog

clr.AddReference('PresentationCore')
clr.AddReference('PresentationFramework')
clr.AddReference('WindowsBase')
from System.Windows.Controls import StackPanel, TextBlock, Border, Orientation
from System.Windows.Media import SolidColorBrush, Color as WpfColor
from System.Windows import Thickness, VerticalAlignment

doc = revit.doc
uidoc = revit.uidoc

BASE_COLORS = [
    (235, 170, 170), (170, 200, 245), (185, 220, 160), (210, 180, 240),
    (50, 170, 150),  (200, 60, 150),  (200, 200, 80),  (230, 90, 20),
    (250, 250, 150), (210, 210, 210), (0, 255, 255),   (50, 110, 210),
    (50, 150, 70),   (130, 70, 210),  (20, 50, 130),   (0, 255, 0),
    (140, 70, 20)
]

CONFIG_FILE = os.path.join(os.path.dirname(__file__), "saved_filter_groups.json")

def load_saved_groups():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r') as f:
                return json.load(f)
        except:
            pass
    return {}

def save_saved_groups(data):
    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print("Failed to save groups: {}".format(e))

def get_id_value(element_id):
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue

def serialize_val(v, st):
    if st == DB.StorageType.ElementId: return get_id_value(v)
    return v

def deserialize_val(v, st_int):
    if v is None: return None
    if st_int == int(DB.StorageType.ElementId):
        try:
            return DB.ElementId(System.Int64(v))
        except TypeError:
            return DB.ElementId(int(v))
    return v

def get_param_value(elem, param_id):
    param = None
    param_val = get_id_value(param_id)
    
    if param_val < 0:
        try:
            bip = System.Enum.ToObject(DB.BuiltInParameter, param_val)
            param = elem.get_Parameter(bip)
        except:
            pass
            
    if not param:
        for p in elem.Parameters:
            if get_id_value(p.Id) == param_val:
                param = p
                break
                
    if param:
        stype = param.StorageType
        if not param.HasValue:
            if stype == DB.StorageType.String:
                return "(empty)", stype
            else:
                return None, None
                
        if stype == DB.StorageType.String:
            val = param.AsString()
            return val if val else "(empty)", stype
        elif stype == DB.StorageType.Integer:
            return param.AsInteger(), stype
        elif stype == DB.StorageType.Double:
            return param.AsDouble(), stype
        elif stype == DB.StorageType.ElementId:
            val = param.AsElementId()
            if val != DB.ElementId.InvalidElementId:
                return val, stype
    return None, None

def get_solid_fill_pattern(doc):
    fill_patterns = DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement)
    for fp in fill_patterns:
        try:
            if fp.GetFillPattern().IsSolidFill:
                return fp
        except:
            pass
    return None

class PreviewItem(object):
    def __init__(self, filter_data_item):
        self._item = filter_data_item
        
    @property
    def ColorBrush(self):
        r, g, b = self._item["color"]
        return SolidColorBrush(WpfColor.FromArgb(255, r, g, b))
        
    @property
    def RGBText(self):
        r, g, b = self._item["color"]
        return "{}, {}, {}".format(r, g, b)
        
    @property
    def FilterName(self):
        return self._item["name"]
        
    @property
    def Param1Value(self):
        return self._item["val1_str"]
        
    @property
    def Param2Value(self):
        return self._item["val2_str"]
        
    @property
    def DataItem(self):
        return self._item

class AutoFilterWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.categories = []
        self.param_dict = {}
        self.filter_data = []
        self.ignore_changes = False
        
        self.saved_groups = load_saved_groups()
        self.update_groups_combo()
        
        # Load categories
        filter_cats = DB.ParameterFilterUtilities.GetAllFilterableCategories()
        for c_id in filter_cats:
            cat = DB.Category.GetCategory(doc, c_id)
            if cat:
                self.categories.append(cat)
        
        self.categories.sort(key=lambda x: x.Name)
        self.comboCategory.ItemsSource = [c.Name for c in self.categories]
        if self.categories:
            self.comboCategory.SelectedIndex = 0

    def update_groups_combo(self):
        self.ignore_changes = True
        self.comboSavedGroups.ItemsSource = sorted(self.saved_groups.keys())
        self.comboSavedGroups.SelectedItem = None
        self.ignore_changes = False

    def saved_group_changed(self, sender, args):
        if self.ignore_changes: return
        group_name = self.comboSavedGroups.SelectedItem
        if not group_name or group_name not in self.saved_groups: return
        
        group_data = self.saved_groups[group_name]
        cat_name = group_data.get("Category")
        param1_name = group_data.get("Param1")
        param2_name = group_data.get("Param2")
        
        self.ignore_changes = True
        
        if cat_name in [c.Name for c in self.categories]:
            self.comboCategory.SelectedItem = cat_name
            self.category_changed(None, None)
            
            if param1_name in self.comboParameter.ItemsSource:
                self.comboParameter.SelectedItem = param1_name
            
            if param2_name and param2_name in self.comboParameter2.ItemsSource:
                self.comboParameter2.SelectedItem = param2_name
            elif not param2_name:
                self.comboParameter2.SelectedItem = "<None>"
                
        self.ignore_changes = False
        
        # Rebuild filter_data from saved JSON
        self.listPreview.ItemsSource = None
        self.filter_data = []
        preview_items = []
        
        sel_cat = next((c for c in self.categories if c.Name == cat_name), None)
        if not sel_cat: return
        
        param_id = self.param_dict.get(param1_name)
        if not param_id: return
        
        use_param2 = bool(param2_name and param2_name != "<None>")
        param2_id = self.param_dict.get(param2_name) if use_param2 else None
        
        for item in group_data.get("Filters", []):
            stype1 = System.Enum.ToObject(DB.StorageType, item["stype1"]) if item["stype1"] is not None else None
            stype2 = System.Enum.ToObject(DB.StorageType, item["stype2"]) if item["stype2"] is not None else None
            val1 = deserialize_val(item["val1"], item["stype1"])
            val2 = deserialize_val(item["val2"], item["stype2"])
            
            item_data = {
                "name": item["name"],
                "cat_id": sel_cat.Id,
                "val1_str": item["val1_str"],
                "val2_str": item["val2_str"],
                "rule_data": (param_id, val1, stype1, param2_id, val2, stype2, use_param2),
                "color": tuple(item["color"])
            }
            self.filter_data.append(item_data)
            preview_items.append(PreviewItem(item_data))
            
        self.listPreview.ItemsSource = preview_items

    def save_group(self, sender, args):
        if not self.filter_data:
            forms.alert("No filters to save. Generate a preview first.")
            return
            
        group_name = forms.ask_for_string(prompt="Enter a name for this Filter Group:", title="Save Filter Group")
        if not group_name: return
        
        cat_name = self.comboCategory.SelectedItem
        param1 = self.comboParameter.SelectedItem
        param2 = self.comboParameter2.SelectedItem
        
        filters = []
        for item in self.filter_data:
            param_id, val1, stype1, param2_id, val2, stype2, use_param2 = item["rule_data"]
            filters.append({
                "name": item["name"],
                "val1_str": item["val1_str"],
                "val2_str": item["val2_str"],
                "val1": serialize_val(val1, stype1),
                "stype1": int(stype1) if stype1 else None,
                "val2": serialize_val(val2, stype2),
                "stype2": int(stype2) if stype2 else None,
                "color": item["color"]
            })
            
        self.saved_groups[group_name] = {
            "Category": cat_name,
            "Param1": param1,
            "Param2": param2 if param2 != "<None>" else "",
            "Filters": filters
        }
        
        save_saved_groups(self.saved_groups)
        self.update_groups_combo()
        self.comboSavedGroups.SelectedItem = group_name
        forms.alert("Group '{}' saved successfully!".format(group_name))

    def delete_group(self, sender, args):
        group_name = self.comboSavedGroups.SelectedItem
        if not group_name: return
        
        res = forms.alert("Are you sure you want to delete group '{}'?".format(group_name), options=["Yes", "No"])
        if res == "Yes":
            if group_name in self.saved_groups:
                del self.saved_groups[group_name]
                save_saved_groups(self.saved_groups)
                self.update_groups_combo()
                self.update_preview()

    def category_changed(self, sender, args):
        sel_cat_name = self.comboCategory.SelectedItem
        if not sel_cat_name:
            return
        
        sel_cat = next((c for c in self.categories if c.Name == sel_cat_name), None)
        if not sel_cat:
            return
            
        param_ids = DB.ParameterFilterUtilities.GetFilterableParametersInCommon(doc, List[DB.ElementId]([sel_cat.Id]))
        
        self.param_dict = {}
        for p_id in param_ids:
            name = None
            p_val = get_id_value(p_id)
            if p_val < 0:
                try:
                    bip = System.Enum.ToObject(DB.BuiltInParameter, p_val)
                    name = DB.LabelUtils.GetLabelFor(bip)
                except:
                    pass
            else:
                param_elem = doc.GetElement(p_id)
                if param_elem:
                    name = param_elem.Name
                    
            if name and name not in self.param_dict:
                self.param_dict[name] = p_id
                
        param_names = sorted(self.param_dict.keys())
        
        self.ignore_changes = True
        self.comboParameter.ItemsSource = param_names
        param2_names = ["<None>"] + param_names
        self.comboParameter2.ItemsSource = param2_names
        
        if "VNT.TypeMark" in param_names:
            self.comboParameter.SelectedItem = "VNT.TypeMark"
        elif param_names:
            self.comboParameter.SelectedIndex = 0
            
        if "VNT.TypeNumber" in param2_names:
            self.comboParameter2.SelectedItem = "VNT.TypeNumber"
        elif param_names:
            self.comboParameter2.SelectedIndex = 0
            
        self.ignore_changes = False
        self.update_preview()

    def parameter_changed(self, sender, args):
        if not self.ignore_changes:
            self.comboSavedGroups.SelectedItem = None
            self.update_preview()

    def update_preview(self):
        if self.ignore_changes: return
        self.listPreview.ItemsSource = None
        self.filter_data = []
        
        sel_cat_name = self.comboCategory.SelectedItem
        sel_param_name = self.comboParameter.SelectedItem
        sel_param2_name = self.comboParameter2.SelectedItem
        
        if not sel_cat_name or not sel_param_name:
            return
            
        sel_cat = next((c for c in self.categories if c.Name == sel_cat_name), None)
        param_id = self.param_dict.get(sel_param_name)
        if not param_id:
            return
            
        use_param2 = sel_param2_name and sel_param2_name != "<None>"
        param2_id = self.param_dict.get(sel_param2_name) if use_param2 else None
        
        collector_inst = DB.FilteredElementCollector(doc).OfCategoryId(sel_cat.Id).WhereElementIsNotElementType()
        collector_type = DB.FilteredElementCollector(doc).OfCategoryId(sel_cat.Id).WhereElementIsElementType()
        
        value_types = {}
        for elem in list(collector_inst) + list(collector_type):
            val1, stype1 = get_param_value(elem, param_id)
            if val1 is not None:
                if use_param2:
                    if not param2_id: continue
                    val2, stype2 = get_param_value(elem, param2_id)
                    if val2 is not None:
                        key = (val1, val2)
                        value_types[key] = (stype1, stype2)
                else:
                    key = (val1, None)
                    value_types[key] = (stype1, None)
                    
        sorted_keys = sorted(value_types.keys(), key=lambda x: str(x[0]) + str(x[1]))
        
        def format_val(v, st):
            if st == DB.StorageType.ElementId: return "ID " + str(get_id_value(v))
            elif st == DB.StorageType.Double: return "{:.3f}".format(v)
            return str(v)
            
        preview_items = []
        for i, key in enumerate(sorted_keys):
            val1, val2 = key
            stype1, stype2 = value_types[key]
            val1_str = format_val(val1, stype1)
            
            if use_param2:
                val2_str = format_val(val2, stype2)
                raw_name = "{} - {} - {} & {} - {}".format(sel_cat_name, sel_param_name, val1_str, sel_param2_name, val2_str)
            else:
                raw_name = "{} - {} - {}".format(sel_cat_name, sel_param_name, val1_str)
                
            filter_name = re.sub(r'[\\:{}\[\]|;<>?\'~]', '_', raw_name)
            if len(filter_name) > 255:
                filter_name = filter_name[:255]
                
            if i < len(BASE_COLORS):
                r, g, b = BASE_COLORS[i]
            else:
                r, g, b = random.randint(0, 255), random.randint(0, 255), random.randint(0, 255)
                
            item_data = {
                "name": filter_name,
                "cat_id": sel_cat.Id,
                "val1_str": val1_str,
                "val2_str": val2_str if use_param2 else "",
                "rule_data": (param_id, val1, stype1, param2_id, val2, stype2, use_param2),
                "color": (r, g, b)
            }
            self.filter_data.append(item_data)
            preview_items.append(PreviewItem(item_data))
            
        self.listPreview.ItemsSource = preview_items

    def preview_double_clicked(self, sender, args):
        sel_item = self.listPreview.SelectedItem
        if not sel_item:
            return
            
        r, g, b = sel_item.DataItem["color"]
        new_rgb = forms.ask_for_string(
            default="{}, {}, {}".format(r, g, b),
            prompt="Enter new RGB values separated by comma (e.g., 255, 0, 0):",
            title="Edit Color"
        )
        
        if new_rgb:
            try:
                parts = [int(x.strip()) for x in new_rgb.split(',')]
                if len(parts) == 3:
                    new_r = max(0, min(255, parts[0]))
                    new_g = max(0, min(255, parts[1]))
                    new_b = max(0, min(255, parts[2]))
                    sel_item.DataItem["color"] = (new_r, new_g, new_b)
                    
                    # Refresh ItemsSource
                    items = list(self.listPreview.ItemsSource)
                    self.listPreview.ItemsSource = None
                    self.listPreview.ItemsSource = items
                else:
                    TaskDialog.Show("Error", "Invalid format. Please enter exactly 3 numbers separated by commas.")
            except:
                TaskDialog.Show("Error", "Invalid input. Please enter numbers only.")

    def create_filters(self, sender, args):
        try:
            if not self.filter_data:
                TaskDialog.Show("Error", "No filters to create. Please select category and parameters.")
                return
                
            view = doc.ActiveView
            target_view = view
            
            if view.ViewTemplateId != DB.ElementId.InvalidElementId:
                template = doc.GetElement(view.ViewTemplateId)
                res = forms.alert(
                    "The current view is controlled by View Template '{}'.\nWhere do you want to apply these filters?".format(template.Name),
                    options=["View Template", "Current View", "Cancel"]
                )
                if res == "View Template":
                    target_view = template
                elif res == "Current View":
                    target_view = view
                else:
                    return
            else:
                res = forms.alert(
                    "Apply these filters to Current View: '{}'?".format(view.Name),
                    options=["Yes", "Cancel"]
                )
                if res != "Yes":
                    return
                
            solid_fill = get_solid_fill_pattern(doc)
            
            with revit.Transaction("Auto Create Filters"):
                existing_filters = DB.FilteredElementCollector(doc).OfClass(DB.ParameterFilterElement)
                filter_dict = {f.Name: f for f in existing_filters}
                
                applied_count = 0
                errors = []
                
                def create_rule(p_id, v, st):
                    if st == DB.StorageType.String:
                        if v == "(empty)":
                            v = ""
                        try:
                            return DB.ParameterFilterRuleFactory.CreateEqualsRule(p_id, v, False)
                        except:
                            return DB.ParameterFilterRuleFactory.CreateEqualsRule(p_id, v)
                    elif st == DB.StorageType.Integer:
                        return DB.ParameterFilterRuleFactory.CreateEqualsRule(p_id, v)
                    elif st == DB.StorageType.Double:
                        return DB.ParameterFilterRuleFactory.CreateEqualsRule(p_id, v, 0.0001)
                    elif st == DB.StorageType.ElementId:
                        return DB.ParameterFilterRuleFactory.CreateEqualsRule(p_id, v)
                    return None
                
                for item in self.filter_data:
                    filter_name = item["name"]
                    r, g, b = item["color"]
                    param_id, val1, stype1, param2_id, val2, stype2, use_param2 = item["rule_data"]
                    cat_id = item["cat_id"]
                    
                    cat_id_list = List[DB.ElementId]()
                    cat_id_list.Add(cat_id)
                    
                    filter_elem = None
                    if filter_name in filter_dict:
                        filter_elem = filter_dict[filter_name]
                    else:
                        try:
                            rule1 = create_rule(param_id, val1, stype1)
                            elem_filter1 = DB.ElementParameterFilter(rule1)
                            
                            if use_param2:
                                rule2 = create_rule(param2_id, val2, stype2)
                                elem_filter2 = DB.ElementParameterFilter(rule2)
                                
                                filters_list = List[DB.ElementFilter]()
                                filters_list.Add(elem_filter1)
                                filters_list.Add(elem_filter2)
                                final_filter = DB.LogicalAndFilter(filters_list)
                            else:
                                final_filter = elem_filter1
                                
                            try:
                                filter_elem = DB.ParameterFilterElement.Create(doc, filter_name, cat_id_list, final_filter)
                            except TypeError:
                                rules_list = List[DB.FilterRule]()
                                rules_list.Add(rule1)
                                if use_param2:
                                    rules_list.Add(rule2)
                                filter_elem = DB.ParameterFilterElement.Create(doc, filter_name, cat_id_list, rules_list)
                                
                        except Exception as e:
                            errors.append("Create Filter Error [{}]: {}".format(filter_name, e))
                            continue
                            
                    if not filter_elem:
                        continue
                        
                    # Apply filter
                    try:
                        if not target_view.IsFilterApplied(filter_elem.Id):
                            target_view.AddFilter(filter_elem.Id)
                            
                        color = DB.Color(r, g, b)
                        override = DB.OverrideGraphicSettings()
                        
                        if solid_fill:
                            try:
                                override.SetSurfaceBackgroundPatternId(solid_fill.Id)
                                override.SetSurfaceBackgroundPatternColor(color)
                                override.SetCutBackgroundPatternId(solid_fill.Id)
                                override.SetCutBackgroundPatternColor(color)
                            except:
                                try:
                                    override.SetProjectionFillPatternId(solid_fill.Id)
                                    override.SetProjectionFillColor(color)
                                    override.SetCutFillPatternId(solid_fill.Id)
                                    override.SetCutFillColor(color)
                                except:
                                    pass
                                    
                        target_view.SetFilterOverrides(filter_elem.Id, override)
                        target_view.SetFilterVisibility(filter_elem.Id, True)
                        
                        applied_count += 1
                    except Exception as e:
                        errors.append("Apply Filter Error [{}]: {}".format(filter_name, e))
                        
            self.Close()
            
            msg = "Successfully applied {}/{} filters.\nTarget view/template: {}".format(applied_count, len(self.filter_data), target_view.Name)
            if errors:
                msg += "\n\nErrors encountered:\n" + "\n".join(errors[:5])
                if len(errors) > 5:
                    msg += "\n... and {} more errors.".format(len(errors) - 5)
                    
            TaskDialog.Show("Filter Tool Result", msg)
        except Exception as ex:
            import traceback
            forms.alert(traceback.format_exc(), title="Critical Error in create_filters")

if __name__ == '__main__':
    AutoFilterWindow('ui.xaml').ShowDialog()
