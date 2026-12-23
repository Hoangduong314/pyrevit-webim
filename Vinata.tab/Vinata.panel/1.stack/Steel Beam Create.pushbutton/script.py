# -*- coding: utf-8 -*-
__title__ = "Create Steel Beam"

import os
import clr
clr.AddReference("System.Data")
from System.Data import DataTable
import System

from pyrevit import forms, revit, DB

doc = revit.doc

class SteelBeamTypeCreator(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.doc = revit.doc
        
        # Lấy danh sách các family Dầm (Structural Framing)
        families = DB.FilteredElementCollector(self.doc)\
            .OfClass(DB.Family)\
            .ToElements()
        
        beam_families = []
        for fam in families:
            if fam.FamilyCategory and fam.FamilyCategory.Id.IntegerValue == int(DB.BuiltInCategory.OST_StructuralFraming):
                beam_families.append(fam)
                
        beam_families.sort(key=lambda x: x.Name)
        
        beam_families.sort(key=lambda x: x.Name)
            
        # Khởi tạo DataTable để bind vào DataGrid
        self.dt = DataTable()
        self.dt.Columns.Add("TypeName", System.String)
        self.dt.Columns.Add("H", System.String)
        self.dt.Columns.Add("H1", System.String)
        self.dt.Columns.Add("B", System.String)
        self.dt.Columns.Add("tw", System.String)
        self.dt.Columns.Add("tf", System.String)
        
        self.is_loading = False
        
        self.dt.ColumnChanged += self.on_column_changed
        self.dataGrid.ItemsSource = self.dt.DefaultView
        
        # Đăng ký các event thủ công để tránh lỗi parsing XAML của pyRevit
        self.cbbFamilies.SelectionChanged += self.cbbFamilies_SelectionChanged
        self.btnAddRow.Click += self.btn_AddRow_Click
        self.btnDeleteRow.Click += self.btn_DeleteRow_Click
        self.btnCreate.Click += self.btn_Create_Click
        self.btnCancel.Click += self.btn_Cancel_Click
        
        self.cbbFamilies.ItemsSource = beam_families
        if beam_families:
            self.cbbFamilies.SelectedIndex = 0
    def add_new_row(self, h, h1, b, tw, tf):
        row = self.dt.NewRow()
        row["H"] = h
        row["H1"] = h1
        row["B"] = b
        row["tw"] = tw
        row["tf"] = tf
        row["TypeName"] = self.generate_name(h, h1, b, tw, tf)
        self.dt.Rows.Add(row)
        
    def generate_name(self, h, h1, b, tw, tf):
        try:
            val_h = float(h) if h else 0
            val_h1 = float(h1) if h1 else 0
            val_b = float(b) if b else 0
            val_tw = float(tw) if tw else 0
            val_tf = float(tf) if tf else 0
            
            # Sử dụng định dạng :g để loại bỏ các số 0 thừa ở phần thập phân
            if val_h == val_h1:
                return "BH-{:g}x{:g}x{:g}x{:g}".format(val_h, val_b, val_tw, val_tf)
            else:
                return "BH-({:g}-{:g})x{:g}x{:g}x{:g}".format(val_h, val_h1, val_b, val_tw, val_tf)
        except Exception:
            return "BH-(Lỗi định dạng)"

    def on_column_changed(self, sender, args):
        if self.is_loading:
            return
        if args.Column.ColumnName in ["H", "H1", "B", "tw", "tf"]:
            row = args.Row
            new_name = self.generate_name(row["H"], row["H1"], row["B"], row["tw"], row["tf"])
            if row["TypeName"] != new_name:
                row["TypeName"] = new_name

    def load_family_types(self, fam):
        self.is_loading = True
        self.dt.Rows.Clear()
        
        symbols_ids = list(fam.GetFamilySymbolIds())
        if symbols_ids:
            for sym_id in symbols_ids:
                sym = self.doc.GetElement(sym_id)
                # Lấy parameter
                def get_param_val(symbol, param_name):
                    param = symbol.LookupParameter(param_name)
                    if param:
                        if param.StorageType == DB.StorageType.Double:
                            # Chuyển từ internal units (feet) sang mm
                            return "{:g}".format(round(param.AsDouble() * 304.8, 1))
                        elif param.StorageType == DB.StorageType.String:
                            return param.AsString()
                    return "0"
                
                h = get_param_val(sym, "H")
                h1 = get_param_val(sym, "H1")
                b = get_param_val(sym, "B")
                tw = get_param_val(sym, "tw")
                tf = get_param_val(sym, "tf")
                
                row = self.dt.NewRow()
                row["H"] = h
                row["H1"] = h1
                row["B"] = b
                row["tw"] = tw
                row["tf"] = tf
                sym_name_param = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                sym_name = sym_name_param.AsString() if sym_name_param else ""
                row["TypeName"] = sym_name
                self.dt.Rows.Add(row)
        else:
            self.add_new_row("400", "200", "200", "8", "12")
            
        self.is_loading = False

    def cbbFamilies_SelectionChanged(self, sender, e):
        fam = self.cbbFamilies.SelectedItem
        if fam:
            self.load_family_types(fam)

    def btn_AddRow_Click(self, sender, e):
        # Lấy thông tin từ dòng cuối cùng để sao chép
        if self.dt.Rows.Count > 0:
            last_row = self.dt.Rows[self.dt.Rows.Count - 1]
            self.add_new_row(last_row["H"], last_row["H1"], last_row["B"], last_row["tw"], last_row["tf"])
        else:
            self.add_new_row("400", "200", "200", "8", "12")

    def btn_DeleteRow_Click(self, sender, e):
        selected_items = self.dataGrid.SelectedItems
        if not selected_items or selected_items.Count == 0:
            return
            
        rows_to_delete = []
        for item in selected_items:
            # item là đối tượng DataRowView
            rows_to_delete.append(item.Row)
            
        for row in rows_to_delete:
            self.dt.Rows.Remove(row)

    def btn_Cancel_Click(self, sender, e):
        self.Close()

    def btn_Create_Click(self, sender, e):
        fam = self.cbbFamilies.SelectedItem
        if not fam:
            forms.alert("Vui lòng chọn Family dầm!", title="Lỗi")
            return
            
        if self.dt.Rows.Count == 0:
            forms.alert("Chưa có type nào được thêm vào danh sách!", title="Lỗi")
            return
            
        symbols_ids = list(fam.GetFamilySymbolIds())
        if not symbols_ids:
            forms.alert("Family được chọn không có type nào (Symbol) để nhân bản. Vui lòng kiểm tra lại family!", title="Lỗi")
            return
            
        base_symbol = self.doc.GetElement(symbols_ids[0])
        
        created_types = []
        updated_types = []
        
        with revit.Transaction("Tạo Type Dầm Thép H Thay Đổi"):
            if not base_symbol.IsActive:
                base_symbol.Activate()
                self.doc.Regenerate()
                
            for i in range(self.dt.Rows.Count):
                row = self.dt.Rows[i]
                type_name = row["TypeName"]
                
                # Kiểm tra xem type đã tồn tại trong family chưa
                existing_symbol = None
                for sym_id in fam.GetFamilySymbolIds():
                    sym = self.doc.GetElement(sym_id)
                    sym_name_param = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                    sym_name = sym_name_param.AsString() if sym_name_param else ""
                    if sym_name == type_name:
                        existing_symbol = sym
                        break
                        
                if existing_symbol:
                    new_symbol = existing_symbol
                    updated_types.append(type_name)
                else:
                    new_symbol = base_symbol.Duplicate(type_name)
                    created_types.append(type_name)
                
                # Cập nhật giá trị parameters
                def set_param(symbol, param_name, value_str):
                    try:
                        val = float(value_str)
                        internal_val = val / 304.8  # Đổi từ mm sang feet
                        param = symbol.LookupParameter(param_name)
                        if param and not param.IsReadOnly:
                            if param.StorageType == DB.StorageType.Double:
                                param.Set(internal_val)
                            elif param.StorageType == DB.StorageType.String:
                                param.Set(value_str)
                    except Exception:
                        pass
                
                set_param(new_symbol, "H", row["H"])
                set_param(new_symbol, "H1", row["H1"])
                set_param(new_symbol, "B", row["B"])
                set_param(new_symbol, "tw", row["tw"])
                set_param(new_symbol, "tf", row["tf"])
                
        msg = []
        if created_types:
            msg.append("Đã tạo mới {} types:\n{}".format(len(created_types), ", ".join(created_types)))
        if updated_types:
            msg.append("Đã cập nhật {} types:\n{}".format(len(updated_types), ", ".join(updated_types)))
            
        if msg:
            forms.alert("\n\n".join(msg), title="Thành công")
        else:
            forms.alert("Không có type nào được tạo hoặc cập nhật.", title="Thông báo")
            
        self.Close()

# Main execution
import traceback
xaml_path = os.path.join(os.path.dirname(__file__), 'ui.xaml')
try:
    SteelBeamTypeCreator(xaml_path).ShowDialog()
except Exception as e:
    forms.alert(traceback.format_exc(), title="Lỗi khởi chạy công cụ")
