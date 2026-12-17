# -*- coding: utf-8 -*-
__title__ = "Grid Manager"
import clr
import re

clr.AddReference('System.Windows.Forms')
clr.AddReference('System.Drawing')
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')

from System.Collections.ObjectModel import ObservableCollection
from System.Windows.Threading import DispatcherPriority
from System.Windows.Media import Brushes, DoubleCollection
from System.Windows.Shapes import Line, Ellipse
from System.Windows.Controls import Canvas, TextBlock, Border
from System.Windows import TextAlignment, VerticalAlignment, HorizontalAlignment, Thickness, CornerRadius
from System import Action

from pyrevit import forms, revit, DB

doc = revit.doc

GRID_EXTENSION_MM = 5000

def get_next_alpha(s):
    if not s:
        return 'A'
    s = s.upper()
    res = ''
    carry = True
    for i in range(len(s)-1, -1, -1):
        if carry:
            if s[i] == 'Z':
                res = 'A' + res
            else:
                res = chr(ord(s[i])+1) + res
                carry = False
        else:
            res = s[i] + res
    if carry:
        res = 'A' + res
    return res

def generate_names(start_name, count, is_numeric):
    names = []
    current = start_name
    
    for i in range(count):
        names.append(current)
        if is_numeric:
            try:
                match = re.search(r'(\d+)$', current)
                if match:
                    num = int(match.group(1))
                    next_num = num + 1
                    current = current[:match.start()] + str(next_num)
                else:
                    current = current + "_1"
            except:
                current = current + "_1"
        else:
            match = re.search(r'([A-Za-z]+)$', current)
            if match:
                alpha = match.group(1)
                next_alpha = get_next_alpha(alpha)
                current = current[:match.start()] + next_alpha
            else:
                current = get_next_alpha(current)
    return names

class GridItem(object):
    def __init__(self, name, distance):
        self._name = name
        self._distance = str(distance)
        
    @property
    def Name(self):
        return self._name
        
    @Name.setter
    def Name(self, value):
        self._name = value
        
    @property
    def Distance(self):
        return self._distance
        
    @Distance.setter
    def Distance(self, value):
        self._distance = value

class GridManagerWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        
        self.listX = ObservableCollection[GridItem]()
        self.listY = ObservableCollection[GridItem]()
        
        self.listX.Add(GridItem("1", "0"))
        self.listX.Add(GridItem("2", "4000"))
        self.listX.Add(GridItem("3", "4000"))
        self.listX.Add(GridItem("4", "4000"))
        
        self.listY.Add(GridItem("A", "0"))
        self.listY.Add(GridItem("B", "4000"))
        self.listY.Add(GridItem("C", "4000"))
        
        self.dgX.ItemsSource = self.listX
        self.dgY.ItemsSource = self.listY
        
        self.update_names_X()
        self.update_names_Y()

    def update_origin_combos(self):
        prev_x = self.cbOriginX.SelectedItem
        prev_y = self.cbOriginY.SelectedItem
        
        self.cbOriginX.ItemsSource = [item.Name for item in self.listX]
        self.cbOriginY.ItemsSource = [item.Name for item in self.listY]
        
        if prev_x in self.cbOriginX.ItemsSource:
            self.cbOriginX.SelectedItem = prev_x
        elif self.cbOriginX.ItemsSource:
            self.cbOriginX.SelectedIndex = 0
            
        if prev_y in self.cbOriginY.ItemsSource:
            self.cbOriginY.SelectedItem = prev_y
        elif self.cbOriginY.ItemsSource:
            self.cbOriginY.SelectedIndex = 0

    def schedule_preview_update(self):
        def _update():
            self.update_origin_combos()
            self.update_totals()
            self.update_preview()
        self.Dispatcher.BeginInvoke(Action(_update), DispatcherPriority.Background)

    def update_totals(self):
        if not hasattr(self, 'tbTotalX') or not hasattr(self, 'tbTotalY'):
            return
            
        total_x = 0.0
        for item in self.listX:
            try:
                total_x += float(item.Distance)
            except:
                pass
                
        total_y = 0.0
        for item in self.listY:
            try:
                total_y += float(item.Distance)
            except:
                pass
                
        def format_dist(val):
            if val == int(val):
                return "{} mm".format(int(val))
            return "{:.2f} mm".format(val)
            
        self.tbTotalX.Text = format_dist(total_x)
        self.tbTotalY.Text = format_dist(total_y)

    def update_names_X(self, *args):
        if getattr(self, 'listX', None) is None: return
        start_name = self.tbStartX.Text
        is_numeric = self.cbPatternX.SelectedIndex == 0
        names = generate_names(start_name, len(self.listX), is_numeric)
        for i, item in enumerate(self.listX):
            item.Name = names[i]
            if i == 0:
                item.Distance = "0"
        self.dgX.Items.Refresh()
        self.schedule_preview_update()

    def update_names_Y(self, *args):
        if getattr(self, 'listY', None) is None: return
        start_name = self.tbStartY.Text
        is_numeric = self.cbPatternY.SelectedIndex == 0
        names = generate_names(start_name, len(self.listY), is_numeric)
        for i, item in enumerate(self.listY):
            item.Name = names[i]
            if i == 0:
                item.Distance = "0"
        self.dgY.Items.Refresh()
        self.schedule_preview_update()

    def tbStartX_TextChanged(self, sender, args):
        self.update_names_X()

    def cbPatternX_SelectionChanged(self, sender, args):
        self.update_names_X()

    def dg_CellEditEnding(self, sender, args):
        self.schedule_preview_update()

    def cbOrigin_SelectionChanged(self, sender, args):
        self.schedule_preview_update()

    def previewCanvas_SizeChanged(self, sender, args):
        self.update_preview()

    def btnAddX_Click(self, sender, args):
        if len(self.listX) > 0:
            last_name = self.listX[len(self.listX) - 1].Name
        else:
            last_name = self.tbStartX.Text
        
        is_numeric = self.cbPatternX.SelectedIndex == 0
        names = generate_names(last_name, 2, is_numeric)
        next_name = names[1] if len(names) > 1 else last_name + "_1"
        
        next_dist = "4000"
        if len(self.listX) > 0:
            last_item = self.listX[len(self.listX) - 1]
            try:
                if float(last_item.Distance) != 0:
                    next_dist = str(last_item.Distance).strip()
            except:
                pass
                
        self.listX.Add(GridItem(next_name, next_dist))
        self.schedule_preview_update()

    def btnRemoveX_Click(self, sender, args):
        if len(self.listX) > 1:
            idx = self.dgX.SelectedIndex
            if idx >= 0:
                self.listX.RemoveAt(idx)
            else:
                self.listX.RemoveAt(len(self.listX)-1)
            if len(self.listX) > 0 and self.listX[0].Distance != "0":
                self.listX[0].Distance = "0"
            self.dgX.Items.Refresh()
            self.schedule_preview_update()

    def btnReverseX_Click(self, sender, args):
        if len(self.listX) < 2: return
        items = list(self.listX)
        names = [item.Name for item in items][::-1]
        dists = [item.Distance for item in items]
        dists = ["0"] + dists[1:][::-1]
        
        for i, item in enumerate(self.listX):
            item.Name = names[i]
            item.Distance = dists[i]
            
        self.dgX.Items.Refresh()
        self.schedule_preview_update()

    def tbStartY_TextChanged(self, sender, args):
        self.update_names_Y()

    def cbPatternY_SelectionChanged(self, sender, args):
        self.update_names_Y()

    def btnAddY_Click(self, sender, args):
        if len(self.listY) > 0:
            last_name = self.listY[len(self.listY) - 1].Name
        else:
            last_name = self.tbStartY.Text
        
        is_numeric = self.cbPatternY.SelectedIndex == 0
        names = generate_names(last_name, 2, is_numeric)
        next_name = names[1] if len(names) > 1 else last_name + "_1"
        
        next_dist = "4000"
        if len(self.listY) > 0:
            last_item = self.listY[len(self.listY) - 1]
            try:
                if float(last_item.Distance) != 0:
                    next_dist = str(last_item.Distance).strip()
            except:
                pass
                
        self.listY.Add(GridItem(next_name, next_dist))
        self.schedule_preview_update()

    def btnRemoveY_Click(self, sender, args):
        if len(self.listY) > 1:
            idx = self.dgY.SelectedIndex
            if idx >= 0:
                self.listY.RemoveAt(idx)
            else:
                self.listY.RemoveAt(len(self.listY)-1)
            if len(self.listY) > 0 and self.listY[0].Distance != "0":
                self.listY[0].Distance = "0"
            self.dgY.Items.Refresh()
            self.schedule_preview_update()

    def btnReverseY_Click(self, sender, args):
        if len(self.listY) < 2: return
        items = list(self.listY)
        names = [item.Name for item in items][::-1]
        dists = [item.Distance for item in items]
        dists = ["0"] + dists[1:][::-1]
        
        for i, item in enumerate(self.listY):
            item.Name = names[i]
            item.Distance = dists[i]
            
        self.dgY.Items.Refresh()
        self.schedule_preview_update()

    def btnCancel_Click(self, sender, args):
        self.Close()

    def get_coordinates(self):
        x_data = []
        current_x = 0.0
        for item in self.listX:
            try:
                dist = float(item.Distance)
            except:
                dist = 0.0
            current_x += dist
            x_data.append({'name': item.Name, 'raw_coord': current_x})
            
        y_data = []
        current_y = 0.0
        for item in self.listY:
            try:
                dist = float(item.Distance)
            except:
                dist = 0.0
            current_y += dist
            y_data.append({'name': item.Name, 'raw_coord': current_y})

        # Adjust for Origin X
        origin_x_name = self.cbOriginX.SelectedItem
        offset_x = 0.0
        if origin_x_name:
            for info in x_data:
                if info['name'] == origin_x_name:
                    offset_x = info['raw_coord']
                    break
        for info in x_data:
            info['coord'] = info['raw_coord'] - offset_x

        # Adjust for Origin Y
        origin_y_name = self.cbOriginY.SelectedItem
        offset_y = 0.0
        if origin_y_name:
            for info in y_data:
                if info['name'] == origin_y_name:
                    offset_y = info['raw_coord']
                    break
        for info in y_data:
            info['coord'] = info['raw_coord'] - offset_y

        return x_data, y_data

    def update_preview(self):
        if not hasattr(self, 'previewCanvas'): return
        self.previewCanvas.Children.Clear()
        
        x_data, y_data = self.get_coordinates()
        if not x_data and not y_data: return
        
        width = self.previewCanvas.ActualWidth
        height = self.previewCanvas.ActualHeight
        if width <= 0 or height <= 0: return
        
        # Bounding box
        min_x = min([d['coord'] for d in x_data]) if x_data else 0
        max_x = max([d['coord'] for d in x_data]) if x_data else 10000
        min_y = min([d['coord'] for d in y_data]) if y_data else 0
        max_y = max([d['coord'] for d in y_data]) if y_data else 10000
        
        range_x = max_x - min_x
        if range_x == 0: range_x = 10000
        range_y = max_y - min_y
        if range_y == 0: range_y = 10000
        
        pad_x = range_x * 0.25
        pad_y = range_y * 0.25
        
        min_x -= pad_x
        max_x += pad_x
        min_y -= pad_y
        max_y += pad_y
        
        range_x = max_x - min_x
        range_y = max_y - min_y
        
        scale_x = width / range_x
        scale_y = height / range_y
        scale = min(scale_x, scale_y)
        
        offset_canvas_x = (width - range_x * scale) / 2
        offset_canvas_y = (height - range_y * scale) / 2
        
        def to_canvas(cx, cy):
            px = (cx - min_x) * scale + offset_canvas_x
            py = height - ((cy - min_y) * scale + offset_canvas_y)
            return px, py
            
        def create_bubble(name, x, y):
            b = Border(Width=24, Height=24, CornerRadius=CornerRadius(12), BorderBrush=Brushes.Black, BorderThickness=Thickness(1), Background=Brushes.White)
            tb = TextBlock(Text=name, TextAlignment=TextAlignment.Center, VerticalAlignment=VerticalAlignment.Center, HorizontalAlignment=HorizontalAlignment.Center)
            b.Child = tb
            Canvas.SetLeft(b, x - 12)
            Canvas.SetTop(b, y - 12)
            return b

        dash_array = DoubleCollection()
        dash_array.Add(10.0)
        dash_array.Add(5.0)
        dash_array.Add(2.0)
        dash_array.Add(5.0)
        
        # Origin Crosshair
        origin_px, origin_py = to_canvas(0, 0)
        line1 = Line(X1=origin_px-15, Y1=origin_py, X2=origin_px+15, Y2=origin_py, Stroke=Brushes.Red, StrokeThickness=2)
        line2 = Line(X1=origin_px, Y1=origin_py-15, X2=origin_px, Y2=origin_py+15, Stroke=Brushes.Red, StrokeThickness=2)
        self.previewCanvas.Children.Add(line1)
        self.previewCanvas.Children.Add(line2)

        # Y grids
        for d in y_data:
            cy = d['coord']
            p1_x, p1_y = to_canvas(min_x + pad_x/3, cy)
            p2_x, p2_y = to_canvas(max_x - pad_x/3, cy)
            
            line = Line(X1=p1_x, Y1=p1_y, X2=p2_x, Y2=p2_y, Stroke=Brushes.Gray, StrokeThickness=1)
            line.StrokeDashArray = dash_array
            self.previewCanvas.Children.Add(line)
            self.previewCanvas.Children.Add(create_bubble(d['name'], p1_x, p1_y))

        # X grids
        for d in x_data:
            cx = d['coord']
            p1_x, p1_y = to_canvas(cx, min_y + pad_y/3)
            p2_x, p2_y = to_canvas(cx, max_y - pad_y/3)
            
            line = Line(X1=p1_x, Y1=p1_y, X2=p2_x, Y2=p2_y, Stroke=Brushes.Gray, StrokeThickness=1)
            line.StrokeDashArray = dash_array
            self.previewCanvas.Children.Add(line)
            self.previewCanvas.Children.Add(create_bubble(d['name'], p2_x, p2_y))

    def btnCreate_Click(self, sender, args):
        self.create_grids_in_revit()
        self.Close()

    def create_grids_in_revit(self):
        try:
            x_data, y_data = self.get_coordinates()
                
            def mm_to_ft(mm):
                return mm / 304.8
                
            def set_unique_grid_name(grid, base_name):
                name = str(base_name).strip()
                if not name:
                    name = "Grid"
                count = 1
                while count <= 100:
                    try:
                        grid.Name = name
                        break
                    except:
                        name = "{}_{}".format(base_name, count)
                        count += 1

            with revit.Transaction("Create Grids"):
                created_grids = []
                
                margin = mm_to_ft(GRID_EXTENSION_MM)
                
                x_coords = [mm_to_ft(d['coord']) for d in x_data]
                y_coords = [mm_to_ft(d['coord']) for d in y_data]
                
                x_min = min(x_coords) if x_coords else mm_to_ft(-2000)
                x_max = max(x_coords) if x_coords else mm_to_ft(10000)
                y_min = min(y_coords) if y_coords else mm_to_ft(-2000)
                y_max = max(y_coords) if y_coords else mm_to_ft(10000)
                
                for x_info in x_data:
                    coord_ft = mm_to_ft(x_info['coord'])
                    p1 = DB.XYZ(coord_ft, y_min - margin, 0)
                    p2 = DB.XYZ(coord_ft, y_max + margin, 0)
                    line = DB.Line.CreateBound(p1, p2)
                    grid = DB.Grid.Create(doc, line)
                    set_unique_grid_name(grid, x_info['name'])
                    created_grids.append(grid)
                
                for y_info in y_data:
                    coord_ft = mm_to_ft(y_info['coord'])
                    p1 = DB.XYZ(x_max + margin, coord_ft, 0)
                    p2 = DB.XYZ(x_min - margin, coord_ft, 0)
                    line = DB.Line.CreateBound(p1, p2)
                    grid = DB.Grid.Create(doc, line)
                    set_unique_grid_name(grid, y_info['name'])
                    created_grids.append(grid)
                    
            forms.alert("Đã tạo thành công {} trục lưới (Grid).".format(len(created_grids)), title="Thành công")
        except Exception as e:
            import traceback
            forms.alert("Lỗi: {}\n{}".format(str(e), traceback.format_exc()), title="Lỗi")

if __name__ == '__main__':
    GridManagerWindow('ui.xaml').ShowDialog()
