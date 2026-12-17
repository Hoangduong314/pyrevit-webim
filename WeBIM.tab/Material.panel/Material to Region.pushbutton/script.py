#! python2
# -*- coding: utf-8 -*-
__title__ = "Material\nto Region"

import clr
clr.AddReference('RevitAPI')
from Autodesk.Revit import DB

from pyrevit import revit, forms, script

# Lấy document hiện hành
doc = revit.doc

def get_safe_name(element):
    """Hàm lấy tên Element an toàn để tránh lỗi IronPython MissingMemberException"""
    try:
        param = element.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
        if param and param.AsString():
            return param.AsString()
        return element.Name
    except Exception:
        return "Unknown"

def create_surface_and_section_fill_regions():
    # 1. Thu thập tất cả vật liệu trong dự án
    materials = DB.FilteredElementCollector(doc).OfClass(DB.Material).ToElements()
    
    if not materials:
        forms.alert("Không tìm thấy vật liệu nào trong dự án.", exitscript=True)

    # 2. Tạo giao diện UI để người dùng chọn vật liệu
    mat_dict = {}
    for m in materials:
        m_name = get_safe_name(m)
        if m_name != "Unknown":
            mat_dict[m_name] = m

    selected_mat_name = forms.SelectFromList.show(
        sorted(mat_dict.keys()),
        title='Chọn vật liệu',
        button_name='Xử lý Fill Region'
    )

    if not selected_mat_name:
        script.exit()

    selected_material = mat_dict[selected_mat_name]
    base_name = selected_mat_name

    # 3. Trích xuất thông tin Surface và Section
    surf_name = "{} Surface".format(base_name)
    surf_fg_pat_id = selected_material.SurfaceForegroundPatternId
    surf_fg_color = selected_material.SurfaceForegroundPatternColor
    surf_bg_pat_id = selected_material.SurfaceBackgroundPatternId
    surf_bg_color = selected_material.SurfaceBackgroundPatternColor

    cut_name = "{} Section".format(base_name)
    cut_fg_pat_id = selected_material.CutForegroundPatternId
    cut_fg_color = selected_material.CutForegroundPatternColor
    cut_bg_pat_id = selected_material.CutBackgroundPatternId
    cut_bg_color = selected_material.CutBackgroundPatternColor

    # 4. Lấy một FilledRegionType có sẵn làm gốc
    all_fr_types = DB.FilteredElementCollector(doc).OfClass(DB.FilledRegionType).ToElements()
    if not all_fr_types:
        forms.alert("Dự án phải có ít nhất 1 Fill Region Type để nhân bản.", exitscript=True)
    
    base_type = all_fr_types[0]
    fr_dict = {get_safe_name(fr): fr for fr in all_fr_types if get_safe_name(fr) != "Unknown"}

    # Biến lưu trữ thông báo kết quả
    result_messages = []

    # 5. Mở Transaction để thay đổi dữ liệu
    with revit.Transaction("Cập nhật/Tạo Fill Region từ Material"):
        
        # --- Xử lý Type Surface ---
        if surf_name in fr_dict:
            surf_type = fr_dict[surf_name]
            result_messages.append("🔄 Đã CẬP NHẬT: {}".format(surf_name))
        else:
            surf_type = base_type.Duplicate(surf_name)
            result_messages.append("✨ Đã TẠO MỚI: {}".format(surf_name))
            
        surf_type.ForegroundPatternId = surf_fg_pat_id
        surf_type.ForegroundPatternColor = surf_fg_color
        surf_type.BackgroundPatternId = surf_bg_pat_id
        surf_type.BackgroundPatternColor = surf_bg_color

        # --- Xử lý Type Section ---
        if cut_name in fr_dict:
            cut_type = fr_dict[cut_name]
            result_messages.append("🔄 Đã CẬP NHẬT: {}".format(cut_name))
        else:
            cut_type = base_type.Duplicate(cut_name)
            result_messages.append("✨ Đã TẠO MỚI: {}".format(cut_name))
            
        cut_type.ForegroundPatternId = cut_fg_pat_id
        cut_type.ForegroundPatternColor = cut_fg_color
        cut_type.BackgroundPatternId = cut_bg_pat_id
        cut_type.BackgroundPatternColor = cut_bg_color

    # Hiển thị kết quả trực quan
    forms.alert("Xử lý thành công!\n\n" + "\n".join(result_messages), title="Kết quả", warn_icon=False)

if __name__ == '__main__':
    create_surface_and_section_fill_regions()