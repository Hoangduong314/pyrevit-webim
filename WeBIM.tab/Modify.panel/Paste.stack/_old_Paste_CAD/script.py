# -*- coding: utf-8 -*-
__title__ = 'Paste CAD'
__doc__ = 'Tự động lấy dữ liệu CAD vừa được Copy/Cut từ AutoCAD và Import vào View hiện hành.'

import os
import time
import clr
import System
from pyrevit import revit, DB, forms

from unit_conversion import choose_cad_unit, configure_import_unit


def get_latest_autocad_clipboard_file():
    # Sử dụng thư mục Temp gốc của Windows để đọc file CAD
    temp_dir = os.path.expandvars(r'%USERPROFILE%\AppData\Local\Temp')
    if not temp_dir or not os.path.exists(temp_dir):
        forms.alert(u"Không thể truy cập thư mục Temp.", title=u"Lỗi hệ thống")
        return None

    try:
        files = []
        for f in os.listdir(temp_dir):
            if f.lower().startswith('a$c') and f.lower().endswith('.dwg'):
                files.append(os.path.join(temp_dir, f))
    except Exception as e:
        forms.alert(u"Lỗi khi đọc thư mục {}:\n{}".format(temp_dir, str(e)), title=u"Lỗi hệ thống")
        return None

    if not files:
        forms.alert(u"Không tìm thấy file CAD tạm (A$C*.dwg) trong thư mục:\n{}\n\nHãy thử Copy lại từ AutoCAD một lần nữa.".format(temp_dir), title=u"Không tìm thấy CAD")
        return None

    latest_file = max(files, key=os.path.getmtime)
    return latest_file


def get_active_uiview(uidoc, active_view):
    for uiview in uidoc.GetOpenUIViews():
        if uiview.ViewId == active_view.Id:
            return uiview
    return None


def get_uiview_center(uiview):
    if not uiview:
        return None

    corners = uiview.GetZoomCorners()
    if not corners or corners.Count < 2:
        return None

    corner_1 = corners[0]
    corner_2 = corners[1]
    return DB.XYZ(
        (corner_1.X + corner_2.X) / 2.0,
        (corner_1.Y + corner_2.Y) / 2.0,
        (corner_1.Z + corner_2.Z) / 2.0,
    )


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    active_view = doc.ActiveView
    active_uiview = get_active_uiview(uidoc, active_view)
    view_center = get_uiview_center(active_uiview)

    latest_dwg = get_latest_autocad_clipboard_file()
    if not latest_dwg:
        return

    mtime = os.path.getmtime(latest_dwg)
    age_minutes = (time.time() - mtime) / 60.0
    if age_minutes > 30:
        msg = u"File CAD trong clipboard đã được Copy từ {:.1f} phút trước.\nBạn có chắc chắn muốn Paste file này không?".format(age_minutes)
        res = forms.alert(msg, options=["Yes", "No"])
        if res != "Yes":
            return

    selected_unit = choose_cad_unit(forms)
    if not selected_unit:
        return

    options = DB.DWGImportOptions()
    options.Placement = DB.ImportPlacement.Centered
    options.ColorMode = DB.ImportColorMode.Preserved
    options.ThisViewOnly = True
    # Revit quy đổi DWG sang internal unit dựa trên đơn vị CAD đã chọn.
    # Ví dụ CAD mét sẽ lớn gấp 1000 lần CAD milimét.
    configure_import_unit(options, DB.ImportUnit, selected_unit)

    t = DB.Transaction(doc, "Paste CAD from Clipboard")
    t.Start()

    try:
        pImportedElement = clr.Reference[DB.ElementId]()
        success = doc.Import(latest_dwg, options, active_view, pImportedElement)

        if success:
            imported_id = pImportedElement.Value
            imported_elem = doc.GetElement(imported_id)

            # File A$C*.dwg của AutoCAD có thể vẫn giữ tọa độ tuyệt đối của
            # đối tượng so với CAD origin. Không phụ thuộc hoàn toàn vào tùy
            # chọn Centered của Revit: sau khi import, chủ động đưa tâm bounding
            # box của phần CAD vào đúng tâm vùng nhìn hiện tại.
            doc.Regenerate()
            bbox = imported_elem.get_BoundingBox(active_view)
            if bbox and view_center:
                cad_center = DB.XYZ(
                    (bbox.Min.X + bbox.Max.X) / 2.0,
                    (bbox.Min.Y + bbox.Max.Y) / 2.0,
                    (bbox.Min.Z + bbox.Max.Z) / 2.0,
                )
                move_vector = DB.XYZ(
                    view_center.X - cad_center.X,
                    view_center.Y - cad_center.Y,
                    0.0,
                )
                DB.ElementTransformUtils.MoveElement(doc, imported_id, move_vector)

            # Chuyển thành Foreground (0 = Foreground, 1 = Background)
            param = imported_elem.get_Parameter(DB.BuiltInParameter.IMPORT_BACKGROUND)
            if param and not param.IsReadOnly:
                param.Set(0)

            t.Commit()

            try:
                revit.get_selection().set_to([imported_id])
            except Exception:
                from System.Collections.Generic import List
                sel_list = List[DB.ElementId]()
                sel_list.Add(imported_id)
                uidoc.Selection.SetElementIds(sel_list)
        else:
            t.RollBack()
            forms.alert(u"Không thể import dữ liệu CAD vào Revit.", title=u"Lỗi Import")
    except Exception as e:
        t.RollBack()
        forms.alert(u"Đã xảy ra lỗi:\n{}".format(str(e)), title=u"Lỗi")


if __name__ == '__main__':
    main()
