# -*- coding: utf-8 -*-
"""Find elements whose bounding boxes coincide within a tolerance."""

__title__ = "Find\nDuplicated"
__doc__ = u"""Tìm các đối tượng trùng nhau về hình khối (chồng lên nhau).

So sánh thuần túy hình học: hai đối tượng được coi là trùng khi bounding box
của chúng khớp nhau trong phạm vi dung sai - không phân biệt Category, Type,
Family hay Group.

Cách dùng:
1. Chọn phạm vi: toàn bộ dự án / view hiện tại / các đối tượng đang chọn.
2. Nhập dung sai (mm).
3. Bảng kết quả hiện ra: chọn dòng để highlight trong Revit, tích chọn hàng
   loạt rồi xóa. Báo cáo chi tiết nằm trong cửa sổ Output.

Tool bỏ qua Level, Grid, Reference Plane, link... để tránh xóa nhầm gây mất
dữ liệu hàng loạt."""

import sys
import traceback
import math

try:
    import clr
    clr.AddReference('RevitAPI')
    clr.AddReference('RevitAPIUI')
    from Autodesk.Revit.DB import (FilteredElementCollector, FamilyInstance, Group,
                                   ElementId, Transaction, BuiltInCategory, View,
                                   CategoryType, RevitLinkInstance, TransactionStatus,
                                   IFailuresPreprocessor, FailureProcessingResult)
    from Autodesk.Revit.UI import (TaskDialog, TaskDialogCommonButtons, TaskDialogResult,
                                   TaskDialogCommandLinkId)
    from pyrevit import script, forms
    from System.Collections.Generic import List
except Exception as e:
    sys.stdout.write("Error importing libraries:\n" + str(e) + "\n")
    sys.stdout.flush()
    raise

uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document
output = script.get_output()

# ---------------------------------------------------------------- settings ---
DEFAULT_TOLERANCE_MM = 5.0   # dung sai mặc định gợi ý trong ô nhập
NEAR_FACTOR = 10.0           # bán kính quét thống kê "suýt trùng" = 10 x dung sai
MAX_NEAR_MISSES = 2000       # giới hạn số cặp suýt trùng ghi lại
MM_PER_FT = 304.8

# Category tuyệt đối không đụng tới: xóa nhầm sẽ kéo theo mất dữ liệu hàng loạt.
BLACKLIST_BIC_NAMES = [
    "OST_Sheets",
    "OST_Views",
    "OST_TitleBlocks",
    "OST_Levels",
    "OST_Grids",
    "OST_CLines",            # Reference Planes
    "OST_VolumeOfInterest",  # Scope Boxes
    "OST_ProjectBasePoint",
    "OST_SharedBasePoint",
    "OST_SitePoint",
    "OST_RvtLinks",
    "OST_Rooms",
    "OST_MEPSpaces",
    "OST_Areas",
    "OST_Cameras",
    "OST_Viewers",
    # Thành phần con của Curtain Wall: Revit tự sinh, không xóa lẻ được.
    # Muốn dọn curtain wall trùng thì xóa chính bức Wall, panel/mullion đi theo.
    "OST_CurtainGrids",
    "OST_CurtainWallPanels",
    "OST_CurtainWallMullions",
]


class WarningSwallower(IFailuresPreprocessor):
    """Nuốt các warning khi xóa để Revit không cố mở hộp thoại rồi rollback."""

    def PreprocessFailures(self, failures_accessor):
        try:
            failures_accessor.DeleteAllWarnings()
        except Exception:
            pass
        return FailureProcessingResult.Continue


def alert(message, title=u"Find Duplicated"):
    TaskDialog.Show(title, message)


def confirm(message, title=u"Xác nhận"):
    dialog = TaskDialog(title)
    dialog.MainInstruction = message
    dialog.CommonButtons = TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No
    return dialog.Show() == TaskDialogResult.Yes


def id_value(element_id):
    """ElementId.Value (Revit 2024+) hoặc IntegerValue (các bản cũ)."""
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


BLACKLIST_IDS = set()
for bic_name in BLACKLIST_BIC_NAMES:
    try:
        BLACKLIST_IDS.add(id_value(ElementId(getattr(BuiltInCategory, bic_name))))
    except Exception:
        pass   # category không tồn tại ở phiên bản Revit này


def category_name(element):
    try:
        return element.Category.Name if element.Category else u"<no category>"
    except Exception:
        return u"<no category>"


def is_model_element(element):
    """Chỉ nhận các đối tượng mô hình an toàn để so sánh và xóa."""
    if isinstance(element, (View, RevitLinkInstance)):
        return False
    try:
        category = element.Category
    except Exception:
        return False
    if category is None:
        return False
    try:
        if category.CategoryType != CategoryType.Model:
            return False
    except Exception:
        return False
    return id_value(category.Id) not in BLACKLIST_IDS


def type_name(element):
    """Tên Type, chỉ dùng để hiển thị trong báo cáo."""
    if isinstance(element, Group):
        try:
            return u"Group: %s" % element.GroupType.Name
        except Exception:
            return u"Group: <?>"
    if isinstance(element, FamilyInstance):
        try:
            return u"%s : %s" % (element.Symbol.Family.Name, element.Symbol.Name)
        except Exception:
            pass
    try:
        etype = doc.GetElement(element.GetTypeId())
        if etype is not None:
            return etype.Name
    except Exception:
        pass
    try:
        return element.Name
    except Exception:
        return u"<no name>"


def describe(element):
    return u"%s - %s" % (category_name(element), type_name(element))


def shape_of(element):
    """(tâm, kích thước) của bounding box theo feet; None nếu không có hình khối."""
    try:
        bbox = element.get_BoundingBox(None)
    except Exception:
        bbox = None
    if not bbox:
        return None
    low, high = bbox.Min, bbox.Max
    center = ((low.X + high.X) / 2.0,
              (low.Y + high.Y) / 2.0,
              (low.Z + high.Z) / 2.0)
    size = (high.X - low.X, high.Y - low.Y, high.Z - low.Z)
    return center, size


def gap(triple_a, triple_b):
    """Sai lệch lớn nhất giữa 2 bộ 3 số, theo feet."""
    return max(abs(a - b) for a, b in zip(triple_a, triple_b))


def print_counter(title, counter, limit=15):
    if not counter:
        return
    output.print_md(u"**{}**".format(title))
    items = sorted(counter.items(), key=lambda kv: -kv[1])
    for name, count in items[:limit]:
        print(u"   {} : {}".format(name, count))
    if len(items) > limit:
        print(u"   ... và {} category khác".format(len(items) - limit))


# --------------------------------------------------------------- phạm vi ----
selected_ids = list(uidoc.Selection.GetElementIds())

mode_dialog = TaskDialog(u"Find Duplicated")
mode_dialog.MainInstruction = u"Chọn phạm vi kiểm tra trùng hình khối"
mode_dialog.AddCommandLink(TaskDialogCommandLinkId.CommandLink1, u"Toàn bộ dự án",
                           u"Quét mọi đối tượng mô hình trong file (có thể chậm).")
mode_dialog.AddCommandLink(TaskDialogCommandLinkId.CommandLink2, u"Trong view hiện tại",
                           u"Chỉ các đối tượng đang nhìn thấy trong view: {}."
                           .format(doc.ActiveView.Name))
if selected_ids:
    mode_dialog.AddCommandLink(TaskDialogCommandLinkId.CommandLink3,
                               u"Trong các đối tượng đang chọn",
                               u"Đang chọn {} đối tượng.".format(len(selected_ids)))
else:
    mode_dialog.AddCommandLink(TaskDialogCommandLinkId.CommandLink3,
                               u"Trong các đối tượng đang chọn",
                               u"Chưa chọn đối tượng nào - hãy chọn trước rồi chạy lại.")
mode_dialog.CommonButtons = TaskDialogCommonButtons.Cancel
mode = mode_dialog.Show()


def collect(view_id=None):
    if view_id is None:
        collector = FilteredElementCollector(doc)
    else:
        collector = FilteredElementCollector(doc, view_id)
    return list(collector.WhereElementIsNotElementType())


if mode == TaskDialogResult.CommandLink1:
    elements = collect()
    scope = u"trong toàn bộ dự án"
elif mode == TaskDialogResult.CommandLink2:
    elements = collect(doc.ActiveView.Id)
    scope = u"trong view {}".format(doc.ActiveView.Name)
elif mode == TaskDialogResult.CommandLink3:
    if not selected_ids:
        alert(u"Chưa chọn đối tượng nào. Hãy chọn trước rồi chạy lại tool.")
        script.exit()
    elements = [doc.GetElement(eid) for eid in selected_ids]
    scope = u"trong vùng chọn"
else:
    script.exit()

# --------------------------------------------------------------- dung sai ---
answer = forms.ask_for_string(default=str(DEFAULT_TOLERANCE_MM),
                              prompt=u"Dung sai (mm) cho cả vị trí và kích thước.\n"
                                     u"Vật thể xuất từ Tekla thường lệch vài mm - "
                                     u"thử 5, 10 hoặc 20 nếu còn sót.",
                              title=u"Find Duplicated - dung sai")
if answer is None:
    script.exit()
try:
    TOLERANCE_MM = abs(float(answer.replace(u",", u".").strip()))
except ValueError:
    TOLERANCE_MM = DEFAULT_TOLERANCE_MM
    alert(u"Giá trị không hợp lệ, dùng mặc định {} mm.".format(TOLERANCE_MM))

TOL_FT = TOLERANCE_MM / MM_PER_FT
NEAR_FT = TOL_FT * NEAR_FACTOR      # bán kính thống kê "suýt trùng"
CELL = max(NEAR_FT, 1e-6)           # ô lưới cho spatial hash

# ------------------------------------------------------------- thu thập -----
candidates = []
size_by_id = {}
checked_categories = {}
skipped_categories = {}

for element in elements:
    if element is None:
        continue
    name = category_name(element)
    if not is_model_element(element):
        skipped_categories[name] = skipped_categories.get(name, 0) + 1
        continue
    shape = shape_of(element)
    if shape is None:
        skipped_categories[name] = skipped_categories.get(name, 0) + 1
        continue
    center, size = shape
    candidates.append((element, center, size))
    size_by_id[id_value(element.Id)] = size
    checked_categories[name] = checked_categories.get(name, 0) + 1

if not candidates:
    alert(u"Không tìm thấy đối tượng nào có hình khối để kiểm tra.")
    script.exit()

# ---------------------------------------------------------------- matching ---
# Spatial hash theo tâm bounding box: chỉ so sánh các đối tượng ở ô lưới kề nhau.
grid = {}
for index, item in enumerate(candidates):
    center = item[1]
    cell = (int(math.floor(center[0] / CELL)),
            int(math.floor(center[1] / CELL)),
            int(math.floor(center[2] / CELL)))
    grid.setdefault(cell, []).append(index)

offsets = [(dx, dy, dz)
           for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]

# Gom cụm quanh 1 phần tử gốc: mọi thành viên đều phải khớp với phần tử gốc,
# tránh hiệu ứng dây chuyền gộp nhầm cả model thành một nhóm.
assigned = [False] * len(candidates)
clusters = []
near_misses = []

for index in range(len(candidates)):
    if assigned[index]:
        continue
    element, center, size = candidates[index]
    cx = int(math.floor(center[0] / CELL))
    cy = int(math.floor(center[1] / CELL))
    cz = int(math.floor(center[2] / CELL))
    members = [index]
    assigned[index] = True
    for dx, dy, dz in offsets:
        neighbours = grid.get((cx + dx, cy + dy, cz + dz))
        if not neighbours:
            continue
        for other_index in neighbours:
            if assigned[other_index]:
                continue
            other, other_center, other_size = candidates[other_index]
            center_gap = gap(center, other_center)
            if center_gap > NEAR_FT:
                continue
            size_gap = gap(size, other_size)
            if center_gap <= TOL_FT and size_gap <= TOL_FT:
                members.append(other_index)
                assigned[other_index] = True
            elif len(near_misses) < MAX_NEAR_MISSES:
                near_misses.append((center_gap * MM_PER_FT, size_gap * MM_PER_FT,
                                    element, other))
    if len(members) > 1:
        clusters.append([candidates[i][0] for i in members])


def print_near_misses(pairs, limit=20):
    """Các cặp gần trùng nhưng vượt dung sai - để biết cần nới bao nhiêu."""
    if not pairs:
        return
    output.print_md(u"## Suýt trùng: {} cặp (vượt dung sai {} mm)"
                    .format(len(pairs), TOLERANCE_MM))
    output.print_md(u"Nếu cặp nào đúng là trùng, chạy lại với dung sai lớn hơn "
                    u"giá trị lệch của cặp đó.")
    for center_gap, size_gap, element_a, element_b in sorted(pairs,
                                                            key=lambda p: p[0])[:limit]:
        print(u"   lệch tâm {:.1f} mm | lệch kích thước {:.1f} mm".format(center_gap,
                                                                         size_gap))
        print(u"      {} | Id: {} | {}".format(output.linkify(element_a.Id),
                                               id_value(element_a.Id),
                                               describe(element_a)))
        print(u"      {} | Id: {} | {}".format(output.linkify(element_b.Id),
                                               id_value(element_b.Id),
                                               describe(element_b)))
    if len(pairs) > limit:
        print(u"   ... và {} cặp khác".format(len(pairs) - limit))


# ------------------------------------------------------------------ report ---
output.print_md(u"# Find Duplicated")
output.print_md(u"Đã kiểm tra **{}** đối tượng {} - so sánh bounding box "
                u"(tâm + kích thước) với dung sai **{} mm**."
                .format(len(candidates), scope, TOLERANCE_MM))

if not clusters:
    output.print_md(u"## Không có đối tượng nào trùng hình khối.")
    print_counter(u"Đã kiểm tra theo category:", checked_categories)
    print_counter(u"Đã bỏ qua:", skipped_categories)
    print_near_misses(near_misses)
    alert(u"Không tìm thấy đối tượng trùng.\n"
          u"Xem Output: có {} cặp suýt trùng.".format(len(near_misses)))
    script.exit()

duplicate_ids = []   # các bản sao thừa (giữ lại 1 phần tử mỗi nhóm)
all_ids = []
clusters.sort(key=lambda c: -len(c))

for index, cluster in enumerate(clusters, 1):
    output.print_md(u"### {}. {} - {} bản trùng"
                    .format(index, describe(cluster[0]), len(cluster)))
    for position, element in enumerate(cluster):
        tag = u"giữ lại" if position == 0 else u"trùng"
        print(u"   {} | {} | Id: {} | {}".format(tag.ljust(8),
                                                 output.linkify(element.Id),
                                                 id_value(element.Id),
                                                 describe(element)))
        all_ids.append(element.Id)
        if position > 0:
            duplicate_ids.append(element.Id)

output.print_md(u"## Tổng kết: {} nhóm trùng, {} đối tượng thừa."
                .format(len(clusters), len(duplicate_ids)))
print_counter(u"Đã bỏ qua:", skipped_categories)
print_near_misses(near_misses)



# ------------------------------------------------------------------- bảng ---
# Bảng dạng ma trận: mỗi dòng là một nhóm trùng, mỗi cột là một Category.
# Nhờ vậy có thể tích cả cột để xóa hàng loạt cấu kiện cùng loại.
from pyrevit.framework import Controls, Data, Windows, Input
from System.Windows.Markup import XamlReader

CELL_TEMPLATE = u'''<DataTemplate
    xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation">
  <CheckBox IsChecked="{{Binding chk{i}, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}}"
            IsEnabled="{{Binding has{i}}}"
            Content="{{Binding txt{i}}}"
            Margin="4,2" VerticalContentAlignment="Center"/>
</DataTemplate>'''


def safe(method):
    """Bọc event handler: lỗi hiện ở thanh trạng thái + Output, không làm sập cửa sổ."""
    def wrapper(self, sender, args):
        try:
            return method(self, sender, args)
        except Exception:
            detail = traceback.format_exc()
            try:
                self.status.Text = u"Lỗi: {}".format(detail.strip().splitlines()[-1])
            except Exception:
                pass
            output.print_md(u"### Lỗi trong `{}`".format(method.__name__))
            print(detail)
    wrapper.__name__ = method.__name__
    return wrapper


class Item(object):
    """Ảnh chụp thông tin element.

    Không giữ tham chiếu tới đối tượng Element: sau khi xóa (kể cả xóa kéo theo),
    mọi truy cập vào Element cũ đều ném InvalidObjectException.
    """

    def __init__(self, element):
        self.eid = element.Id                 # ElementId vẫn hợp lệ sau khi xóa
        self.iid = id_value(element.Id)
        self.category = category_name(element)
        self.type_name = type_name(element)


def cell_text(items):
    """Nội dung ô: id + type, hoặc số lượng nếu nhóm có nhiều cái cùng category."""
    if not items:
        return u""
    if len(items) == 1:
        return u"{} · {}".format(items[0].iid, items[0].type_name)
    return u"{} cái: {}".format(len(items),
                                u", ".join(str(i.iid) for i in items))


def make_check_property(index):
    name = 'chk%d' % index

    def getter(self):
        return self.flags[index]

    def setter(self, value):
        if self.flags[index] != value:
            self.flags[index] = value
            self.OnPropertyChanged(name)

    return property(getter, setter)


def make_readonly_property(attr, index):
    def getter(self):
        return getattr(self, attr)[index]
    return property(getter)


def make_row_class(column_count):
    """Tạo lớp dòng với đúng số cột hiện có (chk0/txt0/has0, chk1/...)."""
    members = {
        # WPF chỉ bind được vào property của lớp, không bind vào attribute rời
        'group_no': property(lambda self: self._group_no),
        'total': property(lambda self: self._total),
    }
    for index in range(column_count):
        members['chk%d' % index] = make_check_property(index)
        members['txt%d' % index] = make_readonly_property('texts', index)
        members['has%d' % index] = make_readonly_property('flags_enabled', index)
    return type('DuplicateRow', (forms.Reactive,), members)


class DuplicateWindow(forms.WPFWindow):
    """Bảng nhóm trùng: highlight, tích theo cột / theo dòng và xóa hàng loạt."""

    def __init__(self, xaml_file, clusters):
        forms.WPFWindow.__init__(self, xaml_file)
        self.groups = [[Item(element) for element in cluster] for cluster in clusters]
        self.build_table()

    # ------------------------------------------------------------ dựng bảng --
    def build_table(self):
        counts = {}
        for group in self.groups:
            for item in group:
                counts[item.category] = counts.get(item.category, 0) + 1
        self.categories = sorted(counts.keys(), key=lambda n: (-counts[n], n))

        row_class = make_row_class(len(self.categories))
        self.rows = []
        for group_no, group in enumerate(self.groups, 1):
            by_category = {}
            for item in group:
                by_category.setdefault(item.category, []).append(item)
            row = row_class()
            row._group_no = group_no
            row._total = len(group)
            row.cells = [by_category.get(name, []) for name in self.categories]
            row.texts = [cell_text(cell) for cell in row.cells]
            row.flags_enabled = [len(cell) > 0 for cell in row.cells]
            row.flags = [False] * len(self.categories)
            self.rows.append(row)

        self.grid.Columns.Clear()
        group_column = Controls.DataGridTextColumn()
        group_column.Header = u"Nhóm"
        group_column.Binding = Data.Binding('group_no')
        group_column.IsReadOnly = True
        group_column.Width = Controls.DataGridLength(55)
        self.grid.Columns.Add(group_column)

        total_column = Controls.DataGridTextColumn()
        total_column.Header = u"Số bản"
        total_column.Binding = Data.Binding('total')
        total_column.IsReadOnly = True
        total_column.Width = Controls.DataGridLength(60)
        self.grid.Columns.Add(total_column)

        for index, name in enumerate(self.categories):
            column = Controls.DataGridTemplateColumn()
            column.Header = u"{} ({})".format(name, counts[name])
            column.CellTemplate = XamlReader.Parse(CELL_TEMPLATE.format(i=index))
            column.Width = Controls.DataGridLength(1, Controls.DataGridLengthUnitType.Star)
            self.grid.Columns.Add(column)

        self.column_buttons.Children.Clear()
        for index, name in enumerate(self.categories):
            button = Controls.Button()
            button.Content = u"Tích cột: {} ({})".format(name, counts[name])
            button.Padding = Windows.Thickness(10, 4, 10, 4)
            button.Margin = Windows.Thickness(0, 0, 6, 6)
            button.Click += self.make_column_handler(index)
            self.column_buttons.Children.Add(button)

        self.header.Text = (u"{} nhóm trùng - {} đối tượng - dung sai {} mm ({})"
                            .format(len(self.groups),
                                    sum(len(g) for g in self.groups),
                                    TOLERANCE_MM, scope))
        self.grid.ItemsSource = None
        self.grid.ItemsSource = self.rows
        self.update_status()

    def make_column_handler(self, index):
        def handler(sender, args):
            try:
                self.check_column(index)
            except Exception:
                detail = traceback.format_exc()
                self.status.Text = u"Lỗi: {}".format(detail.strip().splitlines()[-1])
                print(detail)
        return handler

    # --------------------------------------------------------------- helpers --
    def target_rows(self):
        """Các dòng đang chọn, hoặc toàn bộ nếu không chọn dòng nào."""
        selected = list(self.grid.SelectedItems)
        return selected if selected else self.rows

    def check_column(self, index):
        touched = 0
        for row in self.target_rows():
            if row.flags_enabled[index]:
                setattr(row, 'chk%d' % index, True)
                touched += 1
        self.refresh()
        self.status.Text = u"Đã tích cột '{}' trên {} dòng.".format(
            self.categories[index], touched)

    def set_rows_checked(self, rows, state):
        """Tích / bỏ tích mọi ô có dữ liệu của các dòng cho trước."""
        touched = 0
        for row in rows:
            for index, enabled in enumerate(row.flags_enabled):
                if enabled:
                    setattr(row, 'chk%d' % index, state)
                    touched += 1
        self.refresh()
        return touched

    def checked_items(self):
        result = []
        for row in self.rows:
            for index, flag in enumerate(row.flags):
                if flag:
                    result.extend(row.cells[index])
        return result

    def items_of_rows(self, rows):
        result = []
        for row in rows:
            for cell in row.cells:
                result.extend(cell)
        return result

    def refresh(self):
        # Các thuộc tính chk là reactive nên UI tự cập nhật;
        # không gán lại ItemsSource để không mất vùng chọn Ctrl / Shift.
        self.update_status()

    def update_status(self):
        self.status.Text = u"Đã tích {} đối tượng / {} nhóm.".format(
            len(self.checked_items()), len(self.rows))

    def highlight(self, items, zoom=False):
        id_list = List[ElementId]()
        for item in items:
            id_list.Add(item.eid)
        try:
            uidoc.Selection.SetElementIds(id_list)
            if zoom and id_list.Count:
                uidoc.ShowElements(id_list)
            uidoc.RefreshActiveView()
        except Exception as error:
            self.status.Text = u"Không highlight được: {}".format(error)

    # ---------------------------------------------------------------- events --
    @safe
    def selection_changed(self, sender, args):
        if self.auto_highlight.IsChecked:
            self.highlight(self.items_of_rows(list(self.grid.SelectedItems)))

    @safe
    def zoom_selected(self, sender, args):
        items = self.items_of_rows(list(self.grid.SelectedItems))
        if items:
            self.highlight(items, zoom=True)

    @safe
    def uncheck_all(self, sender, args):
        self.set_rows_checked(self.rows, False)

    @safe
    def check_selected_rows(self, sender, args):
        rows = list(self.grid.SelectedItems)
        if not rows:
            self.status.Text = u"Chưa chọn dòng nào (dùng Ctrl / Shift để chọn nhiều)."
            return
        touched = self.set_rows_checked(rows, True)
        self.status.Text = u"Đã tích {} ô trên {} dòng.".format(touched, len(rows))

    @safe
    def uncheck_selected_rows(self, sender, args):
        rows = list(self.grid.SelectedItems)
        if not rows:
            self.status.Text = u"Chưa chọn dòng nào."
            return
        self.set_rows_checked(rows, False)

    @safe
    def select_all_rows(self, sender, args):
        self.grid.SelectAll()

    @safe
    def grid_key_down(self, sender, args):
        """Space: đảo trạng thái tích của các dòng đang chọn."""
        if args.Key != Input.Key.Space:
            return
        rows = list(self.grid.SelectedItems)
        if not rows:
            return
        all_checked = True
        for row in rows:
            for index, enabled in enumerate(row.flags_enabled):
                if enabled and not row.flags[index]:
                    all_checked = False
                    break
            if not all_checked:
                break
        self.set_rows_checked(rows, not all_checked)
        args.Handled = True

    @safe
    def select_checked(self, sender, args):
        items = self.checked_items()
        if not items:
            self.status.Text = u"Chưa tích ô nào."
            return
        self.highlight(items)
        self.status.Text = u"Đã chọn {} đối tượng trong Revit.".format(len(items))

    @safe
    def close_window(self, sender, args):
        self.Close()

    @safe
    def delete_checked(self, sender, args):
        targets = self.checked_items()
        if not targets:
            self.status.Text = u"Chưa tích ô nào để xóa."
            return

        # Không để nhóm nào bị xóa sạch - luôn giữ lại 1 đối tượng mỗi nhóm
        target_ids = set(item.iid for item in targets)
        rescued = []
        for row in self.rows:
            group_ids = [item.iid for item in self.items_of_rows([row])]
            if group_ids and all(i in target_ids for i in group_ids):
                target_ids.discard(group_ids[0])
                rescued.append(row.group_no)
        if rescued:
            if not confirm(u"{} nhóm bị tích hết tất cả các cột. Tool sẽ tự giữ lại "
                           u"1 đối tượng ở mỗi nhóm đó (nhóm: {}).\n\nTiếp tục?"
                           .format(len(rescued),
                                   u", ".join(str(g) for g in rescued[:20])),
                           u"Giữ lại 1 đối tượng mỗi nhóm"):
                return
        targets = [item for item in targets if item.iid in target_ids]
        if not targets:
            self.status.Text = u"Không còn đối tượng nào để xóa."
            return

        if not confirm(u"Xóa {} đối tượng đã tích?\nCó thể Undo bằng Ctrl+Z."
                       .format(len(targets))):
            return

        self.highlight([])   # bỏ chọn trong Revit trước khi xóa

        requested = len(targets)
        removed = set()
        failed = []
        transaction = Transaction(doc, "Delete duplicated elements")
        transaction.Start()
        # Cửa sổ modal đang mở: nếu để Revit tự hiện hộp thoại cảnh báo thì nó
        # không hiện được và âm thầm rollback cả transaction -> báo đã xóa nhưng
        # model không đổi. Tắt modal handling và tự nuốt warning.
        options = transaction.GetFailureHandlingOptions()
        options.SetForcedModalHandling(False)
        options.SetClearAfterRollback(True)
        options.SetFailuresPreprocessor(WarningSwallower())
        transaction.SetFailureHandlingOptions(options)
        for item in targets:
            if item.iid in removed:
                continue   # đã bị xóa kèm theo element khác
            try:
                result = doc.Delete(item.eid)
                removed.add(item.iid)
                if result:
                    for rid in result:
                        removed.add(id_value(rid))
            except Exception:
                failed.append(item.iid)

        cascade = len(removed) - requested
        if cascade > 0:
            keep = confirm(u"Cảnh báo: yêu cầu xóa {} đối tượng nhưng Revit sẽ xóa "
                           u"tổng cộng {} element (kéo theo {} element phụ thuộc).\n\n"
                           u"Yes để xóa, No để hủy toàn bộ."
                           .format(requested, len(removed), cascade),
                           u"Xóa kéo theo element khác")
            if not keep:
                transaction.RollBack()
                self.status.Text = u"Đã hủy, không xóa element nào."
                return
        status = transaction.Commit()
        try:
            uidoc.RefreshActiveView()
        except Exception:
            pass

        # Kiểm chứng lại với model: element nào thực sự đã biến mất khỏi document.
        # Không tin vào danh sách yêu cầu - Revit có thể rollback hoặc từ chối xóa.
        gone = []
        still_here = []
        for item in targets:
            try:
                exists = doc.GetElement(item.eid) is not None
            except Exception:
                exists = False
            (still_here if exists else gone).append(item)

        # dựng lại bảng theo đúng trạng thái thật của model
        new_groups = []
        for group in self.groups:
            remaining = []
            for item in group:
                try:
                    if doc.GetElement(item.eid) is not None:
                        remaining.append(item)
                except Exception:
                    pass
            if len(remaining) > 1:
                new_groups.append(remaining)
        self.groups = new_groups

        message = u"Đã xóa {} / {} đối tượng.".format(len(gone), requested)
        if status != TransactionStatus.Committed:
            message = (u"Revit KHÔNG commit được giao dịch (status: {}). "
                       u"Model không thay đổi.".format(status))
        elif still_here:
            message += (u" Còn {} đối tượng không xóa được (nằm trong Group, bị pin, "
                        u"hoặc là thành phần con do Revit tự sinh).".format(len(still_here)))
            output.print_md(u"### Không xóa được {} đối tượng".format(len(still_here)))
            for item in still_here[:50]:
                print(u"   Id: {} | {} - {}".format(item.iid, item.category,
                                                    item.type_name))
        if failed:
            output.print_md(u"### Revit từ chối lệnh xóa với {} đối tượng".format(
                len(failed)))
        output.print_md(u"### {}".format(message))

        if not self.groups:
            alert(message + u"\nKhông còn nhóm trùng nào.")
            self.Close()
            return
        self.build_table()
        self.status.Text = message


DuplicateWindow(script.get_bundle_file('ui.xaml'), clusters).show_dialog()
