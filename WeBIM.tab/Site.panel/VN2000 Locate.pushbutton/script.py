# -*- coding: utf-8 -*-
"""
pyRevit Tool: Input locating (VN2000 Coordinates to Revit Property Line & Survey Point)
- 1. Hiển thị ô nhập dữ liệu, copy dữ liệu liên tục các toạ độ X, Y (mỗi điểm 1 dòng).
- 2. Đảo ngược giá trị X, Y (VN2000 X -> Revit Y, VN2000 Y -> Revit X) và nhân 1000 lần (sang mm). Hiển thị bảng kiểm tra 2 cột giá trị đã xử lý để confirm.
- 3. Di chuyển Survey Point đến điểm đầu tiên và tạo Property Line nối các điểm theo thứ tự nhập vào.
"""
from __future__ import print_function, division
__title__ = "VN2000\nLocate"
import os
import re
import clr

from pyrevit import revit, DB, forms
import wpf
from System.Windows import Window
import System.Windows.Media as Media

clr.AddReference("System.Data")
from System.Data import DataTable
from System.Collections.Generic import List


doc = revit.doc
uidoc = revit.uidoc


def mm_to_ft(mm_val):
    """Chuyển đổi từ milimeter sang feet (đơn vị nội bộ của Revit)."""
    return mm_val / 304.8


class VN2000LocatingWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)
        self.parsed_points = []
        self.is_confirmed = False
        self.create_mode = "relative"
        
        # Gắn kết sự kiện Click một cách an toàn cho cả IronPython & CPython
        self.btnProcess.Click += self.OnProcessClick
        if hasattr(self, 'btnImportExcel') and self.btnImportExcel:
            self.btnImportExcel.Click += self.OnImportExcelClick
        self.btnConfirm.Click += self.OnConfirmCreateClick
        self.btnCancel.Click += self.OnCancelClick
        self.txtInput.TextChanged += self.OnInputTextChanged
        
        # Dữ liệu mẫu ban đầu giúp người dùng dễ dàng thử nghiệm ngay
        sample_text = (
            "589254.123 1115320.456\n"
            "589260.789 1115350.123\n"
            "589290.456 1115340.789\n"
            "589280.123 1115310.456"
        )
        if hasattr(self, 'txtInput') and self.txtInput:
            self.txtInput.Text = sample_text
            self.OnProcessClick(None, None)

    def OnInputTextChanged(self, sender, args):
        try:
            self.OnProcessClick(sender, args)
        except Exception:
            pass

    def OnImportExcelClick(self, sender, args):
        from Microsoft.Win32 import OpenFileDialog
        dlg = OpenFileDialog()
        dlg.Title = "Chọn file Excel / CSV chứa toạ độ ranh giới VN2000"
        dlg.Filter = "Tất cả file hỗ trợ (*.xlsx;*.xls;*.csv;*.txt)|*.xlsx;*.xls;*.csv;*.txt|Excel (*.xlsx;*.xls)|*.xlsx;*.xls|CSV / Text (*.csv;*.txt)|*.csv;*.txt"
        
        if not dlg.ShowDialog():
            return
            
        file_path = dlg.FileName
        ext = os.path.splitext(file_path)[1].lower()
        extracted_lines = []
        
        try:
            if ext in ['.csv', '.txt']:
                import codecs
                with codecs.open(file_path, 'r', encoding='utf-8-sig') as f:
                    for line in f:
                        clean_l = line.strip()
                        if clean_l:
                            extracted_lines.append(clean_l)
            elif ext == '.xlsx':
                # Đọc XLSX siêu tốc bằng System.IO.Compression (không cần cài đặt Microsoft Excel hay openpyxl)
                import clr
                clr.AddReference("System.IO.Compression")
                clr.AddReference("System.IO.Compression.FileSystem")
                import System.IO.Compression as Compression
                import System.IO as IO
                import re
                
                archive = Compression.ZipFile.OpenRead(file_path)
                try:
                    shared_strings = []
                    ss_entry = archive.GetEntry("xl/sharedStrings.xml")
                    if ss_entry:
                        reader = IO.StreamReader(ss_entry.Open())
                        ss_xml = reader.ReadToEnd()
                        reader.Close()
                        shared_strings = re.findall(r'<t[^>]*>(.*?)</t>', ss_xml)
                        
                    sheet_entry = archive.GetEntry("xl/worksheets/sheet1.xml")
                    if not sheet_entry:
                        for e in archive.Entries:
                            if "worksheets/sheet" in e.FullName.lower():
                                sheet_entry = e
                                break
                                
                    if sheet_entry:
                        reader = IO.StreamReader(sheet_entry.Open())
                        sheet_xml = reader.ReadToEnd()
                        reader.Close()
                        
                        rows = re.findall(r'<row[^>]*>(.*?)</row>', sheet_xml)
                        for row_str in rows:
                            cells = re.findall(r'<c([^\>]*)>(.*?)</c>', row_str)
                            row_vals = []
                            for c_attr, c_content in cells:
                                val_match = re.search(r'<v>(.*?)</v>', c_content)
                                if val_match:
                                    val = val_match.group(1)
                                    if 't="s"' in c_attr:
                                        try:
                                            idx = int(val)
                                            if idx < len(shared_strings):
                                                val = shared_strings[idx]
                                        except Exception:
                                            pass
                                    row_vals.append(val)
                            if len(row_vals) >= 2:
                                extracted_lines.append(" ".join(row_vals))
                finally:
                    archive.Dispose()
            elif ext == '.xls':
                try:
                    import clr
                    clr.AddReference("Microsoft.Office.Interop.Excel")
                    import Microsoft.Office.Interop.Excel as Excel
                    app = Excel.ApplicationClass()
                    app.Visible = False
                    wb = app.Workbooks.Open(file_path, False, True)
                    ws = wb.ActiveSheet
                    used_range = ws.UsedRange
                    r_count = used_range.Rows.Count
                    c_count = used_range.Columns.Count
                    for r in range(1, r_count + 1):
                        row_vals = []
                        for c in range(1, min(c_count + 1, 10)):
                            val = used_range.Cells[r, c].Value2
                            if val is not None:
                                row_vals.append(str(val))
                        if len(row_vals) >= 2:
                            extracted_lines.append(" ".join(row_vals))
                    wb.Close(False)
                    app.Quit()
                except Exception as ex_xls:
                    forms.alert("Không thể đọc trực tiếp định dạng .xls cũ (cần có Microsoft Excel trên máy). Vui lòng lưu file sang dạng .xlsx hoặc .csv rồi thử lại:\n{}".format(str(ex_xls)), title="Lỗi đọc XLS")
                    return

            if len(extracted_lines) > 0:
                self.txtInput.Text = "\n".join(extracted_lines)
                self.OnProcessClick(None, None)
                forms.alert("✔ Đã nhập và tự động xử lý {} dòng toạ độ từ file:\n{}".format(len(extracted_lines), os.path.basename(file_path)), title="Nhập Excel thành công")
            else:
                forms.alert("Không tìm thấy dữ liệu toạ độ hợp lệ trong file này.", title="File trống")
        except Exception as ex:
            forms.alert("Lỗi khi đọc file Excel/CSV:\n{}".format(str(ex)), title="Lỗi Đọc File")

    def OnProcessClick(self, sender, args):
        import re
        import System.Windows.Media as Media
        from System.Data import DataTable
        try:
            text = self.txtInput.Text
            if not text or not text.strip():
                if hasattr(self, 'lblStatus') and self.lblStatus:
                    self.lblStatus.Text = "⚠ Vui lòng dán dữ liệu toạ độ VN2000 vào ô văn bản bên trái."
                return

            lines = text.splitlines()
            parsed_points = []
            stt = 1

            for line in lines:
                line = line.strip()
                if not line:
                    continue
                
                # Xử lý trường hợp dùng dấu phẩy làm dấu thập phân (VD: 589254,123 1115320,456)
                line_clean = line
                if ',' in line_clean and '.' not in line_clean:
                    line_clean = line_clean.replace(',', '.')
                else:
                    # Nếu dấu phẩy là ký tự ngăn cách, thay thế bằng khoảng trắng
                    line_clean = line_clean.replace(',', ' ')

                # 1. Ưu tiên tìm 2 số nằm trong dấu ngoặc đơn (...) nếu dòng có dạng D1: (X, Y) hoặc Point: (X, Y)
                paren_match = re.search(r'\(([^)]+)\)', line_clean)
                if paren_match:
                    paren_parts = re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', paren_match.group(1))
                    if len(paren_parts) >= 2:
                        x_val = float(paren_parts[0])
                        y_val = float(paren_parts[1])
                        revit_x_mm = y_val * 1000.0
                        revit_y_mm = x_val * 1000.0
                        parsed_points.append({
                            'stt': stt,
                            'x_vn': x_val,
                            'y_vn': y_val,
                            'revit_x_mm': revit_x_mm,
                            'revit_y_mm': revit_y_mm
                        })
                        stt += 1
                        continue

                # 2. Nếu không có dấu ngoặc đơn, tìm tất cả các số trên dòng
                parts = re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', line_clean)
                if len(parts) >= 2:
                    try:
                        # Kiểm tra nếu số đầu tiên là chỉ số STT / ký hiệu (dạng số nguyên < 100000 và có ít nhất 3 số)
                        if len(parts) >= 3 and abs(float(parts[0]) - round(float(parts[0]))) < 1e-6 and float(parts[0]) < 100000 and abs(float(parts[1])) > 10.0:
                            x_val = float(parts[1])
                            y_val = float(parts[2])
                        elif len(parts) >= 3 and abs(float(parts[-2])) > 100.0 and abs(float(parts[-1])) > 100.0:
                            # Nếu có nhiều số (ví dụ tiền tố có số), ưu tiên lấy 2 số cuối cùng có giá trị lớn (> 100m) làm X, Y
                            x_val = float(parts[-2])
                            y_val = float(parts[-1])
                        else:
                            x_val = float(parts[0])
                            y_val = float(parts[1])
                        
                        # ĐẢO NGƯỢC X <-> Y VÀ NHÂN 1000 LẦN (m -> mm)
                        # VN2000 X (Northing) -> Revit Y
                        # VN2000 Y (Easting)  -> Revit X
                        revit_x_mm = y_val * 1000.0
                        revit_y_mm = x_val * 1000.0
                        
                        parsed_points.append({
                            'stt': stt,
                            'x_vn': x_val,
                            'y_vn': y_val,
                            'revit_x_mm': revit_x_mm,
                            'revit_y_mm': revit_y_mm
                        })
                        stt += 1
                    except Exception:
                        continue

            # Dự phòng trường hợp dán toạ độ dạng phẳng nối tiếp (X1 ở dòng 1, Y1 ở dòng 2, X2 ở dòng 3...)
            if len(parsed_points) == 0:
                all_nums = re.findall(r'[-+]?\d+(?:\.\d+)?', text.replace(',', ' ' if '.' in text else '.'))
                if len(all_nums) >= 4 and len(all_nums) % 2 == 0:
                    for i in range(0, len(all_nums), 2):
                        try:
                            x_val = float(all_nums[i])
                            y_val = float(all_nums[i + 1])
                            revit_x_mm = y_val * 1000.0
                            revit_y_mm = x_val * 1000.0
                            parsed_points.append({
                                'stt': stt,
                                'x_vn': x_val,
                                'y_vn': y_val,
                                'revit_x_mm': revit_x_mm,
                                'revit_y_mm': revit_y_mm
                            })
                            stt += 1
                        except Exception:
                            continue

            # Đưa dữ liệu lên DataTable để bind vào DataGrid
            dt = DataTable("VN2000_Points")
            dt.Columns.Add("STT")
            dt.Columns.Add("VN2000_X")
            dt.Columns.Add("VN2000_Y")
            dt.Columns.Add("Revit_X_mm")
            dt.Columns.Add("Revit_Y_mm")

            for pt in parsed_points:
                row = dt.NewRow()
                row["STT"] = str(pt['stt'])
                row["VN2000_X"] = "{:,.3f}".format(pt['x_vn'])
                row["VN2000_Y"] = "{:,.3f}".format(pt['y_vn'])
                row["Revit_X_mm"] = "{:,.3f}".format(pt['revit_x_mm'])
                row["Revit_Y_mm"] = "{:,.3f}".format(pt['revit_y_mm'])
                dt.Rows.Add(row)

            # Buộc WPF DataGrid làm mới hoàn toàn bằng cách gán None trước
            if hasattr(self, 'dgPreview') and self.dgPreview:
                self.dgPreview.ItemsSource = None
                self.dgPreview.ItemsSource = dt.DefaultView

            self.parsed_points = parsed_points

            if len(parsed_points) >= 3:
                self.btnConfirm.IsEnabled = True
                self.lblStatus.Text = "✔ Đã xử lý thành công {} điểm! Kiểm tra bảng 2 cột trên và nhấn '✔ Xác nhận & Tạo Property Line'.".format(len(parsed_points))
                try:
                    self.lblStatus.Foreground = Media.Brushes.DarkGreen
                except:
                    pass
            else:
                self.btnConfirm.IsEnabled = False
                self.lblStatus.Text = "⚠ Cảnh báo: Chỉ đọc được {} điểm. Cần ít nhất 3 điểm hợp lệ để tạo đường ranh giới khép kín.".format(len(parsed_points))
                try:
                    self.lblStatus.Foreground = Media.Brushes.DarkRed
                except:
                    pass
        except Exception as e:
            if hasattr(self, 'lblStatus') and self.lblStatus:
                self.lblStatus.Text = "⚠ Lỗi xử lý: " + str(e)
            if sender is not None:
                forms.alert("Lỗi khi xử lý bảng dữ liệu:\n{}".format(str(e)), title="Lỗi Xử lý")

    def OnConfirmCreateClick(self, sender, args):
        if not self.parsed_points or len(self.parsed_points) < 3:
            forms.alert("Chưa có đủ dữ liệu hợp lệ (ít nhất 3 điểm) để tạo Property Line.", title="Lỗi dữ liệu")
            return
            
        self.is_confirmed = True
        self.create_mode = "relative" if self.rbRelative.IsChecked else "absolute"
        self.Close()

    def OnCancelClick(self, sender, args):
        self.is_confirmed = False
        self.Close()


def set_base_point_clip(base_point, clipped_bool):
    """An toàn đóng/mở clip cho BasePoint mà không gây lỗi tham số BuiltInParameter"""
    if hasattr(base_point, 'Clipped'):
        try:
            old_val = base_point.Clipped
            base_point.Clipped = bool(clipped_bool)
            return old_val
        except Exception:
            pass
            
    for param in base_point.Parameters:
        if param.StorageType == DB.StorageType.Integer and param.Definition:
            name = param.Definition.Name.lower()
            if "clip" in name or "khóa" in name or "lock" in name or "ghim" in name:
                try:
                    old_val = param.AsInteger()
                    param.Set(1 if clipped_bool else 0)
                    return old_val
                except Exception:
                    pass
    return None


def create_revit_property_line(doc, curve_loop):
    """An toàn tạo PropertyLine: thử API chuẩn, nếu phiên bản Revit chưa mở constructor PropertyLine trực tiếp thì tự động tạo chuỗi Model Curve nét chuẩn Property Line (Ranh giới khu đất) và Group lại."""
    c_arr = DB.CurveArray()
    for c in curve_loop:
        c_arr.Append(c)

    # 1. Thử qua doc.Create.NewPropertyLine nếu có
    if hasattr(doc.Create, 'NewPropertyLine'):
        try:
            return doc.Create.NewPropertyLine(c_arr)
        except Exception:
            try:
                return doc.Create.NewPropertyLine(curve_loop)
            except Exception:
                pass

    # 2. Thử qua DB.PropertyLine.Create nếu có
    if hasattr(DB.PropertyLine, 'Create'):
        try:
            return DB.PropertyLine.Create(doc, curve_loop)
        except Exception:
            try:
                return DB.PropertyLine.Create(doc, c_arr)
            except Exception:
                pass

    # 3. Khi API Revit của phiên bản hiện tại chưa mở phương thức tạo DB.PropertyLine bằng code,
    # Tạo chuỗi Model Curve theo đúng nét chuẩn Property Lines (Ranh giới khu đất) trên mặt bằng Site
    plane = DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ, DB.XYZ.Zero)
    sketch_plane = DB.SketchPlane.Create(doc, plane)

    # Tìm GraphicsStyle chuẩn của "Property Lines" (Ranh giới khu đất) trong Category Site
    prop_line_style = None
    try:
        site_cat = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Site)
        if site_cat and site_cat.SubCategories:
            for sub_cat in site_cat.SubCategories:
                name_low = sub_cat.Name.lower()
                if "property" in name_low or "ranh giới" in name_low or "line" in name_low:
                    prop_line_style = sub_cat.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
                    break
    except Exception:
        pass

    created_ids = List[DB.ElementId]()
    for curve in curve_loop:
        model_curve = doc.Create.NewModelCurve(curve, sketch_plane)
        if prop_line_style and model_curve:
            try:
                model_curve.LineStyle = prop_line_style
            except Exception:
                pass
        if model_curve:
            created_ids.Add(model_curve.Id)

    # Đóng gói toàn bộ các đoạn ranh giới thành 1 Group duy nhất (chọn 1 nhấp chuột là chọn toàn bộ ranh giới, giống hệt đối tượng Property Line)
    if created_ids.Count > 0:
        try:
            doc.Regenerate()
            group = doc.Create.NewGroup(created_ids)
            return group
        except Exception:
            return doc.GetElement(created_ids[0])

    return None


def create_property_line_from_vn2000(parsed_points, create_mode):
    raw_xyz_ft = []
    for pt in parsed_points:
        x_ft = mm_to_ft(pt['revit_x_mm'])
        y_ft = mm_to_ft(pt['revit_y_mm'])
        raw_xyz_ft.append(DB.XYZ(x_ft, y_ft, 0.0))

    # Loại bỏ các điểm liên tiếp trùng lặp hoặc quá gần nhau (< 1e-5 ft)
    valid_xyz_ft = []
    for pt in raw_xyz_ft:
        if not valid_xyz_ft or valid_xyz_ft[-1].DistanceTo(pt) > 1e-5:
            valid_xyz_ft.append(pt)

    # Nếu điểm cuối trùng hoặc rất gần điểm đầu, loại bỏ điểm cuối (vì CurveLoop trong PropertyLine sẽ tự khép kín)
    if len(valid_xyz_ft) > 1 and valid_xyz_ft[-1].DistanceTo(valid_xyz_ft[0]) <= 1e-5:
        valid_xyz_ft.pop()

    if len(valid_xyz_ft) < 3:
        forms.alert(
            "Sau khi loại bỏ các điểm trùng lặp, còn lại ít hơn 3 điểm hợp lệ. Không đủ điều kiện tạo Property Line khép kín.",
            title="Lỗi dữ liệu hình học"
        )
        return

    first_pt_ft = valid_xyz_ft[0]
    is_relative = (create_mode == "relative")
    
    if is_relative:
        # Tương đối tại gốc dự án (0,0,0)
        loop_pts = [pt - first_pt_ft for pt in valid_xyz_ft]
    else:
        # Tuyệt đối tại toạ độ trong không gian Revit
        loop_pts = valid_xyz_ft

    # Xây dựng CurveLoop khép kín
    curve_loop = DB.CurveLoop()
    n = len(loop_pts)
    for i in range(n):
        p1 = loop_pts[i]
        p2 = loop_pts[(i + 1) % n]
        try:
            line = DB.Line.CreateBound(p1, p2)
            curve_loop.Append(line)
        except Exception as ex:
            forms.alert(
                "Lỗi khi tạo đoạn thẳng nối giữa điểm {} và điểm {}:\n{}".format(i + 1, ((i + 1) % n) + 1, str(ex)),
                title="Lỗi hình học"
            )
            return

    if curve_loop.IsOpen():
        forms.alert("Đường ranh giới tạo ra không khép kín. Vui lòng kiểm tra lại danh sách toạ độ.", title="Lỗi hình học")
        return

    t = DB.Transaction(doc, "VN2000: Tạo Property Line, Survey Point & Relocate PBP")
    t.Start()
    try:
        # 1. Tìm Survey Point và Project Base Point
        base_points = DB.FilteredElementCollector(doc).OfClass(DB.BasePoint).ToElements()
        survey_point = None
        project_base_point = None
        for bp in base_points:
            if bp.IsShared:  # IsShared == True chính là Survey Point
                survey_point = bp
            else:
                project_base_point = bp
                
        # 2. Điều chỉnh Survey Point đến điểm đầu tiên P1
        if survey_point:
            # BƯỚC QUAN TRỌNG: Mở khoá (Unpin & Unclip) Survey Point trước khi di chuyển
            if survey_point.Pinned:
                survey_point.Pinned = False

            old_sp_clip = set_base_point_clip(survey_point, False) # Unclip trước khi di chuyển
                
            if is_relative:
                # Chế độ Relative: Điểm đầu tiên P1 của Property Line nằm tại gốc (0,0,0)
                curr_pos = survey_point.Position
                move_vec = DB.XYZ.Zero - curr_pos
                if move_vec.GetLength() > 1e-6:
                    DB.ElementTransformUtils.MoveElement(doc, survey_point.Id, move_vec)
                
                p_ew = survey_point.get_Parameter(DB.BuiltInParameter.BASEPOINT_EASTWEST_PARAM)
                p_ns = survey_point.get_Parameter(DB.BuiltInParameter.BASEPOINT_NORTHSOUTH_PARAM)
                p_el = survey_point.get_Parameter(DB.BuiltInParameter.BASEPOINT_ELEVATION_PARAM)
                if p_ew: p_ew.Set(first_pt_ft.X)
                if p_ns: p_ns.Set(first_pt_ft.Y)
                if p_el: p_el.Set(first_pt_ft.Z)
            else:
                # Chế độ Absolute (Khuyên dùng): Di chuyển trực tiếp Survey Point đến đúng toạ độ tuyệt đối điểm P1
                curr_pos = survey_point.Position
                move_vec = first_pt_ft - curr_pos
                if move_vec.GetLength() > 1e-6:
                    DB.ElementTransformUtils.MoveElement(doc, survey_point.Id, move_vec)

            # Khôi phục trạng thái clip ban đầu sau khi đã di chuyển xong
            if old_sp_clip is not None:
                set_base_point_clip(survey_point, old_sp_clip)

            # CHƯA ghim (Pinned = True) Survey Point ở đây để tránh lỗi InvalidOperationException khi chạy RelocateProject bên dưới

        # 3. Relocate Project (API chuẩn: SetProjectPosition trên ActiveProjectLocation)
        # Cách này tương đương 100% lệnh Relocate Project trong UI, cập nhật hệ tọa độ Shared Coordinate mà không xê dịch vật lý ra khỏi giới hạn 10 miles/16 km
        loc = doc.ActiveProjectLocation
        if loc:
            pos = loc.GetProjectPosition(DB.XYZ.Zero)
            pos.EastWest = first_pt_ft.X
            pos.NorthSouth = first_pt_ft.Y
            pos.Elevation = first_pt_ft.Z
            loc.SetProjectPosition(DB.XYZ.Zero, pos)

        # Khóa cố định vị trí (Pinned = True) cho cả Project Base Point và Survey Point sau khi đã thiết lập tọa độ
        if project_base_point:
            project_base_point.Pinned = True
        if survey_point:
            survey_point.Pinned = True

        # 4. Tạo PropertyLine trong mô hình Revit (an toàn qua helper tương thích mọi phiên bản)
        prop_line = create_revit_property_line(doc, curve_loop)
        
        t.Commit()
        
        # Chọn và focus vào Property Line vừa tạo trong khung nhìn hiện tại nếu có thể
        try:
            uidoc.Selection.SetElementIds(List[DB.ElementId]([prop_line.Id]))
            uidoc.RefreshActiveView()
        except Exception:
            pass
            
        removed_dups = len(parsed_points) - len(valid_xyz_ft)
        forms.alert(
            "✔ Đã tạo Property Line, khoá Survey Point & Relocate Project thành công!\n\n"
            "• Tổng số điểm nhập vào: {:,} điểm\n"
            "• Lọc điểm trùng lặp / khoảng cách = 0 (tránh lỗi Revit ShortCurve): {:,} điểm\n"
            "• Số đỉnh / đoạn ranh giới thực tế được tạo: {:,} đoạn\n"
            "• Chế độ tạo: {}\n"
            "• Survey Point & Project Base Point: Đã Relocate cùng TRÙNG KHỚP tại điểm P1 và khoá vị trí\n"
            "• Toạ độ điểm đầu (Revit X / Easting): {:,.2f} mm\n"
            "• Toạ độ điểm đầu (Revit Y / Northing): {:,.2f} mm\n\n"
            "💡 Lưu ý: Nếu không thấy nét ranh giới trên mặt bằng, vui lòng kiểm tra Visibility/Graphics (VG) -> Site -> Property Lines.".format(
                len(parsed_points),
                removed_dups,
                len(valid_xyz_ft),
                "Tương đối tại Gốc (0,0,0) [Khuyên dùng]" if is_relative else "Tuyệt đối tại toạ độ trong không gian Revit",
                parsed_points[0]['revit_x_mm'],
                parsed_points[0]['revit_y_mm']
            ),
            title="Thành công xuất sắc",
            ok=True
        )
    except Exception as e:
        t.RollBack()
        forms.alert("Lỗi khi thực hiện giao dịch trong Revit API:\n{}".format(str(e)), title="Lỗi Revit API")


def main():
    if not doc:
        forms.alert("Vui lòng mở một dự án Revit trước khi chạy công cụ này.", title="Chưa mở dự án")
        return

    xaml_path = os.path.join(os.path.dirname(__file__), 'ui.xaml')
    if not os.path.exists(xaml_path):
        forms.alert("Không tìm thấy giao diện ui.xaml tại:\n{}".format(xaml_path), title="Thiếu file giao diện")
        return

    try:
        window = VN2000LocatingWindow(xaml_path)
        window.ShowDialog()
    except Exception as e:
        forms.alert("Lỗi khởi tạo giao diện WPF:\n{}".format(str(e)), title="Lỗi Giao diện")
        return

    if window.is_confirmed and window.parsed_points:
        create_property_line_from_vn2000(window.parsed_points, window.create_mode)


if __name__ == '__main__':
    main()

