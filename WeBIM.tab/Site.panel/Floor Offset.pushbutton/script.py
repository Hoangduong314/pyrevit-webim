# -*- coding: utf-8 -*-
__title__ = "Floor Offset"
__doc__ = """Offset đường bao của các sàn được chọn.

Cách sử dụng:
1. Chọn một hoặc nhiều sàn (Floor).
2. Chạy công cụ này.
3. Nhập khoảng cách offset (mm) và chọn hướng offset (Ra ngoài hoặc Vào trong).
4. Nhấn OK để thực thi."""

import sys
import clr
clr.AddReference('RevitAPI')
from Autodesk.Revit import DB

from pyrevit import revit, UI
from pyrevit import forms
from pyrevit import script

doc = revit.doc
uidoc = revit.uidoc
selection = revit.get_selection()

# Lọc các đối tượng sàn được chọn
selected_floors = [el for el in selection.elements if isinstance(el, DB.Floor)]

if not selected_floors:
    forms.alert("Vui lòng chọn ít nhất một sàn (Floor) trước khi chạy công cụ.", exitscript=True)

class FloorOffsetForm(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.offset_value = 0.0
        self.is_outward = True
        self.keep_original = False

    def btnOK_Click(self, sender, e):
        try:
            val = float(self.tbOffset.Text)
            # Chuyển đổi mm sang feet (đơn vị nội bộ của Revit)
            self.offset_value = val / 304.8
            self.is_outward = self.rbOutward.IsChecked
            self.keep_original = self.chkKeepOriginal.IsChecked
            self.DialogResult = True
            self.Close()
        except ValueError:
            forms.alert("Vui lòng nhập một số hợp lệ cho khoảng offset.", title="Lỗi nhập liệu")

    def btnCancel_Click(self, sender, e):
        self.DialogResult = False
        self.Close()

# Hiển thị UI
form = FloorOffsetForm('ui.xaml')
form.ShowDialog()

if not form.DialogResult:
    script.exit()

offset_dist = form.offset_value

# Logic offset:
# Với mặt trên (top face) của sàn, outer loop ngược chiều kim đồng hồ, inner loop cùng chiều.
# CreateViaOffset với distance > 0 -> offset outer loop ra ngoài, inner loop vào trong -> làm Sàn to lên.
# CreateViaOffset với distance < 0 -> offset outer loop vào trong, inner loop ra ngoài -> làm Sàn nhỏ đi.
if not form.is_outward:
    offset_dist = -offset_dist

def create_offset_floor(floor, offset_distance):
    opt = DB.Options()
    opt.ComputeReferences = True
    geom_elem = floor.get_Geometry(opt)
    if not geom_elem: return False
    
    faces = []
    for geom_obj in geom_elem:
        if isinstance(geom_obj, DB.Solid) and geom_obj.Faces.Size > 0:
            for face in geom_obj.Faces:
                if isinstance(face, DB.PlanarFace) and face.FaceNormal.IsAlmostEqualTo(DB.XYZ.BasisZ):
                    faces.append(face)
        elif isinstance(geom_obj, DB.GeometryInstance):
            inst_geom = geom_obj.GetInstanceGeometry()
            if inst_geom:
                for inst_obj in inst_geom:
                    if isinstance(inst_obj, DB.Solid) and inst_obj.Faces.Size > 0:
                        for face in inst_obj.Faces:
                            if isinstance(face, DB.PlanarFace) and face.FaceNormal.IsAlmostEqualTo(DB.XYZ.BasisZ):
                                faces.append(face)

    if not faces:
        return False
        
    # Lấy mặt trên cùng
    top_face = max(faces, key=lambda f: f.Origin.Z)
    loops = top_face.GetEdgesAsCurveLoops()
    
    offset_loops = []
    for loop in loops:
        try:
            off_loop = DB.CurveLoop.CreateViaOffset(loop, offset_distance, DB.XYZ.BasisZ)
            if off_loop:
                offset_loops.append(off_loop)
        except Exception as e:
            # Offset có thể lỗi nếu distance quá lớn gây tự giao cắt (self-intersect)
            pass

    if not offset_loops:
        return False

    floor_type = doc.GetElement(floor.GetTypeId())
    level = doc.GetElement(floor.LevelId)
    
    structural = False
    param_struct = floor.get_Parameter(DB.BuiltInParameter.FLOOR_PARAM_IS_STRUCTURAL)
    if param_struct:
        structural = param_struct.AsInteger() == 1

    new_floors = []
    
    if hasattr(DB.Floor, "Create"):
        # Revit 2022+
        from System.Collections.Generic import List
        curve_loop_list = List[DB.CurveLoop]()
        for loop in offset_loops:
            curve_loop_list.Add(loop)
        
        try:
            new_floor = DB.Floor.Create(doc, curve_loop_list, floor_type.Id, level.Id)
            new_floors.append(new_floor)
        except Exception as e:
            return False
    else:
        # Revit 2021 trở về trước
        outer_loops = []
        inner_loops = []
        for loop in offset_loops:
            if loop.IsCounterclockwise(DB.XYZ.BasisZ):
                outer_loops.append(loop)
            else:
                inner_loops.append(loop)
                
        for outer in outer_loops:
            curve_arr = DB.CurveArray()
            for curve in outer:
                curve_arr.Append(curve)
            
            try:
                new_floor = doc.Create.NewFloor(curve_arr, floor_type, level, structural)
                new_floors.append(new_floor)
                
                # Thêm lỗ rỗng (holes)
                for inner in inner_loops:
                    inner_arr = DB.CurveArray()
                    for curve in inner:
                        inner_arr.Append(curve)
                    try:
                        doc.Create.NewOpening(new_floor, inner_arr, True)
                    except:
                        pass
            except Exception as e:
                pass

    if not new_floors:
        return False

    # Copy một số tham số cơ bản từ sàn cũ sang sàn mới
    for new_floor in new_floors:
        height_param = floor.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
        new_height_param = new_floor.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
        if height_param and new_height_param and not new_height_param.IsReadOnly:
            new_height_param.Set(height_param.AsDouble())
            
        comments_param = floor.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        new_comments_param = new_floor.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if comments_param and new_comments_param and not new_comments_param.IsReadOnly:
            new_comments_param.Set(comments_param.AsString() or "")
            
        mark_param = floor.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
        new_mark_param = new_floor.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
        if mark_param and new_mark_param and not new_mark_param.IsReadOnly:
            new_mark_param.Set(mark_param.AsString() or "")

    return True

success_count = 0
failed_count = 0

with revit.Transaction("Offset Sàn"):
    for floor in selected_floors:
        success = create_offset_floor(floor, offset_dist)
        if success:
            success_count += 1
            if not form.keep_original:
                doc.Delete(floor.Id)
        else:
            failed_count += 1

if failed_count > 0:
    forms.alert("Hoàn thành: {} sàn.\nThất bại: {} sàn (Có thể do giá trị offset quá lớn dẫn đến đường bao tự giao cắt).".format(success_count, failed_count), title="Kết quả")
else:
    forms.toast("Thành công", "Đã offset {} sàn.".format(success_count))
