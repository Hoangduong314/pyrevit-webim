# -*- coding: utf-8 -*-
__title__ = "Update Floor"
__doc__ = """Updates a Floor's boundary by matching it to a selected Room.

Usage:
1. Select a Floor (or the tool will prompt you to pick one).
2. Select a Room to use as the new boundary.
3. The original Floor's properties (Level, Type, Offset, Comments) are preserved."""
import clr
import System
from System.Collections.Generic import List

# Import Revit API
clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')
from Autodesk.Revit.DB import *
from Autodesk.Revit.DB.Architecture import Room
from Autodesk.Revit.UI import *
from Autodesk.Revit.UI.Selection import *

from pyrevit import revit, DB, forms

doc = revit.doc
uidoc = revit.uidoc

# --- 1. CÁC HÀM PHỤ TRỢ ---
class RoomFilter(ISelectionFilter):
    def AllowElement(self, e): return isinstance(e, Room)
    def AllowReference(self, r, p): return False

def get_room_loops(room):
    """Lấy biên dạng Room và chuyển thành dạng CurveLoop để tạo Sàn"""
    opt = SpatialElementBoundaryOptions()
    opt.SpatialElementBoundaryLocation = SpatialElementBoundaryLocation.Finish
    
    loops = room.GetBoundarySegments(opt)
    if not loops: return None
    
    profile = List[CurveLoop]()
    
    for loop_segments in loops:
        curve_loop = CurveLoop()
        for seg in loop_segments:
            curve_loop.Append(seg.GetCurve())
        profile.Add(curve_loop)
        
    return profile

# --- 2. CHƯƠNG TRÌNH CHÍNH ---
def run():
    # A. Chọn Sàn (Cần update)
    try:
        sel = uidoc.Selection.GetElementIds()
        if sel.Count == 1 and isinstance(doc.GetElement(sel[0]), Floor):
            old_floor = doc.GetElement(sel[0])
        else:
            ref = uidoc.Selection.PickObject(ObjectType.Element, "Chọn Sàn cũ cần update")
            old_floor = doc.GetElement(ref)
            if not isinstance(old_floor, Floor): 
                forms.alert("Đó không phải là Sàn.")
                return
    except: return

    # B. Chọn Room (Lấy biên dạng)
    try:
        ref_room = uidoc.Selection.PickObject(ObjectType.Element, RoomFilter(), "Chọn Room lấy biên dạng")
        room = doc.GetElement(ref_room)
    except: return

    # C. Xử lý (Transaction)
    t = Transaction(doc, "Update Floor by Room")
    t.Start()

    try:
        # 1. Lấy thông tin từ sàn cũ
        floor_type_id = old_floor.FloorType.Id
        level_id = old_floor.LevelId
        
        # Offset & Structural
        param_height = old_floor.get_Parameter(BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
        height_offset = param_height.AsDouble() if param_height else 0.0

        param_struct = old_floor.get_Parameter(BuiltInParameter.FLOOR_PARAM_IS_STRUCTURAL)
        is_structural = param_struct.AsInteger() == 1 if param_struct else False
        
        # Comments
        param_comm = old_floor.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        comments = param_comm.AsString() if param_comm else ""

        # 2. Lấy biên dạng từ Room
        room_profile = get_room_loops(room)
        if not room_profile:
            forms.alert("Lỗi: Không lấy được biên dạng Room.")
            t.RollBack()
            return

        # 3. Tạo Sàn Mới (SỬA LỖI TẠI ĐÂY)
        # Hàm Floor.Create trả về đối tượng Floor luôn, không phải ID
        try:
            new_floor = Floor.Create(doc, room_profile, floor_type_id, level_id)
        except Exception as create_err:
            # Bắt lỗi nếu biên dạng Room bị lỗi (tự cắt nhau, hở...)
            forms.alert("Lỗi tạo hình học sàn: " + str(create_err))
            t.RollBack()
            return

        # 4. Gán lại thông số
        p_h = new_floor.get_Parameter(BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
        if p_h: p_h.Set(height_offset)

        p_s = new_floor.get_Parameter(BuiltInParameter.FLOOR_PARAM_IS_STRUCTURAL)
        if p_s: p_s.Set(1 if is_structural else 0)
        
        p_c = new_floor.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p_c and comments: p_c.Set(comments)

        # 5. Xóa sàn cũ
        doc.Delete(old_floor.Id)

        t.Commit()
        
        # Chọn lại sàn mới
        new_sel = List[ElementId]()
        new_sel.Add(new_floor.Id)
        uidoc.Selection.SetElementIds(new_sel)

    except Exception as e:
        t.RollBack()
        forms.alert("Có lỗi xảy ra: \n{}".format(e))

if __name__ == '__main__':
    run()