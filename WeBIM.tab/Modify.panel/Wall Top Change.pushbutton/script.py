# -*- coding: utf-8 -*-
__title__ = "Wall Top\nChange"
__doc__ = """Công cụ đổi Top Constraint của tường sang một Level khác và tự động tính toán Top Offset để giữ nguyên chiều cao thực tế của tường.

Cách dùng:
1. Chọn các đối tượng Tường (Wall) trong mô hình.
2. Chạy công cụ.
3. Chọn Level muốn đặt làm Top Constraint mới.
4. Công cụ sẽ tự động đổi Constraint và tính lại Offset."""

from pyrevit import revit, DB, forms, script
import sys

doc = revit.doc
uidoc = revit.uidoc

# 1. Lấy danh sách Element ID của các đối tượng đang chọn
selection_ids = uidoc.Selection.GetElementIds()
if not selection_ids:
    forms.alert("Vui lòng chọn ít nhất 1 đối tượng Tường (Wall) trước khi chạy công cụ.", exitscript=True)

# Lấy các Element từ ID
selection = [doc.GetElement(id) for id in selection_ids]

# Lọc ra các đối tượng là Wall
walls = [e for e in selection if isinstance(e, DB.Wall)]

if not walls:
    forms.alert("Trong các đối tượng đã chọn không có Tường (Wall) nào. Vui lòng chọn lại.", exitscript=True)

# 2. Lấy danh sách tất cả các Level trong dự án
levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
# Sắp xếp các Level theo cao độ từ thấp đến cao
levels = sorted(levels, key=lambda x: x.Elevation)

if not levels:
    forms.alert("Không tìm thấy Level nào trong dự án.", exitscript=True)

# 3. Hiện bảng chọn Level mới
# Tạo dictionary để ánh xạ giữa Tên hiển thị và đối tượng Level
level_dict = {}
for lvl in levels:
    # Chuyển đổi cao độ từ feet (đơn vị nội bộ của Revit) sang mm để hiển thị cho trực quan
    elev_mm = int(round(lvl.Elevation * 304.8))
    name = "{} (Cao độ: {} mm)".format(lvl.Name, elev_mm)
    level_dict[name] = lvl

# Hiện cửa sổ cho phép chọn Level
selected_level_key = forms.SelectFromList.show(
    level_dict.keys(),
    title="Chọn Level làm Top Constraint mới",
    button_name="Chọn Level",
    multiselect=False
)

# Nếu người dùng bấm Cancel thì thoát
if not selected_level_key:
    sys.exit()

selected_level = level_dict[selected_level_key]
new_level_elev = selected_level.Elevation

# 4. Xử lý đổi constraint và offset cho các tường
count = 0

# Bắt đầu Transaction để ghi thay đổi vào mô hình
with revit.Transaction("Đổi Top Constraint và Giữ nguyên chiều cao Tường"):
    for wall in walls:
        # Lấy các Parameter cần thiết
        base_constraint_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT)
        base_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET)
        unconnected_height_param = wall.get_Parameter(DB.BuiltInParameter.WALL_USER_HEIGHT_PARAM)
        top_constraint_param = wall.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE)
        top_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET)
        
        # Kiểm tra xem Tường có đầy đủ các Parameter trên hay không
        if not all([base_constraint_param, base_offset_param, unconnected_height_param, top_constraint_param, top_offset_param]):
            continue
            
        base_level_id = base_constraint_param.AsElementId()
        if base_level_id == DB.ElementId.InvalidElementId:
            continue
            
        base_level = doc.GetElement(base_level_id)
        if not base_level:
            continue
            
        base_elev = base_level.Elevation
        base_offset = base_offset_param.AsDouble()
        unconnected_height = unconnected_height_param.AsDouble()
        
        # Tính toán cao độ Top thực tế hiện tại của tường
        current_top_elev = base_elev + base_offset + unconnected_height
        
        # Tính toán giá trị Top Offset mới = (Cao độ Top hiện tại) - (Cao độ của Level được chọn)
        new_top_offset = current_top_elev - new_level_elev
        
        # Bỏ qua nếu Tường bị khóa (Pinned) hoặc Parameter bị read-only
        if top_constraint_param.IsReadOnly or top_offset_param.IsReadOnly:
            continue
            
        # Gán giá trị Constraint và Offset mới
        top_constraint_param.Set(selected_level.Id)
        top_offset_param.Set(new_top_offset)
        
        count += 1

# Báo cáo kết quả
if count > 0:
    forms.alert("Đã cập nhật thành công Top Constraint cho {} tường.".format(count), title="Hoàn tất")
else:
    forms.alert("Không có tường nào được cập nhật.\n(Có thể do tường bị khóa (Pinned), thuộc Group hoặc là Stacked Wall).", title="Thông báo")
