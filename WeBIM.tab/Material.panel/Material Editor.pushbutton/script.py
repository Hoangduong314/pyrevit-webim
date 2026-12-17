# -*- coding: utf-8 -*-
"""WeBIM Material Editor - Modeless 2-Column Material Editor + Tool Windows."""

__title__ = "Material\nEditor"
__author__ = "WeBIM"
__persistentengine__ = True

import os
import traceback
import unicodedata
import clr

clr.AddReference("System")
clr.AddReference("System.Windows.Forms")
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")

import System
from System.Collections.ObjectModel import ObservableCollection
from System.ComponentModel import INotifyPropertyChanged, PropertyChangedEventArgs
from System.Diagnostics import Process, ProcessStartInfo
from System.Windows import Visibility
from System.Windows.Forms import Clipboard, ColorDialog, DialogResult
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import Color as WpfColor, SolidColorBrush
from System.Windows.Media.Imaging import BitmapCacheOption, BitmapImage
from Microsoft.Win32 import OpenFileDialog as WpfOpenFileDialog, SaveFileDialog as WpfSaveFileDialog

from Autodesk.Revit.DB import FilteredElementCollector, Material, Transaction
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI import ExternalEvent, IExternalEventHandler
from Autodesk.Revit.UI.Selection import ObjectType
from pyrevit import forms, revit

import material_utils as mu
import tabular_io as tio

try:
    unicode
except NameError:
    unicode = str


BASE_DIR = os.path.dirname(__file__)
_ACTIVE_WINDOW = None


def get_uiapp():
    return __revit__


def get_uidoc():
    uiapp = get_uiapp()
    return uiapp.ActiveUIDocument if uiapp else None


def get_doc():
    uidoc = get_uidoc()
    return uidoc.Document if uidoc else None


def strip_accents(text):
    if not text:
        return u""
    try:
        u_txt = mu.to_unicode(text)
        nfd = unicodedata.normalize("NFD", u_txt)
        return u"".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower()
    except Exception:
        return mu.to_unicode(text).lower()


def apply_btn_color(btn, rgb):
    r, g, b = rgb
    btn.Background = SolidColorBrush(WpfColor.FromRgb(r, g, b))
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    btn.Foreground = SolidColorBrush(WpfColor.FromRgb(0, 0, 0) if lum > 140 else WpfColor.FromRgb(255, 255, 255))


def pick_rgb_dialog(initial_rgb):
    dlg = ColorDialog()
    r, g, b = initial_rgb
    dlg.Color = System.Drawing.Color.FromArgb(r, g, b)
    dlg.FullOpen = True
    if dlg.ShowDialog() == DialogResult.OK:
        c = dlg.Color
        return (c.R, c.G, c.B)
    return None


class RevitActionHandler(IExternalEventHandler):
    """Executes queued UI actions inside Revit's valid API context."""

    def __init__(self):
        self.pending_fn = None

    def Execute(self, uiapp):
        fn = self.pending_fn
        self.pending_fn = None
        if fn is None:
            return
        try:
            fn(uiapp)
        except Exception as ex:
            forms.alert(u"Lỗi thực thi Revit:\n{}\n\n{}".format(mu.to_unicode(ex), traceback.format_exc()), title=u"Material Editor")

    def GetName(self):
        return "WeBIM Material Editor Action"


class PatternOption(object):
    def __init__(self, label, id_int):
        self.Label = label
        self.IdInt = id_int


class TextureSlotRow(object):
    def __init__(self, slot_dict):
        self.SlotName = slot_dict["slot_name"]
        self.Label = slot_dict["label"]
        self.RawPath = slot_dict["raw_path"]
        self.ResolvedPath = slot_dict["resolved_path"]
        self.Status = slot_dict["status"]
        if self.RawPath:
            first_cand = self.RawPath.split("|")[0].strip().replace("/", os.sep)
            self.FileName = os.path.basename(first_cand)
        else:
            self.FileName = u"<Trống>"


class MaterialRow(INotifyPropertyChanged):
    """DataGrid row model with INotifyPropertyChanged for reactive checkbox binding."""

    def __init__(self, doc, mat, pat_name_map, search_paths, used_ids=None, missing_mat_ids=None, on_check_changed=None):
        self._handlers = []
        self._on_check_changed = on_check_changed
        self._is_checked = False

        self.IdInt = mu.get_id_int(mat.Id)
        self.Name = mu.to_unicode(mat.Name)
        self.MaterialClass = mu.to_unicode(getattr(mat, "MaterialClass", u"") or u"")

        try:
            c = mat.Color
            self.ColorBrush = SolidColorBrush(WpfColor.FromRgb(c.Red, c.Green, c.Blue))
        except Exception:
            self.ColorBrush = SolidColorBrush(WpfColor.FromRgb(180, 180, 180))

        surf_id = mat.SurfaceForegroundPatternId if hasattr(mat, "SurfaceForegroundPatternId") else mat.SurfacePatternId
        cut_id = mat.CutForegroundPatternId if hasattr(mat, "CutForegroundPatternId") else mat.CutPatternId
        self.SurfacePatternName = pat_name_map.get(mu.get_id_int(surf_id), u"<None>")
        self.CutPatternName = pat_name_map.get(mu.get_id_int(cut_id), u"<None>")

        ident = mu.get_material_identity(mat)
        self.Manufacturer = ident.get("Manufacturer", u"")
        self.Model = ident.get("Model", u"")
        self.Keynote = ident.get("Keynote", u"")
        self.Mark = ident.get("Mark", u"")
        self.Description = ident.get("Description", u"")
        self.Comments = ident.get("Comments", u"")

        tex_list = mu.get_material_texture_paths(doc, mat, search_paths)
        self.HasTexture = len(tex_list) > 0
        self.MissingTexture = any(res is None for _s, _r, res in tex_list)
        if missing_mat_ids is not None and self.IdInt in missing_mat_ids:
            self.MissingTexture = True
        tex_bname, _ = mu.get_primary_diffuse_filename(doc, mat, search_paths)
        self.TextureName = tex_bname if tex_bname else u"-"

        self.IsUnused = (used_ids is not None and self.IdInt not in used_ids)

        status_parts = []
        if used_ids is not None:
            status_parts.append(u"Unused" if self.IsUnused else u"Used")
        if self.MissingTexture:
            status_parts.append(u"Missing Tex")
        elif self.HasTexture:
            status_parts.append(u"Has Tex")
        self.StatusText = u" | ".join(status_parts) if status_parts else u"OK"

        self.SearchBlob = strip_accents(u" ".join([
            self.Name,
            self.TextureName,
            self.MaterialClass,
            self.Manufacturer,
            self.Model,
            self.Keynote,
            self.Mark,
            self.Description,
        ]))

    @property
    def IsChecked(self):
        return self._is_checked

    @IsChecked.setter
    def IsChecked(self, value):
        val = bool(value)
        if self._is_checked != val:
            self._is_checked = val
            self._notify("IsChecked")
            if self._on_check_changed:
                self._on_check_changed()

    def add_PropertyChanged(self, handler):
        self._handlers.append(handler)

    def remove_PropertyChanged(self, handler):
        if handler in self._handlers:
            self._handlers.remove(handler)

    def _notify(self, prop_name):
        args = PropertyChangedEventArgs(prop_name)
        for h in list(self._handlers):
            h(self, args)


# ==============================================================================
# MODELESS TOOL WINDOW 1: BATCH & EXCEL
# ==============================================================================
class BatchDialog(forms.WPFWindow):
    def __init__(self, parent_win):
        forms.WPFWindow.__init__(self, os.path.join(BASE_DIR, "batch_ui.xaml"))
        self.Owner = parent_win
        self.parent_win = parent_win
        self.hatch_colors = {
            "surf_fg": (0, 0, 0),
            "surf_bg": (204, 204, 204),
            "cut_fg": (0, 0, 0),
            "cut_bg": (204, 204, 204),
        }

        mats = self.parent_win._get_target_materials()
        self.txt_batch_target_info.Text = u"Đang chọn để xử lý hàng loạt: {} vật liệu".format(len(mats))
        self._load_patterns()
        self._bind_events()

    def _load_patterns(self):
        doc = get_doc()
        if not doc:
            return
        all_pats, drafting_pats = mu.get_fill_patterns(doc)
        surf_opts = [PatternOption(u"<None (Xóa pattern)>", -1)] + [PatternOption(n, pid) for n, pid, _t in all_pats]
        cut_opts = [PatternOption(u"<None (Xóa pattern)>", -1)] + [PatternOption(n, pid) for n, pid, _t in drafting_pats]
        for cmb, opts in (
            (self.cmb_surf_fg_pat, surf_opts),
            (self.cmb_surf_bg_pat, surf_opts),
            (self.cmb_cut_fg_pat, cut_opts),
            (self.cmb_cut_bg_pat, cut_opts),
        ):
            cmb.ItemsSource = opts
            cmb.SelectedIndex = 0

    def _bind_events(self):
        self.btn_apply_rename.Click += self.on_apply_rename
        self.btn_apply_identity.Click += self.on_apply_identity
        self.btn_export_csv.Click += self.on_export_csv
        self.btn_import_table.Click += self.on_import_table
        self.btn_sync_shading.Click += self.on_sync_shading
        self.btn_surf_fg_color.Click += lambda s, e: self._pick_color("surf_fg", self.btn_surf_fg_color)
        self.btn_surf_bg_color.Click += lambda s, e: self._pick_color("surf_bg", self.btn_surf_bg_color)
        self.btn_cut_fg_color.Click += lambda s, e: self._pick_color("cut_fg", self.btn_cut_fg_color)
        self.btn_cut_bg_color.Click += lambda s, e: self._pick_color("cut_bg", self.btn_cut_bg_color)
        self.btn_apply_hatch.Click += self.on_apply_hatch

    def _pick_color(self, key, btn):
        rgb = pick_rgb_dialog(self.hatch_colors[key])
        if rgb is not None:
            self.hatch_colors[key] = rgb
            apply_btn_color(btn, rgb)

    def on_apply_rename(self, sender, args):
        mat_ids = self.parent_win._get_target_material_ids()
        if not mat_ids:
            forms.alert(u"Hãy tick hoặc chọn ít nhất 1 vật liệu ở bảng chính.", title=u"Đổi tên")
            return
        prefix = self.txt_prefix.Text or u""
        suffix = self.txt_suffix.Text or u""
        find_t = self.txt_find.Text or u""
        repl_t = self.txt_replace.Text or u""
        if not any([prefix, suffix, find_t]):
            forms.alert(u"Hãy nhập Prefix, Suffix hoặc từ cần tìm.", title=u"Đổi tên")
            return

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            mats = [d.GetElement(mu.make_element_id(mid)) for mid in mat_ids if d.GetElement(mu.make_element_id(mid))]
            renamed, errors = mu.batch_rename_materials(d, mats, prefix, suffix, find_t, repl_t)
            self.parent_win._load_materials()
            msg = u"Đã đổi tên {} vật liệu.".format(renamed)
            if errors:
                msg += u" Bỏ qua {} lỗi trùng tên.".format(len(errors))
            self.parent_win._set_status(msg)
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)

    def on_apply_identity(self, sender, args):
        mat_ids = self.parent_win._get_target_material_ids()
        if not mat_ids:
            forms.alert(u"Hãy tick hoặc chọn ít nhất 1 vật liệu ở bảng chính.", title=u"Gán Identity")
            return
        payload = {}
        for key, box in (
            ("Manufacturer", self.txt_id_manufacturer),
            ("Model", self.txt_id_model),
            ("Keynote", self.txt_id_keynote),
            ("Mark", self.txt_id_mark),
            ("Description", self.txt_id_description),
        ):
            if box.Text:
                payload[key] = box.Text
        if not payload:
            forms.alert(u"Hãy nhập ít nhất 1 trường Identity.", title=u"Gán Identity")
            return

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            mats = [d.GetElement(mu.make_element_id(mid)) for mid in mat_ids if d.GetElement(mu.make_element_id(mid))]
            updated = 0
            with Transaction(d, "Batch Update Material Identity") as t:
                t.Start()
                for m in mats:
                    if mu.set_material_identity(m, payload) > 0:
                        updated += 1
                t.Commit()
            self.parent_win._load_materials()
            msg = u"Đã cập nhật Identity cho {} vật liệu.".format(updated)
            self.parent_win._set_status(msg)
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)

    def on_export_csv(self, sender, args):
        doc = get_doc()
        if not doc:
            return
        dlg = WpfSaveFileDialog()
        dlg.Filter = "CSV (UTF-8)|*.csv"
        dlg.FileName = "Revit_Materials_Identity.csv"
        if dlg.ShowDialog(self) != True:
            return
        headers = ["Name", "Manufacturer", "Model", "Keynote", "Mark", "Description", "Comments"]
        mats = self.parent_win._get_target_materials()
        if not mats:
            mats = list(FilteredElementCollector(doc).OfClass(Material))
        mats = sorted(mats, key=lambda m: m.Name.lower())
        records = []
        for m in mats:
            ident = mu.get_material_identity(m)
            rec = {"Name": m.Name}
            for k in headers[1:]:
                rec[k] = ident.get(k, u"")
            records.append(rec)
        tio.write_csv_dicts(dlg.FileName, headers, records)
        self.parent_win._set_status(u"Đã xuất {} vật liệu ra CSV.".format(len(records)))
        forms.alert(u"Đã xuất {} vật liệu thành công!".format(len(records)), warn_icon=False)

    def on_import_table(self, sender, args):
        dlg = WpfOpenFileDialog()
        dlg.Filter = "Excel / CSV|*.xlsx;*.csv"
        dlg.Title = u"Chọn file Excel (.xlsx) hoặc CSV (.csv)"
        if dlg.ShowDialog(self) != True:
            return
        try:
            _headers, records = tio.read_table_dicts(dlg.FileName)
        except Exception as ex:
            forms.alert(u"Lỗi đọc file:\n" + mu.to_unicode(ex), title=u"Import Error")
            return
        if not records:
            forms.alert(u"File không có dữ liệu.", title=u"Import")
            return

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            mat_exact = {}
            mat_lower = {}
            for m in FilteredElementCollector(d).OfClass(Material):
                mat_exact[m.Name] = m
                mat_lower[m.Name.lower()] = m

            alias_map = {
                "name": "Name", "material": "Name", "material name": "Name", "ten": "Name", "ten vat lieu": "Name",
                "manufacturer": "Manufacturer", "model": "Model", "keynote": "Keynote",
                "mark": "Mark", "description": "Description", "comments": "Comments",
            }
            updated = 0
            not_found = []
            with Transaction(d, "Import Material Identity from Excel/CSV") as t:
                t.Start()
                for rec in records:
                    norm_rec = {}
                    for k, v in rec.items():
                        std_k = alias_map.get(strip_accents(k))
                        if std_k:
                            norm_rec[std_k] = v
                    mname = norm_rec.get("Name", u"").strip()
                    if not mname:
                        continue
                    mat = mat_exact.get(mname) or mat_lower.get(mname.lower())
                    if mat is None:
                        not_found.append(mname)
                        continue
                    payload = {k: norm_rec[k] for k in ("Manufacturer", "Model", "Keynote", "Mark", "Description", "Comments") if k in norm_rec}
                    if payload:
                        mu.set_material_identity(mat, payload)
                        updated += 1
                t.Commit()
            self.parent_win._load_materials()
            msg = u"Đã cập nhật Identity cho {} vật liệu.".format(updated)
            if not_found:
                msg += u" Không tìm thấy {} tên.".format(len(not_found))
            self.parent_win._set_status(msg)
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)

    def on_sync_shading(self, sender, args):
        mat_ids = self.parent_win._get_target_material_ids()
        if not mat_ids:
            forms.alert(u"Hãy tick hoặc chọn ít nhất 1 vật liệu ở bảng chính.", title=u"Đồng bộ màu")
            return
        disable_flag = bool(self.chk_disable_use_render.IsChecked)

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            mats = [d.GetElement(mu.make_element_id(mid)) for mid in mat_ids if d.GetElement(mu.make_element_id(mid))]
            synced, skipped, _ = mu.sync_shading_from_appearance(d, mats, disable_flag)
            self.parent_win._load_materials()
            msg = u"Đã đồng bộ màu Graphics cho {} vật liệu (bỏ qua {}).".format(synced, skipped)
            self.parent_win._set_status(msg)
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)

    def on_apply_hatch(self, sender, args):
        mat_ids = self.parent_win._get_target_material_ids()
        if not mat_ids:
            forms.alert(u"Hãy tick hoặc chọn ít nhất 1 vật liệu ở bảng chính.", title=u"Hatch Pattern")
            return
        settings = {}
        if self.chk_surf_fg.IsChecked and self.cmb_surf_fg_pat.SelectedItem is not None:
            settings["surf_fg_pat_id"] = self.cmb_surf_fg_pat.SelectedItem.IdInt
            settings["surf_fg_color"] = self.hatch_colors["surf_fg"]
        if self.chk_surf_bg.IsChecked and self.cmb_surf_bg_pat.SelectedItem is not None:
            settings["surf_bg_pat_id"] = self.cmb_surf_bg_pat.SelectedItem.IdInt
            settings["surf_bg_color"] = self.hatch_colors["surf_bg"]
        if self.chk_cut_fg.IsChecked and self.cmb_cut_fg_pat.SelectedItem is not None:
            settings["cut_fg_pat_id"] = self.cmb_cut_fg_pat.SelectedItem.IdInt
            settings["cut_fg_color"] = self.hatch_colors["cut_fg"]
        if self.chk_cut_bg.IsChecked and self.cmb_cut_bg_pat.SelectedItem is not None:
            settings["cut_bg_pat_id"] = self.cmb_cut_bg_pat.SelectedItem.IdInt
            settings["cut_bg_color"] = self.hatch_colors["cut_bg"]
        if not settings:
            forms.alert(u"Hãy tick ít nhất 1 mục Hatch để áp dụng.", title=u"Hatch Pattern")
            return

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            mats = [d.GetElement(mu.make_element_id(mid)) for mid in mat_ids if d.GetElement(mu.make_element_id(mid))]
            updated = mu.batch_apply_hatch(d, mats, settings)
            self.parent_win._load_materials()
            msg = u"Đã áp dụng Hatch Pattern cho {} vật liệu.".format(updated)
            self.parent_win._set_status(msg)
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)


# ==============================================================================
# MODELESS TOOL WINDOW 2: PBR GENERATOR
# ==============================================================================
class PbrDialog(forms.WPFWindow):
    def __init__(self, parent_win):
        forms.WPFWindow.__init__(self, os.path.join(BASE_DIR, "pbr_ui.xaml"))
        self.Owner = parent_win
        self.parent_win = parent_win
        self.pbr_groups = []
        self.btn_browse_pbr.Click += self.on_browse
        self.btn_browse_pbr_files.Click += self.on_browse_files
        self.chk_pbr_subfolders.Checked += self.on_rescan
        self.chk_pbr_subfolders.Unchecked += self.on_rescan
        self.btn_create_pbr.Click += self.on_create

    def on_browse(self, sender, args):
        folder = forms.pick_folder()
        if folder:
            self.txt_pbr_folder.Text = folder
            self._scan()

    def on_browse_files(self, sender, args):
        dlg = WpfOpenFileDialog()
        dlg.Filter = "Image Files|*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff;*.tga"
        dlg.Title = u"Chọn các file Texture PBR (Diffuse, Bump, Roughness...)"
        dlg.Multiselect = True
        if dlg.ShowDialog(self) != True:
            return
        files = list(dlg.FileNames)
        self.txt_pbr_folder.Text = u"{} file(s) từ {}".format(len(files), os.path.dirname(files[0]))
        self.pbr_groups = mu.scan_pbr_files(files)
        self._render_preview()

    def on_rescan(self, sender, args):
        if self.txt_pbr_folder.Text and os.path.isdir(self.txt_pbr_folder.Text):
            self._scan()

    def _scan(self):
        folder = self.txt_pbr_folder.Text
        if not folder or not os.path.isdir(folder):
            return
        self.pbr_groups = mu.scan_pbr_folder(folder, scan_subfolders=bool(self.chk_pbr_subfolders.IsChecked))
        self._render_preview()

    def _render_preview(self):
        self.lst_pbr_preview.Items.Clear()
        for grp in self.pbr_groups:
            roles = u", ".join(u"{}: {}".format(k.upper(), os.path.basename(v)) for k, v in grp["maps"].items())
            self.lst_pbr_preview.Items.Add(u"[{}] -> {}".format(grp["name"], roles))

    def on_create(self, sender, args):
        if not self.pbr_groups:
            forms.alert(u"Chưa có bộ map PBR nào được nhận diện.", title=u"PBR Generator")
            return
        try:
            bump_amt = float(self.txt_pbr_bump.Text or "0.3")
        except Exception:
            bump_amt = 0.3
        prefix = self.txt_pbr_prefix.Text or u""
        sync_shading = bool(self.chk_pbr_sync_color.IsChecked)
        groups = list(self.pbr_groups)

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            created, skipped = mu.create_pbr_materials(d, groups, prefix=prefix, bump_amount=bump_amt, sync_shading=sync_shading)
            self.parent_win._load_materials()
            if created:
                self.parent_win._select_material_by_id(created[0][0])
            msg = u"Đã tạo {} vật liệu PBR mới.".format(len(created))
            if skipped:
                msg += u" Bỏ qua {} (trùng tên).".format(len(skipped))
            self.parent_win._set_status(msg)
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)


# ==============================================================================
# MODELESS TOOL WINDOW 3: AUDIT & PURGE
# ==============================================================================
class AuditDialog(forms.WPFWindow):
    def __init__(self, parent_win):
        forms.WPFWindow.__init__(self, os.path.join(BASE_DIR, "audit_ui.xaml"))
        self.Owner = parent_win
        self.parent_win = parent_win
        self.unused_items = []
        self.btn_run_audit.Click += self.on_run_audit
        self.btn_select_unused.Click += self.on_select_unused
        self.btn_purge_unused.Click += self.on_purge_unused
        self.btn_relink_textures.Click += self.on_relink
        self._populate_audit(get_doc())

    def _populate_audit(self, doc):
        if not doc:
            return
        used_ids = mu.find_used_material_ids(doc)
        missing_records = mu.find_missing_textures(doc)
        self.parent_win.used_ids = used_ids
        self.parent_win.missing_records = missing_records

        all_mats = sorted(FilteredElementCollector(doc).OfClass(Material), key=lambda m: m.Name.lower())
        self.unused_items = [(mu.get_id_int(m.Id), m.Name) for m in all_mats if mu.get_id_int(m.Id) not in used_ids]

        self.lst_unused.Items.Clear()
        for _mid, mname in self.unused_items:
            self.lst_unused.Items.Add(mname)
        self.txt_unused_header.Text = u"Vật liệu không sử dụng ({}):".format(len(self.unused_items))

        self.lst_missing_tex.Items.Clear()
        for rec in missing_records:
            self.lst_missing_tex.Items.Add(u"{} [{}]: {}".format(rec["material_name"], rec["slot"], rec["raw_path"]))
        self.txt_missing_header.Text = u"Vật liệu thiếu Texture ({}):".format(len(missing_records))

        self.parent_win._load_materials()
        self.parent_win._set_status(u"Audit xong: {} Unused, {} Missing Textures.".format(len(self.unused_items), len(missing_records)))

    def on_run_audit(self, sender, args):
        self._populate_audit(get_doc())

    def on_select_unused(self, sender, args):
        unused_set = set(mid for mid, _n in self.unused_items)
        for r in self.parent_win.all_rows:
            r.IsChecked = (r.IdInt in unused_set)
        self.parent_win._update_checked_count()
        self.parent_win.cmb_filter.SelectedIndex = 3
        self.Close()

    def on_purge_unused(self, sender, args):
        if not self.unused_items:
            forms.alert(u"Không có vật liệu Unused nào.", title=u"Purge")
            return
        selected_names = set(self.lst_unused.SelectedItems)
        if selected_names:
            target_ids = [mid for mid, mname in self.unused_items if mname in selected_names]
        else:
            if not forms.alert(u"Chưa chọn dòng nào. Bạn có muốn XÓA TẤT CẢ {} vật liệu Unused không?".format(len(self.unused_items)), yes=True, no=True):
                return
            target_ids = [mid for mid, _n in self.unused_items]

        if not forms.alert(u"Xác nhận xóa vĩnh viễn {} vật liệu khỏi dự án?".format(len(target_ids)), yes=True, no=True):
            return

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            deleted, failed = mu.purge_materials(d, target_ids)
            self._populate_audit(d)
            msg = u"Đã Purge {} vật liệu.".format(deleted)
            if failed:
                msg += u" Không xóa được {} vật liệu hệ thống.".format(len(failed))
            forms.alert(msg, warn_icon=False)

        self.parent_win._run_in_revit(_do)

    def on_relink(self, sender, args):
        folder = forms.pick_folder()
        if not folder:
            return

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            relinked_slots, mats_updated = mu.relink_missing_textures(d, folder)
            self._populate_audit(d)
            forms.alert(u"Đã nối lại {} texture cho {} vật liệu.".format(relinked_slots, mats_updated), warn_icon=False)

        self.parent_win._run_in_revit(_do)


# ==============================================================================
# MAIN MODELESS WINDOW: 2-COLUMN MATERIAL EDITOR
# ==============================================================================
class MaterialEditorWindow(forms.WPFWindow):
    def __init__(self, xaml_path, ext_event, action_handler):
        forms.WPFWindow.__init__(self, xaml_path)
        self.ext_event = ext_event
        self.action_handler = action_handler

        # Keep window owned by Revit main window so it floats cleanly without locking Revit
        try:
            WindowInteropHelper(self).Owner = get_uiapp().MainWindowHandle
        except Exception:
            pass

        self.all_rows = []
        self.filtered_rows = ObservableCollection[object]()
        self.dg_materials.ItemsSource = self.filtered_rows

        self.used_ids = None
        self.missing_records = []

        self.ed_shading_rgb = (200, 200, 200)
        self.ed_surf_rgb = (0, 0, 0)
        self.ed_cut_rgb = (0, 0, 0)

        self._bind_events()
        self._load_editor_patterns()
        self._load_materials()

    def _run_in_revit(self, fn):
        self.action_handler.pending_fn = fn
        self.ext_event.Raise()

    def _bind_events(self):
        self.Closed += self.on_closed
        self.txt_search.TextChanged += self.on_filter_changed
        self.cmb_filter.SelectionChanged += self.on_filter_changed
        self.dg_materials.SelectionChanged += self.on_material_selection_changed

        # Toolbar buttons
        self.btn_refresh.Click += self.on_refresh
        self.btn_eyedropper.Click += self.on_eyedropper
        self.btn_paint_all.Click += self.on_paint_all
        self.btn_open_batch.Click += lambda s, e: BatchDialog(self).Show()
        self.btn_open_pbr.Click += lambda s, e: PbrDialog(self).Show()
        self.btn_open_audit.Click += lambda s, e: AuditDialog(self).Show()

        # Left list selection helpers
        self.btn_check_all.Click += self.on_check_all
        self.btn_uncheck_all.Click += self.on_uncheck_all
        self.btn_check_highlighted.Click += self.on_check_highlighted

        # Right Editor actions
        self.btn_ed_save.Click += self.on_ed_save
        self.btn_ed_color.Click += self.on_ed_pick_shading_color
        self.btn_ed_sync_color.Click += self.on_ed_sync_color
        self.btn_ed_surf_color.Click += self.on_ed_pick_surf_color
        self.btn_ed_cut_color.Click += self.on_ed_pick_cut_color

        # Right Texture Inspector actions
        self.dg_tex_slots.SelectionChanged += self.on_tex_slot_selected
        self.btn_tex_replace.Click += self.on_tex_replace
        self.btn_tex_clear.Click += self.on_tex_clear
        self.btn_tex_open_folder.Click += self.on_tex_open_folder

    def on_closed(self, sender, args):
        global _ACTIVE_WINDOW
        _ACTIVE_WINDOW = None

    def _set_status(self, msg):
        self.txt_status.Text = mu.to_unicode(msg)

    def _update_checked_count(self):
        cnt = sum(1 for r in self.all_rows if r.IsChecked)
        self.txt_selected_count.Text = u"Đang tick: {}".format(cnt)

    def _get_target_material_ids(self):
        checked_ids = [r.IdInt for r in self.all_rows if r.IsChecked]
        if not checked_ids:
            checked_ids = [r.IdInt for r in self.dg_materials.SelectedItems if hasattr(r, "IdInt")]
        return checked_ids

    def _get_target_materials(self):
        doc = get_doc()
        if not doc:
            return []
        mats = []
        for mid in self._get_target_material_ids():
            m = doc.GetElement(mu.make_element_id(mid))
            if m is not None:
                mats.append(m)
        return mats

    def _get_active_material(self):
        doc = get_doc()
        if not doc:
            return None
        item = self.dg_materials.SelectedItem
        if item is None or not hasattr(item, "IdInt"):
            return None
        return doc.GetElement(mu.make_element_id(item.IdInt))

    def _load_editor_patterns(self):
        doc = get_doc()
        if not doc:
            return
        all_pats, drafting_pats = mu.get_fill_patterns(doc)
        self.cmb_ed_surf_pat.ItemsSource = [PatternOption(u"<None>", -1)] + [PatternOption(n, pid) for n, pid, _t in all_pats]
        self.cmb_ed_cut_pat.ItemsSource = [PatternOption(u"<None>", -1)] + [PatternOption(n, pid) for n, pid, _t in drafting_pats]

    def _load_materials(self, preserve_checked_ids=None):
        doc = get_doc()
        if not doc:
            return
        if preserve_checked_ids is None:
            preserve_checked_ids = set(r.IdInt for r in self.all_rows if r.IsChecked)

        all_pats, _ = mu.get_fill_patterns(doc)
        pat_name_map = {-1: u"<None>"}
        for name, pid, _t in all_pats:
            pat_name_map[pid] = name

        search_paths = mu.get_revit_texture_search_paths(doc)
        missing_mat_ids = set(rec["material_id"] for rec in self.missing_records) if self.missing_records else None

        mats = sorted(FilteredElementCollector(doc).OfClass(Material), key=lambda m: m.Name.lower())
        self.all_rows = []
        for m in mats:
            row = MaterialRow(
                doc,
                m,
                pat_name_map,
                search_paths,
                used_ids=self.used_ids,
                missing_mat_ids=missing_mat_ids,
                on_check_changed=self._update_checked_count,
            )
            if row.IdInt in preserve_checked_ids:
                row._is_checked = True
            self.all_rows.append(row)

        self.txt_total_count.Text = u"{} materials".format(len(self.all_rows))
        self._apply_filter()
        self._update_checked_count()

    def _apply_filter(self):
        doc = get_doc()
        query = strip_accents(self.txt_search.Text.strip())
        filter_idx = self.cmb_filter.SelectedIndex

        self.filtered_rows.Clear()
        for row in self.all_rows:
            if filter_idx == 1 and not row.HasTexture:
                continue
            elif filter_idx == 2 and not row.MissingTexture:
                continue
            elif filter_idx == 3:
                if self.used_ids is None and doc:
                    self.used_ids = mu.find_used_material_ids(doc)
                    for r in self.all_rows:
                        r.IsUnused = r.IdInt not in self.used_ids
                if not row.IsUnused:
                    continue
            if query and query not in row.SearchBlob:
                continue
            self.filtered_rows.Add(row)

    def on_filter_changed(self, sender, args):
        self._apply_filter()

    def on_refresh(self, sender, args):
        self._load_editor_patterns()
        self._load_materials()
        self._refresh_editor()
        self._set_status(u"Đã làm mới danh sách vật liệu.")

    def on_check_all(self, sender, args):
        for r in self.filtered_rows:
            r.IsChecked = True
        self._update_checked_count()

    def on_uncheck_all(self, sender, args):
        for r in self.all_rows:
            r.IsChecked = False
        self._update_checked_count()

    def on_check_highlighted(self, sender, args):
        for item in self.dg_materials.SelectedItems:
            if hasattr(item, "IsChecked"):
                item.IsChecked = True
        self._update_checked_count()

    # ---------------- EYEDROPPER & PAINT ALL ----------------
    def on_eyedropper(self, sender, args):
        def _do(uiapp):
            u = uiapp.ActiveUIDocument
            d = u.Document
            mat_id_int = None
            source_info = u""
            try:
                mat_id_int, source_info = mu.pick_material_from_face(u, d)
            except OperationCanceledException:
                self._set_status(u"Đã hủy thao tác hút vật liệu.")
                return

            if mat_id_int is None:
                forms.alert(source_info or u"Không tìm thấy vật liệu trên mặt đã chọn.", title=u"Hút vật liệu")
                return

            self.cmb_filter.SelectedIndex = 0
            self.txt_search.Text = u""
            self._apply_filter()

            if not self._select_material_by_id(mat_id_int):
                self._load_materials()
                self._select_material_by_id(mat_id_int)

            mat = d.GetElement(mu.make_element_id(mat_id_int))
            mname = mat.Name if mat else str(mat_id_int)
            try:
                Clipboard.SetText(mname)
            except Exception:
                pass
            self._set_status(u"Đã hút & copy tên: '{}' (Nguồn: {})".format(mname, source_info))
            self.Activate()

        self._set_status(u"Hãy click chọn 1 mặt trên mô hình Revit (ESC để hủy)...")
        self._run_in_revit(_do)

    def on_paint_all(self, sender, args):
        mat = self._get_active_material()
        if mat is None:
            forms.alert(u"Hãy chọn 1 vật liệu ở bảng bên trái để làm vật liệu Paint.", title=u"Paint All")
            return
        mat_id = mat.Id
        mat_name = mat.Name

        def _do(uiapp):
            u = uiapp.ActiveUIDocument
            d = u.Document
            sel_ids = list(u.Selection.GetElementIds())
            elements = [d.GetElement(eid) for eid in sel_ids if d.GetElement(eid) is not None]
            if not elements:
                try:
                    refs = u.Selection.PickObjects(
                        ObjectType.Element,
                        u"Chọn các đối tượng cần sơn bằng '{}' rồi nhấn Finish (ESC để hủy)".format(mat_name),
                    )
                    if refs:
                        elements = [d.GetElement(r.ElementId) for r in refs if d.GetElement(r.ElementId) is not None]
                except OperationCanceledException:
                    self._set_status(u"Đã hủy thao tác Paint All.")
                    return

            if not elements:
                return
            cnt_elems, cnt_faces = mu.paint_all_faces(d, elements, mat_id)
            if cnt_faces > 0:
                msg = u"Paint All hoàn tất: '{}' -> {} đối tượng ({} mặt).".format(mat_name, cnt_elems, cnt_faces)
                self._set_status(msg)
                forms.alert(msg, warn_icon=False)
            else:
                forms.alert(u"Không sơn được mặt nào (đối tượng có thể không hỗ trợ Paint).", title=u"Paint All")
            self.Activate()

        self._run_in_revit(_do)

    def _select_material_by_id(self, mat_id_int):
        for r in self.filtered_rows:
            if r.IdInt == mat_id_int:
                self.dg_materials.SelectedItems.Clear()
                self.dg_materials.SelectedItem = r
                self.dg_materials.ScrollIntoView(r)
                self.dg_materials.Focus()
                self._refresh_editor()
                return True
        return False

    # ---------------- RIGHT COLUMN: MATERIAL EDITOR ----------------
    def on_material_selection_changed(self, sender, args):
        self._refresh_editor()

    def _set_editor_enabled(self, enabled):
        for ctrl in (
            self.txt_ed_name, self.txt_ed_class, self.btn_ed_save,
            self.btn_ed_color, self.btn_ed_sync_color, self.chk_ed_use_render,
            self.cmb_ed_surf_pat, self.btn_ed_surf_color,
            self.cmb_ed_cut_pat, self.btn_ed_cut_color,
            self.txt_ed_manufacturer, self.txt_ed_model, self.txt_ed_keynote,
            self.txt_ed_mark, self.txt_ed_description,
            self.btn_tex_replace, self.btn_tex_clear, self.btn_tex_open_folder,
        ):
            ctrl.IsEnabled = enabled

    def _select_combo_by_id(self, cmb, target_id):
        if cmb.ItemsSource is None:
            return
        for idx, opt in enumerate(cmb.ItemsSource):
            if opt.IdInt == target_id:
                cmb.SelectedIndex = idx
                return
        cmb.SelectedIndex = 0

    def _refresh_editor(self):
        doc = get_doc()
        mat = self._get_active_material()
        self.dg_tex_slots.ItemsSource = None
        self._clear_tex_preview()

        if mat is None or doc is None:
            self._set_editor_enabled(False)
            self.txt_ed_name.Text = u""
            self.txt_ed_class.Text = u""
            self.txt_tex_asset_name.Text = u"-"
            for box in (self.txt_ed_manufacturer, self.txt_ed_model, self.txt_ed_keynote, self.txt_ed_mark, self.txt_ed_description):
                box.Text = u""
            return

        self._set_editor_enabled(True)
        self.txt_ed_name.Text = mu.to_unicode(mat.Name)
        self.txt_ed_class.Text = mu.to_unicode(getattr(mat, "MaterialClass", u"") or u"")

        try:
            c = mat.Color
            self.ed_shading_rgb = (c.Red, c.Green, c.Blue)
        except Exception:
            self.ed_shading_rgb = (200, 200, 200)
        apply_btn_color(self.btn_ed_color, self.ed_shading_rgb)

        try:
            self.chk_ed_use_render.IsChecked = bool(mat.UseRenderAppearanceForShading)
        except Exception:
            self.chk_ed_use_render.IsChecked = False

        surf_id = mat.SurfaceForegroundPatternId if hasattr(mat, "SurfaceForegroundPatternId") else mat.SurfacePatternId
        cut_id = mat.CutForegroundPatternId if hasattr(mat, "CutForegroundPatternId") else mat.CutPatternId
        self._select_combo_by_id(self.cmb_ed_surf_pat, mu.get_id_int(surf_id))
        self._select_combo_by_id(self.cmb_ed_cut_pat, mu.get_id_int(cut_id))

        try:
            sc = mat.SurfaceForegroundPatternColor if hasattr(mat, "SurfaceForegroundPatternColor") else mat.SurfacePatternColor
            self.ed_surf_rgb = (sc.Red, sc.Green, sc.Blue)
        except Exception:
            self.ed_surf_rgb = (0, 0, 0)
        apply_btn_color(self.btn_ed_surf_color, self.ed_surf_rgb)

        try:
            cc = mat.CutForegroundPatternColor if hasattr(mat, "CutForegroundPatternColor") else mat.CutPatternColor
            self.ed_cut_rgb = (cc.Red, cc.Green, cc.Blue)
        except Exception:
            self.ed_cut_rgb = (0, 0, 0)
        apply_btn_color(self.btn_ed_cut_color, self.ed_cut_rgb)

        ident = mu.get_material_identity(mat)
        self.txt_ed_manufacturer.Text = ident.get("Manufacturer", u"")
        self.txt_ed_model.Text = ident.get("Model", u"")
        self.txt_ed_keynote.Text = ident.get("Keynote", u"")
        self.txt_ed_mark.Text = ident.get("Mark", u"")
        self.txt_ed_description.Text = ident.get("Description", u"")

        details = mu.get_material_appearance_details(doc, mat)
        self.txt_tex_asset_name.Text = details["asset_name"]
        slot_rows = [TextureSlotRow(s) for s in details["slots"]]
        if not slot_rows and not details["has_asset"]:
            for sname, slabel in mu.STANDARD_SLOT_LABELS[:4]:
                slot_rows.append(TextureSlotRow({
                    "slot_name": sname, "label": slabel, "raw_path": u"", "resolved_path": None, "status": u"Empty"
                }))
        self.dg_tex_slots.ItemsSource = slot_rows
        if slot_rows:
            best_idx = 0
            for idx, sr in enumerate(slot_rows):
                if sr.RawPath:
                    best_idx = idx
                    break
            self.dg_tex_slots.SelectedIndex = best_idx

    def on_ed_pick_shading_color(self, sender, args):
        rgb = pick_rgb_dialog(self.ed_shading_rgb)
        if rgb is not None:
            self.ed_shading_rgb = rgb
            apply_btn_color(self.btn_ed_color, rgb)

    def on_ed_pick_surf_color(self, sender, args):
        rgb = pick_rgb_dialog(self.ed_surf_rgb)
        if rgb is not None:
            self.ed_surf_rgb = rgb
            apply_btn_color(self.btn_ed_surf_color, rgb)

    def on_ed_pick_cut_color(self, sender, args):
        rgb = pick_rgb_dialog(self.ed_cut_rgb)
        if rgb is not None:
            self.ed_cut_rgb = rgb
            apply_btn_color(self.btn_ed_cut_color, rgb)

    def on_ed_sync_color(self, sender, args):
        mat = self._get_active_material()
        if mat is None:
            return
        mid = mu.get_id_int(mat.Id)

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            m = d.GetElement(mu.make_element_id(mid))
            if m is None:
                return
            synced, _skip, details = mu.sync_shading_from_appearance(d, [m], disable_use_render_appearance=True)
            self._load_materials()
            self._select_material_by_id(mid)
            if synced:
                self._set_status(details[0][2])
            else:
                forms.alert(details[0][2] if details else u"Không tìm thấy màu/texture.", title=u"Đồng bộ màu")

        self._run_in_revit(_do)

    def on_ed_save(self, sender, args):
        mat = self._get_active_material()
        if mat is None:
            return
        mid = mu.get_id_int(mat.Id)
        changes = {
            "name": self.txt_ed_name.Text,
            "material_class": self.txt_ed_class.Text,
            "color": self.ed_shading_rgb,
            "use_render_appearance": bool(self.chk_ed_use_render.IsChecked),
            "surf_fg_pat_id": self.cmb_ed_surf_pat.SelectedItem.IdInt if self.cmb_ed_surf_pat.SelectedItem else None,
            "surf_fg_color": self.ed_surf_rgb,
            "cut_fg_pat_id": self.cmb_ed_cut_pat.SelectedItem.IdInt if self.cmb_ed_cut_pat.SelectedItem else None,
            "cut_fg_color": self.ed_cut_rgb,
            "identity": {
                "Manufacturer": self.txt_ed_manufacturer.Text,
                "Model": self.txt_ed_model.Text,
                "Keynote": self.txt_ed_keynote.Text,
                "Mark": self.txt_ed_mark.Text,
                "Description": self.txt_ed_description.Text,
            },
        }

        def _do(uiapp):
            d = uiapp.ActiveUIDocument.Document
            m = d.GetElement(mu.make_element_id(mid))
            if m is None:
                return
            ok, msg = mu.save_single_material(d, m, changes)
            if not ok:
                forms.alert(msg, title=u"Lưu vật liệu")
                return
            self._load_materials()
            self._select_material_by_id(mid)
            self._set_status(msg)

        self._run_in_revit(_do)

    # ---------------- TEXTURE SLOTS & PREVIEW ----------------
    def _clear_tex_preview(self):
        self.img_tex_preview.Source = None
        self.txt_tex_no_preview.Text = u"No Preview"
        self.txt_tex_no_preview.Visibility = Visibility.Visible
        self.txt_tex_preview_info.Text = u"Chọn 1 vật liệu và khe texture để xem."

    def on_tex_slot_selected(self, sender, args):
        slot = self.dg_tex_slots.SelectedItem
        if slot is None or not isinstance(slot, TextureSlotRow):
            self._clear_tex_preview()
            return
        if not slot.RawPath:
            self.img_tex_preview.Source = None
            self.txt_tex_no_preview.Text = u"Khe trống"
            self.txt_tex_no_preview.Visibility = Visibility.Visible
            self.txt_tex_preview_info.Text = u"{}: chưa gắn ảnh.".format(slot.Label)
            return
        if not slot.ResolvedPath or not os.path.isfile(slot.ResolvedPath):
            self.img_tex_preview.Source = None
            self.txt_tex_no_preview.Text = u"Thiếu file!"
            self.txt_tex_no_preview.Visibility = Visibility.Visible
            self.txt_tex_preview_info.Text = u"Không tìm thấy file:\n{}".format(slot.RawPath)
            return
        try:
            bi = BitmapImage()
            bi.BeginInit()
            bi.CacheOption = BitmapCacheOption.OnLoad
            bi.DecodePixelWidth = 300
            bi.UriSource = System.Uri(slot.ResolvedPath)
            bi.EndInit()
            bi.Freeze()
            self.img_tex_preview.Source = bi
            self.txt_tex_no_preview.Visibility = Visibility.Collapsed
            self.txt_tex_preview_info.Text = u"{}\n{}\n{}".format(slot.Label, os.path.basename(slot.ResolvedPath), slot.ResolvedPath)
        except Exception as ex:
            self.img_tex_preview.Source = None
            self.txt_tex_no_preview.Text = u"Lỗi đọc ảnh"
            self.txt_tex_no_preview.Visibility = Visibility.Visible
            self.txt_tex_preview_info.Text = mu.to_unicode(ex)

    def on_tex_replace(self, sender, args):
        try:
            mat = self._get_active_material()
            slot = self.dg_tex_slots.SelectedItem
            if mat is None or slot is None:
                forms.alert(u"Hãy chọn 1 vật liệu và 1 khe Texture trước.", title=u"Textures")
                return
            dlg = WpfOpenFileDialog()
            dlg.Filter = "Image Files|*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff;*.tga"
            dlg.Title = u"Chọn ảnh cho {} -> {}".format(mat.Name, slot.Label)
            if dlg.ShowDialog(self) != True:
                return

            mid = mu.get_id_int(mat.Id)
            mname = mat.Name
            slot_name = slot.SlotName
            slot_label = slot.Label
            img_path = dlg.FileName

            def _do(uiapp):
                d = uiapp.ActiveUIDocument.Document
                m = d.GetElement(mu.make_element_id(mid))
                if m is None:
                    return
                ok, msg = mu.set_material_slot_texture(d, m, slot_name, img_path)
                if not ok:
                    forms.alert(msg, title=u"Textures")
                    return
                self._load_materials()
                self._select_material_by_id(mid)
                self._set_status(u"Đã gắn '{}' vào khe {} của '{}'.".format(os.path.basename(img_path), slot_label, mname))

            self._run_in_revit(_do)
        except Exception as ex:
            forms.alert(u"Lỗi thay thế ảnh:\n" + mu.to_unicode(ex), title=u"Textures")

    def on_tex_clear(self, sender, args):
        try:
            mat = self._get_active_material()
            slot = self.dg_tex_slots.SelectedItem
            if mat is None or slot is None or not slot.RawPath:
                return
            mid = mu.get_id_int(mat.Id)
            mname = mat.Name
            slot_name = slot.SlotName
            slot_label = slot.Label

            def _do(uiapp):
                d = uiapp.ActiveUIDocument.Document
                m = d.GetElement(mu.make_element_id(mid))
                if m is None:
                    return
                ok, msg = mu.set_material_slot_texture(d, m, slot_name, None)
                if not ok:
                    forms.alert(msg, title=u"Textures")
                    return
                self._load_materials()
                self._select_material_by_id(mid)
                self._set_status(u"Đã xóa texture khỏi khe {} của '{}'.".format(slot_label, mname))

            self._run_in_revit(_do)
        except Exception as ex:
            forms.alert(u"Lỗi xóa texture:\n" + mu.to_unicode(ex), title=u"Textures")

    def on_tex_open_folder(self, sender, args):
        slot = self.dg_tex_slots.SelectedItem
        if slot is None or not slot.ResolvedPath or not os.path.isfile(slot.ResolvedPath):
            forms.alert(u"Khe đang chọn chưa có đường dẫn ảnh hợp lệ trên máy.", title=u"Mở thư mục")
            return
        try:
            psi = ProcessStartInfo()
            psi.FileName = "explorer.exe"
            psi.Arguments = u'/select,"{}"'.format(slot.ResolvedPath)
            psi.UseShellExecute = True
            Process.Start(psi)
        except Exception as ex:
            forms.alert(u"Lỗi mở thư mục:\n" + mu.to_unicode(ex), title=u"Mở thư mục")


if __name__ == "__main__":
    if get_doc() is None:
        forms.alert(u"Vui lòng mở một dự án Revit trước khi chạy Material Editor.", exitscript=True)

    if _ACTIVE_WINDOW is not None:
        try:
            _ACTIVE_WINDOW.Show()
            _ACTIVE_WINDOW.Activate()
        except Exception:
            _ACTIVE_WINDOW = None

    if _ACTIVE_WINDOW is None:
        handler = RevitActionHandler()
        ext_event = ExternalEvent.Create(handler)
        _ACTIVE_WINDOW = MaterialEditorWindow(os.path.join(BASE_DIR, "ui.xaml"), ext_event, handler)
        _ACTIVE_WINDOW.Show()
