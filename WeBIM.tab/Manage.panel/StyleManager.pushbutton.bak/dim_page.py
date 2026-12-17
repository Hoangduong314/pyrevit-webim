# -*- coding: utf-8 -*-
"""Quản lý Dim Style (DimensionType) của dự án Revit.

Chức năng:
    - Liệt kê toàn bộ Dim Style theo từng loại dim (Linear, Angular, Radial,
      Diameter, Arc Length, Spot Elevation...) kèm số lượng Dimension đang dùng.
    - Thêm mới / nhân bản (duplicate) / xoá / purge các style không dùng.
    - Gộp (merge) nhiều style vào một style đích: mọi dim của style nguồn được
      chuyển sang style đích rồi style nguồn bị xoá (chỉ gộp trong cùng loại dim).
    - Chỉnh trực tiếp thông số: tên, ký hiệu đầu mút, độ dày nét dim/tick, màu,
      font, cỡ chữ, hệ số rộng, B/I/U, nền, offset text, witness line, làm tròn.
"""


import clr

clr.AddReference('System.Drawing')
clr.AddReference('System.Windows.Forms')
clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')

from System.Collections.ObjectModel import ObservableCollection
from System.Windows.Controls import DataGridComboBoxColumn, DataGridEditingUnit
import System.Drawing as SD
import System.Windows.Forms as WinForms

from pyrevit import forms, revit, DB, script

doc = revit.doc
uidoc = revit.uidoc

MM = 304.8

BG_OPAQUE = u"Đục (Opaque)"
BG_TRANSPARENT = u"Trong suốt"
BG_OPTIONS = [BG_OPAQUE, BG_TRANSPARENT]
NO_TICK = u"<Không có>"
ALL_TYPES = u"<Tất cả>"
NA = u"—"

# Tên loại dim hiển thị trên bảng
STYLE_TYPE_NAMES = {
    "Linear": u"Linear",
    "LinearFixed": u"Linear Fixed",
    "Angular": u"Angular",
    "Radial": u"Radial",
    "Diameter": u"Diameter",
    "ArcLength": u"Arc Length",
    "SpotElevation": u"Spot Elevation",
    "SpotCoordinate": u"Spot Coordinate",
    "SpotSlope": u"Spot Slope",
    "Ordinate": u"Ordinate",
}

# Mỗi tham số khai báo theo (danh sách BuiltInParameter, danh sách tên hiển thị).
# Tra BuiltInParameter trước, không có thì tra theo tên - nhờ vậy tool chạy được
# trên nhiều phiên bản Revit mà không vỡ khi một enum nào đó không tồn tại.
P_TICK = (["DIM_STYLE_TICK_MARK", "DIM_LEADER_ARROWHEAD"], [u"Tick Mark"])
P_LINE_WEIGHT = (["LINE_PEN"], [u"Dimension Line Weight", u"Line Weight"])
P_TICK_WEIGHT = (["TICK_MARK_PEN"], [u"Tick Mark Line Weight"])
P_COLOR = (["LINE_COLOR"], [u"Color"])
P_FONT = (["TEXT_FONT"], [u"Text Font"])
P_SIZE = (["TEXT_SIZE"], [u"Text Size"])
P_WIDTH = (["TEXT_WIDTH_SCALE"], [u"Width Factor"])
P_BOLD = (["TEXT_STYLE_BOLD"], [u"Bold"])
P_ITALIC = (["TEXT_STYLE_ITALIC"], [u"Italic"])
P_UNDERLINE = (["TEXT_STYLE_UNDERLINE"], [u"Underline"])
P_BACKGROUND = (["TEXT_BACKGROUND"], [u"Text Background"])
P_TEXT_OFFSET = (["TEXT_DIST_TO_LINE"],
                 [u"Text Offset from Dimension Line", u"Text Offset"])
P_WITNESS_EXT = (["WITNS_LINE_EXTENSION"], [u"Witness Line Extension"])
P_WITNESS_GAP = (["WITNS_LINE_GAP_TO_ELT", "WITNS_LINE_GAP"],
                 [u"Witness Line Gap to Element"])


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


def parse_int(text, default=None):
    value = parse_num(text)
    if value is None:
        return default
    return int(round(value))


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


def eid_key(element_id):
    """Khoá so sánh ElementId, chạy được cả trước và sau Revit 2024."""
    if element_id is None:
        return None
    try:
        return element_id.IntegerValue
    except Exception:
        return element_id.Value


def get_name(elem):
    try:
        name = elem.Name
        if name:
            return name
    except Exception:
        pass
    param = elem.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    if param:
        return param.AsString() or ""
    return ""


def find_param(elem, spec):
    """Trả về Parameter theo khai báo (BuiltInParameter, tên) hoặc None."""
    for bip_name in spec[0]:
        bip = getattr(DB.BuiltInParameter, bip_name, None)
        if bip is None:
            continue
        try:
            param = elem.get_Parameter(bip)
        except Exception:
            param = None
        if param is not None:
            return param
    for name in spec[1]:
        try:
            param = elem.LookupParameter(name)
        except Exception:
            param = None
        if param is not None:
            return param
    return None


def read_str(elem, spec, default=NA):
    param = find_param(elem, spec)
    if param is None:
        return default
    return param.AsString() or ""


def read_len_mm(elem, spec):
    """Tham số độ dài (feet) -> chuỗi mm; NA nếu style không có tham số này."""
    param = find_param(elem, spec)
    if param is None:
        return NA
    return fmt_num(param.AsDouble() * MM)


def read_dbl(elem, spec, digits=3):
    param = find_param(elem, spec)
    if param is None:
        return NA
    return fmt_num(param.AsDouble(), digits)


def read_int(elem, spec):
    param = find_param(elem, spec)
    if param is None:
        return NA
    return str(param.AsInteger())


def read_bool(elem, spec):
    param = find_param(elem, spec)
    if param is None:
        return False
    return param.AsInteger() == 1


def read_color(elem, spec):
    param = find_param(elem, spec)
    if param is None:
        return NA
    return int_to_hex(param.AsInteger())


def read_elem_id(elem, spec):
    param = find_param(elem, spec)
    if param is None:
        return None
    return param.AsElementId()


def write_param(elem, spec, value):
    """Ghi giá trị nếu tham số tồn tại và không read-only."""
    param = find_param(elem, spec)
    if param is None or param.IsReadOnly:
        return False
    param.Set(value)
    return True


def is_na(text):
    return text is None or str(text).strip() in (NA, "")


# ---------------------------------------------- đơn vị / làm tròn của style --
def get_format_options(dim_type):
    try:
        return dim_type.GetUnitsFormatOptions()
    except Exception:
        return None


def read_accuracy(dim_type):
    fmt = get_format_options(dim_type)
    if fmt is None:
        return NA
    try:
        return fmt_num(fmt.Accuracy, 6)
    except Exception:
        return NA


def read_unit_label(dim_type):
    fmt = get_format_options(dim_type)
    if fmt is None:
        return NA
    # Revit 2021+ dùng ForgeTypeId, các bản cũ dùng DisplayUnitType
    try:
        return DB.LabelUtils.GetLabelForUnit(fmt.GetUnitTypeId())
    except Exception:
        pass
    try:
        return DB.LabelUtils.GetLabelForUnit(fmt.DisplayUnits)
    except Exception:
        return NA


def write_accuracy(dim_type, value):
    fmt = get_format_options(dim_type)
    if fmt is None:
        raise Exception(u"style không có tuỳ chọn đơn vị")
    try:
        if fmt.UseDefault:
            fmt.UseDefault = False
    except Exception:
        pass
    fmt.Accuracy = value
    dim_type.SetUnitsFormatOptions(fmt)


# ------------------------------------------------------------ dòng dữ liệu --
class StyleItem(object):
    """Một dòng trên DataGrid, ứng với một DimensionType."""

    def __init__(self, dim_type, count, style_type_name, tick_name):
        self.Element = dim_type
        self.ElementId = dim_type.Id
        self._count = count
        self._style_type_name = style_type_name

        self._is_checked = False
        self._name = get_name(dim_type)
        self._tick = tick_name
        self._line_weight = read_int(dim_type, P_LINE_WEIGHT)
        self._tick_weight = read_int(dim_type, P_TICK_WEIGHT)
        self._color = read_color(dim_type, P_COLOR)
        self._font = read_str(dim_type, P_FONT)
        self._size = read_len_mm(dim_type, P_SIZE)
        self._width = read_dbl(dim_type, P_WIDTH)
        self._bold = read_bool(dim_type, P_BOLD)
        self._italic = read_bool(dim_type, P_ITALIC)
        self._underline = read_bool(dim_type, P_UNDERLINE)
        self._background = (BG_TRANSPARENT
                            if read_bool(dim_type, P_BACKGROUND)
                            else BG_OPAQUE)
        self._text_offset = read_len_mm(dim_type, P_TEXT_OFFSET)
        self._witness_ext = read_len_mm(dim_type, P_WITNESS_EXT)
        self._witness_gap = read_len_mm(dim_type, P_WITNESS_GAP)
        self._accuracy = read_accuracy(dim_type)
        self._unit_label = read_unit_label(dim_type)
        self.snapshot()

    # -- trạng thái gốc để so sánh khi Áp dụng
    def snapshot(self):
        self._original = self.values()

    def values(self):
        return {
            "name": self._name,
            "tick": self._tick,
            "line_weight": self._line_weight,
            "tick_weight": self._tick_weight,
            "color": self._color,
            "font": self._font,
            "size": self._size,
            "width": self._width,
            "bold": self._bold,
            "italic": self._italic,
            "underline": self._underline,
            "background": self._background,
            "text_offset": self._text_offset,
            "witness_ext": self._witness_ext,
            "witness_gap": self._witness_gap,
            "accuracy": self._accuracy,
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
    def StyleTypeName(self):
        return self._style_type_name

    @property
    def TickMark(self):
        return self._tick

    @TickMark.setter
    def TickMark(self, value):
        self._tick = value

    @property
    def LineWeight(self):
        return self._line_weight

    @LineWeight.setter
    def LineWeight(self, value):
        self._line_weight = value

    @property
    def TickWeight(self):
        return self._tick_weight

    @TickWeight.setter
    def TickWeight(self, value):
        self._tick_weight = value

    @property
    def Color(self):
        return self._color

    @Color.setter
    def Color(self, value):
        self._color = value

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
    def Background(self):
        return self._background

    @Background.setter
    def Background(self, value):
        self._background = value

    @property
    def TextOffset(self):
        return self._text_offset

    @TextOffset.setter
    def TextOffset(self, value):
        self._text_offset = value

    @property
    def WitnessExt(self):
        return self._witness_ext

    @WitnessExt.setter
    def WitnessExt(self, value):
        self._witness_ext = value

    @property
    def WitnessGap(self):
        return self._witness_gap

    @WitnessGap.setter
    def WitnessGap(self, value):
        self._witness_gap = value

    @property
    def Accuracy(self):
        return self._accuracy

    @Accuracy.setter
    def Accuracy(self, value):
        self._accuracy = value

    @property
    def UnitLabel(self):
        return self._unit_label

    @property
    def Count(self):
        return self._count


# ------------------------------------------------------------------ cửa sổ --
class DimStylePage(object):
    """Tab Dim Style bên trong cửa sổ Style Manager.

    Không còn là một Window riêng: mọi control được lấy từ cửa sổ chung
    (tên control trong XAML mang tiền tố `dim_`).
    """

    def __init__(self, window):
        self.window = window
        self.tbSearch = window.dim_tbSearch
        self.cbStyleType = window.dim_cbStyleType
        self.dgStyles = window.dim_dgStyles
        self.tbStatus = window.dim_tbStatus
        self.cbBulkTick = window.dim_cbBulkTick
        self.cbBulkFont = window.dim_cbBulkFont
        self.tbBulkSize = window.dim_tbBulkSize
        self.tbBulkWeight = window.dim_tbBulkWeight
        self.tbBulkAccuracy = window.dim_tbBulkAccuracy
        self.tbBulkColor = window.dim_tbBulkColor
        self.items = []
        self.rows = ObservableCollection[object]()
        self.dgStyles.ItemsSource = self.rows
        self._loading = True

        self._fill_font_combo()
        self.reload(keep_filter=False)
        self._loading = False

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
        # bổ sung font đang dùng trong dự án nhưng chưa cài trên máy, nếu không
        # ComboBox sẽ hiển thị ô trống
        missing = [i.Font for i in self.items
                   if i.Font and i.Font != NA and i.Font not in self.font_names]
        if missing:
            self.font_names = sorted(set(self.font_names) | set(missing))
            self.cbBulkFont.ItemsSource = self.font_names
        col_font = self._column(u"Font")
        if isinstance(col_font, DataGridComboBoxColumn):
            col_font.ItemsSource = self.font_names
        col_bg = self._column(u"Nền")
        if isinstance(col_bg, DataGridComboBoxColumn):
            col_bg.ItemsSource = BG_OPTIONS
        col_tick = self._column(u"Ký hiệu đầu")
        if isinstance(col_tick, DataGridComboBoxColumn):
            col_tick.ItemsSource = self.tick_names
        self.cbBulkTick.ItemsSource = self.tick_names

    def _fill_style_type_combo(self):
        current = self.cbStyleType.SelectedItem
        names = sorted(set(i.StyleTypeName for i in self.items))
        self.cbStyleType.ItemsSource = [ALL_TYPES] + names
        if current in names:
            self.cbStyleType.SelectedItem = current
        else:
            self.cbStyleType.SelectedIndex = 0

    def _collect_ticks(self):
        """Map tên ký hiệu đầu mút (Arrowhead) <-> ElementId."""
        self.tick_by_name = {NO_TICK: DB.ElementId.InvalidElementId}
        self.tick_by_id = {}
        for elem_type in DB.FilteredElementCollector(doc)\
                           .OfClass(DB.ElementType).ToElements():
            try:
                if elem_type.FamilyName != "Arrowhead":
                    continue
            except Exception:
                continue
            name = get_name(elem_type)
            if not name:
                continue
            self.tick_by_name[name] = elem_type.Id
            self.tick_by_id[eid_key(elem_type.Id)] = name
        self.tick_names = [NO_TICK] + sorted(self.tick_by_id.values())

    def _collect_usage(self):
        """Đếm Dimension (kể cả Spot Dimension) theo từng style."""
        found = {}
        for cls in (DB.Dimension, DB.SpotDimension):
            try:
                collector = DB.FilteredElementCollector(doc)\
                              .OfClass(cls)\
                              .WhereElementIsNotElementType()
            except Exception:
                continue
            for dim in collector.ToElements():
                found[eid_key(dim.Id)] = dim
        self.dims = list(found.values())
        self.usage = {}
        for dim in self.dims:
            key = eid_key(dim.GetTypeId())
            self.usage[key] = self.usage.get(key, 0) + 1

    def _style_type_of(self, dim_type):
        try:
            raw = str(dim_type.StyleType)
        except Exception:
            return u"?"
        return STYLE_TYPE_NAMES.get(raw, raw)

    def reload(self, keep_filter=True):
        self._loading = True
        self._collect_ticks()
        self._collect_usage()

        self.items = []
        dim_types = DB.FilteredElementCollector(doc)\
                      .OfClass(DB.DimensionType).ToElements()
        for dim_type in dim_types:
            name = get_name(dim_type)
            if not name:
                continue  # kiểu nội bộ của Revit, không hiện trong UI
            tick_id = read_elem_id(dim_type, P_TICK)
            tick_name = self.tick_by_id.get(eid_key(tick_id), NO_TICK) \
                if tick_id is not None else NO_TICK
            count = self.usage.get(eid_key(dim_type.Id), 0)
            self.items.append(StyleItem(dim_type, count,
                                        self._style_type_of(dim_type),
                                        tick_name))
        self.items.sort(key=lambda i: (i.StyleTypeName.lower(), i.Name.lower()))

        self._set_combo_sources()
        self._fill_style_type_combo()
        if not keep_filter:
            self.tbSearch.Text = ""
        self._loading = False
        self.apply_filter()
        self.set_status(u"{} Dim Style / {} Dimension trong dự án."
                        .format(len(self.items), len(self.dims)))

    # ------------------------------------------------------------ hiển thị --
    def apply_filter(self):
        keyword = (self.tbSearch.Text or "").strip().lower()
        style_type = self.cbStyleType.SelectedItem
        self.rows.Clear()
        for item in self.items:
            if style_type and style_type != ALL_TYPES \
                    and item.StyleTypeName != style_type:
                continue
            if keyword and keyword not in item.Name.lower() \
                    and keyword not in (item.Font or "").lower() \
                    and keyword not in item.StyleTypeName.lower():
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
            forms.alert(u"Hãy tick chọn ít nhất một Dim Style trong bảng.",
                        title=u"Chưa chọn style")
        return items

    # -------------------------------------------------------- sự kiện lệnh --
    def _ready(self):
        """Bỏ qua sự kiện phát sinh lúc cửa sổ đang dựng / đang nạp lại."""
        return (not getattr(self, "_loading", True)
                and getattr(self, "items", None) is not None)

    def tbSearch_TextChanged(self, sender, args):
        if self._ready():
            self.apply_filter()

    def cbStyleType_SelectionChanged(self, sender, args):
        if self._ready():
            self.apply_filter()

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
            forms.alert(u"Dự án chưa có Dim Style nào để làm mẫu.", title=u"Lỗi")
            return
        source = self.checked_items()
        base = source[0] if source else self.items[0]
        name = forms.ask_for_string(
            default=self.unique_name(u"WeBIM Dim"),
            prompt=u"Tên Dim Style mới (nhân bản từ '{}' - loại {}):"
                   .format(base.Name, base.StyleTypeName),
            title=u"Thêm Dim Style")
        if not name:
            return
        name = self.unique_name(name.strip())
        try:
            with revit.Transaction("Create Dim Style"):
                base.Element.Duplicate(name)
        except Exception as ex:
            forms.alert(u"Không tạo được style: {}".format(ex), title=u"Lỗi")
            return
        self.reload()
        self.set_status(u"Đã tạo Dim Style '{}'.".format(name))

    def btnDuplicate_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        created = []
        with revit.Transaction("Duplicate Dim Styles"):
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

    def _last_of_kind(self, items):
        """Các loại dim sẽ bị xoá sạch style nếu xoá hết danh sách items."""
        by_kind = {}
        for item in self.items:
            by_kind.setdefault(item.StyleTypeName, 0)
            by_kind[item.StyleTypeName] += 1
        picked = {}
        for item in items:
            picked.setdefault(item.StyleTypeName, 0)
            picked[item.StyleTypeName] += 1
        return [k for k, n in picked.items() if n >= by_kind.get(k, 0)]

    def btnDelete_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        empty_kinds = self._last_of_kind(items)
        if empty_kinds:
            forms.alert(u"Không thể xoá hết Dim Style của loại: {}.\n"
                        u"Mỗi loại dim phải còn ít nhất một kiểu."
                        .format(u", ".join(empty_kinds)), title=u"Không hợp lệ")
            return
        used = sum(i.Count for i in items)
        message = u"Xoá {} Dim Style?\n\n{}".format(
            len(items), u"\n".join(u"  - {} [{}] [{} dim]"
                                   .format(i.Name, i.StyleTypeName, i.Count)
                                   for i in items))
        if used:
            message += (u"\n\nCẢNH BÁO: {} Dimension đang dùng các kiểu này "
                        u"sẽ bị XOÁ THEO.\nMuốn giữ lại dim, hãy dùng lệnh "
                        u"Gộp (Merge).".format(used))
        if not forms.alert(message, title=u"Xác nhận xoá", yes=True, no=True):
            return
        deleted, failed = self._delete_types(items, "Delete Dim Styles")
        self.reload()
        self.set_status(u"Đã xoá {} style.{}".format(
            len(deleted),
            u" Lỗi: " + u"; ".join(failed) if failed else u""))

    def btnPurge_Click(self, sender, args):
        unused = [i for i in self.items if i.Count == 0]
        if not unused:
            forms.alert(u"Mọi Dim Style đều đang được sử dụng.", title=u"Purge")
            return
        # luôn chừa lại ít nhất một kiểu cho mỗi loại dim
        keep = {}
        for item in self.items:
            keep.setdefault(item.StyleTypeName, []).append(item)
        candidates = []
        for kind, group in keep.items():
            group_unused = [i for i in group if i.Count == 0]
            if len(group_unused) >= len(group):
                group_unused = sorted(group_unused,
                                      key=lambda i: i.Name.lower())[1:]
            candidates.extend(group_unused)
        if not candidates:
            forms.alert(u"Mỗi loại dim chỉ còn đúng một kiểu, không purge được.",
                        title=u"Purge")
            return
        if not forms.alert(u"Xoá {} Dim Style không được dùng?\n\n{}".format(
                len(candidates),
                u"\n".join(u"  - {} [{}]".format(i.Name, i.StyleTypeName)
                           for i in candidates)),
                title=u"Purge Dim Style", yes=True, no=True):
            return
        deleted, failed = self._delete_types(candidates, "Purge Dim Styles")
        self.reload()
        self.set_status(u"Đã purge {} style.{}".format(
            len(deleted), u" Lỗi: " + u"; ".join(failed) if failed else u""))

    def btnMerge_Click(self, sender, args):
        sources = self.require_checked()
        if not sources:
            return
        kinds = set(i.StyleTypeName for i in sources)
        if len(kinds) > 1:
            forms.alert(u"Chỉ gộp được các style CÙNG loại dim.\n"
                        u"Đang tick: {}.".format(u", ".join(sorted(kinds))),
                        title=u"Không hợp lệ")
            return
        kind = list(kinds)[0]

        source_ids = set(eid_key(i.ElementId) for i in sources)
        candidates = [i for i in self.items
                      if i.StyleTypeName == kind
                      and eid_key(i.ElementId) not in source_ids]
        if not candidates:
            forms.alert(u"Cần chừa lại ít nhất một Dim Style loại '{}' làm kiểu "
                        u"đích (bỏ tick style đó ra).".format(kind),
                        title=u"Không hợp lệ")
            return

        options = {}
        for item in sorted(candidates, key=lambda x: x.Name.lower()):
            options[u"{} [{} dim]".format(item.Name, item.Count)] = item
        picked = forms.SelectFromList.show(
            sorted(options.keys()),
            title=u"Chọn Dim Style ĐÍCH loại {} (kiểu được giữ lại)".format(kind),
            button_name=u"Gộp vào kiểu này",
            multiselect=False)
        if not picked:
            return
        target = options[picked]

        if not forms.alert(
                u"Chuyển toàn bộ dim của {} style sau sang '{}' rồi xoá "
                u"các style đó?\n\n{}".format(
                    len(sources), target.Name,
                    u"\n".join(u"  - {} [{} dim]".format(i.Name, i.Count)
                               for i in sources)),
                title=u"Xác nhận gộp", yes=True, no=True):
            return

        changed = 0
        deleted, failed = [], []
        with revit.Transaction("Merge Dim Styles"):
            for dim in self.dims:
                if eid_key(dim.GetTypeId()) in source_ids:
                    try:
                        dim.ChangeTypeId(target.ElementId)
                        changed += 1
                    except Exception as ex:
                        failed.append(u"Dim {}: {}".format(dim.Id, ex))
            for item in sources:
                try:
                    doc.Delete(item.ElementId)
                    deleted.append(item.Name)
                except Exception as ex:
                    failed.append(u"{}: {}".format(item.Name, ex))

        self.reload()
        self.set_status(u"Đã chuyển {} dim sang '{}' và xoá {} style.{}".format(
            changed, target.Name, len(deleted),
            u" Lỗi: " + u"; ".join(failed[:5]) if failed else u""))

    def btnSelect_Click(self, sender, args):
        items = self.require_checked()
        if not items:
            return
        wanted = set(eid_key(i.ElementId) for i in items)
        view_id = eid_key(doc.ActiveView.Id)
        ids = [d.Id for d in self.dims
               if eid_key(d.GetTypeId()) in wanted
               and eid_key(d.OwnerViewId) == view_id]
        if not ids:
            forms.alert(u"Không có Dimension nào của các kiểu đã chọn nằm "
                        u"trong view hiện hành.\n(Revit chỉ chọn được đối "
                        u"tượng thuộc view đang mở.)", title=u"Chọn dim")
            return
        revit.get_selection().set_to(ids)
        self.set_status(u"Đã chọn {} Dimension trong view hiện hành."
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
        tick = self.cbBulkTick.SelectedItem
        font = (self.cbBulkFont.Text or "").strip()
        size = (self.tbBulkSize.Text or "").strip()
        weight = (self.tbBulkWeight.Text or "").strip()
        accuracy = (self.tbBulkAccuracy.Text or "").strip()
        color = (self.tbBulkColor.Text or "").strip()

        if size and parse_num(size) is None:
            forms.alert(u"Cỡ chữ không hợp lệ.", title=u"Lỗi")
            return
        if weight and parse_int(weight) is None:
            forms.alert(u"Độ dày nét phải là số nguyên 1-16.", title=u"Lỗi")
            return
        if accuracy and parse_num(accuracy) is None:
            forms.alert(u"Giá trị làm tròn không hợp lệ.", title=u"Lỗi")
            return
        if color and hex_to_int(color) is None:
            forms.alert(u"Màu phải có dạng #RRGGBB.", title=u"Lỗi")
            return

        for item in items:
            if tick:
                item.TickMark = tick
            if font:
                item.Font = font
            if size and not is_na(item.Size):
                item.Size = size
            if weight and not is_na(item.LineWeight):
                item.LineWeight = str(parse_int(weight))
            if accuracy and not is_na(item.Accuracy):
                item.Accuracy = accuracy
            if color and not is_na(item.Color):
                item.Color = color if color.startswith("#") else "#" + color
        self.dgStyles.Items.Refresh()
        self.set_status(u"Đã gán cho {} dòng - bấm ÁP DỤNG để ghi vào dự án."
                        .format(len(items)))

    # ------------------------------------------------------------- áp dụng --
    def _validate(self, pending):
        errors = []
        seen = {}
        for item in self.items:
            if not item.Name:
                errors.append(u"Có style bị bỏ trống tên.")
                continue
            key = (item.StyleTypeName, item.Name.lower())
            if key in seen:
                errors.append(u"Trùng tên trong loại {}: '{}'."
                              .format(item.StyleTypeName, item.Name))
            seen[key] = True

        for item in pending:
            changed = item.changed_keys()
            if "size" in changed:
                size = parse_num(item.Size)
                if size is None or size <= 0:
                    errors.append(u"'{}': cỡ chữ không hợp lệ.".format(item.Name))
            if "width" in changed:
                width = parse_num(item.WidthFactor)
                if width is None or width <= 0:
                    errors.append(u"'{}': hệ số rộng không hợp lệ."
                                  .format(item.Name))
            for key, label in (("text_offset", u"offset text"),
                               ("witness_ext", u"witness extension"),
                               ("witness_gap", u"witness gap")):
                if key in changed:
                    raw = {"text_offset": item.TextOffset,
                           "witness_ext": item.WitnessExt,
                           "witness_gap": item.WitnessGap}[key]
                    if parse_num(raw) is None:
                        errors.append(u"'{}': {} không hợp lệ."
                                      .format(item.Name, label))
            for key, raw in (("line_weight", item.LineWeight),
                             ("tick_weight", item.TickWeight)):
                if key in changed:
                    value = parse_int(raw)
                    if value is None or not (1 <= value <= 16):
                        errors.append(u"'{}': độ dày nét phải là số 1-16."
                                      .format(item.Name))
            if "accuracy" in changed:
                value = parse_num(item.Accuracy)
                if value is None or value <= 0:
                    errors.append(u"'{}': giá trị làm tròn phải > 0."
                                  .format(item.Name))
            if "color" in changed and hex_to_int(item.Color) is None:
                errors.append(u"'{}': màu phải dạng #RRGGBB.".format(item.Name))
        return errors

    def btnApply_Click(self, sender, args):
        self.commit_grid()
        pending = [i for i in self.items if i.changed_keys()]
        if not pending:
            forms.alert(u"Không có thay đổi nào để áp dụng.", title=u"Áp dụng")
            return

        errors = self._validate(pending)
        if errors:
            forms.alert(u"Vui lòng sửa các lỗi sau:\n\n" + u"\n".join(errors[:15]),
                        title=u"Dữ liệu không hợp lệ")
            return

        applied = 0
        failed = []
        with revit.Transaction("Edit Dim Styles"):
            for item in pending:
                elem = item.Element
                changed = item.changed_keys()
                try:
                    if "name" in changed:
                        elem.Name = item.Name
                    if "tick" in changed:
                        write_param(elem, P_TICK,
                                    self.tick_by_name.get(
                                        item.TickMark,
                                        DB.ElementId.InvalidElementId))
                    if "line_weight" in changed:
                        write_param(elem, P_LINE_WEIGHT,
                                    parse_int(item.LineWeight))
                    if "tick_weight" in changed:
                        write_param(elem, P_TICK_WEIGHT,
                                    parse_int(item.TickWeight))
                    if "color" in changed:
                        write_param(elem, P_COLOR, hex_to_int(item.Color))
                    if "font" in changed:
                        write_param(elem, P_FONT, item.Font)
                    if "size" in changed:
                        write_param(elem, P_SIZE, parse_num(item.Size) / MM)
                    if "width" in changed:
                        write_param(elem, P_WIDTH, parse_num(item.WidthFactor))
                    if "bold" in changed:
                        write_param(elem, P_BOLD, 1 if item.Bold else 0)
                    if "italic" in changed:
                        write_param(elem, P_ITALIC, 1 if item.Italic else 0)
                    if "underline" in changed:
                        write_param(elem, P_UNDERLINE,
                                    1 if item.Underline else 0)
                    if "background" in changed:
                        write_param(elem, P_BACKGROUND,
                                    1 if item.Background == BG_TRANSPARENT else 0)
                    if "text_offset" in changed:
                        write_param(elem, P_TEXT_OFFSET,
                                    parse_num(item.TextOffset) / MM)
                    if "witness_ext" in changed:
                        write_param(elem, P_WITNESS_EXT,
                                    parse_num(item.WitnessExt) / MM)
                    if "witness_gap" in changed:
                        write_param(elem, P_WITNESS_GAP,
                                    parse_num(item.WitnessGap) / MM)
                    if "accuracy" in changed:
                        write_accuracy(elem, parse_num(item.Accuracy))
                    applied += 1
                except Exception as ex:
                    failed.append(u"{}: {}".format(item.Name, ex))

        self.reload()
        if failed:
            forms.alert(u"Đã cập nhật {} style.\n\nKhông cập nhật được:\n{}"
                        .format(applied, u"\n".join(failed)), title=u"Kết quả")
        self.set_status(u"Đã cập nhật {} Dim Style.".format(applied))

    def btnClose_Click(self, sender, args):
        self.window.Close()

