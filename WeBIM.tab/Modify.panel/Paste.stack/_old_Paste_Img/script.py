# -*- coding: utf-8 -*-
__title__ = "Paste Image"
__doc__ = "Dán ảnh từ Clipboard vào Revit. Hỗ trợ Revit 2021 trở lên. Yêu cầu người dùng chọn điểm đặt ảnh."

import os
import clr
from pyrevit import revit, forms

# Import các thư viện Windows để xử lý Clipboard và Ảnh
clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Drawing')
from System.Windows.Forms import Clipboard
from System.Drawing import Image as WinImage
from System.Drawing.Imaging import ImageFormat

# Import Revit API
from Autodesk.Revit.DB import *

doc = revit.doc
uidoc = revit.uidoc

def paste_image_from_clipboard():
    # 1. Kiểm tra Clipboard
    if not Clipboard.ContainsImage():
        forms.alert("Clipboard không chứa ảnh!", exitscript=True)
        return

    # 2. Lấy ảnh và lưu vào thư mục Temp
    try:
        image = Clipboard.GetImage()
        temp_path = os.path.join(os.getenv('TEMP'), "pyrevit_clipboard_temp.png")
        
        # Nếu file tồn tại thì xóa đi để ghi đè
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except:
                pass # Đôi khi file bị lock, có thể đổi tên file ngẫu nhiên nếu cần
        
        image.Save(temp_path, ImageFormat.Png)
    except Exception as e:
        forms.alert("Lỗi khi lưu ảnh tạm: {}".format(e))
        return

    # 3. Import vào Revit
    # Yêu cầu người dùng chọn điểm đặt ảnh trước
    try:
        pick_point = uidoc.Selection.PickPoint("Click chuột để đặt ảnh")
    except Exception:
        return # Hủy lệnh nếu người dùng nhấn Esc

    t = Transaction(doc, "Paste Clipboard Image")
    t.Start()

    try:
        # Xử lý cho Revit 2021 trở lên (Hỗ trợ ImageTypeOptions)
        # Nếu bạn dùng Revit 2020 trở xuống, code sẽ khác một chút ở đoạn Import
        
        # Tạo ImageType từ file tạm
        img_type_options = ImageTypeOptions(temp_path, False, ImageTypeSource.Import)
        image_type = ImageType.Create(doc, img_type_options)

        # Tạo ImageInstance (Đặt ảnh vào view)
        # Sử dụng view hiện tại
        active_view = doc.ActiveView
        
        # ImagePlacementOptions (Mặc định canh giữa điểm pick)
        placement_options = ImagePlacementOptions()
        placement_options.Location = pick_point
        
        ImageInstance.Create(doc, active_view, image_type.Id, placement_options)
        
        t.Commit()
    except Exception as e:
        t.RollBack()
        forms.alert("Lỗi Revit API: {}".format(e))

# Chạy hàm
if __name__ == '__main__':
    paste_image_from_clipboard()