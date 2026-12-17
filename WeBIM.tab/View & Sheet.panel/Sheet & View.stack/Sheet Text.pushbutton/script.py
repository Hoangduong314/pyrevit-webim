# -*- coding: utf-8 -*-
__title__ = "Sheet Text"
from pyrevit import revit, forms
from Autodesk.Revit.DB import FilteredElementCollector, TextNote, Transaction

# Khởi tạo doc và view hiện hành
doc = revit.doc
active_sheet = doc.ActiveView

# Kiểm tra nếu không phải là Sheet
if active_sheet.ViewType != revit.DB.ViewType.DrawingSheet:
    forms.alert("Vui lòng mở một Sheet trước khi chạy script!", exitscript=True)

# Giao diện nhập nội dung tìm và thay thế
find_text = forms.ask_for_string(default="Nhập chữ cần tìm", title="Find")
replace_text = forms.ask_for_string(default="Nhập chữ thay thế", title="Replace")

if find_text and replace_text is not None:
    # Lấy danh sách ID của các View nằm trên Sheet
    viewport_ids = active_sheet.GetAllViewports()
    
    t = Transaction(doc, "Find and Replace Text on Sheet")
    t.Start()
    
    count = 0
    
    # 1. Xử lý TextNote trực tiếp trên Sheet
    sheet_text_notes = FilteredElementCollector(doc, active_sheet.Id)\
                        .OfClass(TextNote).ToElements()
    
    # 2. Xử lý TextNote bên trong các View gắn trên Sheet
    all_text_notes = list(sheet_text_notes)
    for vp_id in viewport_ids:
        vp = doc.GetElement(vp_id)
        view_id = vp.ViewId
        view_text_notes = FilteredElementCollector(doc, view_id)\
                            .OfClass(TextNote).ToElements()
        all_text_notes.extend(view_text_notes)

    # Thực hiện thay thế
    for text_node in all_text_notes:
        if find_text in text_node.Text:
            # Thực hiện replace string
            new_string = text_node.Text.replace(find_text, replace_text)
            text_node.Text = new_string
            count += 1
            
    t.Commit()
    
    forms.alert("Đã thay thế thành công {} vị trí!".format(count))