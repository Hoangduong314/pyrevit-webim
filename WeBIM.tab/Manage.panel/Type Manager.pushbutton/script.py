# -*- coding: utf-8 -*-
"""Type Manager - quản lý Type theo Category dạng bảng.

Hàng   = Type của một Category.
Cột    = Family, Tên Type, Số đối tượng + các parameter (Type) tuỳ chọn thêm/bớt.
Lệnh   = Merge (gộp Type được tick vào Type đích: đổi Type của đối tượng rồi
         xoá các Type nguồn), Nhân bản, Purge Type chưa dùng, sửa trực tiếp
         trên bảng rồi ÁP DỤNG.
"""

__title__ = "Type\nManager"
__author__ = "WeBIM"

import os
import json

import clr
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")

from System.Collections.Generic import Dictionary, List
from System.Windows import RoutedEventHandler
from System.Windows.Controls import (DataGridTextColumn, DataGridTemplateColumn,
                                     DataGridLength, TextBox)
from System.Windows.Controls.Primitives import ButtonBase
from System.Windows.Controls import CheckBox
from System.Windows.Input import Key
from System.Windows.Markup import XamlReader
from System.Windows.Data import Binding, BindingMode

from pyrevit import forms, revit, DB

doc = revit.doc

CONFIG_PATH = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")),
                           "WeBIM", "TypeManager.json")

# Parameter hay dùng, hiện sẵn khi chưa từng chọn cột cho Category
DEFAULT_BIPS = ["ALL_MODEL_TYPE_MARK", "ALL_MODEL_DESCRIPTION",
                "ALL_MODEL_MANUFACTURER", "ALL_MODEL_MODEL",
                "ALL_MODEL_TYPE_COMMENTS"]


CHK_TEMPLATE = (
    u'<DataTemplate xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation">'
    u'<CheckBox IsChecked="{Binding [_chk], Mode=TwoWay, '
    u'UpdateSourceTrigger=PropertyChanged}" '
    u'HorizontalAlignment="Center" VerticalAlignment="Center"/>'
    u'</DataTemplate>')


# ------------------------------------------------------------------ helpers --
def eid_val(element_id):
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


def elem_name(elem):
    try:
        return DB.Element.Name.GetValue(elem)
    except Exception:
        try:
            return elem.Name
        except Exception:
            return u""


def change_type(elem, target_id):
    """Đổi Type của đối tượng; trả (ok, lỗi). Thử ChangeTypeId trước, nếu Revit
    từ chối (vd. Viewport) thì ghi thẳng parameter Type của đối tượng."""
    want = eid_val(target_id)
    err = u""
    try:
        elem.ChangeTypeId(target_id)
        if eid_val(elem.GetTypeId()) == want:
            return True, u""
    except Exception as ex:
        err = u"{}".format(ex)
    for bip in (DB.BuiltInParameter.ELEM_TYPE_PARAM,
                DB.BuiltInParameter.SYMBOL_ID_PARAM):
        try:
            p = elem.get_Parameter(bip)
            if p is not None and not p.IsReadOnly and p.Set(target_id):
                if eid_val(elem.GetTypeId()) == want:
                    return True, u""
        except Exception as ex:
            err = err or u"{}".format(ex)
    return False, err or u"Revit không cho đổi Type của đối tượng này"


def view_id_set():
    ids = set()
    for cls in (DB.View, DB.Viewport):
        for e in DB.FilteredElementCollector(doc).OfClass(cls):
            ids.add(eid_val(e.Id))
    return ids


def safe_delete_type(elem_type, views_before):
    """Xoá Type trong SubTransaction. Nếu sau khi xoá có View/Viewport biến mất
    (so với views_before) hoặc Revit từ chối thì rollback và giữ lại Type."""
    type_id = elem_type.Id
    sub = DB.SubTransaction(doc)
    sub.Start()
    try:
        doc.Delete(type_id)
        lost = views_before - view_id_set()
        if lost:
            sub.RollBack()
            return False, (u"xoá sẽ làm mất {} View/Viewport (vd. ID {}) nên bị huỷ"
                           .format(len(lost), sorted(lost)[0]))
        sub.Commit()
        return True, u""
    except Exception as ex:
        try:
            sub.RollBack()
        except Exception:
            pass
        return False, u"{}".format(ex)


def cat_key(elem_type):
    """Tên nhóm: Category của Type; Type hệ thống không có Category
    (vd. Viewport) gom theo FamilyName dạng [Viewport]."""
    try:
        cat = elem_type.Category
    except Exception:
        cat = None
    if cat is not None:
        return cat.Name, cat.Id
    fam = family_name(elem_type) or elem_type.GetType().Name
    return u"[{}]".format(fam), None


def family_name(elem_type):
    try:
        return elem_type.FamilyName or u""
    except Exception:
        return u""


def read_param(p):
    """Giá trị hiển thị của parameter dạng chuỗi."""
    try:
        st = p.StorageType
        if st == DB.StorageType.String:
            return p.AsString() or u""
        if st == DB.StorageType.ElementId:
            s = p.AsValueString()
            if s:
                return s
            ref = doc.GetElement(p.AsElementId())
            return elem_name(ref) if ref else u""
        if not p.HasValue:
            return u""
        return p.AsValueString() or u""
    except Exception:
        return u""


def write_param(p, text):
    """Ghi giá trị; trả (ok, lỗi)."""
    if p.IsReadOnly:
        return False, u"parameter chỉ đọc"
    st = p.StorageType
    if st == DB.StorageType.String:
        return bool(p.Set(text)), u""
    if st == DB.StorageType.ElementId:
        return False, u"kiểu ElementId chưa hỗ trợ sửa trên bảng"
    if text == u"":
        return False, u"giá trị rỗng"
    try:
        if p.SetValueString(text):
            return True, u""
    except Exception:
        pass
    if st == DB.StorageType.Integer:
        try:
            return bool(p.Set(int(text))), u""
        except Exception:
            pass
    return False, u"giá trị '{}' không hợp lệ".format(text)


def load_config():
    try:
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        folder = os.path.dirname(CONFIG_PATH)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f)
    except Exception:
        pass


def type_params(elem_type):
    """{tên: Parameter} của một Type."""
    result = {}
    for p in elem_type.Parameters:
        try:
            name = p.Definition.Name
        except Exception:
            continue
        if name not in result:
            result[name] = p
    return result


# ------------------------------------------------------------------- window --
class TypeManagerWindow(forms.WPFWindow):
    ready = False

    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)
        self.cfg = load_config()
        self.cat_types = {}       # tên category -> [ElementType]
        self.cat_ids = {}         # tên category -> ElementId
        self.cur_cat = None
        self.cols = []            # tên param đang hiển thị
        self.col_keys = []        # [(key, tên param)]
        self.rows = []            # mọi hàng (Dictionary)
        self.orig = {}            # id Type -> {key: giá trị gốc}
        self.types_by_id = {}     # id Type -> ElementType
        self.load_categories()
        # CheckBox trong bảng: bấm 1 lần là tick; nếu dòng đang nằm trong vùng
        # chọn nhiều dòng thì tick/bỏ tick đồng loạt cả vùng.
        self.dgTypes.AddHandler(ButtonBase.ClickEvent,
                                RoutedEventHandler(self.on_chk_click))
        self.ready = True
        if self.cbCategory.Items.Count:
            self.cbCategory.SelectedIndex = 0

    # ------------------------------------------------------------ nạp dữ liệu
    def load_categories(self):
        types = DB.FilteredElementCollector(doc).WhereElementIsElementType()
        for t in types:
            name, cid = cat_key(t)
            self.cat_types.setdefault(name, []).append(t)
            self.cat_ids[name] = cid
        names = sorted(self.cat_types.keys(), key=lambda s: s.lower())
        self.cbCategory.ItemsSource = names

    def instances_of(self, cat_name):
        """Đối tượng thuộc nhóm: theo Category, hoặc (nhóm không Category)
        theo danh sách Type của nhóm."""
        cid = self.cat_ids[cat_name]
        coll = DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
        if cid is not None:
            return list(coll.OfCategoryId(cid))
        ids = set(eid_val(t.Id) for t in self.cat_types[cat_name])
        return [e for e in coll if eid_val(e.GetTypeId()) in ids]

    def usage_counts(self, cat_name):
        counts = {}
        for e in self.instances_of(cat_name):
            key = eid_val(e.GetTypeId())
            counts[key] = counts.get(key, 0) + 1
        return counts

    def all_param_names(self, cat_name):
        names = set()
        for t in self.cat_types[cat_name]:
            for p in t.Parameters:
                try:
                    names.add(p.Definition.Name)
                except Exception:
                    pass
        return sorted(names, key=lambda s: s.lower())

    def default_cols(self, cat_name):
        saved = self.cfg.get(cat_name)
        if saved is not None:
            return list(saved)
        types = self.cat_types[cat_name]
        found = []
        if types:
            wanted = [getattr(DB.BuiltInParameter, n, None) for n in DEFAULT_BIPS]
            for p in types[0].Parameters:
                try:
                    bip = p.Definition.BuiltInParameter
                except Exception:
                    continue
                if bip in wanted and p.Definition.Name not in found:
                    found.append(p.Definition.Name)
        return found

    def reload(self):
        """Dựng lại toàn bộ bảng cho Category hiện tại."""
        cat = self.cur_cat
        if not cat:
            return
        # nạp lại danh sách Type (có thể vừa xoá/thêm)
        self.cat_types[cat] = [
            t for t in DB.FilteredElementCollector(doc).WhereElementIsElementType()
            if cat_key(t)[0] == cat]
        counts = self.usage_counts(cat)

        self.col_keys = [("c{}".format(i), n) for i, n in enumerate(self.cols)]
        self.rows = []
        self.orig = {}
        self.types_by_id = {}
        for t in self.cat_types[cat]:
            tid = eid_val(t.Id)
            row = Dictionary[str, object]()
            row["_chk"] = False
            row["_id"] = tid
            row["Family"] = family_name(t)
            row["Type"] = elem_name(t)
            row["Count"] = counts.get(tid, 0)
            params = type_params(t) if self.col_keys else {}
            for key, pname in self.col_keys:
                p = params.get(pname)
                row[key] = read_param(p) if p is not None else u""
            self.orig[tid] = {k: row[k] for k in row.Keys if k != "_chk"}
            self.types_by_id[tid] = t
            self.rows.append(row)
        self.rows.sort(key=lambda r: (r["Family"].lower(), r["Type"].lower()))
        self.build_columns()
        self.apply_filter()

    def build_columns(self):
        grid = self.dgTypes
        grid.Columns.Clear()

        chk = DataGridTemplateColumn()
        chk.Header = u"✓"
        chk.Width = DataGridLength(34)
        chk.CellTemplate = XamlReader.Parse(CHK_TEMPLATE)
        grid.Columns.Add(chk)

        def add_text(header, key, readonly, width=None):
            col = DataGridTextColumn()
            col.Header = header
            bd = Binding("[{}]".format(key))
            bd.Mode = BindingMode.OneWay if readonly else BindingMode.TwoWay
            col.Binding = bd
            col.IsReadOnly = readonly
            if width:
                col.Width = DataGridLength(width)
            grid.Columns.Add(col)

        add_text(u"Family", "Family", True, 170)
        add_text(u"Type", "Type", False, 200)
        add_text(u"Số đối tượng", "Count", True, 90)
        for key, pname in self.col_keys:
            add_text(pname, key, False, 130)

    def apply_filter(self):
        text = (self.tbSearch.Text or u"").strip().lower()
        only_unused = bool(self.chkUnused.IsChecked)
        shown = List[object]()
        for r in self.rows:
            if only_unused and r["Count"] > 0:
                continue
            if text and text not in (r["Family"] + u" " + r["Type"]).lower():
                continue
            shown.Add(r)
        self.dgTypes.ItemsSource = None
        self.dgTypes.ItemsSource = shown
        self.set_status(u"{} / {} Type của '{}'.".format(
            shown.Count, len(self.rows), self.cur_cat))

    def set_status(self, msg):
        self.tbStatus.Text = msg

    # ----------------------------------------------------------- tiện ích UI
    def commit_grid(self):
        try:
            from System.Windows.Controls import DataGridEditingUnit
            self.dgTypes.CommitEdit(DataGridEditingUnit.Cell, True)
            self.dgTypes.CommitEdit(DataGridEditingUnit.Row, True)
        except Exception:
            pass

    def dirty_rows(self):
        """[(row, {key: giá trị mới})] các hàng có ô bị sửa."""
        self.commit_grid()
        out = []
        for r in self.rows:
            o = self.orig.get(r["_id"])
            if o is None:
                continue
            diff = {}
            for k, v in o.items():
                if k in ("_id", "Family", "Count"):
                    continue
                if r[k] != v:
                    diff[k] = r[k]
            if diff:
                out.append((r, diff))
        return out

    def checked_rows(self):
        self.commit_grid()
        return [r for r in self.rows if r["_chk"]]

    def confirm_discard(self):
        if self.dirty_rows():
            return forms.alert(u"Có ô đã sửa nhưng chưa ÁP DỤNG. Bỏ các thay đổi đó?",
                               title=u"Thay đổi chưa áp dụng", yes=True, no=True)
        return True

    def row_label(self, row):
        return u"{} : {} [{} đối tượng]".format(row["Family"], row["Type"], row["Count"])

    def show_failures(self, title, failed):
        if not failed:
            return
        forms.alert(u"\n".join(failed[:30]) +
                    (u"\n... (+{} lỗi nữa)".format(len(failed) - 30)
                     if len(failed) > 30 else u""),
                    title=title)

    # ----------------------------------------------------------- sự kiện
    def cbCategory_SelectionChanged(self, sender, args):
        if not self.ready:
            return
        new_cat = self.cbCategory.SelectedItem
        if not new_cat or new_cat == self.cur_cat:
            return
        if self.cur_cat and not self.confirm_discard():
            self.ready = False
            self.cbCategory.SelectedItem = self.cur_cat
            self.ready = True
            return
        self.cur_cat = new_cat
        self.cols = self.default_cols(new_cat)
        self.reload()

    def tbSearch_TextChanged(self, sender, args):
        if self.ready and self.rows:
            self.apply_filter()

    def chkUnused_Changed(self, sender, args):
        if self.ready and self.rows:
            self.apply_filter()

    def btnRefresh_Click(self, sender, args):
        if self.confirm_discard():
            self.reload()

    def btnClose_Click(self, sender, args):
        self.Close()

    def selected_rows(self):
        return [r for r in self.dgTypes.SelectedItems]

    def set_rows_checked(self, rows, state):
        for r in rows:
            r["_chk"] = state
        self.dgTypes.Items.Refresh()

    def on_chk_click(self, sender, args):
        cb = args.OriginalSource
        if not isinstance(cb, CheckBox):
            return
        row = cb.DataContext
        state = bool(cb.IsChecked)
        sel = self.selected_rows()
        if len(sel) > 1 and any(r is row for r in sel):
            self.set_rows_checked(sel, state)

    def dgTypes_PreviewKeyDown(self, sender, args):
        if args.Key != Key.Space or isinstance(args.OriginalSource, TextBox):
            return
        sel = self.selected_rows()
        if not sel:
            return
        self.set_rows_checked(sel, not all(r["_chk"] for r in sel))
        args.Handled = True

    def btnTickSel_Click(self, sender, args):
        self.commit_grid()
        self.set_rows_checked(self.selected_rows(), True)

    def btnUntickSel_Click(self, sender, args):
        self.commit_grid()
        self.set_rows_checked(self.selected_rows(), False)

    def btnCheckAll_Click(self, sender, args):
        self.commit_grid()
        for r in self.dgTypes.ItemsSource:
            r["_chk"] = True
        self.dgTypes.Items.Refresh()

    def btnUncheckAll_Click(self, sender, args):
        self.commit_grid()
        for r in self.rows:
            r["_chk"] = False
        self.dgTypes.Items.Refresh()

    def btnColumns_Click(self, sender, args):
        if not self.cur_cat or not self.confirm_discard():
            return
        items = [forms.TemplateListItem(n, checked=(n in self.cols))
                 for n in self.all_param_names(self.cur_cat)]
        picked = forms.SelectFromList.show(
            items, title=u"Chọn cột parameter cho '{}'".format(self.cur_cat),
            button_name=u"Hiển thị", multiselect=True)
        if picked is None:
            return
        self.cols = list(picked)
        self.cfg[self.cur_cat] = self.cols
        save_config(self.cfg)
        self.reload()

    # ------------------------------------------------------------ ÁP DỤNG
    def btnApply_Click(self, sender, args):
        dirty = self.dirty_rows()
        if not dirty:
            self.set_status(u"Không có thay đổi nào để áp dụng.")
            return
        key_to_param = dict(self.col_keys)
        failed = []
        done = 0
        with revit.Transaction("Type Manager - sửa Type"):
            for row, diff in dirty:
                t = self.types_by_id[row["_id"]]
                params = type_params(t)
                label = u"{} : {}".format(row["Family"], self.orig[row["_id"]]["Type"])
                for key, newval in diff.items():
                    try:
                        if key == "Type":
                            if newval.strip():
                                t.Name = newval.strip()
                                done += 1
                            else:
                                failed.append(u"{}: tên Type rỗng".format(label))
                            continue
                        pname = key_to_param.get(key)
                        p = params.get(pname)
                        if p is None:
                            failed.append(u"{}: không có parameter '{}'".format(label, pname))
                            continue
                        ok, why = write_param(p, newval)
                        if ok:
                            done += 1
                        else:
                            failed.append(u"{} / {}: {}".format(label, pname, why))
                    except Exception as ex:
                        failed.append(u"{} / {}: {}".format(label, key, ex))
        self.reload()
        self.set_status(u"Đã áp dụng {} ô, lỗi {}.".format(done, len(failed)))
        self.show_failures(u"Một số ô không ghi được", failed)

    # ------------------------------------------------------------ NHÂN BẢN
    def btnDuplicate_Click(self, sender, args):
        rows = self.checked_rows()
        if len(rows) != 1:
            forms.alert(u"Tick đúng 1 Type để nhân bản.", title=u"Nhân bản")
            return
        src = rows[0]
        new_name = forms.ask_for_string(default=src["Type"] + u" copy",
                                        prompt=u"Tên Type mới:",
                                        title=u"Nhân bản Type")
        if not new_name:
            return
        try:
            with revit.Transaction("Type Manager - nhân bản Type"):
                self.types_by_id[src["_id"]].Duplicate(new_name)
        except Exception as ex:
            forms.alert(u"Không nhân bản được:\n{}".format(ex), title=u"Lỗi")
            return
        self.reload()
        self.set_status(u"Đã nhân bản thành '{}'.".format(new_name))

    # --------------------------------------------------------------- PURGE
    def btnPurge_Click(self, sender, args):
        if not self.confirm_discard():
            return
        unused = [r for r in self.rows if r["Count"] == 0]
        if not unused:
            forms.alert(u"Không có Type nào chưa dùng.", title=u"Purge")
            return
        if not forms.alert(
                u"Xoá {} Type chưa có đối tượng nào dùng trong '{}'?\n"
                u"(Type đang được tham chiếu nơi khác hoặc là Type cuối của "
                u"Family sẽ bị Revit từ chối và được giữ lại.)".format(
                    len(unused), self.cur_cat),
                title=u"Xác nhận purge", yes=True, no=True):
            return
        deleted, failed = 0, []
        with revit.Transaction("Type Manager - purge Type"):
            for r in unused:
                try:
                    doc.Delete(self.types_by_id[r["_id"]].Id)
                    deleted += 1
                except Exception as ex:
                    failed.append(u"{}: {}".format(self.row_label(r), ex))
        self.reload()
        self.set_status(u"Đã xoá {} Type, giữ lại {}.".format(deleted, len(failed)))
        self.show_failures(u"Type không xoá được", failed)

    # --------------------------------------------------------------- MERGE
    def btnMerge_Click(self, sender, args):
        sources = self.checked_rows()
        if not sources:
            forms.alert(u"Tick các Type cần gộp (nguồn) trước.", title=u"Merge")
            return
        if not self.confirm_discard_for_merge():
            return
        src_ids = set(r["_id"] for r in sources)
        candidates = [r for r in self.rows if r["_id"] not in src_ids]
        if not candidates:
            forms.alert(u"Cần chừa lại ít nhất một Type (bỏ tick) làm Type đích.",
                        title=u"Merge")
            return
        options = {}
        for r in sorted(candidates, key=lambda x: (x["Family"].lower(), x["Type"].lower())):
            options[self.row_label(r)] = r
        picked = forms.SelectFromList.show(
            sorted(options.keys(), key=lambda s: s.lower()),
            title=u"Chọn Type ĐÍCH (được giữ lại)",
            button_name=u"Gộp vào Type này", multiselect=False)
        if not picked:
            return
        target = options[picked]
        total_inst = sum(r["Count"] for r in sources)
        if not forms.alert(
                u"Đổi Type của {} đối tượng sang '{}' rồi xoá {} Type nguồn "
                u"(giống Purge Unused, có kiểm tra không làm mất View/Viewport)?\n\n{}".format(
                    total_inst, self.row_label(target), len(sources),
                    u"\n".join(u"  - " + self.row_label(r) for r in sources)),
                title=u"Xác nhận Merge", yes=True, no=True):
            return

        target_type = self.types_by_id[target["_id"]]
        target_id = target_type.Id
        changed = 0
        failed = []
        failed_src = set()
        # Bước 1: đổi Type, commit riêng để Revit cập nhật tham chiếu
        with revit.Transaction("Type Manager - Merge: đổi Type"):
            if isinstance(target_type, DB.FamilySymbol) and not target_type.IsActive:
                target_type.Activate()
                doc.Regenerate()
            for e in self.instances_of(self.cur_cat):
                tid = eid_val(e.GetTypeId())
                if tid not in src_ids:
                    continue
                ok, why = change_type(e, target_id)
                if ok:
                    changed += 1
                else:
                    failed_src.add(tid)
                    failed.append(u"ID {} ({}): {}".format(
                        eid_val(e.Id), self.cat_name_of(e), why))

        # Bước 2: xoá Type nguồn (transaction riêng), từng Type một
        deleted = []
        views_before = view_id_set()
        with revit.Transaction("Type Manager - Merge: xoá Type nguồn"):
            for r in sources:
                if r["_id"] in failed_src:
                    failed.append(u"Giữ lại '{}': còn đối tượng chưa đổi được.".format(
                        self.row_label(r)))
                    continue
                ok, why = safe_delete_type(self.types_by_id[r["_id"]], views_before)
                if ok:
                    deleted.append(r["Type"])
                    views_before = view_id_set()
                else:
                    failed.append(u"Giữ lại '{}' (đối tượng đã đổi sang Type đích; "
                                  u"có thể xoá bằng Purge Unused của Revit): {}".format(
                                      self.row_label(r), why))
        self.reload()
        self.set_status(u"Merge: đổi {} đối tượng, xoá {} Type, giữ lại/lỗi {}.".format(
            changed, len(deleted), len(failed)))
        self.show_failures(u"Merge - các mục lỗi / giữ lại", failed)

    def cat_name_of(self, elem):
        try:
            return elem.Category.Name
        except Exception:
            return u"?"

    def confirm_discard_for_merge(self):
        return self.confirm_discard()


if __name__ == "__main__":
    TypeManagerWindow("ui.xaml").show_dialog()
