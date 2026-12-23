# -*- coding: utf-8 -*-
__title__ = "Update Fireproof\n(Sync Delete)"
__doc__ = "Cập nhật thông số chữa cháy (Đồng bộ cả việc XÓA)."

from pyrevit import revit, DB, forms, script
from System import Guid

doc = revit.doc
output = script.get_output()

# --- 1. CONFIGURATION ---
TARGET_GUID = Guid("f190b0fd-6cde-4baa-897d-ecc3ee91010c")

# Logic quy đổi
RULES = {
    "REI 150": "EI 60",
    "REI 90":  "EI 60",
    "EI 90":   "EI 60",
    "REI 60":  "EI 30",
    "REI 45":  "EI 30",
    "EI 60":   "EI 30",
    "EI 45":   "EI 30",
    "EI 30":   "EI 15"
}

# Thứ tự hiển thị bảng thông báo
DISPLAY_ORDER = [
    "REI 150",
    "REI 90",
    "EI 90",
    "REI 60",
    "REI 45",
    "EI 60",
    "EI 45",
    "EI 30"
]

# --- 2. SELECT SCOPE ---
options = ['Cap nhat Tuong DANG CHON', 'Cap nhat TOAN BO du an']
res = forms.CommandSwitchWindow.show(options, message='Buoc 1: Chon pham vi')
if not res: raise SystemExit

# --- 3. SHOW TABLE ---
msg_table = "{:<12} --->    {}\n".format("TUONG", "CUA")
msg_table += "-" * 35 + "\n"

for wall_val in DISPLAY_ORDER:
    if wall_val in RULES:
        door_val = RULES[wall_val]
        msg_table += "{:<12} --->    {}\n".format(wall_val, door_val)

msg_table += "-" * 35 + "\n"
msg_table += "*LUU Y MOI: Neu Tuong bi XOA trang, Cua cung se bi XOA theo.\n"
msg_table += "Ban co muon thuc hien khong?"

confirm = forms.alert(msg_table, title="Xac nhan", ok=True, cancel=True, warn_icon=False)
if not confirm: raise SystemExit

# --- 4. COLLECT DATA ---
walls = []
if res == options[0]:
    selection = revit.get_selection()
    walls = [e for e in selection if isinstance(e, DB.Wall)]
    if not walls:
        forms.alert("Chua chon tuong.", exitscript=True)
elif res == options[1]:
    walls = DB.FilteredElementCollector(doc).OfClass(DB.Wall).WhereElementIsNotElementType().ToElements()

# --- 5. EXECUTE ---
error_log = [] 
count_updated = 0
count_cleared = 0 # Đếm số cửa bị xóa

with forms.ProgressBar(title='Dang xu ly...', step=1, cancellable=True) as pb:
    with revit.Transaction("Update Fireproof"):
        total = len(walls)
        
        for i, wall in enumerate(walls):
            pb.update_progress(i, total)
            if pb.cancelled: break

            # Get parameter by GUID
            p_wall = wall.get_Parameter(TARGET_GUID)
            if not p_wall: continue # Tường không có tham số này -> Bỏ qua

            # Lấy giá trị tường (Xử lý chuỗi rỗng an toàn)
            wall_val_raw = ""
            if p_wall.HasValue:
                val = p_wall.AsString()
                if val: wall_val_raw = val

            # --- LOGIC MỚI ---
            target_val = None 

            # TRƯỜNG HỢP 1: Tường Rỗng -> Target là chuỗi rỗng ""
            if not wall_val_raw:
                target_val = ""
            
            # TRƯỜNG HỢP 2: Tường có chữ -> Tra cứu RULES
            else:
                wall_val = wall_val_raw.strip().upper()
                if wall_val in RULES:
                    target_val = RULES[wall_val]
                else:
                    # Tường sai cú pháp -> Ghi lỗi và bỏ qua (Không xóa cửa)
                    error_log.append((wall, wall_val_raw))
                    continue

            # --- ÁP DỤNG target_val CHO CỬA ---
            # Nếu target_val vẫn là None thì không làm gì cả
            if target_val is not None:
                insert_ids = wall.FindInserts(True, False, False, False)
                for ins_id in insert_ids:
                    door = doc.GetElement(ins_id)
                    if door.Category and door.Category.Id.Value == int(DB.BuiltInCategory.OST_Doors):
                        p_door = door.get_Parameter(TARGET_GUID)
                        if p_door and not p_door.IsReadOnly:
                            # Lấy giá trị hiện tại của cửa (An toàn)
                            curr_door_val = ""
                            if p_door.HasValue:
                                v = p_door.AsString()
                                if v: curr_door_val = v
                            
                            # Chỉ set nếu khác nhau
                            if curr_door_val != target_val:
                                p_door.Set(target_val)
                                
                                if target_val == "":
                                    count_cleared += 1
                                else:
                                    count_updated += 1

# --- 6. REPORT ---
print("=== KET QUA ===")
print("Pham vi: {}".format(res))
print("So tuong quet: {}".format(len(walls)))
print("So cua da update gia tri moi: {}".format(count_updated))
print("So cua da bi XOA trang: {}".format(count_cleared))

if error_log:
    print("\n" + "="*30)
    print("PHAT HIEN {} TUONG SAI CU PHAP".format(len(error_log)))
    print("="*30)
    for item in error_log:
        print("Wall ID: {} - Gia tri: '{}'".format(output.linkify(item[0].Id), item[1]))
    forms.alert("Canh bao: Co {} tuong ghi sai gia tri.\nXen Output de sua.".format(len(error_log)))
else:
    print("\nDu lieu Chuan.")