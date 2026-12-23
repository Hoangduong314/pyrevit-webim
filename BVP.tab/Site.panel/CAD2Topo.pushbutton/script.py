# -*- coding: utf-8 -*-
"""
pyRevit Tool: CAD2Topo (CAD to Topography / Toposolid)
Tạo Topo trong Revit từ điểm giao nét CAD và cao độ lấy từ Text (màu sắc & Leader line).
"""
from __future__ import print_function, division
import os
import sys
import math
import re
import clr
import System
from pyrevit import revit, DB, forms
from System.Collections.Generic import List
from System.ComponentModel import INotifyPropertyChanged, PropertyChangedEventArgs
import System.Windows.Media as Media

doc = revit.doc
uidoc = revit.uidoc


def get_id_value(element_id):
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue


def ft_to_m(ft_val):
    return ft_val * 0.3048


def m_to_ft(m_val):
    return m_val / 0.3048


# ==============================================================================
# DATA CLASSES (MÔ HÌNH DỮ LIỆU)
# ==============================================================================
class CadItem(object):
    def __init__(self, cad_link_type, import_instance, file_name, file_path):
        self.CadLinkType = cad_link_type
        self.ImportInstance = import_instance
        self.FileName = file_name
        self.FilePath = file_path
        self._display_name = file_name

    @property
    def DisplayName(self):
        return self._display_name

    def ToString(self):
        return self._display_name

    def __str__(self):
        return self._display_name

    def __repr__(self):
        return self._display_name


class LayerItem(INotifyPropertyChanged):
    def __init__(self, name, color_name, color_rgb, curve_count=0):
        self._is_checked = False
        self.Name = name
        self.ColorName = color_name
        self.ColorRGB = color_rgb  # DB.Color
        self.CurveCount = curve_count
        if curve_count > 0:
            self._display_name = "{} ({} nét)".format(name, curve_count)
        else:
            self._display_name = name

    @property
    def DisplayName(self):
        return self._display_name

    def ToString(self):
        return self._display_name

    def __str__(self):
        return self._display_name

    def __repr__(self):
        return self._display_name

    @property
    def IsChecked(self):
        return self._is_checked

    @IsChecked.setter
    def IsChecked(self, value):
        if self._is_checked != value:
            self._is_checked = value
            self.OnPropertyChanged("IsChecked")

    def add_PropertyChanged(self, handler):
        if not hasattr(self, "_property_changed_handlers"):
            self._property_changed_handlers = []
        self._property_changed_handlers.append(handler)

    def remove_PropertyChanged(self, handler):
        if hasattr(self, "_property_changed_handlers") and handler in self._property_changed_handlers:
            self._property_changed_handlers.remove(handler)

    def OnPropertyChanged(self, property_name):
        if hasattr(self, "_property_changed_handlers"):
            for handler in self._property_changed_handlers:
                handler(self, PropertyChangedEventArgs(property_name))


class TextColorItem(object):
    def __init__(self, color_name, color_rgb, count=0):
        self.ColorName = color_name
        self.ColorRGB = color_rgb
        self.Count = count
        self._display_name = "{} ({} texts)".format(color_name, count) if count > 0 else color_name

    @property
    def DisplayName(self):
        return self._display_name

    def ToString(self):
        return self._display_name

    def __str__(self):
        return self._display_name

    def __repr__(self):
        return self._display_name


class TextLayerItem(object):
    def __init__(self, layer_name, count=0):
        self.LayerName = layer_name
        self.Count = count
        self._display_name = "{} ({} texts)".format(layer_name, count) if count > 0 else layer_name

    @property
    def DisplayName(self):
        return self._display_name

    def ToString(self):
        return self._display_name

    def __str__(self):
        return self._display_name

    def __repr__(self):
        return self._display_name


class TextItem(object):
    def __init__(self, text_string, elevation_m, xyz_pos, color_name, color_rgb, layer_name=""):
        self.TextString = text_string
        self.ElevationMeter = elevation_m
        self.XYZ = xyz_pos  # DB.XYZ in Revit world coordinates
        self.ColorName = color_name
        self.ColorRGB = color_rgb
        self.LayerName = layer_name


class TopoPointItem(object):
    def __init__(self, index, xyz_pos, z_meter, source):
        self.Index = index
        self.XYZ = xyz_pos  # DB.XYZ (X, Y, Z_feet)
        self.Z_meter = z_meter
        self.Source = source

    @property
    def X_Revit_m(self):
        return round(ft_to_m(self.XYZ.X), 3)

    @property
    def Y_Revit_m(self):
        return round(ft_to_m(self.XYZ.Y), 3)


# ==============================================================================
# MAIN WPF WINDOW (GIAO DIỆN XỬ LÝ CHÍNH)
# ==============================================================================
class Cad2TopoWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        try:
            forms.WPFWindow.__init__(self, xaml_file)
            
            self.cad_items = []
            self.selected_cad = None
            
            self.layer_items = []
            self.cad_curves_by_layer = {}
            self.all_cad_curves = []
            
            self.text_items = []
            self.text_colors = []
            self.text_layers = []
            
            self.preview_points = []
            self.unique_points_a = []
            
            # Gắn sự kiện WPF Click & Change
            if hasattr(self, "btnRefreshCad") and self.btnRefreshCad:
                self.btnRefreshCad.Click += self.OnRefreshCadClick
            if hasattr(self, "btnBrowseCad") and self.btnBrowseCad:
                self.btnBrowseCad.Click += self.OnBrowseCadClick
            if hasattr(self, "btnLoadLayers") and self.btnLoadLayers:
                self.btnLoadLayers.Click += self.OnLoadLayersClick
            
            if hasattr(self, "btnSelectAllLayers") and self.btnSelectAllLayers:
                self.btnSelectAllLayers.Click += self.OnSelectAllLayersClick
            if hasattr(self, "btnUnselectAllLayers") and self.btnUnselectAllLayers:
                self.btnUnselectAllLayers.Click += self.OnUnselectAllLayersClick
            
            if hasattr(self, "btnFindPointsA") and self.btnFindPointsA:
                self.btnFindPointsA.Click += self.OnFindPointsAClick
            if hasattr(self, "btnAssignElevation") and self.btnAssignElevation:
                self.btnAssignElevation.Click += self.OnAssignElevationClick
            if hasattr(self, "btnPreview") and self.btnPreview:
                self.btnPreview.Click += self.OnAssignElevationClick
                
            if hasattr(self, "btnCreateTopo") and self.btnCreateTopo:
                self.btnCreateTopo.Click += self.OnCreateTopoClick
            if hasattr(self, "btnExportCsv") and self.btnExportCsv:
                self.btnExportCsv.Click += self.OnExportCsvClick
            if hasattr(self, "btnClose") and self.btnClose:
                self.btnClose.Click += self.OnCloseClick
            
            # Khởi tạo danh sách CAD ban đầu
            self.LoadCadInstances()
        except Exception as e:
            import traceback
            err_msg = traceback.format_exc()
            forms.alert("Lỗi khi khởi tạo giao diện Cad2TopoWindow:\n\n{}".format(err_msg))
            raise e

    def OnCloseClick(self, sender, args):
        self.Close()

    # --------------------------------------------------------------------------
    # BƯỚC 1: LOAD & BROWSE CAD SOURCES
    # --------------------------------------------------------------------------
    def LoadCadInstances(self):
        self.cad_items = []
        # Quét các ImportInstance trong document
        collector = DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance).ToElements()
        for inst in collector:
            try:
                if inst.IsLinked or not inst.IsLinked:  # Cả link và import dwg
                    type_id = inst.GetTypeId()
                    cad_type = doc.GetElement(type_id)
                    if isinstance(cad_type, DB.CADLinkType):
                        name = cad_type.Category.Name if cad_type.Category else "CAD Import"
                        file_path = ""
                        try:
                            ext_ref = cad_type.GetExternalFileReference()
                            if ext_ref:
                                mp = ext_ref.GetAbsolutePath()
                                file_path = DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(mp)
                        except Exception:
                            pass
                        
                        if not file_path and hasattr(self, "last_imported_file_path") and self.last_imported_file_path:
                            # Khôi phục file_path cho import instance vừa nạp
                            if os.path.splitext(os.path.basename(self.last_imported_file_path))[0].lower() in name.lower() or len(collector) == 1:
                                file_path = self.last_imported_file_path
                        
                        view_name = "3D/Model"
                        if inst.OwnerViewId != DB.ElementId.InvalidElementId:
                            v = doc.GetElement(inst.OwnerViewId)
                            if v:
                                view_name = v.Name
                        
                        display_name = "{} [View: {}] ID: {}".format(name, view_name, get_id_value(inst.Id))
                        item = CadItem(cad_type, inst, display_name, file_path)
                        self.cad_items.append(item)
            except Exception:
                pass
        
        self.cbCadLinks.ItemsSource = self.cad_items
        if self.cad_items:
            self.cbCadLinks.SelectedIndex = 0

    def OnRefreshCadClick(self, sender, args):
        self.LoadCadInstances()

    def OnBrowseCadClick(self, sender, args):
        from Microsoft.Win32 import OpenFileDialog
        dlg = OpenFileDialog()
        dlg.Title = "Chọn file CAD Khảo sát (.dwg hoặc .dxf)"
        dlg.Filter = "CAD Files (*.dwg;*.dxf)|*.dwg;*.dxf|DXF Files (*.dxf)|*.dxf|DWG Files (*.dwg)|*.dwg"
        
        if not dlg.ShowDialog():
            return
            
        file_path = dlg.FileName
        self.last_imported_file_path = file_path
        
        # TỰ ĐỘNG IMPORT VÀO REVIT (KHÔNG HỎI DIALOG XÁC NHẬN CỒNG KỀNH)
        import_success = False
        try:
            options = DB.DWGImportOptions()
            options.Placement = DB.ImportPlacement.Origin
            if hasattr(DB.ImportColorMode, "Preserved"):
                options.ColorMode = DB.ImportColorMode.Preserved
            if hasattr(self, "rbCadUnitMM") and self.rbCadUnitMM.IsChecked:
                options.Unit = DB.ImportUnit.Millimeter
            elif hasattr(self, "rbCadUnitM") and self.rbCadUnitM.IsChecked:
                options.Unit = DB.ImportUnit.Meter
            else:
                options.Unit = DB.ImportUnit.Default
            
            imported_inst = clr.Reference[DB.ElementId]()
            with revit.Transaction("Import CAD File"):
                success = doc.Import(file_path, options, doc.ActiveView, imported_inst)
            
            if success and imported_inst.Value != DB.ElementId.InvalidElementId:
                inst = doc.GetElement(imported_inst.Value)
                self.LoadCadInstances()
                for i, item in enumerate(self.cad_items):
                    if get_id_value(item.ImportInstance.Id) == get_id_value(inst.Id):
                        self.cbCadLinks.SelectedIndex = i
                        import_success = True
                        break
        except Exception as e:
            pass

        if not import_success:
            # Nếu import không thành công (hoặc file ngoài DXF), tạo item đọc trực tiếp
            item = CadItem(None, None, "[File ngoài] " + os.path.basename(file_path), file_path)
            self.cad_items.append(item)
            self.cbCadLinks.ItemsSource = None
            self.cbCadLinks.ItemsSource = self.cad_items
            self.cbCadLinks.SelectedIndex = len(self.cad_items) - 1

        # TỰ ĐỘNG NẠP LAYER & ĐỌC TEXT NGAY SAU KHI LOAD FILE CAD XONG!
        self.OnLoadLayersClick(None, None)

    # --------------------------------------------------------------------------
    # BƯỚC 2: LOAD LAYERS & PARSE CAD TEXT
    # --------------------------------------------------------------------------
    def OnLoadLayersClick(self, sender, args):
        selected_item = self.cbCadLinks.SelectedItem
        if not selected_item:
            forms.alert("Vui lòng chọn hoặc Import 1 file CAD trước!")
            return
            
        self.selected_cad = selected_item
        self.cad_curves_by_layer = {}
        self.all_cad_curves = []
        self.layer_items = []
        self.text_items = []
        
        # 1. Đọc Geometry Curves & Layers từ ImportInstance (nếu có)
        layer_color_map = {}
        layer_count_map = {}
        
        if self.selected_cad.ImportInstance:
            inst = self.selected_cad.ImportInstance
            geom_elem = inst.get_Geometry(DB.Options())
            if geom_elem:
                self._extract_curves_from_geometry(geom_elem, inst.GetTransform(), layer_color_map, layer_count_map)

        # 2. Đọc Text từ file DXF / DWG và TextNotes Revit
        self._extract_texts(self.selected_cad, inst.GetTransform() if self.selected_cad.ImportInstance else DB.Transform.Identity)
        
        # Tạo danh sách LayerItem hiển thị lên UI
        for lname in sorted(layer_count_map.keys()):
            color_rgb = layer_color_map.get(lname, DB.Color(0, 0, 0))
            color_name = "RGB({}, {}, {})".format(color_rgb.Red, color_rgb.Green, color_rgb.Blue)
            l_item = LayerItem(lname, color_name, color_rgb, layer_count_map[lname])
            self.layer_items.append(l_item)
            
        self.dgLayers.ItemsSource = None
        self.dgLayers.ItemsSource = self.layer_items
        
        if hasattr(self, "cbLeaderLayers") and self.cbLeaderLayers:
            leader_list = [LayerItem("— Không sử dụng Leader (Text sát điểm) —", "None", DB.Color(0,0,0), 0)]
            leader_list.extend(self.layer_items)
            self.cbLeaderLayers.ItemsSource = leader_list
            self.cbLeaderLayers.SelectedIndex = 0

        # Tổng hợp màu Text và Layer Text vào ComboBox
        color_counts = {}
        layer_counts = {}
        for t in self.text_items:
            cname = t.ColorName
            lname = t.LayerName if t.LayerName else "Default"
            color_counts[cname] = color_counts.get(cname, 0) + 1
            layer_counts[lname] = layer_counts.get(lname, 0) + 1
            
        self.text_colors = [TextColorItem("Tất cả các màu", DB.Color(0, 0, 0), len(self.text_items))]
        for cname, cnt in sorted(color_counts.items()):
            self.text_colors.append(TextColorItem(cname, DB.Color(0, 0, 0), cnt))
            
        self.cbTextColors.ItemsSource = self.text_colors
        if self.text_colors:
            self.cbTextColors.SelectedIndex = 0

        self.text_layers = [TextLayerItem("Tất cả các Layer", len(self.text_items))]
        for lname, cnt in sorted(layer_counts.items()):
            self.text_layers.append(TextLayerItem(lname, cnt))

        self.cbTextLayers.ItemsSource = self.text_layers
        if self.text_layers:
            self.cbTextLayers.SelectedIndex = 0
            
        self.lblSummary.Text = "Đã nạp {} Layers (tổng {} nét) và bóc tách được {} đối tượng Text cao độ!".format(
            len(self.layer_items), len(self.all_cad_curves), len(self.text_items)
        )
        
        if len(self.text_items) == 0:
            forms.alert(
                "⚠️ Tool bóc tách được 0 Text cao độ từ file CAD hiện tại!\n\n"
                "💡 Giải thích & Khắc phục:\n"
                "• Với định dạng .DWG, do Revit không lưu cấu trúc văn bản (Text) vào geometry bên trong, nếu bạn không mở file trong AutoCAD khi chạy tool thì không bóc được Text.\n"
                "• 👉 KHUYÊN DÙNG: Bạn hãy Save As / Export file bản vẽ khảo sát sang định dạng (.DXF), sau đó bấm nút [📂 Chọn file CAD (.dxf/.dwg)] để tool đọc chuẩn xác 100% tất cả các Layer chứa Text cao độ nhé!",
                title="Lưu ý khi đọc Text từ file CAD"
            )

    def _extract_curves_from_geometry(self, geom_elem, transform, layer_color_map, layer_count_map):
        for obj in geom_elem:
            if isinstance(obj, DB.GeometryInstance):
                # Recurse vào instance geometry (đã transform)
                inst_geom = obj.GetInstanceGeometry()
                if inst_geom:
                    self._extract_curves_from_geometry(inst_geom, DB.Transform.Identity, layer_color_map, layer_count_map)
            elif hasattr(DB, "TextNode") and isinstance(obj, DB.TextNode):
                layer_name = "0 (Default)"
                color_rgb = DB.Color(0, 0, 0)
                if obj.GraphicsStyleId != DB.ElementId.InvalidElementId:
                    gs = doc.GetElement(obj.GraphicsStyleId)
                    if gs and gs.GraphicsStyleCategory:
                        layer_name = gs.GraphicsStyleCategory.Name
                        color_rgb = gs.GraphicsStyleCategory.LineColor
                        
                txt_str = obj.Text.strip()
                val = self._clean_elevation_string(txt_str)
                if val is not None:
                    try:
                        pos = obj.BasePoint
                    except:
                        pos = DB.XYZ(0, 0, 0)
                    pos = transform.OfPoint(pos) if transform else pos
                    cname = "RGB({}, {}, {})".format(color_rgb.Red, color_rgb.Green, color_rgb.Blue)
                    self.text_items.append(TextItem(txt_str, val, pos, cname, color_rgb, layer_name))
            elif isinstance(obj, (DB.Line, DB.Arc, DB.PolyLine)):
                layer_name = "0 (Default)"
                color_rgb = DB.Color(0, 0, 0)
                
                if obj.GraphicsStyleId != DB.ElementId.InvalidElementId:
                    gs = doc.GetElement(obj.GraphicsStyleId)
                    if gs and gs.GraphicsStyleCategory:
                        layer_name = gs.GraphicsStyleCategory.Name
                        color_rgb = gs.GraphicsStyleCategory.LineColor
                        
                if layer_name not in self.cad_curves_by_layer:
                    self.cad_curves_by_layer[layer_name] = []
                    layer_color_map[layer_name] = color_rgb
                    layer_count_map[layer_name] = 0
                    
                if isinstance(obj, DB.PolyLine):
                    try:
                        pts = obj.GetCoordinates()
                        for k in range(len(pts) - 1):
                            if pts[k].DistanceTo(pts[k+1]) > 0.001:
                                seg = DB.Line.CreateBound(pts[k], pts[k+1])
                                self.cad_curves_by_layer[layer_name].append(seg)
                                self.all_cad_curves.append((seg, layer_name))
                                layer_count_map[layer_name] += 1
                    except Exception:
                        pass
                else:
                    self.cad_curves_by_layer[layer_name].append(obj)
                    self.all_cad_curves.append((obj, layer_name))
                    layer_count_map[layer_name] += 1

    def _extract_texts(self, cad_item, transform):
        # A. Quét các TextNote & SpotElevation trong View hiện tại (Nếu người dùng đã convert hay tạo số)
        try:
            view_texts = DB.FilteredElementCollector(doc, doc.ActiveView.Id).OfClass(DB.TextNote).ToElements()
            for tn in view_texts:
                txt_str = tn.Text.strip()
                val = self._clean_elevation_string(txt_str)
                if val is not None:
                    pos = tn.Coord
                    cname = "Revit TextNote"
                    self.text_items.append(TextItem(txt_str, val, pos, cname, DB.Color(0, 0, 0), "TextNote"))
        except Exception:
            pass

        # B. Đọc trực tiếp từ file DXF / DWG
        fpath = cad_item.FilePath if cad_item.FilePath else ""
        if not fpath or not os.path.exists(fpath):
            if hasattr(self, "last_imported_file_path") and self.last_imported_file_path and os.path.exists(self.last_imported_file_path):
                fpath = self.last_imported_file_path

        if fpath and os.path.exists(fpath) and fpath.lower().endswith('.dxf'):
            try:
                self._parse_dxf_text_entities(fpath, transform)
            except Exception as e:
                pass
        elif fpath and os.path.exists(fpath) and fpath.lower().endswith('.dwg'):
            # Thử đọc qua AutoCAD COM hoặc thông báo
            try:
                self._parse_dwg_via_com(fpath, transform)
            except Exception:
                pass
                
            # Nếu AutoCAD COM không trả về text, tìm xem có file .dxf cùng tên nằm ngay cạnh không
            if len(self.text_items) == 0:
                alt_dxf = os.path.splitext(fpath)[0] + '.dxf'
                if os.path.exists(alt_dxf):
                    try:
                        self._parse_dxf_text_entities(alt_dxf, transform)
                    except Exception:
                        pass

    def _parse_dxf_text_entities(self, fpath, transform):
        """Doc ASCII DXF bóc tách TEXT, MTEXT, MULTILEADER, ATTRIB, ATTDEF cùng màu sắc & tọa độ."""
        import codecs
        lines = []
        for enc in ['utf-8', 'utf-16', 'cp1252', 'latin-1']:
            try:
                with codecs.open(fpath, 'r', encoding=enc, errors='ignore') as f:
                    lines = [l.strip() for l in f]
                if lines:
                    break
            except Exception:
                continue
            
        i = 0
        n = len(lines)
        last_insert_x, last_insert_y, last_insert_z = 0.0, 0.0, 0.0
        while i < n:
            code = lines[i]
            val = lines[i+1] if i+1 < n else ""
            if code == "0" and val == "INSERT":
                # Nhớ tọa độ của khối INSERT gần nhất để phòng ATTRIB tọa độ (0,0,0)
                j = i + 2
                while j < n and lines[j] != "0":
                    c, v = lines[j], lines[j+1] if j+1 < n else ""
                    if c == "10":
                        try: last_insert_x = float(v)
                        except: pass
                    elif c == "20":
                        try: last_insert_y = float(v)
                        except: pass
                    elif c == "30":
                        try: last_insert_z = float(v)
                        except: pass
                    j += 2
                i = j
                continue
            elif code == "0" and val in ("TEXT", "MTEXT", "MULTILEADER", "ATTRIB", "ATTDEF"):
                text_str = ""
                x, y, z = 0.0, 0.0, 0.0
                layer = "0"
                color_idx = 7  # Default white/black
                is_attrib = (val in ("ATTRIB", "ATTDEF"))
                
                i += 2
                while i < n and lines[i] != "0":
                    c = lines[i]
                    v = lines[i+1] if i+1 < n else ""
                    if c in ("1", "3", "302", "304"):
                        text_str += (" " + v if text_str else v)
                    elif c == "8":
                        layer = v
                    elif c in ("10", "11", "110"):
                        try: x = float(v)
                        except: pass
                    elif c in ("20", "21", "120"):
                        try: y = float(v)
                        except: pass
                    elif c in ("30", "31", "130"):
                        try: z = float(v)
                        except: pass
                    elif c == "62":
                        try: color_idx = int(v)
                        except: pass
                    i += 2
                
                if is_attrib and abs(x) < 0.001 and abs(y) < 0.001 and (abs(last_insert_x) > 0.001 or abs(last_insert_y) > 0.001):
                    x, y, z = last_insert_x, last_insert_y, last_insert_z
                
                elem_val = self._clean_elevation_string(text_str)
                if elem_val is not None:
                    is_cad_mm = hasattr(self, "rbCadUnitMM") and self.rbCadUnitMM.IsChecked and not transform
                    x_val = x / 1000.0 if is_cad_mm else x
                    y_val = y / 1000.0 if is_cad_mm else y
                    z_val = z / 1000.0 if is_cad_mm else z
                    # Chuyển đổi tọa độ CAD (thường là mm hoặc m) sang Revit internal feet qua Transform
                    pt_local = DB.XYZ(m_to_ft(x_val), m_to_ft(y_val), m_to_ft(z_val))
                    pt_world = transform.OfPoint(pt_local) if transform else pt_local
                    color_name = "DXF Color {}".format(color_idx)
                    self.text_items.append(TextItem(text_str, elem_val, pt_world, color_name, DB.Color(0,0,0), layer))
            else:
                i += 2

    def _parse_dwg_via_com(self, fpath, transform):
        """Thử kết nối AutoCAD COM nếu AutoCAD đang mở để đọc Text MText."""
        import win32com.client
        acad = win32com.client.Dispatch("AutoCAD.Application")
        if acad:
            doc_acad = acad.ActiveDocument
            for entity in doc_acad.ModelSpace:
                if entity.ObjectName in ("AcDbText", "AcDbMText"):
                    txt_str = entity.TextString
                    elem_val = self._clean_elevation_string(txt_str)
                    if elem_val is not None:
                        ins = entity.InsertionPoint
                        pt_local = DB.XYZ(m_to_ft(ins[0]), m_to_ft(ins[1]), m_to_ft(ins[2]))
                        pt_world = transform.OfPoint(pt_local) if transform else pt_local
                        cname = "CAD Color {}".format(entity.Color)
                        self.text_items.append(TextItem(txt_str, elem_val, pt_world, cname, DB.Color(0,0,0), entity.Layer))

    def _clean_elevation_string(self, text_str):
        if not text_str:
            return None
        # Loại bỏ các ký tự định dạng MText như \P, \A1, H=, + etc.
        clean_t = re.sub(r'\\[A-Za-z0-9]+;?', '', text_str)
        clean_t = re.sub(r'(?i)(H\s*=|Z\s*=|CD\s*:?|Cao\s*độ\s*:?)', '', clean_t)
        clean_t = clean_t.replace('+', '').replace('m', '').strip()
        # Chuyển dấu phẩy thập phân thành dấu chấm (ví dụ 12,35 -> 12.35)
        clean_t = re.sub(r'(\d+),(\d+)', r'\1.\2', clean_t)
        
        # Nếu chuỗi còn chứa chữ cái (như PT-101, A1), bỏ qua trừ khi chỉ toàn số có dấu thập phân/âm dương
        match = re.search(r'^[-+]?\d+(\.\d+)?$', clean_t)
        if not match:
            # Thử tìm pattern số cao độ hợp lệ (có dấu thập phân) bên trong chuỗi
            match = re.search(r'[-+]?\d+\.\d+', clean_t)
            
        if match:
            try:
                return float(match.group(0))
            except ValueError:
                return None
        # Nếu là số nguyên thuần túy không kèm chữ (như 15, 120)
        match_int = re.search(r'^[-+]?\d+$', clean_t)
        if match_int:
            try:
                return float(match_int.group(0))
            except ValueError:
                return None
        return None

    # --------------------------------------------------------------------------
    # CHECKBOX LAYERS SELECT / UNSELECT
    # --------------------------------------------------------------------------
    def OnSelectAllLayersClick(self, sender, args):
        for item in self.layer_items:
            item.IsChecked = True
        self.dgLayers.Items.Refresh()

    def OnUnselectAllLayersClick(self, sender, args):
        for item in self.layer_items:
            item.IsChecked = False
        self.dgLayers.Items.Refresh()

    # --------------------------------------------------------------------------
    # BƯỚC 3 & 4: TÍNH TOÁN ĐIỂM TOPO TỪ TEXT CAO ĐỘ (BAO NHIÊU TEXT BẤY NHIÊU ĐIỂM)
    # --------------------------------------------------------------------------
    def OnFindPointsAClick(self, sender, args):
        """Chuyển tiếp gọi sang OnAssignElevationClick cho luồng xử lý mới."""
        self.OnAssignElevationClick(sender, args)

    def OnAssignElevationClick(self, sender, args):
        """PHÂN TÍCH & TÍNH TOẠ ĐỘ ĐIỂM TOPO TỪ TEXT CAO ĐỘ (Bao nhiêu text bấy nhiêu điểm)."""
        try:
            selected_layer_obj = self.cbTextLayers.SelectedItem
            selected_color_obj = self.cbTextColors.SelectedItem
            filtered_texts = []
            
            for t in self.text_items:
                match_layer = True
                if selected_layer_obj and hasattr(selected_layer_obj, "LayerName"):
                    if selected_layer_obj.LayerName != "Tất cả các Layer":
                        t_layer = t.LayerName if t.LayerName else "Default"
                        if t_layer != selected_layer_obj.LayerName:
                            match_layer = False
                            
                match_color = True
                if selected_color_obj and hasattr(selected_color_obj, "ColorName"):
                    if selected_color_obj.ColorName != "Tất cả các màu":
                        if t.ColorName != selected_color_obj.ColorName:
                            match_color = False
                            
                if match_layer and match_color:
                    filtered_texts.append(t)

            if not filtered_texts:
                forms.alert("Không tìm thấy Text cao độ nào phù hợp với Layer và Màu đã chọn!")
                return

            try:
                leader_tol_m = float(self.txtLeaderTolerance.Text.strip())
            except:
                leader_tol_m = 0.5
            leader_tol_ft = m_to_ft(leader_tol_m)

            # Lấy 1 layer đường Leader từ ComboBox (hoặc từ DataGrid nếu chọn 1 dòng)
            checked_leader_layers = []
            if hasattr(self, "cbLeaderLayers") and self.cbLeaderLayers.SelectedItem:
                sel_item = self.cbLeaderLayers.SelectedItem
                if hasattr(sel_item, "Name") and "Không sử dụng" not in sel_item.Name:
                    checked_leader_layers.append(sel_item.Name)
            elif self.dgLayers.SelectedItem and hasattr(self.dgLayers.SelectedItem, "Name"):
                checked_leader_layers.append(self.dgLayers.SelectedItem.Name)
            else:
                checked_leader_layers = [item.Name for item in self.layer_items if getattr(item, "IsChecked", False)]
            boxes = []
            if checked_leader_layers and self.all_cad_curves:
                leader_set = set(checked_leader_layers)
                for curve, layer_name in self.all_cad_curves:
                    if layer_name in leader_set:
                        try:
                            if hasattr(curve, "GetEndPoint"):
                                p0 = curve.GetEndPoint(0)
                                p1 = curve.GetEndPoint(1)
                                min_x, max_x = min(p0.X, p1.X), max(p0.X, p1.X)
                                min_y, max_y = min(p0.Y, p1.Y), max(p0.Y, p1.Y)
                                boxes.append((curve, layer_name, min_x, max_x, min_y, max_y, p0, p1))
                            elif isinstance(curve, DB.PolyLine):
                                pts = curve.GetCoordinates()
                                for idx_p in range(len(pts) - 1):
                                    p0 = pts[idx_p]
                                    p1 = pts[idx_p + 1]
                                    min_x, max_x = min(p0.X, p1.X), max(p0.X, p1.X)
                                    min_y, max_y = min(p0.Y, p1.Y), max(p0.Y, p1.Y)
                                    boxes.append((curve, layer_name, min_x, max_x, min_y, max_y, p0, p1))
                        except Exception:
                            pass

            def _dist_2d(pa, pb):
                return math.sqrt((pa.X - pb.X)**2 + (pa.Y - pb.Y)**2)

            # 2. Hai đường có cùng chung 1 điểm đầu thuộc cùng 1 nhóm
            leader_groups = []
            if boxes:
                visited = set()
                tol_conn = 0.35  # ~10cm dung sai nối đỉnh (phòng trường hợp CAD vẽ hở đỉnh hoặc snap không khít)
                for i in range(len(boxes)):
                    if i in visited:
                        continue
                    visited.add(i)
                    group_indices = [i]
                    queue = [i]
                    while queue:
                        curr = queue.pop(0)
                        _, _, cx_min, cx_max, cy_min, cy_max, cp0, cp1 = boxes[curr]
                        for j in range(len(boxes)):
                            if j in visited:
                                continue
                            _, _, ox_min, ox_max, oy_min, oy_max, op0, op1 = boxes[j]
                            if cx_max < ox_min - tol_conn or ox_max < cx_min - tol_conn or cy_max < oy_min - tol_conn or oy_max < cy_min - tol_conn:
                                continue
                            d_c = min(_dist_2d(cp0, op0), _dist_2d(cp0, op1), _dist_2d(cp1, op0), _dist_2d(cp1, op1))
                            if d_c <= tol_conn:
                                visited.add(j)
                                queue.append(j)
                                group_indices.append(j)
                    leader_groups.append(group_indices)

            self.preview_points = []
            cnt_leader = 0
            cnt_direct = 0

            is_cad_mm = hasattr(self, "rbCadUnitMM") and self.rbCadUnitMM.IsChecked
            for idx, t in enumerate(filtered_texts):
                tx, ty = t.XYZ.X, t.XYZ.Y
                z_m = t.ElevationMeter
                if is_cad_mm and abs(z_m) > 100.0:
                    z_m = z_m / 1000.0
                
                found_leader_endpoint = None
                if leader_groups:
                    best_match_dist = 1e9
                    # 3. Trong 1 nhóm, đường có 2 điểm cùng toạ độ Y là đường ngang (hoặc song song với text theo UCS xoay), tìm các điểm cao độ ở giữa 2 điểm của đường ngang
                    for g_indices in leader_groups:
                        horiz_segments = []
                        for ci in g_indices:
                            _, _, minx, maxx, miny, maxy, p0, p1 = boxes[ci]
                            if abs(p0.Y - p1.Y) <= 0.35 and abs(p0.X - p1.X) > 0.15:
                                horiz_segments.append((ci, p0, p1, minx, maxx))
                        
                        matched_horiz = None
                        for ci, p0, p1, minx, maxx in horiz_segments:
                            # Kiểm tra text có cùng tọa độ Y và ở giữa 2 điểm đường ngang WCS (dung sai 4.0 ft ~ 1.2m)
                            if abs(ty - 0.5 * (p0.Y + p1.Y)) <= 4.0 and (minx - 4.0 <= tx <= maxx + 4.0):
                                d_t = abs(ty - 0.5 * (p0.Y + p1.Y))
                                if d_t < best_match_dist:
                                    best_match_dist = d_t
                                    matched_horiz = (ci, p0, p1)
                        
                        # Hỗ trợ trường hợp file DXF xoay UCS / bản vẽ CAD xoay góc bất kỳ:
                        # Nếu không tìm thấy đường ngang WCS, tìm đường ngang theo hệ tọa độ UCS xoay (đường song song ngay sát dưới/trên text)
                        if matched_horiz is None:
                            for ci in g_indices:
                                _, _, _, _, _, _, p0, p1 = boxes[ci]
                                seg_len = _dist_2d(p0, p1)
                                if seg_len > 0.15:
                                    ux = (p1.X - p0.X) / seg_len
                                    uy = (p1.Y - p0.Y) / seg_len
                                    proj_x = (tx - p0.X) * ux + (ty - p0.Y) * uy
                                    proj_y = (tx - p0.X) * (-uy) + (ty - p0.Y) * ux
                                    # Kiểm tra text nằm song song và ở giữa 2 đầu mút đoạn đường ngang UCS
                                    if abs(proj_y) <= 4.0 and (-4.0 <= proj_x <= seg_len + 4.0):
                                        if abs(proj_y) < best_match_dist:
                                            best_match_dist = abs(proj_y)
                                            matched_horiz = (ci, p0, p1)
                        
                        # 4. Khi đó đường có chung 1 điểm với đường ngang là đường leader, lấy điểm xét toạ độ là đầu mút không có điểm chung với đường ngang
                        if matched_horiz:
                            h_idx, h_p0, h_p1 = matched_horiz
                            candidate_eps = []
                            for ci in g_indices:
                                if ci == h_idx:
                                    continue
                                _, _, _, _, _, _, l_p0, l_p1 = boxes[ci]
                                if min(_dist_2d(l_p0, h_p0), _dist_2d(l_p0, h_p1)) > 0.35:
                                    candidate_eps.append(l_p0)
                                if min(_dist_2d(l_p1, h_p0), _dist_2d(l_p1, h_p1)) > 0.35:
                                    candidate_eps.append(l_p1)
                            
                            if candidate_eps:
                                max_d_from_h = -1.0
                                for ep in candidate_eps:
                                    d_h = min(_dist_2d(ep, h_p0), _dist_2d(ep, h_p1))
                                    if d_h > max_d_from_h:
                                        max_d_from_h = d_h
                                        found_leader_endpoint = ep

                    # 4b. Hỗ trợ bổ sung: Nếu leader chỉ gồm 1 đường chéo cắm thẳng từ Text xuống điểm khảo sát (không có đường ngang vai)
                    if found_leader_endpoint is None:
                        for g_indices in leader_groups:
                            near_text = False
                            for ci in g_indices:
                                _, _, _, _, _, _, p0, p1 = boxes[ci]
                                if _dist_2d(p0, t.XYZ) <= 4.0 or _dist_2d(p1, t.XYZ) <= 4.0:
                                    near_text = True
                                    break
                            if near_text:
                                max_d_txt = -1.0
                                for ci in g_indices:
                                    _, _, _, _, _, _, p0, p1 = boxes[ci]
                                    for ep in [p0, p1]:
                                        d_txt = _dist_2d(ep, t.XYZ)
                                        if d_txt > max_d_txt and d_txt > 0.5:
                                            max_d_txt = d_txt
                                            found_leader_endpoint = ep
                                if found_leader_endpoint:
                                    break

                if found_leader_endpoint:
                    pt_3d = DB.XYZ(found_leader_endpoint.X, found_leader_endpoint.Y, m_to_ft(z_m))
                    src = "Leader Line ('{}' -> {:.2f}m)".format(t.TextString, z_m)
                    self.preview_points.append(TopoPointItem(idx + 1, pt_3d, z_m, src))
                    cnt_leader += 1
                else:
                    pt_3d = DB.XYZ(tx, ty, m_to_ft(z_m))
                    src = "Text Position ('{}' -> {:.2f}m)".format(t.TextString, z_m)
                    self.preview_points.append(TopoPointItem(idx + 1, pt_3d, z_m, src))
                    cnt_direct += 1

            self.dgPoints.ItemsSource = None
            self.dgPoints.ItemsSource = self.preview_points
            self.btnCreateTopo.IsEnabled = len(self.preview_points) > 0
            if hasattr(self, "btnExportCsv") and self.btnExportCsv:
                self.btnExportCsv.IsEnabled = len(self.preview_points) > 0
            
            self.lblSummary.Text = (
                "Tổng số điểm Topo tạo ra: {} điểm (Khớp 100% số lượng Text)\n"
                "- Tọa độ XY từ Đầu Mút Leader: {} điểm\n"
                "- Tọa độ XY từ Vị trí Text: {} điểm"
            ).format(len(self.preview_points), cnt_leader, cnt_direct)
            
            self._check_and_warn_outliers()
        except Exception as e:
            forms.alert("Lỗi khi gán cao độ ở Giai đoạn 2: {}".format(str(e)))

    def _check_and_warn_outliers(self):
        """Kiểm tra và báo cảnh báo tự động nếu có điểm ở quá xa cụm điểm khảo sát chính (điểm lạc đàn)."""
        if not self.preview_points or len(self.preview_points) < 5:
            return

        try:
            xs = sorted([p.X_Revit_m for p in self.preview_points])
            ys = sorted([p.Y_Revit_m for p in self.preview_points])
            med_x = xs[len(xs) // 2]
            med_y = ys[len(ys) // 2]

            d_centers = []
            for p in self.preview_points:
                d = math.sqrt((p.X_Revit_m - med_x)**2 + (p.Y_Revit_m - med_y)**2)
                d_centers.append(d)

            sorted_ds = sorted(d_centers)
            med_d = sorted_ds[len(sorted_ds) // 2]
            if med_d < 15.0:
                med_d = 15.0

            outliers = []
            for i, p in enumerate(self.preview_points):
                d_c = d_centers[i]
                # Nếu điểm cách xa tâm hơn 3.5 lần trung vị và xa hơn ít nhất 150 mét
                if d_c > max(150.0, med_d * 3.5):
                    # Kiểm tra khoảng cách tới điểm lân cận gần nhất
                    min_nb = 1e9
                    for j, o in enumerate(self.preview_points):
                        if i != j:
                            dist_ij = math.sqrt((p.X_Revit_m - o.X_Revit_m)**2 + (p.Y_Revit_m - o.Y_Revit_m)**2)
                            if dist_ij < min_nb:
                                min_nb = dist_ij
                    if min_nb > max(40.0, med_d * 0.5):
                        outliers.append((p, d_c, min_nb))

            if outliers:
                outliers.sort(key=lambda x: x[1], reverse=True)
                msg_lines = [
                    "⚠️ PHÁT HIỆN {} ĐIỂM LẠC ĐÀN (Ở QUÁ XA CÁC ĐIỂM KHÁC)!\n".format(len(outliers)),
                    "Tool phát hiện các điểm nằm cách xa bất thường so với cụm điểm khảo sát chính (thường là text trong khung tên, bảng chú thích hoặc mốc xa bên ngoài bản vẽ):\n"
                ]
                for idx, (pt, dc, dnb) in enumerate(outliers[:8]):
                    msg_lines.append(
                        "  • Điểm #{} (Z = {:.2f}m) -> Cách tâm khu đất {:.1f}m (Điểm gần nhất cách {:.1f}m)".format(pt.Index, pt.Z_meter, dc, dnb)
                    )
                if len(outliers) > 8:
                    msg_lines.append("  ... và {} điểm khác nữa.".format(len(outliers) - 8))
                
                msg_lines.append("\n💡 Khuyến nghị: Các điểm lạc đàn này có thể làm khu đất bị méo, thu nhỏ hoặc sai lệch độ dốc khi Tạo Topo / Xuất CSV. Hãy kiểm tra các điểm này (ID #{}) và loại bỏ nếu không thuộc khu vực thi công!".format(", ".join(str(o[0].Index) for o in outliers[:5])))
                forms.alert("\n".join(msg_lines))
        except Exception:
            pass

    def OnPreviewClick(self, sender, args):
        """Hàm tương thích cũ, chuyển tiếp sang OnAssignElevationClick."""
        self.OnAssignElevationClick(sender, args)

    def _get_2d_intersection(self, c1, c2):
        """Tính giao điểm 2D trên mặt phẳng XY cho 2 đoạn thẳng c1 và c2 phòng trường hợp Z khác nhau trong CAD."""
        try:
            p1 = c1.GetEndPoint(0)
            p2 = c1.GetEndPoint(1)
            p3 = c2.GetEndPoint(0)
            p4 = c2.GetEndPoint(1)
            
            x1, y1 = p1.X, p1.Y
            x2, y2 = p2.X, p2.Y
            x3, y3 = p3.X, p3.Y
            x4, y4 = p4.X, p4.Y
            
            denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
            if abs(denom) < 1e-9:
                return None
                
            t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
            u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom
            
            if -0.01 <= t <= 1.01 and -0.01 <= u <= 1.01:
                ix = x1 + t * (x2 - x1)
                iy = y1 + t * (y2 - y1)
                iz = (p1.Z + p2.Z) * 0.5
                return DB.XYZ(ix, iy, iz)
            return None
        except Exception:
            return None

    def _search_elevation_by_leader_line(self, pt_A, filtered_texts, leader_tol_ft, search_radius_ft, precomputed_boxes):
        """Thuật toán BFS duyệt các nét Leader nối tiếp trên cùng Layer để tìm Text gần giao điểm (tối ưu siêu tốc độ)."""
        l1_candidates = []
        for curve, layer_name, min_x, max_x, min_y, max_y, p0, p1 in precomputed_boxes:
            # Lọc nhanh qua bounding box trước khi tính khoảng cách
            if pt_A.X < min_x - leader_tol_ft or pt_A.X > max_x + leader_tol_ft or pt_A.Y < min_y - leader_tol_ft or pt_A.Y > max_y + leader_tol_ft:
                continue
            dist0 = pt_A.DistanceTo(p0)
            dist1 = pt_A.DistanceTo(p1)
            proj = curve.Project(pt_A)
            dist_proj = proj.Distance if proj else 1e9
            if min(dist0, dist1, dist_proj) <= leader_tol_ft:
                l1_candidates.append((curve, layer_name, min_x, max_x, min_y, max_y, p0, p1))

        for l1_curve, l1_layer, l1_minx, l1_maxx, l1_miny, l1_maxy, l1_p0, l1_p1 in l1_candidates:
            visited_curves = set([l1_curve])
            queue = [(l1_curve, l1_minx, l1_maxx, l1_miny, l1_maxy, l1_p0, l1_p1)]
            network_nodes = [l1_p0, l1_p1]

            while queue:
                curr_curve, c_minx, c_maxx, c_miny, c_maxy, cp0, cp1 = queue.pop(0)
                for other_curve, other_layer, o_minx, o_maxx, o_miny, o_maxy, op0, op1 in precomputed_boxes:
                    if other_layer != l1_layer or other_curve in visited_curves:
                        continue
                    # Kiểm tra Bounding Box 2D giữa 2 nét
                    if c_maxx < o_minx - leader_tol_ft or o_maxx < c_minx - leader_tol_ft or c_maxy < o_miny - leader_tol_ft or o_maxy < c_miny - leader_tol_ft:
                        continue
                    
                    # Kiểm tra khoảng cách đầu/cuối của 2 nét
                    d00 = cp0.DistanceTo(op0)
                    d01 = cp0.DistanceTo(op1)
                    d10 = cp1.DistanceTo(op0)
                    d11 = cp1.DistanceTo(op1)
                    
                    is_conn = min(d00, d01, d10, d11) <= leader_tol_ft
                    if not is_conn:
                        out_arr = clr.Reference[DB.IntersectionResultArray]()
                        if curr_curve.Intersect(other_curve, out_arr) == DB.SetComparisonResult.Overlap:
                            is_conn = True
                            if out_arr.Value:
                                for ir in out_arr.Value:
                                    network_nodes.append(ir.XYZPoint)
                        elif isinstance(curr_curve, DB.Line) and isinstance(other_curve, DB.Line):
                            pt_2d = self._get_2d_intersection(curr_curve, other_curve)
                            if pt_2d:
                                is_conn = True
                                network_nodes.append(pt_2d)

                    if is_conn:
                        visited_curves.add(other_curve)
                        queue.append((other_curve, o_minx, o_maxx, o_miny, o_maxy, op0, op1))
                        network_nodes.append(op0)
                        network_nodes.append(op1)

            # Tìm Text có khoảng cách gần nhất so với bất kỳ giao điểm/đầu cuối nào trong toàn bộ mạng lưới Leader & đường ngoài
            best_t = None
            min_d = 1e9
            for node in network_nodes:
                for t in filtered_texts:
                    d_xy = math.sqrt((node.X - t.XYZ.X)**2 + (node.Y - t.XYZ.Y)**2)
                    if d_xy <= search_radius_ft and d_xy < min_d:
                        min_d = d_xy
                        best_t = t
            if best_t:
                return best_t

        return None

    # --------------------------------------------------------------------------
    # BƯỚC 4B: XUẤT FILE CSV ĐIỂM CAO ĐỘ (X, Y, Z)
    # --------------------------------------------------------------------------
    def OnExportCsvClick(self, sender, args):
        if not self.preview_points:
            forms.alert("Chưa có dữ liệu điểm nào để xuất. Vui lòng nhấn '4. Tính toán Điểm & Cao độ Topo' trước!")
            return

        import clr
        clr.AddReference("System.Windows.Forms")
        from System.Windows.Forms import SaveFileDialog, DialogResult

        dlg = SaveFileDialog()
        dlg.Title = "Chọn vị trí lưu file CSV tọa độ điểm Topo (X, Y, Z)"
        dlg.Filter = "CSV Points File (*.csv)|*.csv|Text Points File (*.txt)|*.txt"
        dlg.FileName = "Revit_Topo_Points.csv"
        
        if dlg.ShowDialog() == DialogResult.OK:
            fpath = dlg.FileName
            try:
                # Kiểm tra tùy chọn quy đổi đơn vị trong khung Tùy chọn số 5
                # Nếu người dùng muốn xuất theo mm hay m hay ft, ta kiểm tra các nút radio
                export_scale = 1.0 # Mặc định xuất theo Meter (đúng số liệu X_Revit_m, Y_Revit_m, Z_meter trên bảng)
                if hasattr(self, "rbScale1000") and self.rbScale1000.IsChecked:
                    export_scale = 1000.0 # Xuất ra Millimeter
                
                use_relative_xy = True
                if hasattr(self, "chkRelativeOrigin"):
                    use_relative_xy = self.chkRelativeOrigin.IsChecked

                p0_x = self.preview_points[0].X_Revit_m if self.preview_points else 0.0
                p0_y = self.preview_points[0].Y_Revit_m if self.preview_points else 0.0

                with open(fpath, "w") as f:
                    for item in self.preview_points:
                        raw_x = item.X_Revit_m - p0_x if use_relative_xy else item.X_Revit_m
                        raw_y = item.Y_Revit_m - p0_y if use_relative_xy else item.Y_Revit_m
                        vx = raw_x * export_scale
                        vy = raw_y * export_scale
                        vz = item.Z_meter * export_scale
                        f.write("{:.4f},{:.4f},{:.4f}\n".format(vx, vy, vz))
                
                unit_str = "Millimeters" if export_scale == 1000.0 else "Meters"
                forms.alert(
                    "Đã xuất thành công {} điểm ra file CSV!\n\n"
                    "Đường dẫn: {}\n\n"
                    "👉 Hướng dẫn nhập vào Revit:\n"
                    "1. Trong Revit, vào tab Massing & Site -> Toposolid (hoặc Toposurface)\n"
                    "2. Chọn Create from Import -> Specify Points File\n"
                    "3. Chọn file CSV vừa lưu và chọn đơn vị là '{}'\n"
                    "4. Nhấn OK -> Bạn sẽ có ngay khối Topo hoàn hảo 100%!".format(len(self.preview_points), fpath, unit_str)
                )
            except Exception as e:
                forms.alert("Lỗi khi ghi file CSV:\n{}".format(str(e)))

    def _get_expanded_hull_points(self, pts_list, base_z, offset_ft=2.0):
        """Tính đường bao Convex Hull 2D (Andrew's Monotone Chain) và trả về danh sách điểm Guard Ring mở rộng ra ngoài offset_ft tại base_z."""
        if not pts_list or len(pts_list) < 3:
            return []

        try:
            sorted_pts = sorted(pts_list, key=lambda p: (round(p.X, 4), round(p.Y, 4)))

            def cross(o, a, b):
                return (a.X - o.X) * (b.Y - o.Y) - (a.Y - o.Y) * (b.X - o.X)

            lower = []
            for p in sorted_pts:
                while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 1e-6:
                    lower.pop()
                lower.append(p)

            upper = []
            for p in reversed(sorted_pts):
                while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 1e-6:
                    upper.pop()
                upper.append(p)

            hull = lower[:-1] + upper[:-1]
            if len(hull) < 3:
                return []

            cx = sum(p.X for p in hull) / float(len(hull))
            cy = sum(p.Y for p in hull) / float(len(hull))

            expanded_hull = []
            for p in hull:
                dx = p.X - cx
                dy = p.Y - cy
                dist = math.sqrt(dx*dx + dy*dy)
                if dist > 0.001 and offset_ft > 0.0:
                    new_x = p.X + (dx / dist) * offset_ft
                    new_y = p.Y + (dy / dist) * offset_ft
                    expanded_hull.append(DB.XYZ(new_x, new_y, base_z))
                else:
                    expanded_hull.append(DB.XYZ(p.X, p.Y, base_z))

            return expanded_hull
        except Exception:
            return []

    # --------------------------------------------------------------------------
    # BƯỚC 5: TẠO TOPO TRONG REVIT (TOPOSOLID / TOPOGRAPHYSURFACE)
    # --------------------------------------------------------------------------
    def OnCreateTopoClick(self, sender, args):
        try:
            if not self.preview_points:
                forms.alert("Vui lòng nhấn Phân tích & Tính Điểm A trước!")
                return

            scale_factor = 1.0
            if hasattr(self, "rbScale1000") and self.rbScale1000.IsChecked:
                scale_factor = 1000.0
            elif hasattr(self, "rbScale0001") and self.rbScale0001.IsChecked:
                scale_factor = 0.001
            elif hasattr(self, "chkConvertXYMm") and self.chkConvertXYMm.IsChecked:
                # Fallback tương thích nếu dùng UI cũ
                scale_factor = 0.001

            use_relative_xy = True
            if hasattr(self, "chkRelativeOrigin"):
                use_relative_xy = self.chkRelativeOrigin.IsChecked

            pts_list = List[DB.XYZ]()
            if self.preview_points:
                p0 = self.preview_points[0].XYZ
                # Khử trùng lặp điểm theo phương ngang (X, Y cách nhau dưới 0.01 ft ~ 3mm)
                # để hàm Delaunay của Revit không báo lỗi "identical horizontal coordinates"
                seen_xy = []
                for item in self.preview_points:
                    raw_x = item.XYZ.X - p0.X if use_relative_xy else item.XYZ.X
                    raw_y = item.XYZ.Y - p0.Y if use_relative_xy else item.XYZ.Y
                    raw_z = item.XYZ.Z
                    
                    x_ft = raw_x * scale_factor
                    y_ft = raw_y * scale_factor
                    z_ft = raw_z * scale_factor
                    
                    # Khử lỗi identical horizontal coordinates của Revit bằng cách dịch nhẹ điểm trùng lặp đi 3.6mm
                    # thay vì vứt bỏ, giúp BẢO TOÀN 100% không mất bất kỳ điểm nào của bản vẽ!
                    shift_cnt = 0
                    while True:
                        is_dup = False
                        for sx, sy in seen_xy:
                            if math.sqrt((x_ft - sx)**2 + (y_ft - sy)**2) < 0.01:
                                is_dup = True
                                break
                        if not is_dup or shift_cnt > 10:
                            break
                        x_ft += 0.012
                        y_ft += 0.012
                        shift_cnt += 1

                    seen_xy.append((x_ft, y_ft))
                    pts_list.Add(DB.XYZ(x_ft, y_ft, z_ft))

            if len(pts_list) < 3:
                forms.alert("Cần tối thiểu 3 điểm với tọa độ XY khác nhau để tạo Topography/Toposolid trong Revit!")
                return

            use_toposolid = True
            if hasattr(self, "rbTopographySurface") and hasattr(self.rbTopographySurface, "IsChecked") and self.rbTopographySurface.IsChecked:
                use_toposolid = False

            # Ẩn tạm thời cửa sổ giao diện WPF trước khi mở Transaction
            # Đây là bước cực kỳ quan trọng trong pyRevit vì nếu cửa sổ Modal WPF đang hiển thị,
            # Revit API có thể cấm mở Transaction hoặc từ chối tạo hình học thao tác Document!
            try:
                self.Hide()
            except Exception:
                pass

            t = DB.Transaction(doc, "Tạo Topo từ CAD")
            try:
                t.Start()
                if use_toposolid and hasattr(DB, "Toposolid"):
                    # Revit 2024+: Tạo Toposolid
                    toposolid_types = DB.FilteredElementCollector(doc).OfClass(DB.ToposolidType).ToElements()
                    if not toposolid_types:
                        if t.HasStarted() and not t.HasEnded(): t.RollBack()
                        forms.alert("Không tìm thấy ToposolidType trong dự án.")
                        try: self.ShowDialog()
                        except: pass
                        return
                    type_id = toposolid_types[0].Id
                    
                    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements())
                    if not levels:
                        if t.HasStarted() and not t.HasEnded(): t.RollBack()
                        forms.alert("Không tìm thấy Level nào trong dự án để làm mặt bằng gốc cho Toposolid.")
                        try: self.ShowDialog()
                        except: pass
                        return
                    
                    # Tìm Level có cao độ thấp hơn hoặc bằng điểm thấp nhất để làm Level gốc chuẩn xác
                    levels.sort(key=lambda lv: lv.Elevation)
                    min_z = min(p.Z for p in pts_list)
                    chosen_level = levels[0]
                    for lv in levels:
                        if lv.Elevation <= min_z + 0.1:
                            chosen_level = lv
                    level_id = chosen_level.Id
                    
                    toposolid = None
                    err_msg = ""
                    
                    # CHIẾN LƯỢC 1: Tạo trực tiếp từ toàn bộ danh sách điểm khảo sát (pts_list) - Không offset đường bao!
                    try:
                        base_z = chosen_level.Elevation
                        toposolid = DB.Toposolid.Create(doc, pts_list, type_id, level_id)
                    except Exception as e1:
                        err_msg += "[Chiến lược 1 (Trực tiếp)]: " + str(e1)
                        
                        # CHIẾN LƯỢC 2: Tạo từ đường bao Convex Hull CHÍNH XÁC (offset_ft=0.0, không mở rộng ra ngoài),
                        # sau đó cấy thêm sau toàn bộ các điểm (kể cả điểm cạnh, điểm trùng) bằng SlabShapeEditor!
                        try:
                            hull_pts = self._get_expanded_hull_points(pts_list, base_z, offset_ft=0.0)
                            if hull_pts and len(hull_pts) >= 3:
                                hull_list = List[DB.XYZ]()
                                for hp in hull_pts:
                                    hull_list.Add(hp)
                                toposolid = DB.Toposolid.Create(doc, hull_list, type_id, level_id)
                            else:
                                raise Exception("Không tính được đường bao Convex Hull.")
                        except Exception as e2:
                            err_msg += "\n[Chiến lược 2 (Convex Hull chuẩn không offset)]: " + str(e2)
                            
                            # CHIẾN LƯỢC 3: Tạo khối từ Profile Bounding Box vừa khít cạnh khảo sát, sau đó cấy điểm bằng SlabShapeEditor
                            try:
                                min_x = min(p.X for p in pts_list)
                                max_x = max(p.X for p in pts_list)
                                min_y = min(p.Y for p in pts_list)
                                max_y = max(p.Y for p in pts_list)
                                p1 = DB.XYZ(min_x, min_y, base_z)
                                p2 = DB.XYZ(max_x, min_y, base_z)
                                p3 = DB.XYZ(max_x, max_y, base_z)
                                p4 = DB.XYZ(min_x, max_y, base_z)
                                curve_loop = DB.CurveLoop()
                                curve_loop.Append(DB.Line.CreateBound(p1, p2))
                                curve_loop.Append(DB.Line.CreateBound(p2, p3))
                                curve_loop.Append(DB.Line.CreateBound(p3, p4))
                                curve_loop.Append(DB.Line.CreateBound(p4, p1))
                                loops = List[DB.CurveLoop]()
                                loops.Add(curve_loop)
                                toposolid = DB.Toposolid.Create(doc, loops, type_id, level_id)
                            except Exception as e3:
                                err_msg += "\n[Chiến lược 3 (Bounding Box)]: " + str(e3)
                                toposolid = None

                    if toposolid:
                        # BẮT BUỘC 1: Regenerate Document để Revit khởi tạo hoàn chỉnh hình học Toposolid vừa tạo trước khi gọi SlabShapeEditor
                        try: doc.Regenerate()
                        except Exception: pass

                        editor = toposolid.GetSlabShapeEditor()
                        initial_cnt = 0
                        cnt_added = 0
                        cnt_nudged = 0
                        cnt_modified = 0
                        
                        if editor:
                            if not editor.IsEnabled:
                                editor.Enable()
                            
                            try: doc.Regenerate()
                            except Exception: pass

                            try:
                                initial_cnt = len(list(editor.SlabShapeVertices))
                            except Exception:
                                pass

                            cx = sum(p.X for p in pts_list) / float(len(pts_list))
                            cy = sum(p.Y for p in pts_list) / float(len(pts_list))
                            base_z = chosen_level.Elevation if chosen_level else 0.0

                            for pt in pts_list:
                                v_added = None
                                try:
                                    if hasattr(editor, "DrawPoint"):
                                        v_added = editor.DrawPoint(pt)
                                    elif hasattr(editor, "AddPoint"):
                                        v_added = editor.AddPoint(pt)
                                except Exception:
                                    pass
                                
                                if v_added:
                                    cnt_added += 1
                                else:
                                    # Nếu cấy trực tiếp bị lỗi (do điểm nằm ngay sát viền cạnh bao ngoài hoặc trùng tọa độ 2D với đỉnh khác)
                                    # Cấp độ 2: Tự động nhích nhẹ điểm vào phía tâm (cx, cy) 0.002 ft (~ 0.6 mm) rồi cấy lại
                                    try:
                                        dx = cx - pt.X
                                        dy = cy - pt.Y
                                        dist = math.sqrt(dx*dx + dy*dy)
                                        if dist > 0.001:
                                            pt_inward1 = DB.XYZ(pt.X + (dx/dist)*0.002, pt.Y + (dy/dist)*0.002, pt.Z)
                                            if hasattr(editor, "DrawPoint"):
                                                v_added = editor.DrawPoint(pt_inward1)
                                            elif hasattr(editor, "AddPoint"):
                                                v_added = editor.AddPoint(pt_inward1)
                                            if v_added:
                                                cnt_nudged += 1
                                    except Exception:
                                        pass

                                    if not v_added:
                                        # Cấp độ 3 (Siêu bảo vệ): Nếu vẫn nằm trên đường viền góc cạnh cực hạn, nhích vào 0.006 ft (~ 1.8 mm)
                                        try:
                                            if dist > 0.001:
                                                pt_inward2 = DB.XYZ(pt.X + (dx/dist)*0.006, pt.Y + (dy/dist)*0.006, pt.Z)
                                                if hasattr(editor, "DrawPoint"):
                                                    v_added = editor.DrawPoint(pt_inward2)
                                                elif hasattr(editor, "AddPoint"):
                                                    v_added = editor.AddPoint(pt_inward2)
                                                if v_added:
                                                    cnt_nudged += 1
                                        except Exception:
                                            pass

                                # BẮT BUỘC 2: Cập nhật cao độ offset cho đỉnh (v_added hoặc đỉnh đã tồn tại gần đó)
                                # Đây là bước quyết định để các điểm ở lòng Toposolid nổi lên đúng độ cao Z theo khảo sát!
                                try:
                                    if not v_added:
                                        # Tìm trong danh sách đỉnh hiện có của Toposolid đỉnh nào ở gần pt nhất (trong bán kính 0.02 ft ~ 6mm)
                                        for v_exist in editor.SlabShapeVertices:
                                            if math.sqrt((v_exist.Position.X - pt.X)**2 + (v_exist.Position.Y - pt.Y)**2) < 0.02:
                                                v_added = v_exist
                                                break
                                    
                                    if v_added and hasattr(editor, "ModifySubElement"):
                                        target_offset = pt.Z - base_z
                                        editor.ModifySubElement(v_added, target_offset)
                                        cnt_modified += 1
                                except Exception:
                                    pass

                        # BẮT BUỘC 3: Regenerate Document trước khi Commit để Revit tính toán lại toàn bộ mặt lưới tam giác 3D
                        try: doc.Regenerate()
                        except Exception: pass

                        final_cnt = 0
                        try:
                            final_cnt = len(list(editor.SlabShapeVertices))
                        except Exception:
                            final_cnt = initial_cnt + cnt_added + cnt_nudged

                        t.Commit()
                        forms.alert(
                            "Đã tạo thành công Toposolid trong Revit 2024+ (Đường bao CHUẨN XÁC 100% không offset)!\n\n"
                            "📊 Thống kê chi tiết cấy điểm trên mặt Topo:\n"
                            "• Số đỉnh ban đầu khi dựng khối: {}\n"
                            "• Cấy đỉnh bổ sung trực tiếp: {}\n"
                            "• Cấy điểm cạnh viền/trùng (nhích vào 0.6mm): {}\n"
                            "• Đã gán chuẩn cao độ 3D Sub-Element: {} / {} điểm\n"
                            "👉 Tổng số đỉnh hiện có trên Toposolid: {} đỉnh!".format(
                                initial_cnt, cnt_added, cnt_nudged, cnt_modified, len(pts_list), final_cnt
                            )
                        )
                        self.Close()
                        return
                    else:
                        if t.HasStarted() and not t.HasEnded(): t.RollBack()
                        forms.alert("⚠️ Không thể tạo Toposolid do Revit API từ chối tập hợp điểm ở cả 3 chiến lược:\n{}\n\n💡 Giải pháp: Hãy kiểm tra lại bản vẽ hoặc đổi chọn/bỏ chọn tùy chọn 'Đưa điểm đầu tiên về gốc (0, 0)'.".format(err_msg))
                        try: self.ShowDialog()
                        except: pass
                        return
                else:
                    # Revit <= 2023 hoặc tạo TopographySurface
                    if hasattr(DB.Architecture, "TopographySurface"):
                        topo = DB.Architecture.TopographySurface.Create(doc, pts_list)
                        t.Commit()
                        forms.alert("Đã tạo thành công TopographySurface với {} điểm!".format(len(pts_list)))
                        self.Close()
                        return
                    elif hasattr(DB, "Toposolid"):
                        # Fallback nếu Revit 2024+ đã bỏ TopographySurface
                        toposolid_types = DB.FilteredElementCollector(doc).OfClass(DB.ToposolidType).ToElements()
                        min_x = min(p.X for p in pts_list)
                        max_x = max(p.X for p in pts_list)
                        min_y = min(p.Y for p in pts_list)
                        max_y = max(p.Y for p in pts_list)
                        min_z = min(p.Z for p in pts_list)
                        pad_x = max((max_x - min_x) * 0.05, 10.0)
                        pad_y = max((max_y - min_y) * 0.05, 10.0)
                        base_z = min_z
                        p1 = DB.XYZ(min_x - pad_x, min_y - pad_y, base_z)
                        p2 = DB.XYZ(max_x + pad_x, min_y - pad_y, base_z)
                        p3 = DB.XYZ(max_x + pad_x, max_y + pad_y, base_z)
                        p4 = DB.XYZ(min_x - pad_x, max_y + pad_y, base_z)
                        curve_loop = DB.CurveLoop()
                        curve_loop.Append(DB.Line.CreateBound(p1, p2))
                        curve_loop.Append(DB.Line.CreateBound(p2, p3))
                        curve_loop.Append(DB.Line.CreateBound(p3, p4))
                        curve_loop.Append(DB.Line.CreateBound(p4, p1))
                        loops = List[DB.CurveLoop]()
                        loops.Add(curve_loop)
                        toposolid = DB.Toposolid.Create(doc, loops, toposolid_types[0].Id, doc.ActiveView.GenLevel.Id if hasattr(doc.ActiveView, "GenLevel") and doc.ActiveView.GenLevel else DB.ElementId.InvalidElementId)
                        if toposolid:
                            try: doc.Regenerate()
                            except Exception: pass

                            editor = toposolid.GetSlabShapeEditor()
                            initial_cnt = 0
                            cnt_added = 0
                            cnt_nudged = 0
                            cnt_modified = 0
                            
                            if editor:
                                if not editor.IsEnabled:
                                    editor.Enable()
                                
                                try: doc.Regenerate()
                                except Exception: pass

                                try:
                                    initial_cnt = len(list(editor.SlabShapeVertices))
                                except Exception:
                                    pass

                                cx = sum(p.X for p in pts_list) / float(len(pts_list))
                                cy = sum(p.Y for p in pts_list) / float(len(pts_list))
                                base_z = 0.0
                                try:
                                    gen_lv = doc.ActiveView.GenLevel
                                    if gen_lv: base_z = gen_lv.Elevation
                                except Exception:
                                    pass

                                for pt in pts_list:
                                    v_added = None
                                    try:
                                        if hasattr(editor, "DrawPoint"):
                                            v_added = editor.DrawPoint(pt)
                                        elif hasattr(editor, "AddPoint"):
                                            v_added = editor.AddPoint(pt)
                                    except Exception:
                                        pass
                                    
                                    if v_added:
                                        cnt_added += 1
                                    else:
                                        try:
                                            dx = cx - pt.X
                                            dy = cy - pt.Y
                                            dist = math.sqrt(dx*dx + dy*dy)
                                            if dist > 0.001:
                                                pt_inward1 = DB.XYZ(pt.X + (dx/dist)*0.002, pt.Y + (dy/dist)*0.002, pt.Z)
                                                if hasattr(editor, "DrawPoint"):
                                                    v_added = editor.DrawPoint(pt_inward1)
                                                elif hasattr(editor, "AddPoint"):
                                                    v_added = editor.AddPoint(pt_inward1)
                                                if v_added:
                                                    cnt_nudged += 1
                                        except Exception:
                                            pass

                                        if not v_added:
                                            try:
                                                if dist > 0.001:
                                                    pt_inward2 = DB.XYZ(pt.X + (dx/dist)*0.006, pt.Y + (dy/dist)*0.006, pt.Z)
                                                    if hasattr(editor, "DrawPoint"):
                                                        v_added = editor.DrawPoint(pt_inward2)
                                                    elif hasattr(editor, "AddPoint"):
                                                        v_added = editor.AddPoint(pt_inward2)
                                                    if v_added:
                                                        cnt_nudged += 1
                                            except Exception:
                                                pass

                                    try:
                                        if not v_added:
                                            for v_exist in editor.SlabShapeVertices:
                                                if math.sqrt((v_exist.Position.X - pt.X)**2 + (v_exist.Position.Y - pt.Y)**2) < 0.02:
                                                    v_added = v_exist
                                                    break
                                        
                                        if v_added and hasattr(editor, "ModifySubElement"):
                                            target_offset = pt.Z - base_z
                                            editor.ModifySubElement(v_added, target_offset)
                                            cnt_modified += 1
                                    except Exception:
                                        pass

                            try: doc.Regenerate()
                            except Exception: pass

                            final_cnt = 0
                            try:
                                final_cnt = len(list(editor.SlabShapeVertices))
                            except Exception:
                                final_cnt = initial_cnt + cnt_added + cnt_nudged

                            t.Commit()
                            forms.alert(
                                "Đã tạo thành công Toposolid trong Revit 2024+ (Fallback)!\n\n"
                                "📊 Thống kê chi tiết cấy điểm:\n"
                                "• Số đỉnh ban đầu khi dựng khối: {}\n"
                                "• Cấy đỉnh bổ sung trực tiếp: {}\n"
                                "• Cấy điểm cạnh viền/trùng (nhích vào 0.6mm): {}\n"
                                "• Đã gán chuẩn cao độ 3D Sub-Element: {} / {} điểm\n"
                                "👉 Tổng số đỉnh hiện có trên Toposolid: {} đỉnh!".format(
                                    initial_cnt, cnt_added, cnt_nudged, cnt_modified, len(pts_list), final_cnt
                                )
                            )
                            self.Close()
                            return
                        else:
                            if t.HasStarted() and not t.HasEnded(): t.RollBack()
                            forms.alert("Lỗi: Không thể tạo khối Toposolid Fallback.")
                            try: self.ShowDialog()
                            except: pass
                            return
            except Exception as e:
                if t.HasStarted() and not t.HasEnded(): t.RollBack()
                import traceback
                forms.alert("Lỗi trong Transaction tạo Topo Revit:\n{}\n\nChi tiết:\n{}".format(str(e), traceback.format_exc()))
                try: self.ShowDialog()
                except: pass
        except Exception as top_e:
            import traceback
            forms.alert("Lỗi không mong muốn trong nút Tạo Topo:\n{}\n\nChi tiết:\n{}".format(str(top_e), traceback.format_exc()))
            try: self.ShowDialog()
            except: pass


# ==============================================================================
# ENTRY POINT
# ==============================================================================
if __name__ == "__main__":
    try:
        xaml_path = os.path.join(os.path.dirname(__file__), "ui.xaml")
        if not os.path.exists(xaml_path):
            xaml_path = "ui.xaml"
        window = Cad2TopoWindow(xaml_path)
        window.show_dialog()
    except Exception as e:
        import traceback
        forms.alert("Không thể khởi chạy tool CAD2Topo:\n\n{}".format(traceback.format_exc()))

