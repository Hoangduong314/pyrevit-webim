# -*- coding: utf-8 -*-
"""
pyRevit Tool: Topo Elevation (Auto Spot Elevation cho Toposolid)
Tự động đánh spot elevation (kích thước cao độ) cho tất cả các điểm cao độ của 1 Toposolid / Floor được chọn.
"""
from __future__ import print_function, division
__title__ = "Topo Elevation"
import os
import sys
import math
import traceback
import clr

from pyrevit import revit, DB, forms
import wpf
from System.Windows import Window
import System.Windows as Windows
from System.ComponentModel import INotifyPropertyChanged, PropertyChangedEventArgs
import System.Windows.Media as Media
from System.Collections.Generic import List
from System.Collections.ObjectModel import ObservableCollection

# Revit document and uidoc
doc = revit.doc
uidoc = revit.uidoc


def ft_to_m(ft_val):
    return ft_val * 0.3048


def m_to_ft(m_val):
    return m_val / 0.3048


def get_id_value(element_id):
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue


def is_valid_topo_or_floor(elem):
    if not elem:
        return False
    try:
        # 1. Check by type / class name
        type_name = getattr(elem.GetType(), "Name", "")
        if "Toposolid" in type_name or "Floor" in type_name or "Topography" in type_name:
            return True
        # 2. Check by isinstance
        if hasattr(DB, "Toposolid") and isinstance(elem, DB.Toposolid):
            return True
        if isinstance(elem, DB.Floor):
            return True
        if hasattr(DB.Architecture, "TopographySurface") and isinstance(elem, DB.Architecture.TopographySurface):
            return True
        # 3. Check by Category ID and Category Name
        cat = elem.Category
        if cat:
            cat_id = cat.Id.IntegerValue
            # OST_Toposolid (-2008180), OST_Floors (-2000032), OST_Topography (-2000180)
            if cat_id in [-2008180, -2000032, -2000180]:
                return True
            cat_name = getattr(cat, "Name", "").lower()
            if "toposolid" in cat_name or "topo" in cat_name or "floor" in cat_name or "sàn" in cat_name:
                return True
    except Exception:
        pass
    return False


# ==============================================================================
# DATA CLASSES (USING DICT + PROPERTY FOR 100% WPF BINDING FIDELITY)
# ==============================================================================
class PointItem(dict):
    def __init__(self, index, xyz_pos, vertex_type_str, is_valid=True, status_str="Hợp lệ"):
        super(PointItem, self).__init__()
        # Populate dict keys for native .NET IDictionary indexer binding ({Binding [ColName]})
        self["Index"] = index
        self["X_Revit_m"] = round(ft_to_m(xyz_pos.X), 3)
        self["Y_Revit_m"] = round(ft_to_m(xyz_pos.Y), 3)
        self["Z_Revit_m"] = round(ft_to_m(xyz_pos.Z), 3)
        self["VertexTypeStr"] = vertex_type_str
        self["IsValid"] = is_valid
        self["IsChecked"] = is_valid
        self["StatusStr"] = status_str

        if is_valid:
            self["StatusColor"] = Media.SolidColorBrush(Media.Color.FromRgb(22, 163, 74))  # Green
        elif "Đã có" in status_str:
            self["StatusColor"] = Media.SolidColorBrush(Media.Color.FromRgb(217, 119, 6))  # Orange
        else:
            self["StatusColor"] = Media.SolidColorBrush(Media.Color.FromRgb(220, 38, 38))  # Red

        # Keep attributes for direct Python code access
        self.XYZ = xyz_pos
        self.Index = index
        self.IsValid = is_valid
        self.StatusStr = status_str
        self.VertexTypeStr = vertex_type_str
        self.X_Revit_m = self["X_Revit_m"]
        self.Y_Revit_m = self["Y_Revit_m"]
        self.Z_Revit_m = self["Z_Revit_m"]
        self.StatusColor = self["StatusColor"]

    @property
    def IsChecked(self):
        return self.get("IsChecked", False)

    @IsChecked.setter
    def IsChecked(self, value):
        self["IsChecked"] = value


class SpotTypeItem(object):
    def __init__(self, spot_type):
        self.SpotType = spot_type
        self.Id = spot_type.Id
        try:
            self.Name = spot_type.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME).AsString()
        except Exception:
            self.Name = getattr(spot_type, "Name", "Spot Elevation Type")
        if not self.Name:
            self.Name = "Spot Elevation Type ID: {}".format(get_id_value(spot_type.Id))

    @property
    def DisplayName(self):
        return self.Name

    def __str__(self):
        return self.Name


# ==============================================================================
# SELECTION FILTER FOR TOPOSOLID & FLOORS
# ==============================================================================
try:
    from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
    class TopoSelectionFilter(ISelectionFilter):
        def AllowElement(self, elem):
            return is_valid_topo_or_floor(elem)

        def AllowReference(self, ref, pos):
            return True
except Exception:
    class TopoSelectionFilter(object):
        def AllowElement(self, elem):
            return is_valid_topo_or_floor(elem)
        def AllowReference(self, ref, pos):
            return True


# ==============================================================================
# HELPER FUNCTIONS FOR TOPOSOLID POINTS & REFERENCES
# ==============================================================================
def get_toposolid_points_and_faces(elem):
    points = []
    top_faces = []
    seen_pts = set()

    # 1. Get geometry and extract top faces (try without view first for full solid, then with view)
    try:
        for use_view in [False, True]:
            opt = DB.Options()
            opt.ComputeReferences = True
            if use_view and doc.ActiveView:
                opt.View = doc.ActiveView
            else:
                opt.DetailLevel = DB.ViewDetailLevel.Fine
            geom = elem.get_Geometry(opt)

            def extract_faces(g_elem):
                for obj in g_elem:
                    if isinstance(obj, DB.Solid) and obj.Faces.Size > 0:
                        for face in obj.Faces:
                            try:
                                norm = face.ComputeNormal(DB.UV(0.5, 0.5))
                                if norm.Z > -0.05:  # Any top or sloped or side face
                                    if face not in top_faces:
                                        top_faces.append(face)
                            except Exception:
                                if face not in top_faces:
                                    top_faces.append(face)
                    elif isinstance(obj, DB.GeometryInstance):
                        inst_g = obj.GetInstanceGeometry()
                        if inst_g:
                            extract_faces(inst_g)

            if geom:
                extract_faces(geom)
    except Exception:
        pass

    # 2. Extract points via SlabShapeEditor if available
    editor = None
    try:
        if hasattr(elem, "GetSlabShapeEditor"):
            editor = elem.GetSlabShapeEditor()
    except Exception:
        pass

    has_slab_vertices = False
    if editor and hasattr(editor, "SlabShapeVertices") and editor.SlabShapeVertices:
        try:
            for v in editor.SlabShapeVertices:
                try:
                    pos = v.Position
                    k = (round(pos.X, 3), round(pos.Y, 3), round(pos.Z, 3))
                    if k not in seen_pts:
                        seen_pts.add(k)
                        vtype_str = "Điểm nội bộ (Interior)"
                        if hasattr(v, "VertexType"):
                            vstr = str(v.VertexType)
                            if "Edge" in vstr or "Corner" in vstr:
                                vtype_str = "Điểm biên (Boundary)"
                        points.append((pos, vtype_str))
                        has_slab_vertices = True
                except Exception:
                    pass
        except Exception:
            pass

    # 3. Fallback or supplement if no points found via SlabShapeVertices: get unique vertices from top faces
    if not has_slab_vertices or len(points) == 0:
        for face in top_faces:
            try:
                mesh = face.Triangulate()
                if mesh:
                    for i in range(mesh.Vertices.Count):
                        pt = mesh.Vertices[i]
                        k = (round(pt.X, 3), round(pt.Y, 3), round(pt.Z, 3))
                        if k not in seen_pts:
                            seen_pts.add(k)
                            points.append((pt, "Điểm lưới (Geometry Mesh)"))
            except Exception:
                pass

    # 4. Final Fallback: if STILL 0 points, extract all vertices from any mesh or solid in geometry
    if len(points) == 0:
        try:
            opt = DB.Options()
            opt.DetailLevel = DB.ViewDetailLevel.Fine
            geom = elem.get_Geometry(opt)

            def extract_all_raw(g_elem):
                for obj in g_elem:
                    if isinstance(obj, DB.Solid) and obj.Faces.Size > 0:
                        for face in obj.Faces:
                            try:
                                mesh = face.Triangulate()
                                if mesh:
                                    for i in range(mesh.Vertices.Count):
                                        pt = mesh.Vertices[i]
                                        k = (round(pt.X, 3), round(pt.Y, 3), round(pt.Z, 3))
                                        if k not in seen_pts:
                                            seen_pts.add(k)
                                            points.append((pt, "Điểm Solid Raw"))
                            except Exception:
                                pass
                    elif isinstance(obj, DB.Mesh):
                        for i in range(obj.Vertices.Count):
                            pt = obj.Vertices[i]
                            k = (round(pt.X, 3), round(pt.Y, 3), round(pt.Z, 3))
                            if k not in seen_pts:
                                seen_pts.add(k)
                                points.append((pt, "Điểm Mesh Raw"))
                    elif isinstance(obj, DB.GeometryInstance):
                        inst_g = obj.GetInstanceGeometry()
                        if inst_g:
                            extract_all_raw(inst_g)

            if geom:
                extract_all_raw(geom)
        except Exception:
            pass

    # Sort points by X then Y then Z for clean display
    points.sort(key=lambda item: (item[0].X, item[0].Y, item[0].Z))
    return points, top_faces


def get_spot_reference_for_point(elem, pt, top_faces):
    # Method 1: Find the top Face containing or closest to pt
    best_face = None
    min_dist = 1e9
    for face in top_faces:
        try:
            res = face.Project(pt)
            if res and res.Distance < min_dist:
                min_dist = res.Distance
                best_face = face
        except Exception:
            pass

    if best_face and min_dist < 1.0:
        try:
            ref = best_face.Reference
            if ref:
                return ref
        except Exception:
            pass

    # Method 2: Try element reference directly
    try:
        ref = DB.Reference(elem)
        if ref:
            return ref
    except Exception:
        pass

    # Method 3: Try any valid face reference from top_faces
    for face in top_faces:
        try:
            if face.Reference:
                return face.Reference
        except Exception:
            pass

    return None


# ==============================================================================
# MAIN WPF WINDOW
# ==============================================================================
class TopoSpotWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        try:
            forms.WPFWindow.__init__(self, xaml_file)

            self.selected_topo = None
            self.raw_points = []
            self.top_faces = []
            self.point_items = []
            self.spot_types = []

            # Bind events
            if hasattr(self, "btnRefreshTopo") and self.btnRefreshTopo:
                self.btnRefreshTopo.Click += self.OnRefreshTopoClick
            if hasattr(self, "btnSelectTopo") and self.btnSelectTopo:
                self.btnSelectTopo.Click += self.OnSelectTopoClick
            if hasattr(self, "btnFilterPoints") and self.btnFilterPoints:
                self.btnFilterPoints.Click += self.OnFilterPointsClick
            if hasattr(self, "btnSelectAllPoints") and self.btnSelectAllPoints:
                self.btnSelectAllPoints.Click += self.OnSelectAllPointsClick
            if hasattr(self, "btnUnselectAllPoints") and self.btnUnselectAllPoints:
                self.btnUnselectAllPoints.Click += self.OnUnselectAllPointsClick
            if hasattr(self, "btnExportCsv") and self.btnExportCsv:
                self.btnExportCsv.Click += self.OnExportCsvClick
            if hasattr(self, "btnCreateSpot") and self.btnCreateSpot:
                self.btnCreateSpot.Click += self.OnCreateSpotClick
            if hasattr(self, "btnClose") and self.btnClose:
                self.btnClose.Click += self.OnCloseClick

            # Bind filter changes for auto-refresh
            if hasattr(self, "cbPointFilter") and self.cbPointFilter:
                self.cbPointFilter.SelectionChanged += self.OnFilterChanged
            if hasattr(self, "cbViewFilter") and self.cbViewFilter:
                self.cbViewFilter.SelectionChanged += self.OnFilterChanged
            if hasattr(self, "chkSkipExisting") and self.chkSkipExisting:
                self.chkSkipExisting.Checked += self.OnFilterChanged
                self.chkSkipExisting.Unchecked += self.OnFilterChanged
            if hasattr(self, "chkProximity") and self.chkProximity:
                self.chkProximity.Checked += self.OnFilterChanged
                self.chkProximity.Unchecked += self.OnFilterChanged

            # Load Spot Elevation Types from current document
            self.LoadSpotTypes()

            # Detect initial selection
            self.DetectInitialSelection()
        except Exception as e:
            err_msg = traceback.format_exc()
            forms.alert("Lỗi khởi tạo giao diện Topo Spot Elevation:\n\n{}".format(err_msg))
            raise e

    def OnCloseClick(self, sender, args):
        self.Close()

    def LoadSpotTypes(self):
        self.spot_types = []
        collector = DB.FilteredElementCollector(doc).OfClass(DB.SpotDimensionType).ToElements()
        for st in collector:
            try:
                self.spot_types.append(SpotTypeItem(st))
            except Exception:
                pass

        # Sort alphabetically by name
        self.spot_types.sort(key=lambda x: x.Name)
        self.cbSpotTypes.ItemsSource = self.spot_types
        if self.spot_types:
            selected_idx = 0
            for idx, item in enumerate(self.spot_types):
                if "elevation" in item.Name.lower() or "cao độ" in item.Name.lower() or "spot" in item.Name.lower():
                    selected_idx = idx
                    break
            self.cbSpotTypes.SelectedIndex = selected_idx

    def DetectInitialSelection(self):
        try:
            sel_ids = uidoc.Selection.GetElementIds()
            for eid in sel_ids:
                elem = doc.GetElement(eid)
                if is_valid_topo_or_floor(elem):
                    self.SetSelectedTopo(elem)
                    return
        except Exception:
            pass

    def SetSelectedTopo(self, elem):
        try:
            self.selected_topo = elem
            elem_name = getattr(elem, "Name", "Toposolid")
            elem_id_val = get_id_value(elem.Id)
            
            # Extract points and faces
            self.raw_points, self.top_faces = get_toposolid_points_and_faces(elem)

            # Get area if available
            area_str = "N/A"
            try:
                param_area = elem.get_Parameter(DB.BuiltInParameter.HOST_AREA_COMPUTED)
                if not param_area:
                    param_area = elem.get_Parameter(DB.BuiltInParameter.HOST_AREA_PARAM)
                if param_area:
                    area_sqm = param_area.AsDouble() * 0.092903
                    area_str = "{:.2f} m²".format(area_sqm)
            except Exception:
                pass

            self.lblTopoName.Text = "{} [ID: {}]".format(elem_name, elem_id_val)
            self.lblTopoDetails.Text = "Tổng số điểm cao độ tìm thấy: {} điểm  |  Diện tích: {}".format(len(self.raw_points), area_str)

            if len(self.raw_points) == 0:
                forms.alert("⚠️ Đã nhận diện đối tượng {} [ID: {}] nhưng không tìm thấy điểm cao độ (SlabShape/Mesh Vertices) nào bên trong!".format(elem_name, elem_id_val))

            self.FilterAndRefreshPoints()
        except Exception as e:
            err_msg = traceback.format_exc()
            forms.alert("Lỗi khi xử lý đối tượng được chọn:\n{}".format(err_msg))

    def OnRefreshTopoClick(self, sender, args):
        if self.selected_topo:
            elem = doc.GetElement(self.selected_topo.Id)
            if elem and is_valid_topo_or_floor(elem):
                self.SetSelectedTopo(elem)
            else:
                self.selected_topo = None
                self.lblTopoName.Text = "Chưa chọn đối tượng nào"
                self.lblTopoDetails.Text = "Vui lòng chọn 1 Toposolid trong mô hình."
                self.dgPoints.ItemsSource = None
        else:
            self.DetectInitialSelection()

    def OnSelectTopoClick(self, sender, args):
        picked_elem = None
        try:
            self.Hide()
            filter_obj = TopoSelectionFilter()
            picked = uidoc.Selection.PickObject(ObjectType.Element, filter_obj, "Bấm chọn 1 Toposolid / Floor trong mô hình")
            if picked:
                picked_elem = doc.GetElement(picked.ElementId)
        except Exception as e:
            # OperationCanceledException when user presses ESC / cancels selection
            pass
        finally:
            try:
                self.Show()
                self.Activate()
            except Exception:
                try:
                    self.Visibility = Windows.Visibility.Visible
                except Exception:
                    pass

        # IMPORTANT: Call SetSelectedTopo AFTER the window is shown and active on screen!
        if picked_elem:
            try:
                self.SetSelectedTopo(picked_elem)
            except Exception as e:
                err_msg = traceback.format_exc()
                forms.alert("Lỗi khi xử lý đối tượng được chọn:\n{}".format(err_msg))

    def OnFilterChanged(self, sender, args):
        try:
            if self.selected_topo and self.raw_points:
                self.FilterAndRefreshPoints()
        except Exception:
            pass

    def OnFilterPointsClick(self, sender, args):
        self.FilterAndRefreshPoints()

    def FilterAndRefreshPoints(self):
        if not self.selected_topo or not self.raw_points:
            self.dgPoints.ItemsSource = None
            self.lblSummary.Text = "Tổng số điểm: 0  |  Hợp lệ: 0 điểm"
            self.btnCreateSpot.IsEnabled = False
            if hasattr(self, "btnExportCsv") and self.btnExportCsv:
                self.btnExportCsv.IsEnabled = False
            return

        # 1. Point type filter
        point_filter_idx = self.cbPointFilter.SelectedIndex if self.cbPointFilter else 0
        
        # 2. View scope filter & crop box
        view_filter_idx = self.cbViewFilter.SelectedIndex if self.cbViewFilter else 0
        crop_box = None
        crop_transform = None
        if view_filter_idx == 1:
            active_view = doc.ActiveView
            if active_view and active_view.CropBoxActive:
                crop_box = active_view.CropBox
                crop_transform = active_view.CropBox.Transform

        # 3. Existing Spot Elevations in active view
        skip_existing = self.chkSkipExisting.IsChecked if self.chkSkipExisting else True
        existing_spot_pts = []
        if skip_existing:
            try:
                collector = DB.FilteredElementCollector(doc, doc.ActiveView.Id).OfClass(DB.SpotDimension).ToElements()
                for sd in collector:
                    try:
                        origin = sd.Origin
                        if origin:
                            existing_spot_pts.append(origin)
                    except Exception:
                        pass
            except Exception:
                pass

        # 4. Proximity check
        check_proximity = self.chkProximity.IsChecked if self.chkProximity else False
        min_dist_ft = 0.0
        if check_proximity:
            try:
                min_dist_m = float(self.txtMinDist.Text.strip())
                min_dist_ft = m_to_ft(min_dist_m)
            except Exception:
                min_dist_ft = m_to_ft(0.3)

        self.point_items = []
        accepted_pts_for_proximity = []
        valid_count = 0

        for idx, (pos, vtype_str) in enumerate(self.raw_points):
            is_valid = True
            status_str = "Hợp lệ"

            # Filter by Interior vs Boundary
            if point_filter_idx == 1 and "Boundary" in vtype_str:
                is_valid = False
                status_str = "Loại bỏ (Điểm biên)"
            elif point_filter_idx == 2 and "Interior" in vtype_str:
                is_valid = False
                status_str = "Loại bỏ (Điểm nội bộ)"

            # Filter by Crop Box
            if is_valid and crop_box:
                try:
                    pt_local = crop_transform.Inverse.OfPoint(pos) if crop_transform else pos
                    if (pt_local.X < crop_box.Min.X - 0.1 or pt_local.X > crop_box.Max.X + 0.1 or
                        pt_local.Y < crop_box.Min.Y - 0.1 or pt_local.Y > crop_box.Max.Y + 0.1):
                        is_valid = False
                        status_str = "Ngoài vùng cắt (Crop Box)"
                except Exception:
                    pass

            # Filter by existing Spot Elevations
            if is_valid and skip_existing and existing_spot_pts:
                for ept in existing_spot_pts:
                    if math.sqrt((pos.X - ept.X)**2 + (pos.Y - ept.Y)**2) < 0.15:
                        is_valid = False
                        status_str = "Đã có Spot Elevation trong View"
                        break

            # Filter by Proximity
            if is_valid and check_proximity and min_dist_ft > 0:
                for apt in accepted_pts_for_proximity:
                    if math.sqrt((pos.X - apt.X)**2 + (pos.Y - apt.Y)**2) < min_dist_ft:
                        is_valid = False
                        status_str = "Quá gần điểm khác (< {:.1f}m)".format(ft_to_m(min_dist_ft))
                        break

            if is_valid:
                accepted_pts_for_proximity.append(pos)
                valid_count += 1

            item = PointItem(idx + 1, pos, vtype_str, is_valid, status_str)
            self.point_items.append(item)

        # Wrap in ObservableCollection for 100% reliable WPF UI notification and cell display
        obs_collection = ObservableCollection[object]()
        for item in self.point_items:
            obs_collection.Add(item)

        self.dgPoints.ItemsSource = None
        self.dgPoints.ItemsSource = obs_collection
        try:
            self.dgPoints.Items.Refresh()
        except Exception:
            pass
        
        self.lblSummary.Text = "Tổng số điểm: {}  |  Hợp lệ / Được chọn: {} điểm".format(len(self.point_items), valid_count)
        self.btnCreateSpot.IsEnabled = valid_count > 0
        if hasattr(self, "btnExportCsv") and self.btnExportCsv:
            self.btnExportCsv.IsEnabled = len(self.point_items) > 0

    def OnSelectAllPointsClick(self, sender, args):
        count = 0
        for item in self.point_items:
            if item.get("IsValid", False):
                item["IsChecked"] = True
                count += 1
        self.dgPoints.Items.Refresh()
        self.lblSummary.Text = "Tổng số điểm: {}  |  Hợp lệ / Được chọn: {} điểm".format(len(self.point_items), count)

    def OnUnselectAllPointsClick(self, sender, args):
        for item in self.point_items:
            item["IsChecked"] = False
        self.dgPoints.Items.Refresh()
        self.lblSummary.Text = "Tổng số điểm: {}  |  Hợp lệ / Được chọn: 0 điểm".format(len(self.point_items))

    def OnExportCsvClick(self, sender, args):
        from Microsoft.Win32 import SaveFileDialog
        import codecs

        dlg = SaveFileDialog()
        dlg.Title = "Xuất danh sách điểm cao độ Toposolid ra file CSV"
        dlg.Filter = "CSV Files (*.csv)|*.csv|Text Files (*.txt)|*.txt"
        dlg.FileName = "Toposolid_Elevations.csv"

        if not dlg.ShowDialog():
            return

        file_path = dlg.FileName
        try:
            with codecs.open(file_path, "w", encoding="utf-8-sig") as f:
                f.write("STT,Toa_do_X_m,Toa_do_Y_m,Cao_do_Z_m,Phan_loai,Trang_thai\n")
                for item in self.point_items:
                    line = "{},{:.3f},{:.3f},{:.3f},\"{}\",\"{}\"\n".format(
                        item.get("Index", 0), item.get("X_Revit_m", 0.0), item.get("Y_Revit_m", 0.0), item.get("Z_Revit_m", 0.0),
                        item.get("VertexTypeStr", ""), item.get("StatusStr", "")
                    )
                    f.write(line)
            forms.alert("Đã xuất CSV bảng cao độ thành công!\nFile: {}".format(file_path), exitscript=False)
        except Exception as e:
            forms.alert("Lỗi khi xuất file CSV: {}".format(str(e)))

    def OnCreateSpotClick(self, sender, args):
        # 1. Check active view
        active_view = doc.ActiveView
        if not active_view:
            forms.alert("Không xác định được View hiện tại trong Revit!")
            return

        if not isinstance(active_view, (DB.ViewPlan, DB.ViewSection, DB.View3D)):
            forms.alert("⚠️ Spot Elevation chỉ có thể đặt trong khung nhìn Mặt bằng (ViewPlan), Mặt cắt (ViewSection) hoặc 3D View đã khóa hướng!")
            return

        if isinstance(active_view, DB.View3D) and not active_view.IsLocked:
            res = forms.alert(
                "Khung nhìn 3D hiện tại chưa được khóa hướng.\nRevit yêu cầu khóa hướng View 3D mới có thể tạo Spot Elevation (kích thước cao độ).\n\nBạn có muốn tool tự động khóa hướng View 3D ngay để tiếp tục không?",
                yes=True, no=True, title="Khóa hướng View 3D"
            )
            if res:
                try:
                    with revit.Transaction("Lock 3D View Orientation"):
                        active_view.SaveOrientationAndLock()
                except Exception as e:
                    forms.alert("Không thể khóa hướng View 3D: {}\nVui lòng khóa bằng tay trong Revit rồi chạy lại.".format(str(e)))
                    return
            else:
                return

        # 2. Get checked valid points
        points_to_spot = [item for item in self.point_items if item.get("IsChecked", False) and item.get("IsValid", False)]
        if not points_to_spot:
            forms.alert("Vui lòng tích chọn ít nhất 1 điểm cao độ hợp lệ để đánh Spot Elevation!")
            return

        # 3. Get selected Spot Type
        selected_spot_type_item = self.cbSpotTypes.SelectedItem
        spot_type_id = selected_spot_type_item.Id if selected_spot_type_item else None

        # 4. Get leader configuration
        has_leader = self.chkHasLeader.IsChecked if self.chkHasLeader else False
        offset_x_ft = 0.0
        offset_y_ft = 0.0
        if has_leader:
            try:
                offset_x_ft = m_to_ft(float(self.txtOffsetX.Text.strip()))
            except Exception:
                offset_x_ft = m_to_ft(0.5)
            try:
                offset_y_ft = m_to_ft(float(self.txtOffsetY.Text.strip()))
            except Exception:
                offset_y_ft = m_to_ft(0.5)

        # 5. Create Spot Elevations within Transaction
        created_count = 0
        failed_count = 0

        with revit.Transaction("Auto Spot Elevation Toposolid"):
            for item in points_to_spot:
                pt = item.XYZ
                ref = get_spot_reference_for_point(self.selected_topo, pt, self.top_faces)

                origin = pt
                if not has_leader:
                    bend = pt
                    end = pt
                else:
                    bend = DB.XYZ(pt.X + offset_x_ft, pt.Y + offset_y_ft, pt.Z)
                    end = DB.XYZ(pt.X + offset_x_ft + m_to_ft(0.3), pt.Y + offset_y_ft, pt.Z)

                spot_dim = None
                # Attempt 1: Using face/geometry reference
                if ref:
                    try:
                        spot_dim = doc.Create.NewSpotElevation(active_view, ref, origin, bend, end, pt, has_leader)
                    except Exception:
                        spot_dim = None

                # Attempt 2: Using element reference
                if not spot_dim:
                    try:
                        elem_ref = DB.Reference(self.selected_topo)
                        spot_dim = doc.Create.NewSpotElevation(active_view, elem_ref, origin, bend, end, pt, has_leader)
                    except Exception:
                        spot_dim = None

                # Attempt 3: Iterate over any top face reference
                if not spot_dim and self.top_faces:
                    for face in self.top_faces:
                        try:
                            if face.Reference:
                                spot_dim = doc.Create.NewSpotElevation(active_view, face.Reference, origin, bend, end, pt, has_leader)
                                if spot_dim:
                                    break
                        except Exception:
                            pass

                # Change Spot Type if specified
                if spot_dim:
                    created_count += 1
                    if spot_type_id and spot_type_id != DB.ElementId.InvalidElementId:
                        try:
                            spot_dim.ChangeTypeId(spot_type_id)
                        except Exception:
                            try:
                                param_type = spot_dim.get_Parameter(DB.BuiltInParameter.ELEM_TYPE_PARAM)
                                if param_type:
                                    param_type.Set(spot_type_id)
                            except Exception:
                                pass
                else:
                    failed_count += 1

        # Refresh UI after creation
        self.FilterAndRefreshPoints()

        # Show summary dialog
        msg = "🚀 Đã hoàn thành đánh Spot Elevation tự động!\n\n"
        msg += "• Đối tượng: {}\n".format(self.lblTopoName.Text)
        msg += "• Số điểm tạo thành công: {} Spot Elevations\n".format(created_count)
        if failed_count > 0:
            msg += "• Số điểm thất bại: {} (do ngoài phạm vi hoặc reference không hợp lệ)\n".format(failed_count)
        forms.alert(msg, exitscript=False)


# ==============================================================================
# ENTRY POINT
# ==============================================================================
if __name__ == "__main__":
    xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")
    if os.path.exists(xaml_path):
        window = TopoSpotWindow(xaml_path)
        window.ShowDialog()
    else:
        forms.alert("Không tìm thấy file giao diện ui.xaml tại folder Topo Elevation.pushbutton!")

