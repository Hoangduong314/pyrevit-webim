# -*- coding: utf-8 -*-
__title__ = "Revalue\nSchedule"
__doc__ = "Cập nhật giá trị tham biến của các hàng trong bảng thống kê."
import os
from Autodesk.Revit.DB import *
from pyrevit import revit, forms, script

# --- PHẦN 1: CHUẨN BỊ DỮ LIỆU ---
doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument
selection = revit.get_selection()

if not selection:
    forms.alert("Vui lòng chọn ít nhất một hàng trong bảng thống kê.", title="Chưa chọn đối tượng")
    script.exit()

first_element = selection[0]
param_names = set() # Dùng set để tránh trùng tên

# 1a. Lấy tham biến Instance
for p in first_element.Parameters:
    if p.StorageType == StorageType.String and not p.IsReadOnly:
        if p.Definition.Name:
            param_names.add(p.Definition.Name)

# 1b. Lấy tham biến Type
type_id = first_element.GetTypeId()
if type_id != ElementId.InvalidElementId:
    type_elem = doc.GetElement(type_id)
    if type_elem:
        for p in type_elem.Parameters:
            if p.StorageType == StorageType.String and not p.IsReadOnly:
                if p.Definition.Name:
                    param_names.add(p.Definition.Name)

# Chuyển về list và sắp xếp
param_options = sorted(list(param_names))

if not param_options:
    forms.alert("Không tìm thấy tham biến văn bản nào.")
    script.exit()

# --- PHẦN 2: TẠO GIAO DIỆN ---
class BatchEditWindow(forms.WPFWindow):
    def __init__(self):
        xaml_file = os.path.join(os.path.dirname(__file__), 'ui.xaml')
        forms.WPFWindow.__init__(self, xaml_file)
        
        self.cmb_params.ItemsSource = param_options
        self.cmb_params.SelectedIndex = 0
        self.btn_ok.Click += self.run_tool

    def run_tool(self, sender, args):
        self.Close()
        
        selected_param_name = self.cmb_params.SelectedItem
        prefix = self.txt_prefix.Text
        suffix = self.txt_suffix.Text
        find_value = self.txt_find.Text
        replace_value = self.txt_replace.Text
        
        # --- PHẦN 3: THỰC THI (LOGIC MỚI) ---
        with revit.Transaction("Batch Edit (Instance & Type)"):
            count = 0
            # Set này để lưu các ID của Type đã được chỉnh sửa
            processed_type_ids = set()

            for element in selection:
                # ƯU TIÊN 1: Tìm trong Instance trước
                param = element.LookupParameter(selected_param_name)
                
                # Nếu tìm thấy ở Instance và sửa được -> Xử lý luôn
                if param and not param.IsReadOnly:
                    if self.update_param(param, prefix, suffix, find_value, replace_value):
                        count += 1
                
                # ƯU TIÊN 2: Nếu không có ở Instance -> Tìm trong Type
                else:
                    t_id = element.GetTypeId()
                    # Chỉ xử lý nếu Type này chưa được xử lý trong lần chạy này
                    if t_id not in processed_type_ids:
                        type_elem = doc.GetElement(t_id)
                        if type_elem:
                            type_param = type_elem.LookupParameter(selected_param_name)
                            if type_param and not type_param.IsReadOnly:
                                if self.update_param(type_param, prefix, suffix, find_value, replace_value):
                                    count += 1
                                # Đánh dấu là Type này đã xong, các đối tượng sau cùng Type sẽ bị bỏ qua
                                processed_type_ids.add(t_id)

        print("Đã xử lý thông tin cho {} đối tượng/type.".format(count))

    def update_param(self, param, prefix, suffix, find_value, replace_value):
        """Update text parameter using replace, prefix, and suffix inputs."""
        current_val = param.AsString()
        if current_val is None:
            current_val = ""

        if find_value:
            if find_value not in current_val:
                return False
            current_val = current_val.replace(find_value, replace_value)

        new_val = prefix + current_val + suffix

        param.Set(new_val)
        return True

# Khởi chạy
if __name__ == '__main__':
    BatchEditWindow().ShowDialog()
