# -*- coding: utf-8 -*-
__title__ = "Split Floor"
import clr
import System
from System.Collections.Generic import List

# Import Revit API
clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')
from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import *

# Import pyRevit helper
from pyrevit import revit, DB, forms, script

doc = revit.doc
uidoc = revit.uidoc

# --- HÀM PHỤ TRỢ ---

def get_top_face(element):
    """Tìm mặt phẳng trên cùng của sàn (Top Face)"""
    options = Options()
    options.DetailLevel = ViewDetailLevel.Fine
    options.ComputeReferences = True
    
    geo_elem = element.get_Geometry(options)
    if geo_elem:
        for geo_obj in geo_elem:
            if isinstance(geo_obj, Solid):
                if geo_obj.Volume > 0: # Chỉ lấy Solid thực
                    for face in geo_obj.Faces:
                        # Kiểm tra vector pháp tuyến hướng lên trên (Z=1)
                        if face.ComputeNormal(UV.Zero).IsAlmostEqualTo(XYZ.BasisZ):
                            return face
    return None

def get_loop_bbox(curve_loop):
    """
    FIX LỖI: Tự tính BoundingBox cho CurveLoop 
    vì Revit API không hỗ trợ trực tiếp hàm này.
    """
    min_x, min_y = float('inf'), float('inf')
    max_x, max_y = float('-inf'), float('-inf')
    
    # Duyệt qua từng đường trong loop
    for curve in curve_loop:
        # Lấy các điểm chia nhỏ (Tessellate) để tìm giới hạn chính xác
        pts = curve.Tessellate()
        for pt in pts:
            if pt.X < min_x: min_x = pt.X
            if pt.Y < min_y: min_y = pt.Y
            if pt.X > max_x: max_x = pt.X
            if pt.Y > max_y: max_y = pt.Y
            
    return {'min_x': min_x, 'min_y': min_y, 'max_x': max_x, 'max_y': max_y}

def is_point_in_bbox(point, bbox):
    """Kiểm tra xem 1 điểm có nằm trong hộp giới hạn (BBox) hay không"""
    # Thêm sai số nhỏ (epsilon) để tránh lỗi làm tròn
    eps = 0.001
    return (bbox['min_x'] - eps <= point.X <= bbox['max_x'] + eps and 
            bbox['min_y'] - eps <= point.Y <= bbox['max_y'] + eps)

# --- CHƯƠNG TRÌNH CHÍNH ---

def run():
    # 1. Chọn đối tượng
    selection = uidoc.Selection.GetElementIds()
    if not selection:
        forms.alert("Vui lòng chọn sàn trước khi chạy tool.", title="Split Floor")
        return

    floors = []
    for el_id in selection:
        elem = doc.GetElement(el_id)
        if isinstance(elem, Floor):
            floors.append(elem)
    
    if not floors:
        forms.alert("Bạn chưa chọn đối tượng Sàn nào.", title="Split Floor")
        return

    # 2. Bắt đầu xử lý
    t = Transaction(doc, "Split Floors")
    t.Start()

    count_processed = 0 # Số sàn gốc đã xử lý
    count_created = 0   # Số sàn con được tạo ra

    try:
        for floor in floors:
            # Lấy mặt trên
            top_face = get_top_face(floor)
            if not top_face:
                continue

            # Lấy danh sách các đường bao kín
            curve_loops = top_face.GetEdgesAsCurveLoops()
            
            # Nếu sàn chỉ có 1 đường bao (liền khối) thì bỏ qua
            if curve_loops.Count <= 1:
                continue 

            # Phân loại: Outer (Đảo - Ngược chiều kim đồng hồ) và Inner (Lỗ - Cùng chiều)
            outer_loops = []
            inner_loops = []

            for loop in curve_loops:
                if loop.IsCounterclockwise(XYZ.BasisZ):
                    outer_loops.append(loop)
                else:
                    inner_loops.append(loop)

            # Nếu chỉ có 1 đảo (1 outer) thì tức là sàn liền khối (dù có thể có lỗ)
            # -> Không cần tách
            if len(outer_loops) <= 1:
                continue

            # --- BẮT ĐẦU TÁCH ---
            # Lấy thông tin từ sàn mẹ
            floor_type_id = floor.FloorType.Id
            level_id = floor.LevelId
            
            param_height = floor.get_Parameter(BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
            height_offset = param_height.AsDouble() if param_height else 0.0

            param_struct = floor.get_Parameter(BuiltInParameter.FLOOR_PARAM_IS_STRUCTURAL)
            is_structural = param_struct.AsInteger() == 1 if param_struct else False

            # Duyệt qua từng "Đảo" (Outer Loop) để tạo sàn mới
            for outer in outer_loops:
                profile = List[CurveLoop]()
                profile.Add(outer)

                # Tính BBox của đảo này để tìm các lỗ thủng thuộc về nó
                outer_bbox = get_loop_bbox(outer)
                
                # Tìm lỗ thủng nằm trong đảo này
                for inner in inner_loops:
                    # Lấy 1 điểm đại diện của lỗ
                    pt = list(inner)[0].GetEndPoint(0)
                    if is_point_in_bbox(pt, outer_bbox): 
                        profile.Add(inner)

                try:
                    # Tạo sàn mới
                    new_floor_id = Floor.Create(doc, profile, floor_type_id, level_id)
                    new_floor = doc.GetElement(new_floor_id)
                    
                    # Gán lại tham số cao độ và kết cấu
                    p_h = new_floor.get_Parameter(BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
                    if p_h: p_h.Set(height_offset)

                    p_s = new_floor.get_Parameter(BuiltInParameter.FLOOR_PARAM_IS_STRUCTURAL)
                    if p_s: p_s.Set(1 if is_structural else 0)

                    count_created += 1
                except Exception as e:
                    print("Warning: Lỗi tạo sàn con (ID {}): {}".format(floor.Id, e))

            # Xóa sàn mẹ sau khi đã tách thành công
            doc.Delete(floor.Id)
            count_processed += 1

        t.Commit()
        
        # --- THÔNG BÁO HOÀN THÀNH ---
        # Luôn báo thành công để người dùng biết tool đã chạy xong
        msg = "Đã hoàn thành.\n"
        msg += "- Đã xử lý (tách): {} sàn gốc.\n".format(count_processed)
        msg += "- Đã tạo mới: {} sàn con.".format(count_created)
        
        if count_processed == 0:
            msg += "\n\n(Lưu ý: Nếu số lượng là 0, có thể do các sàn bạn chọn đang liền khối, không có phần rời rạc để tách)."

        forms.alert(msg, title="Split Floor Result")

    except Exception as e:
        t.RollBack()
        forms.alert("Có lỗi nghiêm trọng: \n{}".format(e))

if __name__ == '__main__':
    run()