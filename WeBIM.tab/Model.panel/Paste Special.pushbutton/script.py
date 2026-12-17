# -*- coding: utf-8 -*-
__title__ = "Paste\nSpecial"
__doc__ = ('Tự động nhận diện dữ liệu đang có trong Clipboard (CAD từ AutoCAD, '
           'ảnh, hoặc file DWG/DXF/ảnh được Copy trong Explorer) và dán vào '
           'View hiện hành.')

import os
import time
import clr
from pyrevit import revit, DB, forms

clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Drawing')
from System.Windows.Forms import Clipboard
from System.Drawing.Imaging import ImageFormat

from unit_conversion import choose_cad_unit, configure_import_unit


CAD_EXTENSIONS = ('.dwg', '.dxf')
IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff')

# Các format mà AutoCAD đặt vào Clipboard khi Copy/Cut đối tượng.
AUTOCAD_CLIPBOARD_FORMATS = ('autocad', 'acad')


# ---------------------------------------------------------------------------
# Nhận diện Clipboard
# ---------------------------------------------------------------------------

def get_clipboard_formats():
    try:
        data = Clipboard.GetDataObject()
        if not data:
            return []
        return [str(f) for f in data.GetFormats()]
    except Exception:
        return []


def has_autocad_format(formats):
    for fmt in formats:
        lowered = fmt.lower()
        for marker in AUTOCAD_CLIPBOARD_FORMATS:
            if lowered.startswith(marker):
                return True
    return False


def get_clipboard_file_paths():
    """Trả về danh sách file được Copy trong Windows Explorer."""
    try:
        if not Clipboard.ContainsFileDropList():
            return []
        return [str(p) for p in Clipboard.GetFileDropList()]
    except Exception:
        return []


def filter_by_extension(paths, extensions):
    return [p for p in paths
            if os.path.splitext(p)[1].lower() in extensions and os.path.isfile(p)]


def get_latest_autocad_clipboard_file():
    """Tìm file DWG tạm (A$C*.dwg) mà AutoCAD tạo ra khi Copy/Cut."""
    temp_dir = os.path.expandvars(r'%USERPROFILE%\AppData\Local\Temp')
    if not temp_dir or not os.path.exists(temp_dir):
        return None

    try:
        files = [os.path.join(temp_dir, f) for f in os.listdir(temp_dir)
                 if f.lower().startswith('a$c') and f.lower().endswith('.dwg')]
    except Exception:
        return None

    if not files:
        return None
    return max(files, key=os.path.getmtime)


def detect_clipboard_content():
    """Xác định loại dữ liệu cần dán.

    Trả về tuple (kind, payload):
      ('cad', đường dẫn file dwg/dxf)
      ('image', đường dẫn file ảnh)
      (None, None) nếu Clipboard không có gì dùng được.
    """
    formats = get_clipboard_formats()
    file_paths = get_clipboard_file_paths()

    # 1. Ưu tiên đối tượng vừa Copy trực tiếp từ AutoCAD.
    if has_autocad_format(formats):
        dwg = get_latest_autocad_clipboard_file()
        if dwg:
            return 'cad', dwg

    # 2. File DWG/DXF được Copy từ Explorer.
    cad_files = filter_by_extension(file_paths, CAD_EXTENSIONS)
    if cad_files:
        return 'cad', cad_files[0]

    # 3. File ảnh được Copy từ Explorer.
    image_files = filter_by_extension(file_paths, IMAGE_EXTENSIONS)
    if image_files:
        return 'image', image_files[0]

    # 4. Ảnh bitmap nằm trực tiếp trong Clipboard (screenshot, copy từ web...).
    try:
        if Clipboard.ContainsImage():
            saved = save_clipboard_image()
            if saved:
                return 'image', saved
    except Exception:
        pass

    # 5. Không nhận diện được format nhưng vẫn còn file DWG tạm của AutoCAD.
    dwg = get_latest_autocad_clipboard_file()
    if dwg:
        return 'cad', dwg

    return None, None


def save_clipboard_image():
    """Lưu ảnh trong Clipboard ra file PNG tạm, trả về đường dẫn."""
    try:
        image = Clipboard.GetImage()
        if not image:
            return None
        temp_path = os.path.join(os.getenv('TEMP'), 'pyrevit_clipboard_temp.png')
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                temp_path = os.path.join(
                    os.getenv('TEMP'),
                    'pyrevit_clipboard_{}.png'.format(int(time.time())))
        image.Save(temp_path, ImageFormat.Png)
        return temp_path
    except Exception as e:
        forms.alert(u"Lỗi khi lưu ảnh tạm:\n{}".format(e), title=u"Lỗi")
        return None


# ---------------------------------------------------------------------------
# Tiện ích View
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Paste CAD
# ---------------------------------------------------------------------------

def paste_cad(doc, uidoc, dwg_path):
    active_view = doc.ActiveView
    view_center = get_uiview_center(get_active_uiview(uidoc, active_view))

    # Cảnh báo nếu file tạm của AutoCAD đã cũ (có thể là dữ liệu Copy lần trước).
    if os.path.basename(dwg_path).lower().startswith('a$c'):
        age_minutes = (time.time() - os.path.getmtime(dwg_path)) / 60.0
        if age_minutes > 30:
            msg = (u"File CAD trong clipboard đã được Copy từ {:.1f} phút trước.\n"
                   u"Bạn có chắc chắn muốn Paste file này không?".format(age_minutes))
            if forms.alert(msg, options=["Yes", "No"]) != "Yes":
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

    t = DB.Transaction(doc, "Paste Special - CAD")
    t.Start()

    try:
        pImportedElement = clr.Reference[DB.ElementId]()
        success = doc.Import(dwg_path, options, active_view, pImportedElement)

        if not success:
            t.RollBack()
            forms.alert(u"Không thể import dữ liệu CAD vào Revit.", title=u"Lỗi Import")
            return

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
    except Exception as e:
        t.RollBack()
        forms.alert(u"Đã xảy ra lỗi khi Paste CAD:\n{}".format(str(e)), title=u"Lỗi")


# ---------------------------------------------------------------------------
# Paste Image
# ---------------------------------------------------------------------------

def paste_image(doc, uidoc, image_path):
    # Yêu cầu người dùng chọn điểm đặt ảnh trước khi mở Transaction.
    try:
        pick_point = uidoc.Selection.PickPoint(u"Click chuột để đặt ảnh")
    except Exception:
        return  # Hủy lệnh nếu người dùng nhấn Esc

    t = DB.Transaction(doc, "Paste Special - Image")
    t.Start()

    try:
        # ImageTypeOptions yêu cầu Revit 2021 trở lên.
        img_type_options = DB.ImageTypeOptions(
            image_path, False, DB.ImageTypeSource.Import)
        image_type = DB.ImageType.Create(doc, img_type_options)

        placement_options = DB.ImagePlacementOptions()
        placement_options.Location = pick_point

        instance = DB.ImageInstance.Create(
            doc, doc.ActiveView, image_type.Id, placement_options)

        t.Commit()

        try:
            revit.get_selection().set_to([instance.Id])
        except Exception:
            pass
    except Exception as e:
        t.RollBack()
        forms.alert(u"Lỗi Revit API khi Paste ảnh:\n{}".format(e), title=u"Lỗi")


# ---------------------------------------------------------------------------

def main():
    doc = revit.doc
    uidoc = revit.uidoc

    kind, payload = detect_clipboard_content()

    if kind == 'cad':
        paste_cad(doc, uidoc, payload)
    elif kind == 'image':
        paste_image(doc, uidoc, payload)
    else:
        forms.alert(
            u"Clipboard không chứa dữ liệu có thể dán.\n\n"
            u"Hỗ trợ:\n"
            u"  • Đối tượng Copy/Cut từ AutoCAD\n"
            u"  • File DWG/DXF hoặc file ảnh Copy trong Explorer\n"
            u"  • Ảnh trong Clipboard (screenshot, copy từ web...)",
            title=u"Không nhận diện được Clipboard")


if __name__ == '__main__':
    main()
