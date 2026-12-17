# -*- coding: utf-8 -*-
__title__ = "Select Doors\nOn Wall"
__doc__ = "Chọn tường -> Tự động chọn tất cả cửa. Báo lỗi nếu không tìm thấy."
__shortcut__ = "SD" # Phím tắt (Tùy bạn chỉnh)

from pyrevit import revit, DB, forms

# 1. Khởi tạo
doc = revit.doc
selection = revit.get_selection()
door_ids = []

# Kiểm tra nếu chưa chọn gì cả
if not selection:
    forms.alert("Vui lòng chọn ít nhất một bức tường.", exitscript=True)

# Lấy ID Category Cửa chuẩn
door_cat_id = DB.Category.GetCategory(doc, DB.BuiltInCategory.OST_Doors).Id

# 2. Duyệt qua danh sách chọn
for elem in selection:
    if isinstance(elem, DB.Wall):
        # Tìm vật thể gắn trên tường
        insert_ids = elem.FindInserts(True, False, False, False)
        
        for insert_id in insert_ids:
            insert_elem = doc.GetElement(insert_id)
            # Lọc lấy Cửa
            if insert_elem.Category and insert_elem.Category.Id == door_cat_id:
                door_ids.append(insert_id)

# 3. Xử lý kết quả
if door_ids:
    # Nếu tìm thấy cửa -> Chọn ngay (Im lặng)
    selection.set_to(door_ids)
else:
    # Nếu danh sách rỗng -> Hiện thông báo
    forms.alert("Không tìm thấy Cửa (Doors) nào trên các bức tường bạn chọn.")