# -*- coding: utf-8 -*-
import re
import os
from System.Collections.Generic import List
from pyrevit import revit, DB, UI
from pyrevit.forms import WPFWindow

def get_elementid_value(element_id):
    value = getattr(element_id, 'Value', None)
    if value is not None:
        return int(value)
    return int(element_id.IntegerValue)

def get_element_name(element):
    try:
        name = element.Name
        if name:
            return name
        elif name == "":
            return ""
    except:
        pass
    try:
        return DB.Element.Name.__get__(element)
    except:
        pass
    return "Unknown"

def get_param_value(element, param_name):
    param = element.LookupParameter(param_name)
    if param:
        if param.StorageType == DB.StorageType.String:
            return param.AsString() or ""
        else:
            return param.AsValueString() or ""
    return ""

def parse_type_name_parts(type_name):
    match = re.match(r"^VNT-([A-Za-z0-9]{2,3})\.(\d{2})-(.+)-([^-]+)-(.+)$", type_name)
    if not match:
        return None
    return {
        "mark": match.group(1),
        "number": match.group(2),
        "thick": match.group(3),
        "height": match.group(4),
        "desc": match.group(5)
    }

class TypeItem(object):
    def __init__(self, element_id, type_name, count, status, type_mark, type_number, thickness, height, description):
        self._element_id = element_id
        self._type_name = type_name
        self._count = count
        self._status = status
        self._type_mark = type_mark
        self._type_number = type_number
        self._thickness = thickness
        self._height = height
        self._description = description
        
    @property
    def TypeName(self):
        return self._type_name

    @property
    def ElementId(self):
        return self._element_id

    @property
    def Count(self):
        return str(self._count)
        
    @property
    def TypeMark(self):
        return self._type_mark
        
    @property
    def TypeNumber(self):
        return self._type_number
        
    @property
    def Status(self):
        return self._status

    @property
    def Thickness(self):
        return self._thickness

    @property
    def Height(self):
        return self._height

    @property
    def Description(self):
        return self._description

class TypeNameChecker(WPFWindow):
    def __init__(self, xaml_file_name):
        WPFWindow.__init__(self, xaml_file_name)
        self.doc = revit.doc
        self.sort_column = None
        self.sort_reverse = False
        self.current_results = []
        
        # Populate categories
        self.categories = [
            DB.Category.GetCategory(self.doc, DB.BuiltInCategory.OST_Walls),
            DB.Category.GetCategory(self.doc, DB.BuiltInCategory.OST_Floors),
            DB.Category.GetCategory(self.doc, DB.BuiltInCategory.OST_Ceilings),
            DB.Category.GetCategory(self.doc, DB.BuiltInCategory.OST_Roofs),
            DB.Category.GetCategory(self.doc, DB.BuiltInCategory.OST_Doors),
            DB.Category.GetCategory(self.doc, DB.BuiltInCategory.OST_Windows)
        ]
        # Remove None values
        self.categories = [c for c in self.categories if c]
        
        self.category_combo.ItemsSource = self.categories
        if self.categories:
            self.category_combo.SelectedIndex = 0
            self.refresh_types()

    def on_category_changed(self, sender, e):
        self.refresh_types()

    def on_check_clicked(self, sender, e):
        self.refresh_types()

    def on_header_clicked(self, sender, e):
        sort_column = getattr(sender, "Tag", None)
        if not sort_column:
            return

        if self.sort_column == sort_column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = sort_column
            self.sort_reverse = False

        self.current_results = self.sort_results(self.current_results)
        self.results_list.ItemsSource = self.current_results

    def on_edit_type_clicked(self, sender, e):
        selected_item = self.results_list.SelectedItem
        if not selected_item:
            from pyrevit import forms
            forms.alert("Please select a type in the table first.")
            return

        elem_type = self.doc.GetElement(selected_item.ElementId)
        if not elem_type:
            from pyrevit import forms
            forms.alert("Selected type no longer exists. Please refresh and select again.")
            return

        selected_ids = List[DB.ElementId]()
        selected_ids.Add(selected_item.ElementId)
        revit.uidoc.Selection.SetElementIds(selected_ids)

        command_id = UI.RevitCommandId.LookupPostableCommandId(UI.PostableCommand.TypeProperties)
        uiapp = revit.uidoc.Application
        if not uiapp.CanPostCommand(command_id):
            from pyrevit import forms
            forms.alert("Revit cannot open Type Properties for the selected item right now.")
            return

        uiapp.PostCommand(command_id)
        self.Close()

    def set_combo_suggestions(self, combo, values):
        current_text = combo.Text
        combo.ItemsSource = sorted(values)
        combo.Text = current_text

    def get_sort_value(self, item, column):
        if column == "Count":
            return item._count
        value = getattr(item, column, "")
        if value is None:
            return ""
        return str(value).lower()

    def sort_results(self, results):
        if not self.sort_column:
            return results
        return sorted(results, key=lambda item: self.get_sort_value(item, self.sort_column), reverse=self.sort_reverse)

    def refresh_types(self):
        selected_cat = self.category_combo.SelectedItem
        if not selected_cat:
            self.current_results = []
            self.results_list.ItemsSource = self.current_results
            self.base_type_combo.ItemsSource = []
            self.set_combo_suggestions(self.inp_mark, [])
            self.set_combo_suggestions(self.inp_number, [])
            self.set_combo_suggestions(self.inp_thick, [])
            self.set_combo_suggestions(self.inp_height, [])
            self.set_combo_suggestions(self.inp_desc, [])
            return
            
        hide_zero = self.hide_zero_cb.IsChecked
        
        collector = DB.FilteredElementCollector(self.doc).OfCategoryId(selected_cat.Id).WhereElementIsElementType()
        
        results = []
        marks = set()
        numbers = set()
        thicks = set()
        heights = set()
        descs = set()
        
        # Collect all instances of the selected category to count them
        instances = DB.FilteredElementCollector(self.doc).OfCategoryId(selected_cat.Id).WhereElementIsNotElementType().ToElements()
        type_counts = {}
        for inst in instances:
            t_id = inst.GetTypeId()
            if t_id != DB.ElementId.InvalidElementId:
                t_val = get_elementid_value(t_id)
                type_counts[t_val] = type_counts.get(t_val, 0) + 1
        
        for elem_type in collector:
            type_name = get_element_name(elem_type)
            parsed_parts = parse_type_name_parts(type_name)
            if parsed_parts:
                marks.add(parsed_parts["mark"])
                numbers.add(parsed_parts["number"])
                thicks.add(parsed_parts["thick"])
                heights.add(parsed_parts["height"])
                descs.add(parsed_parts["desc"])

            count = type_counts.get(get_elementid_value(elem_type.Id), 0)
            if hide_zero and count == 0:
                continue
                
            type_mark = get_param_value(elem_type, "VNT.TypeMark")
            type_number = get_param_value(elem_type, "VNT.TypeNumber")
                
            if parsed_parts:
                results.append(TypeItem(
                    elem_type.Id,
                    type_name,
                    count,
                    "Valid",
                    type_mark,
                    type_number,
                    parsed_parts["thick"],
                    parsed_parts["height"],
                    parsed_parts["desc"]
                ))
            else:
                results.append(TypeItem(elem_type.Id, type_name, count, "Invalid", type_mark, type_number, "", "", ""))
                
        self.current_results = self.sort_results(results)
        self.results_list.ItemsSource = self.current_results
        self.set_combo_suggestions(self.inp_mark, marks)
        self.set_combo_suggestions(self.inp_number, numbers)
        self.set_combo_suggestions(self.inp_thick, thicks)
        self.set_combo_suggestions(self.inp_height, heights)
        self.set_combo_suggestions(self.inp_desc, descs)
        
        type_elements = DB.FilteredElementCollector(self.doc).OfCategoryId(selected_cat.Id).WhereElementIsElementType().ToElements()
        self.base_type_combo.ItemsSource = type_elements
        if type_elements:
            self.base_type_combo.SelectedIndex = 0
        else:
            self.base_type_combo.SelectedIndex = -1

    def on_sync_clicked(self, sender, e):
        selected_cat = self.category_combo.SelectedItem
        if not selected_cat:
            return
            
        collector = DB.FilteredElementCollector(self.doc).OfCategoryId(selected_cat.Id).WhereElementIsElementType()
        regex_extract = r"^VNT-([A-Za-z0-9]{2,3})\.(\d{2})"
        
        with revit.Transaction("Sync VNT Parameters"):
            for elem_type in collector:
                type_name = get_element_name(elem_type)
                match = re.match(regex_extract, type_name)
                if match:
                    mark_val = match.group(1)
                    num_val = match.group(2)
                    
                    p_mark = elem_type.LookupParameter("VNT.TypeMark")
                    if p_mark and not p_mark.IsReadOnly:
                        p_mark.Set(mark_val)
                        
                    p_num = elem_type.LookupParameter("VNT.TypeNumber")
                    if p_num and not p_num.IsReadOnly:
                        p_num.Set(num_val)
                        
        self.on_check_clicked(None, None)

    def on_create_clicked(self, sender, e):
        base_type = self.base_type_combo.SelectedItem
        if not base_type:
            from pyrevit import forms
            forms.alert("Please select a base type to duplicate.")
            return

        mark = self.inp_mark.Text.strip()
        num = self.inp_number.Text.strip()
        thick = self.inp_thick.Text.strip()
        height = self.inp_height.Text.strip()
        desc = self.inp_desc.Text.strip()

        if not all([mark, num, thick, height, desc]):
            from pyrevit import forms
            forms.alert("Please fill in all the format fields.")
            return

        new_name = "VNT-{}.{}-{}-{}-{}".format(mark, num, thick, height, desc)

        with revit.Transaction("Create New Type"):
            try:
                new_type = base_type.Duplicate(new_name)
                
                p_mark = new_type.LookupParameter("VNT.TypeMark")
                if p_mark and not p_mark.IsReadOnly:
                    p_mark.Set(mark)
                    
                p_num = new_type.LookupParameter("VNT.TypeNumber")
                if p_num and not p_num.IsReadOnly:
                    p_num.Set(num)
                
            except Exception as ex:
                from pyrevit import forms
                forms.alert("Error creating type: \n" + str(ex))
                return

        self.inp_mark.Text = ""
        self.inp_number.Text = ""
        self.inp_thick.Text = ""
        self.inp_height.Text = ""
        self.inp_desc.Text = ""
        self.on_check_clicked(None, None)

if __name__ == '__main__':
    TypeNameChecker('ui.xaml').show_dialog()
