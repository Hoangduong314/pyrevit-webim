# -*- coding: utf-8 -*-
__title__ = "CAD Layouts"
import clr
clr.AddReference('System')
clr.AddReference('PresentationFramework')
clr.AddReference('WindowsBase')

import System
import os
import json
import subprocess
from pyrevit import forms

class ViewportData(object):
    def __init__(self, layout, vpid, scale, loc, size):
        self._layout = layout
        self._vpid = vpid
        self._scale = scale
        self._loc = loc
        self._size = size
        
    @property
    def LayoutName(self): return self._layout
    
    @property
    def ViewportID(self): return self._vpid
    
    @property
    def Scale(self): return self._scale
    
    @property
    def Location(self): return self._loc
    
    @property
    def Size(self): return self._size

class CADDetailsWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.lvData.ItemsSource = []
        
        # Gắn sự kiện (event binding)
        self.btPick.Click += self.PickDwg_Click
        self.btLoad.Click += self.LoadDwg_Click
        self.btClose.Click += self.Close_Click
        
    def PickDwg_Click(self, sender, args):
        file_path = forms.pick_file(file_ext='dwg', title="Chọn file DWG")
        if file_path:
            self.tbFilePath.Text = file_path
            self.tbStatus.Text = "Đã chọn file: " + file_path

    def LoadDwg_Click(self, sender, args):
        dwg_path = self.tbFilePath.Text
        if not dwg_path:
            forms.alert("Vui lòng chọn file DWG trước!", title="Thông báo")
            return
            
        self.tbStatus.Text = "Đang mượn Python hệ thống để xử lý DWG..."
        if hasattr(self.tbStatus, 'UpdateLayout'):
            self.tbStatus.UpdateLayout()
            
        try:
            self.read_dwg_external(dwg_path)
        except Exception as e:
            forms.alert("Đã xảy ra lỗi:\n" + str(e), title="Lỗi hệ thống")
            self.tbStatus.Text = "Đã xảy ra lỗi phân tích DWG."

    def read_dwg_external(self, dwg_path):
        helper_script = os.path.join(os.path.dirname(__file__), "helper.py")
        out_json = os.path.join(os.environ.get("TEMP", "C:\\temp"), "dwg_data_out.json")
        
        try:
            # Gọi tiến trình ẩn python
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            
            p = subprocess.Popen(
                ["python", helper_script, dwg_path, out_json],
                startupinfo=si,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )
            p.communicate()
            
            if not os.path.exists(out_json):
                forms.alert("Lỗi: Không thể chạy code Python chứa ezdxf.\nHãy chắc chắn bạn đã cài Python trên máy và gõ được lệnh 'python' trong command prompt.", title="Lỗi Python")
                self.tbStatus.Text = "Không có Python trên máy."
                return
                
            # Đọc lại output
            with open(out_json, "r") as f:
                res = json.load(f)
                
            if "error" in res:
                forms.alert(res["error"], title="Lỗi ODA/ezdxf")
                self.tbStatus.Text = "Lỗi đọc file."
                return
                
            data_list = []
            for item in res.get("data", []):
                data_list.append(ViewportData(
                    item["LayoutName"], item["ViewportID"], item["Scale"], item["Location"], item["Size"]
                ))
            
            self.lvData.ItemsSource = data_list
            self.tbStatus.Text = "✅ Đọc dữ liệu thành công! Tìm thấy {} viewports.".format(len(data_list))
            
        except Exception as e:
            forms.alert("Đã xảy ra lỗi khi gọi subprocess: " + str(e))
            self.tbStatus.Text = "Lỗi subprocess."

    def Close_Click(self, sender, args):
        self.Close()

try:
    xaml_path = os.path.join(os.path.dirname(__file__), 'ui.xaml')
    window = CADDetailsWindow(xaml_path)
    window.show_dialog()
except Exception as e:
    forms.alert("Lỗi giao diện:\n{}".format(e), title="Lỗi hiển thị")
