# -*- coding: utf-8 -*-
__title__ = "Link Views"
from pyrevit import revit, DB, UI, forms
from System.Collections.Generic import List
from System.Windows.Input import Key
import sys

doc = revit.doc
uidoc = revit.uidoc

# ==========================================
# CÁC HÀM HỖ TRỢ & MODEL DỮ LIỆU
# ==========================================
def get_safe_name(elem):
    try:
        return elem.Name
    except Exception:
        try:
            param = elem.get_Parameter(DB.BuiltInParameter.ELEM_NAME)
            return param.AsString() if param else "Unknown Name"
        except:
            return "Unknown Name"

class LinkItem(object):
    def __init__(self, display_name, data, is_cad=False):
        self.DisplayName = display_name
        self.IsCAD = is_cad
        
        if self.IsCAD:
            # Nếu là CAD, 'data' là một List chứa các ImportInstance của cùng 1 file
            self.Instances = data
            self.CategoryId = self.Instances[0].Category.Id
            
            # Quét tìm xem file CAD này có được đặt ở dạng 2D (ViewSpecific) trên những View nào không
            self.OwnerViewIds = [inst.OwnerViewId for inst in self.Instances if inst.ViewSpecific]
            
            # Kiểm tra xem nó có tồn tại ít nhất 1 bản 3D (không bị khóa vào view cụ thể) không
            self.Has3D = any(not inst.ViewSpecific for inst in self.Instances)
            
            # Tìm xem các View chứa CAD 2D có đang bị quản lý bởi Template nào không
            self.OwnerTemplateIds = []
            for vid in self.OwnerViewIds:
                ov = doc.GetElement(vid)
                if ov and ov.ViewTemplateId != DB.ElementId.InvalidElementId:
                    if ov.ViewTemplateId not in self.OwnerTemplateIds:
                        self.OwnerTemplateIds.append(ov.ViewTemplateId)
        else:
            # Nếu là Revit/IFC, 'data' là một RevitLinkInstance duy nhất
            self.LinkInstance = data
            self.Id = self.LinkInstance.Id

class ViewItem(object):
    def __init__(self, name, view_elem, is_show, is_enabled=True, is_child=False):
        self.Name = name
        self.ViewElem = view_elem
        self.IsChecked = is_show
        self.IsEnabled = is_enabled
        self.TextColor = "Gray" if is_child or not is_enabled else "Black"
        self.FontWeight = "Normal" if is_child else "Bold"
        self.Children = []

# ==========================================
# 1. THU THẬP TẤT CẢ LINKS VÀ VIEWS
# ==========================================
valid_view_types = [
    DB.ViewType.FloorPlan, DB.ViewType.CeilingPlan, DB.ViewType.Elevation, 
    DB.ViewType.ThreeD, DB.ViewType.Section, DB.ViewType.Detail, DB.ViewType.DraftingView
]

all_views = DB.FilteredElementCollector(doc).OfClass(DB.View).WhereElementIsNotElementType().ToElements()
valid_views = [v for v in all_views if v.ViewType in valid_view_types and (v.IsTemplate or v.CanBePrinted)]

revit_items = []
cad_items = []
ifc_items = []

# LẤY REVIT & IFC (Giữ nguyên theo dạng Instance)
revit_instances = DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance).ToElements()
for link in revit_instances:
    link_type = doc.GetElement(link.GetTypeId())
    name = get_safe_name(link)
    type_name = get_safe_name(link_type) if link_type else ""
    is_ifc = ".ifc" in type_name.lower() or ".ifc" in name.lower()
    
    display = "{} [{}]".format(name, link.Id.IntegerValue)
    
    if is_ifc:
        ifc_items.append(LinkItem(display, link, is_cad=False))
    else:
        revit_items.append(LinkItem(display, link, is_cad=False))

# LẤY CAD (Gom nhóm theo File gốc / Category)
cad_instances = DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance).ToElements()
cad_dict = {}

for imp in cad_instances:
    if imp.IsLinked and imp.Category:
        cat_id = imp.Category.Id
        if cat_id not in cad_dict:
            cad_dict[cat_id] = {
                "Name": imp.Category.Name,
                "Instances": []
            }
        cad_dict[cat_id]["Instances"].append(imp)

for cat_id, data in cad_dict.items():
    # Tên hiển thị bên cột trái giờ chỉ còn gọn lỏn là Tên File (vd: Mat_Bang.dwg)
    display = data["Name"]
    cad_items.append(LinkItem(display, data["Instances"], is_cad=True))

revit_items.sort(key=lambda x: x.DisplayName)
cad_items.sort(key=lambda x: x.DisplayName)
ifc_items.sort(key=lambda x: x.DisplayName)

# ==========================================
# 2. LOGIC GIAO DIỆN WPF
# ==========================================
class UnifiedVisibilityWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        
        self.RevitLinkList.ItemsSource = revit_items
        self.CadLinkList.ItemsSource = cad_items
        self.IfcLinkList.ItemsSource = ifc_items
        
        self.current_flat_items = []
        self.current_link_item = None
        
        if revit_items:
            self.RevitLinkList.SelectedIndex = 0
        elif cad_items:
            self.CadLinkList.SelectedIndex = 0
        elif ifc_items:
            self.IfcLinkList.SelectedIndex = 0
        
    def LinkList_SelectionChanged(self, sender, args):
        selected_item = sender.SelectedItem
        if not selected_item:
            return 
            
        self.current_link_item = selected_item
        
        if sender != self.RevitLinkList:
            self.RevitLinkList.SelectedIndex = -1
        if sender != self.CadLinkList:
            self.CadLinkList.SelectedIndex = -1
        if sender != self.IfcLinkList:
            self.IfcLinkList.SelectedIndex = -1
            
        self.build_view_list(selected_item)
        
    def get_visibility(self, link_item, v):
        try:
            if link_item.IsCAD and link_item.CategoryId:
                return not v.GetCategoryHidden(link_item.CategoryId)
            else:
                return not link_item.LinkInstance.IsHidden(v)
        except:
            return False

    def build_view_list(self, link_item):
        templates_dict = {}     
        independent_views = []  
        
        # THU THẬP TEMPLATE
        for v in valid_views:
            if v.IsTemplate:
                is_show = self.get_visibility(link_item, v)
                item_name = "[Template] " + get_safe_name(v)
                is_enabled = True
                
                # Logic khóa/mở cho CAD
                if link_item.IsCAD:
                    if not link_item.Has3D:
                        # Nếu CAD này CHỈ toàn là 2D, thì chỉ mở những Template có quản lý View chứa nó
                        if v.Id in link_item.OwnerTemplateIds:
                            is_enabled = True
                            item_name += " [📌 Quản lý CAD 2D]"
                        else:
                            is_enabled = False
                    else:
                        # Nếu CAD có bản 3D, mở tuốt các Template
                        pass
                        
                item = ViewItem(item_name, v, is_show, is_enabled=is_enabled, is_child=False)
                if link_item.IsCAD and not link_item.Has3D and v.Id in link_item.OwnerTemplateIds:
                    item.TextColor = "Red"
                templates_dict[v.Id] = item

        # THU THẬP VIEW
        for v in valid_views:
            if not v.IsTemplate:
                vt_id = v.ViewTemplateId
                is_show = self.get_visibility(link_item, v)
                item_name = get_safe_name(v)
                is_enabled = True

                if link_item.IsCAD:
                    if v.Id in link_item.OwnerViewIds:
                        item_name += " [📌 2D Annotation]"
                        if vt_id != DB.ElementId.InvalidElementId:
                            is_enabled = False # Có template thì khóa
                        else:
                            is_enabled = True # Độc lập thì mở
                    else:
                        if not link_item.Has3D:
                            # CAD không có 3D, và view này cũng không phải view chứa nó -> Ẩn & Khóa
                            is_enabled = False
                            is_show = False
                        elif vt_id != DB.ElementId.InvalidElementId and vt_id in templates_dict:
                            is_enabled = False
                else:
                    if vt_id != DB.ElementId.InvalidElementId and vt_id in templates_dict:
                        is_enabled = False

                item = ViewItem(item_name, v, is_show, is_enabled=is_enabled, is_child=False)

                if link_item.IsCAD and v.Id in link_item.OwnerViewIds:
                    item.TextColor = "Red"
                    item.FontWeight = "Bold"

                if vt_id != DB.ElementId.InvalidElementId and vt_id in templates_dict:
                    item.Name = "      └─ " + item.Name
                    if not (link_item.IsCAD and v.Id in link_item.OwnerViewIds):
                        item.TextColor = "Black" if is_enabled else "Gray"
                        item.FontWeight = "Normal"
                    templates_dict[vt_id].Children.append(item)
                else:
                    independent_views.append(item)

        # ĐẨY VÀO DANH SÁCH WPF
        self.current_flat_items = []
        for t_id, t_item in sorted(templates_dict.items(), key=lambda x: x[1].Name):
            if len(t_item.Children) > 0:
                self.current_flat_items.append(t_item)
                for child in sorted(t_item.Children, key=lambda x: x.Name):
                    self.current_flat_items.append(child)

        if independent_views:
            indep_root = ViewItem("📂 CÁC VIEW ĐỘC LẬP (KHÔNG CÓ TEMPLATE)", None, False, is_enabled=False, is_child=False)
            indep_root.TextColor = "DarkBlue"
            self.current_flat_items.append(indep_root)
            for v_item in sorted(independent_views, key=lambda x: x.Name):
                v_item.Name = "      " + v_item.Name
                self.current_flat_items.append(v_item)
                
        self.ViewList.ItemsSource = self.current_flat_items
        self.ViewList.Items.Refresh()

    def CheckAll_Click(self, sender, args):
        for item in self.current_flat_items:
            if item.IsEnabled:
                item.IsChecked = True
                if len(item.Children) > 0:
                    for child in item.Children:
                        child.IsChecked = True
        self.ViewList.Items.Refresh()
        
    def UncheckAll_Click(self, sender, args):
        for item in self.current_flat_items:
            if item.IsEnabled:
                item.IsChecked = False
                if len(item.Children) > 0:
                    for child in item.Children:
                        child.IsChecked = False
        self.ViewList.Items.Refresh()
        
    def CheckBox_Click(self, sender, args):
        clicked_item = sender.DataContext
        if len(clicked_item.Children) > 0:
            for child in clicked_item.Children:
                child.IsChecked = clicked_item.IsChecked
        if clicked_item in self.ViewList.SelectedItems:
            new_state = clicked_item.IsChecked
            for item in self.ViewList.SelectedItems:
                if item.IsEnabled:
                    item.IsChecked = new_state
                    if len(item.Children) > 0:
                        for child in item.Children:
                            child.IsChecked = new_state
        self.ViewList.Items.Refresh()
            
    def ViewList_KeyDown(self, sender, args):
        if args.Key == Key.Space:
            if self.ViewList.SelectedItems.Count > 0:
                first_item = self.ViewList.SelectedItems[0]
                new_state = not first_item.IsChecked
                for item in self.ViewList.SelectedItems:
                    if item.IsEnabled:
                        item.IsChecked = new_state
                        if len(item.Children) > 0:
                            for child in item.Children:
                                child.IsChecked = new_state
                self.ViewList.Items.Refresh()
                args.Handled = True

    def Close_Click(self, sender, args):
        self.Close()
        
    def Apply_Click(self, sender, args):
        if not self.current_link_item:
            return
            
        success_count = 0
        with revit.Transaction("Cập nhật hiển thị: " + self.current_link_item.DisplayName):
            
            if not self.current_link_item.IsCAD:
                link_id_list = List[DB.ElementId]()
                link_id_list.Add(self.current_link_item.Id)
            
            for item in self.current_flat_items:
                if item.ViewElem is None:
                    continue

                v = item.ViewElem
                should_show = item.IsChecked

                try:
                    if self.current_link_item.IsCAD and self.current_link_item.CategoryId:
                        if item.IsEnabled:
                            current_hidden = v.GetCategoryHidden(self.current_link_item.CategoryId)
                            should_hide = not should_show
                            if current_hidden != should_hide:
                                v.SetCategoryHidden(self.current_link_item.CategoryId, should_hide)
                                success_count += 1
                    else:
                        if not v.IsTemplate:
                            is_currently_hidden = self.current_link_item.LinkInstance.IsHidden(v)
                            if should_show and is_currently_hidden:
                                v.UnhideElements(link_id_list)
                                success_count += 1
                            elif not should_show and not is_currently_hidden:
                                v.HideElements(link_id_list)
                                success_count += 1
                except Exception:
                    pass
            
        forms.alert("Đã lưu thành công {} thiết lập hiển thị cho:\n{}".format(
            success_count, self.current_link_item.DisplayName), title="Hoàn tất")

# ==========================================
# KHỞI CHẠY TOOL
# ==========================================
UnifiedVisibilityWindow('ui.xaml').ShowDialog()