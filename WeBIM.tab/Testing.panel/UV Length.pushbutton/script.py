# -*- coding: utf-8 -*-
__title__ = "Đo Lưới\nMass U V"
__doc__ = "Chọn một bề mặt Divided Surface của Mass để tính tổng chiều dài lưới U và V"

from Autodesk.Revit.DB import *
from pyrevit import forms, script
import clr
clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")
from System.Windows.Forms import (Form, DataGridView, DataGridViewTextBoxColumn, 
                                  DataGridViewSelectionMode, DataGridViewAutoSizeColumnsMode, 
                                  DockStyle, FormBorderStyle, Label, Button, Panel, 
                                  Padding, DialogResult, FormStartPosition)
from System.Drawing import Size, Point, Font, FontStyle, Color as DrawingColor
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
from Autodesk.Revit.DB import IFailuresPreprocessor, FailureProcessingResult, FailureSeverity, Transaction

class WarningSilencer(IFailuresPreprocessor):
    def PreprocessFailures(self, failuresAccessor):
        try:
            failures = failuresAccessor.GetFailureMessages()
            for f in failures:
                if f.GetSeverity() == FailureSeverity.Warning:
                    failuresAccessor.DeleteWarning(f)
            return FailureProcessingResult.Continue
        except:
            return FailureProcessingResult.Continue

def start_silent_transaction(doc, name):
    t = Transaction(doc, name)
    t.Start()
    try:
        options = t.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(WarningSilencer())
        t.SetFailureHandlingOptions(options)
    except:
        pass
    return t

class HighlightExternalHandler(IExternalEventHandler):
    def __init__(self, explorer):
        self.explorer = explorer
        self.target_name = None
        self.target_curves = None
        self.action_type = "HIGHLIGHT" # hoặc "DELETE"
        
    def start_silent_transaction(self, doc, name):
        from Autodesk.Revit.DB import Transaction
        t = Transaction(doc, name)
        t.Start()
        try:
            options = t.GetFailureHandlingOptions()
            options.SetFailuresPreprocessor(WarningSilencer())
            t.SetFailureHandlingOptions(options)
        except:
            pass
        return t
        
    def Execute(self, app):
        try:
            doc = self.explorer.doc
            uidoc = self.explorer.uidoc
            
            from Autodesk.Revit.DB import (DirectShape, ElementId, 
                                         BuiltInCategory, OverrideGraphicSettings, 
                                         Color, Line, XYZ, Plane, SketchPlane, Transform)
            from System.Collections.Generic import List as SysList
            
            # Xoá highlight cũ trước
            if self.explorer.current_highlight_ids:
                try:
                    t_del = self.start_silent_transaction(doc, "Xoá Highlight cũ")
                    for el_id in self.explorer.current_highlight_ids:
                        try:
                            doc.Delete(el_id)
                        except:
                            pass
                    t_del.Commit()
                    self.explorer.current_highlight_ids = []
                except:
                    self.explorer.current_highlight_ids = []
                    
            if self.action_type == "DELETE" or not self.target_curves or not self.target_name:
                try:
                    uidoc.Selection.SetElementIds(SysList[ElementId]())
                    uidoc.RefreshActiveView()
                except:
                    pass
                return

            if self.action_type == "PICK_AND_FIND":
                from Autodesk.Revit.UI.Selection import ObjectType
                try:
                    ref = uidoc.Selection.PickObject(ObjectType.PointOnElement, "Hãy click chọn một vị trí trên đường lưới UV ngoài 3D...")
                    if ref and ref.GlobalPoint:
                        pt = ref.GlobalPoint
                        best_idx = -1
                        min_dist = float('inf')
                        for idx, item in enumerate(self.explorer.all_items):
                            name_str, dir_str, len_str, curves, refs = item
                            if not curves:
                                continue
                            for c in curves:
                                try:
                                    res = c.Project(pt)
                                    d = res.Distance if res else min(pt.DistanceTo(c.Evaluate(i/10.0, True)) for i in range(11))
                                    if d < min_dist:
                                        min_dist = d
                                        best_idx = idx
                                except:
                                    pass
                        if best_idx != -1 and min_dist < 10.0:
                            self.explorer.grid.ClearSelection()
                            self.explorer.grid.Rows[best_idx].Selected = True
                            try:
                                self.explorer.grid.FirstDisplayedScrollingRowIndex = max(0, best_idx - 3)
                            except:
                                pass
                            
                            # Kích hoạt highlight cho dòng vừa tìm được
                            name_str, dir_str, len_str, curves, refs = self.explorer.all_items[best_idx]
                            self.target_name = name_str
                            self.target_curves = curves
                            self.target_refs = refs
                            self.action_type = "HIGHLIGHT"
                        else:
                            from pyrevit import forms
                            forms.alert("Không tìm thấy đường lưới UV nào ở gần vị trí bạn vừa click (khoảng cách tối thiểu: {:.2f}m).".format(min_dist * 0.3048), title="Kết Quả Tìm Kiếm")
                            return
                except:
                    # Người dùng bấm ESC hoặc huỷ pick
                    return

            name = self.target_name
            curves = self.target_curves
            
            t = self.start_silent_transaction(doc, "Highlight " + name)
            
            override = OverrideGraphicSettings()
            override.SetProjectionLineColor(Color(255, 0, 0)) # MÀU ĐỎ RỰC RỠ
            override.SetProjectionLineWeight(10) # Nét số 10 siêu dày
            override.SetCutLineColor(Color(255, 0, 0)) # MÀU ĐỎ RỰC RỠ
            override.SetCutLineWeight(10) # Nét số 10 siêu dày
            
            # Tính toán dịch chuyển nhẹ đường cong về phía camera (30mm ~ 0.1ft)
            # để nét vẽ 1D nổi lên trước bề mặt Mass trong Z-buffer, không bao giờ bị che khuất
            offset_curves = []
            try:
                if doc.ActiveView and doc.ActiveView.ViewDirection:
                    trans = Transform.CreateTranslation(doc.ActiveView.ViewDirection.Multiply(0.1))
                    for c in curves:
                        try:
                            offset_curves.append(c.CreateTransformed(trans))
                        except:
                            offset_curves.append(c)
                else:
                    offset_curves = list(curves)
            except:
                offset_curves = list(curves)
            
            # 1. Tạo DirectShape chứa nét vẽ (cả nét gốc và nét dịch về camera) trên 3 Category
            target_cats = [BuiltInCategory.OST_Mass, BuiltInCategory.OST_GenericModel, BuiltInCategory.OST_Lines]
            for cat_enum in target_cats:
                try:
                    cat_id = ElementId(cat_enum)
                    if DirectShape.IsValidCategoryId(cat_id, doc):
                        ds = DirectShape.CreateElement(doc, cat_id)
                        ds.ApplicationId = "UVLengthTool"
                        ds.ApplicationDataId = name
                        ds.Name = name
                        ds.SetShape(list(offset_curves) + list(curves))
                        self.explorer.current_highlight_ids.append(ds.Id)
                        if doc.ActiveView:
                            try:
                                if doc.ActiveView.GetCategoryHidden(cat_id):
                                    doc.ActiveView.SetCategoryHidden(cat_id, False)
                                doc.ActiveView.SetElementOverrides(ds.Id, override)
                            except:
                                pass
                except:
                    pass
                    
            # 2. Tạo bổ sung nét native ModelCurve 3D chuẩn xác của Revit (cả nét dịch chuyển)
            for c_list in [offset_curves, curves]:
                for c in c_list:
                    try:
                        pts = c.Tessellate() if hasattr(c, "Tessellate") else [c.GetEndPoint(0), c.GetEndPoint(1)]
                        for i in range(len(pts) - 1):
                            p1 = pts[i]
                            p2 = pts[i+1]
                            if p1.DistanceTo(p2) < 0.001:
                                continue
                            vec = (p2 - p1).Normalize()
                            up = XYZ.BasisZ if abs(vec.Z) < 0.99 else XYZ.BasisX
                            normal = vec.CrossProduct(up).Normalize()
                            plane = Plane.CreateByNormalAndOrigin(normal, p1)
                            sketch_plane = SketchPlane.Create(doc, plane)
                            line_geom = Line.CreateBound(p1, p2)
                            mc = doc.Create.NewModelCurve(line_geom, sketch_plane)
                            self.explorer.current_highlight_ids.append(mc.Id)
                            if doc.ActiveView:
                                try:
                                    doc.ActiveView.SetElementOverrides(mc.Id, override)
                                except:
                                    pass
                    except:
                        pass

            t.Commit()
            
            try:
                sel_ids = SysList[ElementId]()
                for el_id in self.explorer.current_highlight_ids:
                    sel_ids.Add(el_id)
                if sel_ids.Count > 0:
                    uidoc.Selection.SetElementIds(sel_ids)
                    uidoc.ShowElements(sel_ids)
                    uidoc.RefreshActiveView()
            except:
                pass
        except Exception as e:
            from pyrevit import forms
            forms.alert("Lỗi tạo highlight cho " + str(self.target_name) + ":\n" + str(e), title="Lỗi Highlight")
            
    def GetName(self):
        return "UVLengthHighlightHandler"

class UVInteractiveExplorer(Form):
    def __init__(self, doc, uidoc, u_data, v_data):
        self.doc = doc
        self.uidoc = uidoc
        self.current_highlight_ids = []
        self.handler = HighlightExternalHandler(self)
        self.ext_event = ExternalEvent.Create(self.handler)
        
        self.all_items = []
        for name, l_mm, curves, refs in u_data:
            self.all_items.append((name, "Hướng U", "{:,.2f}".format(l_mm), curves, refs))
        for name, l_mm, curves, refs in v_data:
            self.all_items.append((name, "Hướng V", "{:,.2f}".format(l_mm), curves, refs))
            
        self.init_ui()
        
    def init_ui(self):
        self.Text = "🔍 Bảng Kiểm Tra & Highlight Trực Tiếp Lưới UV"
        self.Size = Size(550, 650)
        self.StartPosition = FormStartPosition.CenterScreen
        self.TopMost = True
        
        lbl_info = Label()
        lbl_info.Text = "💡 Click vào bất kỳ dòng nào bên dưới để vẽ 1 ĐƯỜNG MÀU ĐỎ trực tiếp trên mô hình 3D.\nKhi chọn dòng khác, đường cũ tự động xoá và vẽ đường mới. Đóng cửa sổ sẽ xoá sạch!"
        lbl_info.Dock = DockStyle.Top
        lbl_info.Height = 55
        lbl_info.Padding = Padding(10)
        lbl_info.Font = Font("Segoe UI", 9, FontStyle.Italic)
        self.Controls.Add(lbl_info)
        
        panel_bot = Panel()
        panel_bot.Dock = DockStyle.Bottom
        panel_bot.Height = 55
        
        btn_pick = Button()
        btn_pick.Text = "👆 Chọn Đường Trên 3D"
        btn_pick.Size = Size(200, 38)
        btn_pick.Location = Point(40, 8)
        btn_pick.Font = Font("Segoe UI", 9, FontStyle.Bold)
        btn_pick.Click += self.on_pick_clicked
        panel_bot.Controls.Add(btn_pick)
        
        btn_close = Button()
        btn_close.Text = "Đóng & Xoá Highlight"
        btn_close.Size = Size(180, 38)
        btn_close.Location = Point(280, 8)
        btn_close.Font = Font("Segoe UI", 9, FontStyle.Bold)
        btn_close.Click += self.on_close_clicked
        panel_bot.Controls.Add(btn_close)
        self.Controls.Add(panel_bot)
        
        self.grid = DataGridView()
        self.grid.Dock = DockStyle.Fill
        self.grid.ReadOnly = True
        self.grid.AllowUserToAddRows = False
        self.grid.AllowUserToDeleteRows = False
        self.grid.SelectionMode = DataGridViewSelectionMode.FullRowSelect
        self.grid.MultiSelect = False
        self.grid.AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill
        self.grid.RowHeadersVisible = False
        self.grid.Font = Font("Segoe UI", 10)
        
        col_name = DataGridViewTextBoxColumn()
        col_name.HeaderText = "Tên đường lưới"
        col_name.Name = "col_name"
        self.grid.Columns.Add(col_name)
        
        col_dir = DataGridViewTextBoxColumn()
        col_dir.HeaderText = "Hướng"
        col_dir.Name = "col_dir"
        col_dir.FillWeight = 50
        self.grid.Columns.Add(col_dir)
        
        col_len = DataGridViewTextBoxColumn()
        col_len.HeaderText = "Chiều dài (mm)"
        col_len.Name = "col_len"
        self.grid.Columns.Add(col_len)
        
        for item in self.all_items:
            self.grid.Rows.Add(item[0], item[1], item[2])
            
        self.grid.SelectionChanged += self.on_row_selected
        self.Controls.Add(self.grid)
        self.grid.BringToFront()
        
        self.FormClosed += self.on_form_closed

    def delete_current_highlight(self):
        if hasattr(self, 'ext_event') and self.ext_event and self.handler:
            self.handler.action_type = "DELETE"
            self.ext_event.Raise()

    def on_row_selected(self, sender, args):
        if self.grid.SelectedRows.Count == 0:
            return
        idx = self.grid.SelectedRows[0].Index
        if idx < 0 or idx >= len(self.all_items):
            return
            
        name, dir_str, len_str, curves, refs = self.all_items[idx]
        if not curves:
            return
            
        if hasattr(self, 'ext_event') and self.ext_event and self.handler:
            self.handler.action_type = "HIGHLIGHT"
            self.handler.target_name = name
            self.handler.target_curves = curves
            self.handler.target_refs = refs
            self.ext_event.Raise()

    def on_pick_clicked(self, sender, args):
        if hasattr(self, 'ext_event') and self.ext_event and self.handler:
            self.handler.action_type = "PICK_AND_FIND"
            self.ext_event.Raise()

    def on_close_clicked(self, sender, args):
        self.delete_current_highlight()
        self.Close()

    def on_form_closed(self, sender, args):
        self.delete_current_highlight()

# Lấy dữ liệu document hiện tại
uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document
# Lấy danh sách các đối tượng đang được chọn
selected_elements = [doc.GetElement(id) for id in uidoc.Selection.GetElementIds() if doc.GetElement(id)]

# 1. Tìm các đối tượng DividedSurface cần đo
target_div_surfaces = []

# Cách 1: Kiểm tra trực tiếp trong các đối tượng đang chọn có DividedSurface không
for elem in selected_elements:
    if isinstance(elem, DividedSurface) or elem.GetType().Name == "DividedSurface":
        if elem not in target_div_surfaces:
            target_div_surfaces.append(elem)

# Cách 2: Nếu người dùng chọn khối Mass (Form, FamilyInstance, DirectShape...), tìm các DividedSurface liên kết với khối đó
if not target_div_surfaces and selected_elements:
    all_div_surfaces = list(FilteredElementCollector(doc).OfClass(DividedSurface).ToElements())
    selected_ids = [e.Id for e in selected_elements]
    
    for ds in all_div_surfaces:
        # Kiểm tra theo Host hoặc HostElementId
        host = getattr(ds, "Host", None)
        host_id = getattr(ds, "HostElementId", None)
        if (host and host.Id in selected_ids) or (host_id and host_id in selected_ids):
            if ds not in target_div_surfaces:
                target_div_surfaces.append(ds)
                
    # Nếu vẫn không tìm thấy qua Host, kiểm tra theo vùng bao (Bounding Box) giao nhau
    if not target_div_surfaces:
        for ds in all_div_surfaces:
            ds_bb = ds.get_BoundingBox(doc.ActiveView) or ds.get_BoundingBox(None)
            for sel_el in selected_elements:
                sel_bb = sel_el.get_BoundingBox(doc.ActiveView) or sel_el.get_BoundingBox(None)
                if ds_bb and sel_bb:
                    if (ds_bb.Min.X <= sel_bb.Max.X and ds_bb.Max.X >= sel_bb.Min.X and
                        ds_bb.Min.Y <= sel_bb.Max.Y and ds_bb.Max.Y >= sel_bb.Min.Y and
                        ds_bb.Min.Z <= sel_bb.Max.Z and ds_bb.Max.Z >= sel_bb.Min.Z):
                        if ds not in target_div_surfaces:
                            target_div_surfaces.append(ds)

# Cách 3: Nếu vẫn không có (do không chọn gì trước đó hoặc chọn sai), kiểm tra toàn bộ document
if not target_div_surfaces:
    all_div_surfaces = list(FilteredElementCollector(doc).OfClass(DividedSurface).ToElements())
    if len(all_div_surfaces) == 1:
        target_div_surfaces = [all_div_surfaces[0]]
    else:
        # Chuyển sang chế độ nhấp chuột chọn trực tiếp ngoài màn hình 3D!
        try:
            from Autodesk.Revit.UI.Selection import ObjectType
            picked_ref = uidoc.Selection.PickObject(ObjectType.Element, "Hãy chọn bề mặt chia lưới (Divided Surface) hoặc khối Mass trên 3D")
            if picked_ref:
                picked_el = doc.GetElement(picked_ref)
                if picked_el:
                    if isinstance(picked_el, DividedSurface) or picked_el.GetType().Name == "DividedSurface":
                        target_div_surfaces.append(picked_el)
                    else:
                        found_in_pick = False
                        try:
                            if hasattr(picked_el, "GetDependentElements"):
                                for dep_id in picked_el.GetDependentElements(None):
                                    dep_el = doc.GetElement(dep_id)
                                    if isinstance(dep_el, DividedSurface) or (dep_el and dep_el.GetType().Name == "DividedSurface"):
                                        if dep_el not in target_div_surfaces:
                                            target_div_surfaces.append(dep_el)
                                            found_in_pick = True
                        except:
                            pass
                            
                        try:
                            if hasattr(picked_el, "GetSubComponentIds") and not found_in_pick:
                                for sub_id in picked_el.GetSubComponentIds():
                                    sub_el = doc.GetElement(sub_id)
                                    if isinstance(sub_el, DividedSurface) or (sub_el and sub_el.GetType().Name == "DividedSurface"):
                                        if sub_el not in target_div_surfaces:
                                            target_div_surfaces.append(sub_el)
                                            found_in_pick = True
                        except:
                            pass
                            
                        if not found_in_pick and isinstance(picked_el, FamilyInstance) and picked_el.Symbol and picked_el.Symbol.Family:
                            try:
                                fam_doc = doc.EditFamily(picked_el.Symbol.Family)
                                if fam_doc:
                                    fam_ds = list(FilteredElementCollector(fam_doc).OfClass(DividedSurface).ToElements())
                                    if fam_ds:
                                        trans = picked_el.GetTransform()
                                        for ds in fam_ds:
                                            target_div_surfaces.append((ds, trans, fam_doc))
                                        found_in_pick = True
                                    else:
                                        fam_doc.Close(False)
                            except:
                                pass
                                
                        if not found_in_pick and picked_el not in target_div_surfaces:
                            target_div_surfaces.append(picked_el)
        except Exception:
            pass

# Nếu đã có danh sách cần tính toán
if target_div_surfaces:
    # Hàm chuyển đổi đơn vị từ Feet (Revit API) sang Milimet (VND)
    def feet_to_mm(feet_val):
        return feet_val * 304.8

    # Tự động dọn dẹp toàn bộ đường 3D highlight cũ từ các lần chạy trước để trả lại mô hình sạch sẽ 100%
    try:
        from System.Collections.Generic import List as SysList
        old_ds = FilteredElementCollector(doc).OfClass(DirectShape).ToElements()
        to_del = [el.Id for el in old_ds if hasattr(el, "ApplicationId") and el.ApplicationId == "UVLengthTool"]
        if to_del:
            t_clean = start_silent_transaction(doc, "Dọn dẹp đường lưới tạm")
            doc.Delete(SysList[ElementId](to_del))
            t_clean.Commit()
    except:
        pass

    all_interactive_u_data = []
    all_interactive_v_data = []

    def clone_curves_safe(c_list):
        res = []
        if not c_list:
            return res
        for c in c_list:
            try:
                if c and c.Length > 0.0001:
                    try:
                        res.append(c.Clone())
                    except:
                        res.append(Line.CreateBound(c.GetEndPoint(0), c.GetEndPoint(1)))
            except:
                pass
        return res
        
    grand_total_u = 0.0
    grand_total_v = 0.0
    grand_total_lines_u = 0
    grand_total_lines_v = 0
    
    # Hàm tạo GridNode an toàn tương thích với các phiên bản Revit API
    def create_grid_node(u_val, v_val):
        try:
            return GridNode(u_val, v_val)
        except:
            gn = GridNode()
            gn.UIndex = u_val
            gn.VIndex = v_val
            return gn

    for idx, item in enumerate(target_div_surfaces, 1):
        if isinstance(item, tuple):
            div_surf, trans, fam_doc = item
        else:
            div_surf, trans, fam_doc = item, None, None

        num_u = getattr(div_surf, "NumberOfUGridlines", 0)
        num_v = getattr(div_surf, "NumberOfVGridlines", 0)
        
        total_length_u = 0.0
        total_length_v = 0.0
        
        u_lines_data = []
        v_lines_data = []
        
        # 2. Quét qua hệ thống nút lưới để tính toán
        # Phương pháp 1: Thử quét bằng GetGridSegmentReference với dải chỉ số mở rộng (phòng trường hợp mặt Mass bị Trimmed làm lệch chỉ số)
        for u in range(-10, num_u + 11):
            line_len_u = 0.0
            u_curves_m1 = []
            u_refs_m1 = []
            for v in range(-10, num_v + 11):
                try:
                    node = create_grid_node(u, v)
                    node_ref = div_surf.GetGridSegmentReference(node, GridSegmentType.UGridSegment)
                    if node_ref:
                        geom_curve = div_surf.GetGeometryObjectFromReference(node_ref)
                        if geom_curve:
                            if trans:
                                try:
                                    geom_curve = geom_curve.CreateTransformed(trans)
                                except:
                                    pass
                            line_len_u += geom_curve.Length
                            u_curves_m1.append(geom_curve)
                            u_refs_m1.append(node_ref)
                except:
                    pass
            if line_len_u > 0.001:
                name_str = "Đường U - {:02d}".format(len(u_lines_data) + 1)
                u_lines_data.append((name_str, feet_to_mm(line_len_u), u_curves_m1))
                all_interactive_u_data.append((name_str if len(target_div_surfaces) == 1 else "[BM {}] {}".format(idx, name_str), feet_to_mm(line_len_u), clone_curves_safe(u_curves_m1), u_refs_m1))
                total_length_u += line_len_u

        for v in range(-10, num_v + 11):
            line_len_v = 0.0
            v_curves_m1 = []
            v_refs_m1 = []
            for u in range(-10, num_u + 11):
                try:
                    node = create_grid_node(u, v)
                    node_ref = div_surf.GetGridSegmentReference(node, GridSegmentType.VGridSegment)
                    if node_ref:
                        geom_curve = div_surf.GetGeometryObjectFromReference(node_ref)
                        if geom_curve:
                            if trans:
                                try:
                                    geom_curve = geom_curve.CreateTransformed(trans)
                                except:
                                    pass
                            line_len_v += geom_curve.Length
                            v_curves_m1.append(geom_curve)
                            v_refs_m1.append(node_ref)
                except:
                    pass
            if line_len_v > 0.001:
                name_str = "Đường V - {:02d}".format(len(v_lines_data) + 1)
                v_lines_data.append((name_str, feet_to_mm(line_len_v), v_curves_m1))
                all_interactive_v_data.append((name_str if len(target_div_surfaces) == 1 else "[BM {}] {}".format(idx, name_str), feet_to_mm(line_len_v), clone_curves_safe(v_curves_m1), v_refs_m1))
                total_length_v += line_len_v
                    
        # Phương pháp 2 (Bảo vệ tuyệt đối): Nếu lưới ở dạng Mặc định (No Pattern) hoặc GetGridSegmentReference trả về 0,
        # ta trích xuất trực tiếp toàn bộ các đường cong (Curve) từ hình học thực tế của DividedSurface
        if total_length_u == 0.0 and total_length_v == 0.0:
            u_lines_data = []
            v_lines_data = []
            try:
                opts = Options()
                opts.ComputeReferences = True
                opts.IncludeNonVisibleObjects = False
                if doc.ActiveView:
                    opts.View = doc.ActiveView
                geom_elem = div_surf.get_Geometry(opts)
                
                # Hàm đệ quy lấy toàn bộ các đường Curve từ GeometryElement
                def extract_all_curves(g_obj):
                    res = []
                    if not g_obj:
                        return res
                    if isinstance(g_obj, Curve):
                        res.append(g_obj)
                    elif isinstance(g_obj, GeometryElement) or hasattr(g_obj, "__iter__"):
                        for item in g_obj:
                            res.extend(extract_all_curves(item))
                    elif isinstance(g_obj, GeometryInstance):
                        inst_geom = g_obj.GetInstanceGeometry()
                        if inst_geom:
                            res.extend(extract_all_curves(inst_geom))
                    return res
                
                curves = extract_all_curves(geom_elem)
                # Nếu không tìm thấy trong chế độ visible, thử bật IncludeNonVisibleObjects
                if not curves:
                    opts = Options()
                    opts.ComputeReferences = False
                    opts.IncludeNonVisibleObjects = True
                    geom_elem = div_surf.get_Geometry(opts)
                    curves = extract_all_curves(geom_elem)
                    
                # Lọc bỏ các đoạn quá ngắn (< 0.001 feet ~ 0.3 mm) và chuyển đổi tọa độ nếu đọc từ family ngầm
                valid_curves = []
                for c in curves:
                    if c and c.Length > 0.001:
                        if trans:
                            try:
                                valid_curves.append(c.CreateTransformed(trans))
                            except:
                                valid_curves.append(c)
                        else:
                            valid_curves.append(c)
                
                if valid_curves:
                    # Hàm lấy vectơ tiếp tuyến chuẩn hóa tại điểm giữa đường cong (hoặc vectơ nối 2 đầu mút)
                    def get_curve_tangent(c):
                        try:
                            return c.ComputeDerivatives(0.5, True).BasisX.Normalize()
                        except:
                            try:
                                return (c.GetEndPoint(1) - c.GetEndPoint(0)).Normalize()
                            except:
                                return None

                    # Tính sẵn vectơ tiếp tuyến cho từng curve để tối ưu tốc độ
                    curve_tangents = {}
                    for c in valid_curves:
                        t = get_curve_tangent(c)
                        if t:
                            curve_tangents[c] = t
                            
                    # Thuật toán gom cụm theo chuỗi liên kết (Single-Linkage Chain Clustering)
                    # Giúp nhận diện chuẩn xác hướng U và V trên bề mặt cong phức tạp (mái vòm, tường cong...)
                    # nơi mà vectơ tiếp tuyến bị xoay dần trong không gian 3D
                    group_1 = []
                    group_2 = []
                    
                    if valid_curves:
                        group_1.append(valid_curves[0])
                        remaining = valid_curves[1:]
                        
                        added_new = True
                        while added_new and remaining:
                            added_new = False
                            next_remaining = []
                            for c in remaining:
                                t_c = curve_tangents.get(c)
                                if not t_c:
                                    continue
                                is_similar = False
                                for g in group_1:
                                    t_g = curve_tangents.get(g)
                                    if t_g and abs(t_c.DotProduct(t_g)) > 0.75:
                                        is_similar = True
                                        break
                                if is_similar:
                                    group_1.append(c)
                                    added_new = True
                                else:
                                    next_remaining.append(c)
                            remaining = next_remaining
                            
                        group_2 = remaining
                                
                        len_1 = sum(c.Length for c in group_1)
                        len_2 = sum(c.Length for c in group_2)
                        
                        # Phân định group nào là hướng U, group nào là hướng V dựa theo tương quan số lượng lưới num_u, num_v
                        if num_u >= num_v:
                            if len(group_1) >= len(group_2) or len_1 >= len_2:
                                u_group_raw, v_group_raw = group_1, group_2
                            else:
                                u_group_raw, v_group_raw = group_2, group_1
                        else:
                            if len(group_1) < len(group_2) or len_1 < len_2:
                                u_group_raw, v_group_raw = group_1, group_2
                            else:
                                u_group_raw, v_group_raw = group_2, group_1
                                
                        # Hàm gộp các đoạn curve kết nối đầu đuôi thuộc cùng 1 đường lưới vật lý
                        # (Giải quyết việc Revit ASM tự tách 1 đường lưới hoặc vòng tròn khép kín thành nhiều đoạn cung arc)
                        def merge_connected_lines(curve_list, tol=0.01):
                            if not curve_list:
                                return []
                            merged_groups = []
                            remaining = list(curve_list)
                            while remaining:
                                current_group = [remaining.pop(0)]
                                found_more = True
                                while found_more and remaining:
                                    found_more = False
                                    next_remaining = []
                                    for c in remaining:
                                        c_p0 = c.GetEndPoint(0)
                                        c_p1 = c.GetEndPoint(1)
                                        touches = False
                                        for g in current_group:
                                            g_p0 = g.GetEndPoint(0)
                                            g_p1 = g.GetEndPoint(1)
                                            if (c_p0.DistanceTo(g_p0) <= tol or c_p0.DistanceTo(g_p1) <= tol or
                                                c_p1.DistanceTo(g_p0) <= tol or c_p1.DistanceTo(g_p1) <= tol):
                                                touches = True
                                                break
                                        if touches:
                                            current_group.append(c)
                                            found_more = True
                                        else:
                                            next_remaining.append(c)
                                    remaining = next_remaining
                                merged_groups.append(current_group)
                            return merged_groups

                        # Hàm sắp xếp các đường lưới vật lý theo thứ tự không gian tuần tự trên bề mặt
                        def sort_merged_groups(group_list, ref_groups):
                            if not group_list:
                                return group_list
                            try:
                                def get_group_mid(g):
                                    pts = [c.Evaluate(0.5, True) for c in g]
                                    return XYZ(sum(p.X for p in pts)/len(pts), sum(p.Y for p in pts)/len(pts), sum(p.Z for p in pts)/len(pts))
                                    
                                if ref_groups and ref_groups[0]:
                                    trans_vec = get_curve_tangent(ref_groups[0][0])
                                    if trans_vec:
                                        return sorted(group_list, key=lambda g: get_group_mid(g).DotProduct(trans_vec))
                                return sorted(group_list, key=lambda g: (get_group_mid(g).Z, get_group_mid(g).Y, get_group_mid(g).X))
                            except:
                                return group_list
                                
                        u_merged = merge_connected_lines(u_group_raw)
                        v_merged = merge_connected_lines(v_group_raw)
                        
                        u_sorted = sort_merged_groups(u_merged, v_merged)
                        v_sorted = sort_merged_groups(v_merged, u_merged)
                        
                        for idx_g, g_curves in enumerate(u_sorted, 1):
                            line_len = sum(c.Length for c in g_curves)
                            len_mm = feet_to_mm(line_len)
                            name_str = "Đường U - {:02d}".format(idx_g)
                            u_lines_data.append((name_str, len_mm, g_curves))
                            g_refs = [c.Reference for c in g_curves if hasattr(c, "Reference") and c.Reference]
                            all_interactive_u_data.append((name_str if len(target_div_surfaces) == 1 else "[BM {}] {}".format(idx, name_str), len_mm, clone_curves_safe(g_curves), g_refs))
                            total_length_u += line_len
                            
                        for idx_g, g_curves in enumerate(v_sorted, 1):
                            line_len = sum(c.Length for c in g_curves)
                            len_mm = feet_to_mm(line_len)
                            name_str = "Đường V - {:02d}".format(idx_g)
                            v_lines_data.append((name_str, len_mm, g_curves))
                            g_refs = [c.Reference for c in g_curves if hasattr(c, "Reference") and c.Reference]
                            all_interactive_v_data.append((name_str if len(target_div_surfaces) == 1 else "[BM {}] {}".format(idx, name_str), len_mm, clone_curves_safe(g_curves), g_refs))
                            total_length_v += line_len
            except Exception as e:
                pass
                    
        actual_num_u = len(u_lines_data) if u_lines_data else num_u
        actual_num_v = len(v_lines_data) if v_lines_data else num_v
        grand_total_u += total_length_u
        grand_total_v += total_length_v
        grand_total_lines_u += actual_num_u
        grand_total_lines_v += actual_num_v
        
        if fam_doc:
            try:
                fam_doc.Close(False)
            except:
                pass
        
    # Mở cửa sổ kiểm tra tương tác trực tiếp WinForms (Không mở bảng báo cáo pyRevit để tránh rối mắt)
    try:
        if all_interactive_u_data or all_interactive_v_data:
            explorer = UVInteractiveExplorer(doc, uidoc, all_interactive_u_data, all_interactive_v_data)
            explorer.TopMost = True
            explorer.Show()
    except Exception as e:
        pass