# -*- coding: utf-8 -*-
__title__ = "Level Manager"
import re

import clr

clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

from System import Action
from System.Windows import (
    FontWeights,
    HorizontalAlignment,
    Thickness,
    TextWrapping,
    Window,
    WindowStartupLocation,
)
from System.Windows.Controls import (
    Button,
    CheckBox,
    Orientation,
    ScrollBarVisibility,
    ScrollViewer,
    StackPanel,
    TextBlock,
)

from pyrevit import DB, forms, revit


doc = revit.doc
MM_PER_FOOT = 304.8


def get_levels():
    return list(
        DB.FilteredElementCollector(doc)
        .OfClass(DB.Level)
        .WhereElementIsNotElementType()
        .ToElements()
    )


def get_scope_boxes():
    return sorted(
        list(
            DB.FilteredElementCollector(doc)
            .OfCategory(DB.BuiltInCategory.OST_VolumeOfInterest)
            .WhereElementIsNotElementType()
            .ToElements()
        ),
        key=lambda sb: sb.Name or ""
    )


class ScopeBoxOption(object):
    def __init__(self, scope_box=None, name="None"):
        self.scope_box = scope_box
        self._name = scope_box.Name if scope_box else name
        self.ElementId = scope_box.Id if scope_box else DB.ElementId.InvalidElementId
        self.IdValue = element_id_value(scope_box.Id) if scope_box else None

    @property
    def Name(self):
        return self._name


def get_level_scope_box_id_value(level):
    if not level:
        return None
    param = level.get_Parameter(DB.BuiltInParameter.DATUM_VOLUME_OF_INTEREST)
    if param and param.HasValue:
        sb_id = param.AsElementId()
        if sb_id and sb_id != DB.ElementId.InvalidElementId:
            val = element_id_value(sb_id)
            if val != -1:
                return val
    return None


def set_level_scope_box(level, scope_box_option):
    param = level.get_Parameter(DB.BuiltInParameter.DATUM_VOLUME_OF_INTEREST)
    if not param or param.IsReadOnly:
        return
    target_id = (
        scope_box_option.ElementId
        if (scope_box_option and scope_box_option.IdValue is not None)
        else DB.ElementId.InvalidElementId
    )
    current_id = param.AsElementId()
    if element_id_value(current_id) != element_id_value(target_id):
        param.Set(target_id)


def get_plan_views():
    return list(
        DB.FilteredElementCollector(doc)
        .OfClass(DB.ViewPlan)
        .WhereElementIsNotElementType()
        .ToElements()
    )


def get_view_names():
    return set(
        view.Name
        for view in DB.FilteredElementCollector(doc)
        .OfClass(DB.View)
        .WhereElementIsNotElementType()
        .ToElements()
    )


def element_id_value(element_id):
    if element_id is None:
        return -1
    if hasattr(element_id, "IntegerValue"):
        return element_id.IntegerValue
    return element_id.Value


def get_related_plan_views(level, plan_views=None):
    level_id = element_id_value(level.Id)
    related_views = []

    for view in plan_views or get_plan_views():
        if view.IsTemplate:
            continue

        try:
            gen_level = view.GenLevel
        except Exception:
            gen_level = None

        if gen_level and element_id_value(gen_level.Id) == level_id:
            related_views.append(view)

    return related_views


def renamed_view_name(view_name, old_level_name, new_level_name):
    if view_name == old_level_name:
        return new_level_name

    pattern = r"(?<![A-Za-z0-9]){}(?![A-Za-z0-9])".format(re.escape(old_level_name))
    new_view_name = re.sub(pattern, new_level_name, view_name, count=1)
    if new_view_name != view_name:
        return new_view_name

    return None


def unique_view_name(target_name, existing_names):
    if target_name not in existing_names:
        return target_name

    number = 1
    while True:
        candidate = "{} ({})".format(target_name, number)
        if candidate not in existing_names:
            return candidate
        number += 1


def next_level_name(base_name, existing_names):
    match = re.match(r"^(.*?)(\d+)$", base_name or "")
    if match:
        prefix = match.group(1)
        start_number = int(match.group(2)) + 1
        number_width = len(match.group(2))
    else:
        prefix = "{} ".format((base_name or "Level").strip())
        start_number = 1
        number_width = 0

    number = start_number
    while True:
        suffix = str(number).zfill(number_width) if number_width else str(number)
        name = "{}{}".format(prefix, suffix)
        if name not in existing_names:
            return name
        number += 1


class LevelItem(object):
    def __init__(self, level, window_ref, is_new=False):
        self.level = level
        self.window = window_ref
        self.is_new = is_new
        self.original_name = level.Name if level else ""
        self._name = level.Name if level else ""
        self._abs_elevation = round(level.Elevation * MM_PER_FOOT) if level else 0.0
        sb_id_val = get_level_scope_box_id_value(level)
        self._selected_scope_box = self.window.get_scope_box_option(sb_id_val)

    @property
    def Name(self):
        return self._name

    @Name.setter
    def Name(self, value):
        self._name = value or ""

    @property
    def AbsElevation(self):
        return self._abs_elevation

    @AbsElevation.setter
    def AbsElevation(self, value):
        self._abs_elevation = float(value)

    @property
    def ScopeBoxOptions(self):
        return self.window.scope_box_options

    @property
    def SelectedScopeBox(self):
        return self._selected_scope_box

    @SelectedScopeBox.setter
    def SelectedScopeBox(self, value):
        self._selected_scope_box = value if value is not None else self.window.none_scope_box_option

    def _previous_item(self):
        if self not in self.window.level_items:
            return None

        item_index = self.window.level_items.index(self)
        if item_index == 0:
            return None
        return self.window.level_items[item_index - 1]

    @property
    def LevelSpacing(self):
        previous_item = self._previous_item()
        if not previous_item:
            return 0.0
        return self._abs_elevation - previous_item.AbsElevation

    @LevelSpacing.setter
    def LevelSpacing(self, value):
        previous_item = self._previous_item()
        if previous_item:
            self._abs_elevation = previous_item.AbsElevation + float(value)

    @property
    def RelElevation(self):
        return self._abs_elevation - self.window.benchmark_elevation

    @RelElevation.setter
    def RelElevation(self, value):
        self._abs_elevation = float(value) + self.window.benchmark_elevation

    @property
    def Status(self):
        return "Mới" if self.is_new else ""


class ViewRenameDialog(Window):
    def __init__(self, rename_items):
        Window.__init__(self)
        self.rename_items = rename_items
        self.selected_items = []
        self.checkboxes = []

        self.Title = "Xác nhận đổi tên View liên quan"
        self.Width = 760
        self.Height = 480
        self.WindowStartupLocation = WindowStartupLocation.CenterScreen

        root = StackPanel()
        root.Margin = Thickness(12)
        self.Content = root

        title = TextBlock()
        title.Text = "Chọn các View cần đổi tên:"
        title.FontWeight = FontWeights.Bold
        title.Margin = Thickness(0, 0, 0, 8)
        root.Children.Add(title)

        scroll = ScrollViewer()
        scroll.Height = 360
        scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        root.Children.Add(scroll)

        list_panel = StackPanel()
        scroll.Content = list_panel

        for view, old_view_name, new_view_name in rename_items:
            checkbox = CheckBox()
            checkbox.IsChecked = True
            checkbox.Margin = Thickness(0, 0, 0, 8)

            content = StackPanel()

            old_text = TextBlock()
            old_text.Text = "Cũ: {}".format(old_view_name)
            old_text.TextWrapping = TextWrapping.Wrap
            content.Children.Add(old_text)

            new_text = TextBlock()
            new_text.Text = "Mới: {}".format(new_view_name)
            new_text.TextWrapping = TextWrapping.Wrap
            new_text.Margin = Thickness(0, 2, 0, 0)
            content.Children.Add(new_text)

            checkbox.Content = content
            self.checkboxes.append((checkbox, (view, old_view_name, new_view_name)))
            list_panel.Children.Add(checkbox)

        button_panel = StackPanel()
        button_panel.Orientation = Orientation.Horizontal
        button_panel.HorizontalAlignment = HorizontalAlignment.Right
        button_panel.Margin = Thickness(0, 12, 0, 0)
        root.Children.Add(button_panel)

        yes_button = Button()
        yes_button.Content = "Yes"
        yes_button.Width = 90
        yes_button.Height = 30
        yes_button.Margin = Thickness(0, 0, 8, 0)
        yes_button.Click += self._confirm
        button_panel.Children.Add(yes_button)

        no_button = Button()
        no_button.Content = "No"
        no_button.Width = 90
        no_button.Height = 30
        no_button.Click += self._skip
        button_panel.Children.Add(no_button)

    def _confirm(self, sender, args):
        self.selected_items = [
            rename_item
            for checkbox, rename_item in self.checkboxes
            if checkbox.IsChecked
        ]
        self.DialogResult = True
        self.Close()

    def _skip(self, sender, args):
        self.selected_items = []
        self.DialogResult = False
        self.Close()


class LevelManagerWindow(forms.WPFWindow):
    def __init__(self, xaml_file_name):
        forms.WPFWindow.__init__(self, xaml_file_name)
        self.benchmark_elevation = 0.0
        self.none_scope_box_option = ScopeBoxOption(None, "None")
        self.scope_box_options = [self.none_scope_box_option] + [
            ScopeBoxOption(sb) for sb in get_scope_boxes()
        ]
        self.level_items = sorted(
            [LevelItem(level, self) for level in get_levels()],
            key=lambda item: item.AbsElevation
        )
        self._bind_data()

    def get_scope_box_option(self, sb_id_val):
        if sb_id_val is None:
            return self.none_scope_box_option
        for opt in self.scope_box_options:
            if opt.IdValue == sb_id_val:
                return opt
        return self.none_scope_box_option

    def _bind_data(self):
        self.level_items = sorted(self.level_items, key=lambda item: item.AbsElevation)
        previous_benchmark = self.comboBenchmark.SelectedItem

        self.comboBenchmark.ItemsSource = None
        self.comboBenchmark.ItemsSource = self.level_items
        self.levelsDataGrid.ItemsSource = None
        self.levelsDataGrid.ItemsSource = self.level_items

        if previous_benchmark in self.level_items:
            self.comboBenchmark.SelectedItem = previous_benchmark
            self.benchmark_elevation = previous_benchmark.AbsElevation
        elif self.level_items:
            default_benchmark = next(
                (item for item in self.level_items if item.AbsElevation == 0),
                self.level_items[0]
            )
            self.comboBenchmark.SelectedItem = default_benchmark
            self.benchmark_elevation = default_benchmark.AbsElevation

        self.levelsDataGrid.Items.Refresh()

    def benchmark_changed(self, sender, args):
        selected_item = self.comboBenchmark.SelectedItem
        if selected_item:
            self.benchmark_elevation = selected_item.AbsElevation
            self.levelsDataGrid.Items.Refresh()

    def _refresh_after_edit(self):
        self._bind_data()

    def levels_grid_cell_edit_ending(self, sender, args):
        self.Dispatcher.BeginInvoke(Action(self._refresh_after_edit))

    def add_level(self, sender, args):
        self._commit_grid_edits()
        existing_names = {item.Name for item in self.level_items}
        selected_item = self.levelsDataGrid.SelectedItem

        if selected_item in self.level_items:
            selected_index = self.level_items.index(selected_item)
            spacing = (
                selected_item.AbsElevation - self.level_items[selected_index - 1].AbsElevation
                if selected_index > 0 else 3000
            )
            base_elevation = selected_item.AbsElevation
            name = next_level_name(selected_item.Name, existing_names)
        else:
            spacing = 3000
            base_elevation = self.level_items[-1].AbsElevation if self.level_items else -spacing
            name = next_level_name("Level 0", existing_names)

        new_item = LevelItem(None, self, is_new=True)
        new_item.Name = name
        new_item.AbsElevation = base_elevation + spacing
        if selected_item in self.level_items:
            new_item.SelectedScopeBox = selected_item.SelectedScopeBox
        elif self.level_items:
            new_item.SelectedScopeBox = self.level_items[-1].SelectedScopeBox

        self.level_items.append(new_item)
        self._bind_data()
        self.levelsDataGrid.SelectedItem = new_item
        self.levelsDataGrid.ScrollIntoView(new_item)

    def remove_level(self, sender, args):
        selected_item = self.levelsDataGrid.SelectedItem
        if not selected_item:
            forms.alert("Hãy chọn một Level để xóa.")
            return

        if not forms.alert(
            "Xóa Level '{}'?".format(selected_item.Name),
            ok=False,
            yes=True,
            no=True
        ):
            return

        self.level_items.remove(selected_item)
        self._bind_data()

    def _commit_grid_edits(self):
        try:
            self.levelsDataGrid.CommitEdit()
            self.levelsDataGrid.CommitEdit()
        except Exception:
            pass

    def _validate_items(self):
        names = set()
        for item in self.level_items:
            item.Name = item.Name.strip()
            if not item.Name:
                forms.alert("Tên Level không được để trống.")
                return False

            if item.Name in names:
                forms.alert("Tên Level bị trùng: {}".format(item.Name))
                return False
            names.add(item.Name)

            try:
                item.AbsElevation = item.AbsElevation
            except Exception:
                forms.alert("Cao độ không hợp lệ tại Level: {}".format(item.Name))
                return False

        return True

    def apply_changes(self, sender, args):
        self._commit_grid_edits()
        if not self._validate_items():
            return

        current_levels = {}
        for level in get_levels():
            current_levels[element_id_value(level.Id)] = level

        existing_ids = set()
        for item in self.level_items:
            if item.level:
                existing_ids.add(element_id_value(item.level.Id))

        levels_to_delete = [
            current_levels[level_id]
            for level_id in current_levels
            if level_id not in existing_ids
        ]

        current_plan_views = get_plan_views()
        existing_view_names = get_view_names()
        views_to_rename = []
        for item in self.level_items:
            if item.is_new or not item.level:
                continue

            old_level_name = item.original_name or item.level.Name
            if old_level_name == item.Name:
                continue

            for view in get_related_plan_views(item.level, current_plan_views):
                original_view_name = view.Name
                target_view_name = renamed_view_name(
                    original_view_name,
                    old_level_name,
                    item.Name
                )
                if target_view_name:
                    existing_view_names.discard(original_view_name)
                    existing_view_names.discard(view.Name)
                    unique_name = unique_view_name(target_view_name, existing_view_names)
                    existing_view_names.add(unique_name)
                    views_to_rename.append((view, original_view_name, unique_name))

        if views_to_rename:
            rename_dialog = ViewRenameDialog(views_to_rename)
            try:
                rename_dialog.Owner = self
            except Exception:
                pass
            if rename_dialog.ShowDialog():
                views_to_rename = rename_dialog.selected_items
            else:
                views_to_rename = []

        errors = []
        with revit.Transaction("Cập nhật Level"):
            for item in self.level_items:
                try:
                    elevation_feet = float(item.AbsElevation) / MM_PER_FOOT
                    if item.is_new:
                        created_level = DB.Level.Create(doc, elevation_feet)
                        created_level.Name = item.Name
                        set_level_scope_box(created_level, item.SelectedScopeBox)
                        item.level = created_level
                        item.is_new = False
                        continue

                    if item.SelectedScopeBox and item.SelectedScopeBox.IdValue is None:
                        set_level_scope_box(item.level, item.SelectedScopeBox)

                    if item.level.Name != item.Name:
                        item.level.Name = item.Name

                    if abs(item.level.Elevation - elevation_feet) > 0.0001:
                        item.level.Elevation = elevation_feet

                    if item.SelectedScopeBox and item.SelectedScopeBox.IdValue is not None:
                        set_level_scope_box(item.level, item.SelectedScopeBox)
                except Exception as exc:
                    errors.append("{}: {}".format(item.Name or "<không tên>", exc))

            for view, original_view_name, target_view_name in views_to_rename:
                try:
                    if view.Name != target_view_name:
                        view.Name = target_view_name
                except Exception as exc:
                    errors.append("{}: {}".format(original_view_name, exc))

            for level in levels_to_delete:
                try:
                    doc.Delete(level.Id)
                except Exception as exc:
                    errors.append("{}: {}".format(level.Name, exc))

        if errors:
            forms.alert(
                "Có lỗi khi cập nhật một số Level:\n\n{}".format("\n".join(errors)),
                exitscript=False
            )
            self._bind_data()
            return

        self.Close()


if __name__ == "__main__":
    LevelManagerWindow("ui.xaml").ShowDialog()
