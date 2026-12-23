# -*- coding: utf-8 -*-
"""Quản lý Text Style (TextNoteType) của dự án Revit.

Chức năng:
    - Liệt kê toàn bộ Text Style kèm số lượng Text Note đang sử dụng.
    - Thêm mới / nhân bản (duplicate) / xoá / purge các style không dùng.
    - Gộp (merge) nhiều style vào một style đích: mọi text của style nguồn
      được chuyển sang style đích rồi style nguồn bị xoá.
    - Chỉnh trực tiếp thông số: tên, font, cỡ chữ, hệ số rộng, đậm/nghiêng/
      gạch chân, màu, nền, viền, tab, mũi tên leader.
"""


import clr

clr.AddReference('System.Drawing')
clr.AddReference('System.Windows.Forms')
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')

from System.Collections.ObjectModel import ObservableCollection
from System.Windows.Controls import DataGridComboBoxColumn, DataGridEditingUnit
from System.Windows.Controls import DataGridCell, TextBox
from System.Windows.Input import Key, Keyboard, ModifierKeys
import System.Drawing as SD
import System.Windows.Forms as WinForms

from pyrevit import forms, revit, DB, script

doc = revit.doc
uidoc = revit.uidoc

MM = 304.8

BG_OPAQUE = u"Đục (Opaque)"
BG_TRANSPARENT = u"Trong suốt"
BG_OPTIONS = [BG_OPAQUE, BG_TRANSPARENT]
NO_ARROW = u"<Không có>"

BIP = DB.BuiltInParameter


# ---------------------------------------------------------------- tiện ích --
def fmt_num(value, digits=2):
    """Số thực -> chuỗi gọn (3.50 -> '3.5')."""
    text = ("{:." + str(digits) + "f}").format(value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_num(text, default=None):
    try:
        return float(str(text).strip().replace(",", "."))
    except Exception:
        return default


def int_to_hex(color_int):
    """Tham số LINE_COLOR lưu dạng R + G*256 + B*65536."""
    try:
        c = int(color_int)
    except Exception:
        return "#000000"
    if c < 0:
        return "#000000"
    return "#{:02X}{:02X}{:02X}".format(c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF)


def hex_to_int(text):
    s = str(text).strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
    except Exception:
        return None
    return r + g * 256 + b * 65536


def get_type_name(elem_type):
    param = elem_type.get_Parameter(BIP.SYMBOL_NAME_PARAM)
    if param:
        return param.AsString() or ""
    return ""


def get_str(elem, bip, default=""):
    param = elem.get_Parameter(bip)
    if param:
        value = param.AsString()
        if value:
            return value
    return default


def get_dbl(elem, bip, default=0.0):
    param = elem.get_Parameter(bip)
    if param:
        return param.AsDouble()
    return default


def get_int(elem, bip, default=0):
    param = elem.get_Parameter(bip)
    if param:
        return param.AsInteger()
    return default


def get_id(elem, bip):
    param = elem.get_Parameter(bip)
    if param:
        return param.AsElementId()
    return DB.ElementId.InvalidElementId


def set_param(elem, bip, value):
    """Ghi giá trị nếu tham số tồn tại và không read-only."""
    param = elem.get_Parameter(bip)
    if param is None or param.IsReadOnly:
        return False
    param.Set(value)
    return True


# ------------------------------------------------------------ dòng dữ liệu --
class StyleItem(object):
    """Một dòng trên DataGrid, ứng với một TextNoteType."""

    def __init__(self, text_type, count, arrow_name):
        self.Element = text_type
        self.ElementId = text_type.Id
        self._count = count

        self._is_checked = False
        self._name = (get_type_name(text_type) or "").strip()
        self._font = get_str(text_type, BIP.TEXT_FONT, "Arial")
        self._size = fmt_num(get_dbl(text_type, BIP.TEXT_SIZE) * MM)
        self._width = fmt_num(get_dbl(text_type, BIP.TEXT_WIDTH_SCALE), 3)
        self._bold = get_int(text_type, BIP.TEXT_STYLE_BOLD) == 1
        self._italic = get_int(text_type, BIP.TEXT_STYLE_ITALIC) == 1
        self._underline = get_int(text_type, BIP.TEXT_STYLE_UNDERLINE) == 1
        self._color = int_to_hex(get_int(text_type, BIP.LINE_COLOR))
        self._background = (BG_TRANSPARENT
                            if get_int(text_type, BIP.TEXT_BACKGROUND) == 1
                            else BG_OPAQUE)
        self._border = get_int(text_type, BIP.TEXT_BOX_VISIBILITY) == 1
        self._tab = fmt_num(get_dbl(text_type, BIP.TEXT_TAB_SIZE) * MM)
        self._arrowhead = arrow_name
        self.snapshot()

    # -- trạng thái gốc để so sánh khi Áp dụng
    def snapshot(self):
        self._original = self.values()

    def values(self):
        return {
            "name": self._name,
            "font": self._font,
            "size": self._size,
            "width": self._width,
            "bold": self._bold,
            "italic": self._italic,
            "underline": self._underline,
            "color": self._color,
            "background": self._background,
            "border": self._border,
            "tab": self._tab,
            "arrowhead": self._arrowhead,
        }

    def changed_keys(self):
        current = self.values()
        return [k for k in current if current[k] != self._original.get(k)]

    # -- thuộc tính binding với DataGrid
    @property
    def IsChecked(self):
        return self._is_checked

    @IsChecked.setter
    def IsChecked(self, value):
        self._is_checked = bool(value)

    @property
    def Name(self):
        return self._name

    @Name.setter
    def Name(self, value):
        self._name = (value or "").strip()

    @property
    def Font(self):
        return self._font

    @Font.setter
    def Font(self, value):
        self._font = value

    @property
    def Size(self):
        return self._size

    @Size.setter
    def Size(self, value):
        self._size = value

    @property
    def WidthFactor(self):
        return self._width

    @WidthFactor.setter
    def WidthFactor(self, value):
        self._width = value

    @property
    def Bold(self):
        return self._bold

    @Bold.setter
    def Bold(self, value):
        self._bold = bool(value)

    @property
    def Italic(self):
        return self._italic

    @Italic.setter
    def Italic(self, value):
        self._italic = bool(value)

    @property
    def Underline(self):
        return self._underline

    @Underline.setter
    def Underline(self, value):
        self._underline = bool(value)

    @property
    def Color(self):
        return self._color

    @Color.setter
    def Color(self, value):
        self._color = value

    @property
    def Background(self):
        return self._background

    @Background.setter
    def Background(self, value):
        self._background = value

    @property
    def ShowBorder(self):
        return self._border

    @ShowBorder.setter
    def ShowBorder(self, value):
        self._border = bool(value)

    @property
    def TabSize(self):
        return self._tab

    @TabSize.setter
    def TabSize(self, value):
        self._tab = value

    @property
    def Arrowhead(self):
        return self._arrowhead

    @Arrowhead.setter
    def Arrowhead(self, value):
        self._arrowhead = value

    @property
    def Count(self):
        return self._count


# ------------------------------------------------------------------ cửa sổ --
class TextStylePage(object):
    """Tab Text Style bên trong cửa sổ Style Manager.

    Không còn là một Window riêng: mọi control được lấy từ cửa sổ chung
    (tên control trong XAML mang tiền tố `txt_`).
    """

    def __init__(self, window):
        self.window = window
        self.tbSearch = window.txt_tbSearch
        self.dgStyles = window.txt_dgStyles
        self.tbStatus = window.txt_tbStatus
        self.cbBulkFont = window.txt_cbBulkFont
        self.tbBulkSize = window.txt_tbBulkSize
        self.tbBulkWidth = window.txt_tbBulkWidth
        self.tbBulkColor = window.txt_tbBulkColor
        self.items = []
        self.rows = ObservableCollection[object]()
        self.dgStyles.ItemsSource = self.rows

        self._fill_font_combo()
        self.reload(keep_filter=False)

    # ------------------------------------------------------------ thu thập --
    def _fill_font_combo(self):
        fonts = []
        try:
            for family in SD.FontFamily.Families:
                fonts.append(family.Name)
        except Exception:
            pass
        self.font_names = sorted(set(fonts))
        self.cbBulkFont.ItemsSource = self.font_names

    def _column(self, header):
        for col in self.dgStyles.Columns:
            if col.Header == header:
                return col
        return None

    def _set_combo_sources(self):
        # bổ sung các font đang dùng trong dự án nhưng chưa cài trên máy,
        # nếu không ComboBox sẽ hiển thị ô trống
        missing = [i.Font for i in self.items
                   if i.Font and i.Font not in self.font_names]
        if missing:
            self.font_names = sorted(set(self.font_names) | set(missing))
            self.cbBulkFont.ItemsSource = self.font_names
        col_font = self._column("Font")
        if isinstance(col_font, DataGridComboBoxColumn):
            col_font.ItemsSource = self.font_names
        col_bg = self._column(u"Nền")
        if isinstance(col_bg, DataGridComboBoxColumn):
            col_bg.ItemsSource = BG_OPTIONS
        col_arrow = self._column(u"Mũi tên Leader")
        if isinstance(col_arrow, DataGridComboBoxColumn):
            col_arrow.ItemsSource = self.arrow_names

    def _collect_arrowheads(self):
        """Map tên mũi tên <-> ElementId."""
        self.arrow_by_name = {NO_ARROW: DB.ElementId.InvalidElementId}
        self.arrow_by_id = {}
        for elem_type in DB.FilteredElementCollector(doc)\
                           .OfClass(DB.ElementType).ToElements():
            try:
                if elem_type.FamilyName != "Arrowhead":
                    continue
            except Exception:
                continue
            name = get_type_name(elem_type)
            if not name:
                continue
            self.arrow_by_name[name] = elem_type.Id
            self.arrow_by_id[elem_type.Id.IntegerValue] = name
        self.arrow_names = [NO_ARROW] + sorted(self.arrow_by_id.values())

    def _collect_usage(self):
        """Đếm Text Note theo từng style."""
        self.notes = list(DB.FilteredElementCollector(doc)
                          .OfClass(DB.TextNote)
                          .WhereElementIsNotElementType()
                          .ToElements())
        self.usage = {}
        for note in self.notes:
            key = note.GetTypeId().IntegerValue
            self.usage[key] = self.usage.get(key, 0) + 1

    def reload(self, keep_filter=True):
        self._collect_arrowheads()
        self._collect_usage()

        self.items = []
        text_types = DB.FilteredElementCollector(doc)\
                       .OfClass(DB.TextNoteType).ToElements()
        for text_type in text_types:
            arrow_id = get_id(text_type, BIP.LEADER_ARROWHEAD)
            arrow_name = self.arrow_by_id.get(arrow_id.IntegerValue, NO_ARROW)
            count = self.usage.get(text_type.Id.IntegerValue, 0)
            self.items.append(StyleItem(text_type, count, arrow_name))
        self.items.sort(key=lambda i: i.Name.lower())

        self._set_combo_sources()
        if not keep_filter:
            self.tbSearch.Text = ""
        self.apply_filter()
        self.set_status(u"{} Text Style / {} Text Note trong dự án."
                        .format(len(self.items), len(self.notes)))

    # ------------------------------------------------------------ hiển thị --
    def apply_filter(self):
        keyword = (self.tbSearch.Text or "").strip().lower()
        self.rows.Clear()
        for item in self.items:
            if keyword and keyword not in item.Name.lower() \
                    and keyword not in item.Font.lower():
                continue
            self.rows.Add(item)

    def set_status(self, message):
        self.tbStatus.Text = message

    def commit_grid(self):
        """Ép DataGrid ghi ô đang sửa dở vào object trước khi đọc dữ liệu."""
        try:
            self.dgStyles.CommitEdit(DataGridEditingUnit.Cell, True)
            self.dgStyles.CommitEdit(DataGridEditingUnit.Row, True)
        except Exception:
            pass

    def checked_items(self):
        self.commit_grid()
        return [i for i in self.items if i.IsChecked]

    def require_checked(self):
        items = self.checked_items()
        if not items:
            forms.alert(u"Hãy tick chọn ít nhất một Text Style trong bảng.",
                        title=u"Chưa chọn style")
        return items

    # -------------------------------------------------------- sự kiện lệnh --
    def tbSearch_TextChanged(self, sender, args):
        if getattr(self, "items", None) is not None:
            self.apply_filter()

    # ------------------------------------------------- tick chọn hàng loạt --
    def _set_checked(self, items, value):
        for item in items:
            item.IsChecked = value
        self.dgStyles.Items.Refresh()

    def chkRow_Click(self, sender, args):
        """Shift+click: tick cả dải từ ô tick trước đó.
        Click khi đang chọn nhiều dòng: áp cho mọi dòng đang chọn."""
        item = sender.DataContext
        if item is None:
            return
        value = bool(sender.IsChecked)
        rows = list(self.rows)
        anchor = getattr(self, "_tick_anchor", None)
        shift = Keyboard.Modifiers.HasFlag(ModifierKeys.Shift)
        if shift and anchor is not None and anchor in rows and item in rows:
            start = rows.index(anchor)
            end = rows.index(item)
            if start > end:
                start, end = end, start
            self._set_checked(rows[start:end + 1], value)
        else:
            selected = [r for r in self.dgStyles.SelectedItems]
            if len(selected) > 1 and item in selected:
                self._set_checked(selected, value)
        self._tick_anchor = item

    def dgStyles_PreviewKeyDown(self, sender, args):
        """Space: bật/tắt tick cho mọi dòng đang được chọn."""
        if args.Key != Key.Space:
            return
        # đang gõ trong ô văn bản thì không can thiệp
        source = args.OriginalSource
        if isinstance(source, TextBox) or not isinstance(source, DataGridCell):
            return
        selected = [r for r in self.dgStyles.SelectedItems]
        if not selected:
            return
        self._set_checked(selected, not selected[0].IsChecked)
        args.Handled = True

    def btnCheckAll_Click(self, sender, args):
        for item in self.rows:
            item.IsChecked = True
        self.dgStyles.Items.Refresh()

    def btnUncheckAll_Click(self, sender, args):
        for item in self.items:
            item.IsChecked = False
        self.dgStyles.Items.Refresh()

    def btnRefresh_Click(self, sender, args):
        self.reload()

    def unique_name(self, base_name):
        existing = [i.Name.lower() for i in self.items]
        name = base_name
        index = 1
        while name.lower() in existing:
            name = u"{} {}".format(base_name, index)
            index += 1
        return name

    def btnNew_Click(self, sender, args):
        if not self.items:
            forms.alert(u"Dự án chưa có Text Style nào để làm mẫu.", title=u"Lỗi")
            return
        source = self.checked_items()
        base = source[0] if source else self.items[0]
        name = forms.ask_for_string(
            default=self.unique_name(u"WeBIM Text"),
            prompt=u"Tên Text Style mới (nhân bản từ '{}'):".format(base.Name),
            title=u"Thêm Text Style")
        if not name:
            return
        name = self.unique_name(name.strip())
        try:
            with revit.Transaction("Create Text Style"):
                base.Element.Duplicate(name)
        except Exception as ex:
            forms.alert(u"Không tạo được style: {}".format(ex), title=u"Lỗi")
            return
        self.reload()
        self.set_status(u"Đã tạo Text Style '{}'.".format(name))

    def btnDuplicate_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        created = []
        with revit.Transaction("Duplicate Text Styles"):
            for item in items:
                name = self.unique_name(u"{} Copy".format(item.Name))
                try:
                    item.Element.Duplicate(name)
                    created.append(name)
                except Exception as ex:
                    print(u"Không nhân bản được '{}': {}".format(item.Name, ex))
        self.reload()
        self.set_status(u"Đã nhân bản {} style: {}"
                        .format(len(created), u", ".join(created)))

    def _delete_types(self, items, transaction_name):
        deleted, failed = [], []
        with revit.Transaction(transaction_name):
            for item in items:
                try:
                    doc.Delete(item.ElementId)
                    deleted.append(item.Name)
                except Exception as ex:
                    failed.append(u"{} ({})".format(item.Name, ex))
        return deleted, failed

    def btnDelete_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        if len(items) >= len(self.items):
            forms.alert(u"Không thể xoá toàn bộ Text Style. "
                        u"Dự án phải còn ít nhất một kiểu.", title=u"Không hợp lệ")
            return
        used = sum(i.Count for i in items)
        message = u"Xoá {} Text Style?\n\n{}".format(
            len(items), u"\n".join(u"  - {} [{} text]".format(i.Name, i.Count)
                                   for i in items))
        if used:
            message += (u"\n\nCẢNH BÁO: {} Text Note đang dùng các kiểu này "
                        u"sẽ bị XOÁ THEO.\nMuốn giữ lại text, hãy dùng lệnh "
                        u"Gộp (Merge).".format(used))
        if not forms.alert(message, title=u"Xác nhận xoá", yes=True, no=True):
            return
        deleted, failed = self._delete_types(items, "Delete Text Styles")
        self.reload()
        self.set_status(u"Đã xoá {} style.{}".format(
            len(deleted),
            u" Lỗi: " + u"; ".join(failed) if failed else u""))

    def btnPurge_Click(self, sender, args):
        unused = [i for i in self.items if i.Count == 0]
        if not unused:
            forms.alert(u"Mọi Text Style đều đang được sử dụng.", title=u"Purge")
            return
        if len(unused) >= len(self.items):
            unused = unused[1:]  # giữ lại ít nhất một kiểu
        if not forms.alert(u"Xoá {} Text Style không được dùng?\n\n{}".format(
                len(unused), u"\n".join(u"  - " + i.Name for i in unused)),
                title=u"Purge Text Style", yes=True, no=True):
            return
        deleted, failed = self._delete_types(unused, "Purge Text Styles")
        self.reload()
        self.set_status(u"Đã purge {} style.{}".format(
            len(deleted), u" Lỗi: " + u"; ".join(failed) if failed else u""))

    def btnMerge_Click(self, sender, args):
        sources = self.require_checked()
        if not sources:
            return
        source_ids = set(i.ElementId.IntegerValue for i in sources)
        candidates = [i for i in self.items
                      if i.ElementId.IntegerValue not in source_ids]
        if not candidates:
            forms.alert(u"Cần chừa lại ít nhất một Text Style làm kiểu đích "
                        u"(bỏ tick style đó ra).", title=u"Không hợp lệ")
            return

        options = {}
        for item in sorted(candidates, key=lambda x: x.Name.lower()):
            options[u"{} [{} text]".format(item.Name, item.Count)] = item
        picked = forms.SelectFromList.show(
            sorted(options.keys()),
            title=u"Chọn Text Style ĐÍCH (kiểu được giữ lại)",
            button_name=u"Gộp vào kiểu này",
            multiselect=False)
        if not picked:
            return
        target = options[picked]

        if not forms.alert(
                u"Chuyển toàn bộ text của {} style sau sang '{}' rồi xoá "
                u"các style đó?\n\n{}".format(
                    len(sources), target.Name,
                    u"\n".join(u"  - {} [{} text]".format(i.Name, i.Count)
                               for i in sources)),
                title=u"Xác nhận gộp", yes=True, no=True):
            return

        changed = 0
        deleted, failed = [], []
        with revit.Transaction("Merge Text Styles"):
            for note in self.notes:
                if note.GetTypeId().IntegerValue in source_ids:
                    try:
                        note.ChangeTypeId(target.ElementId)
                        changed += 1
                    except Exception as ex:
                        failed.append(u"Text {}: {}".format(note.Id, ex))
            for item in sources:
                try:
                    doc.Delete(item.ElementId)
                    deleted.append(item.Name)
                except Exception as ex:
                    failed.append(u"{}: {}".format(item.Name, ex))

        self.reload()
        self.set_status(u"Đã chuyển {} text sang '{}' và xoá {} style.{}".format(
            changed, target.Name, len(deleted),
            u" Lỗi: " + u"; ".join(failed) if failed else u""))

    def btnSelect_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        wanted = set(i.ElementId.IntegerValue for i in items)
        view_id = doc.ActiveView.Id
        ids = [n.Id for n in self.notes
               if n.GetTypeId().IntegerValue in wanted
               and n.OwnerViewId == view_id]
        if not ids:
            forms.alert(u"Không có Text Note nào của các kiểu đã chọn nằm "
                        u"trong view hiện hành.\n(Revit chỉ chọn được đối "
                        u"tượng thuộc view đang mở.)", title=u"Chọn text")
            return
        revit.get_selection().set_to(ids)
        self.set_status(u"Đã chọn {} Text Note trong view hiện hành."
                        .format(len(ids)))

    # ----------------------------------------------------------- gán nhanh --
    def btnBulkColor_Click(self, sender, args):
        dialog = WinForms.ColorDialog()
        dialog.FullOpen = True
        if dialog.ShowDialog() == WinForms.DialogResult.OK:
            color = dialog.Color
            self.tbBulkColor.Text = "#{:02X}{:02X}{:02X}".format(
                color.R, color.G, color.B)

    def btnBulkApply_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        font = (self.cbBulkFont.Text or "").strip()
        size = (self.tbBulkSize.Text or "").strip()
        width = (self.tbBulkWidth.Text or "").strip()
        color = (self.tbBulkColor.Text or "").strip()

        if size and parse_num(size) is None:
            forms.alert(u"Cỡ chữ không hợp lệ.", title=u"Lỗi")
            return
        if width and parse_num(width) is None:
            forms.alert(u"Hệ số rộng không hợp lệ.", title=u"Lỗi")
            return
        if color and hex_to_int(color) is None:
            forms.alert(u"Màu phải có dạng #RRGGBB.", title=u"Lỗi")
            return

        for item in items:
            if font:
                item.Font = font
            if size:
                item.Size = size
            if width:
                item.WidthFactor = width
            if color:
                item.Color = color if color.startswith("#") else "#" + color
        self.dgStyles.Items.Refresh()
        self.set_status(u"Đã gán cho {} dòng - bấm ÁP DỤNG để ghi vào dự án."
                        .format(len(items)))

    # ------------------------------------------------------------- áp dụng --
    def btnApply_Click(self, sender, args):
        self.commit_grid()
        pending = [i for i in self.items if i.changed_keys()]
        if not pending:
            forms.alert(u"Không có thay đổi nào để áp dụng.", title=u"Áp dụng")
            return

        # kiểm tra dữ liệu trước khi mở transaction
        errors = []
        warnings = []
        seen_names = {}
        for item in self.items:
            if not item.Name:
                if item in pending:
                    errors.append(u"Có style bị bỏ trống tên.")
                continue
            # Revit phân biệt hoa/thường nên so sánh nguyên văn
            other = seen_names.get(item.Name)
            if other is not None:
                # chỉ chặn khi chính lần sửa này tạo ra xung đột tên
                if "name" in item.changed_keys() or "name" in other.changed_keys():
                    errors.append(
                        u"Trùng tên '{}' với một style khác trong bảng."
                        .format(item.Name))
                else:
                    warnings.append(item.Name)
                continue
            seen_names[item.Name] = item
        for item in pending:
            size = parse_num(item.Size)
            width = parse_num(item.WidthFactor)
            if size is None or size <= 0:
                errors.append(u"'{}': cỡ chữ không hợp lệ.".format(item.Name))
            if width is None or width <= 0:
                errors.append(u"'{}': hệ số rộng không hợp lệ.".format(item.Name))
            if parse_num(item.TabSize) is None:
                errors.append(u"'{}': tab không hợp lệ.".format(item.Name))
            if hex_to_int(item.Color) is None:
                errors.append(u"'{}': màu phải dạng #RRGGBB.".format(item.Name))
        if errors:
            forms.alert(u"Vui lòng sửa các lỗi sau:\n\n" + u"\n".join(errors[:15]),
                        title=u"Dữ liệu không hợp lệ")
            return
        if warnings:
            if not forms.alert(
                    u"Dự án sẵn có style trùng tên (không phải do bạn sửa):\n{}"
                    u"\n\nVẫn tiếp tục áp dụng các thay đổi khác?"
                    .format(u"\n".join(u"  - " + n for n in warnings[:10])),
                    title=u"Cảnh báo", yes=True, no=True):
                return

        applied = 0
        failed = []
        with revit.Transaction("Edit Text Styles"):
            for item in pending:
                elem = item.Element
                changed = item.changed_keys()
                try:
                    if "name" in changed:
                        elem.Name = item.Name
                    if "font" in changed:
                        set_param(elem, BIP.TEXT_FONT, item.Font)
                    if "size" in changed:
                        set_param(elem, BIP.TEXT_SIZE, parse_num(item.Size) / MM)
                    if "width" in changed:
                        set_param(elem, BIP.TEXT_WIDTH_SCALE,
                                  parse_num(item.WidthFactor))
                    if "bold" in changed:
                        set_param(elem, BIP.TEXT_STYLE_BOLD, 1 if item.Bold else 0)
                    if "italic" in changed:
                        set_param(elem, BIP.TEXT_STYLE_ITALIC,
                                  1 if item.Italic else 0)
                    if "underline" in changed:
                        set_param(elem, BIP.TEXT_STYLE_UNDERLINE,
                                  1 if item.Underline else 0)
                    if "color" in changed:
                        set_param(elem, BIP.LINE_COLOR, hex_to_int(item.Color))
                    if "background" in changed:
                        set_param(elem, BIP.TEXT_BACKGROUND,
                                  1 if item.Background == BG_TRANSPARENT else 0)
                    if "border" in changed:
                        set_param(elem, BIP.TEXT_BOX_VISIBILITY,
                                  1 if item.ShowBorder else 0)
                    if "tab" in changed:
                        set_param(elem, BIP.TEXT_TAB_SIZE,
                                  parse_num(item.TabSize) / MM)
                    if "arrowhead" in changed:
                        set_param(elem, BIP.LEADER_ARROWHEAD,
                                  self.arrow_by_name.get(
                                      item.Arrowhead,
                                      DB.ElementId.InvalidElementId))
                    applied += 1
                except Exception as ex:
                    failed.append(u"{}: {}".format(item.Name, ex))

        self.reload()
        if failed:
            forms.alert(u"Đã cập nhật {} style.\n\nKhông cập nhật được:\n{}"
                        .format(applied, u"\n".join(failed)), title=u"Kết quả")
        self.set_status(u"Đã cập nhật {} Text Style.".format(applied))

    def btnClose_Click(self, sender, args):
        self.window.Close()

