# -*- coding: utf-8 -*-
"""Copy sheets from a source Revit file into another open file, together with
their views, view templates, view filters and callout parent views."""

__title__ = "Copy Sheets"
__doc__ = u"""Copy các Sheet từ một file Revit nguồn sang file đích đang mở.

Kèm theo: View đặt trên Sheet, View Template, View Filter, Schedule,
parent view của Callout (giữ cả variance view chứa callout).
Có bảng đồng bộ Level giữa 2 file, mặc định ghép theo cùng tên."""

import os
import math
import traceback
import clr

clr.AddReference('PresentationFramework')
clr.AddReference('PresentationCore')
clr.AddReference('WindowsBase')

from System.Collections.Generic import List
from System.Windows import Thickness
from System.Windows.Controls import CheckBox, ComboBox, TextBlock, StackPanel, Orientation
from Autodesk.Revit.DB import (
    Transaction, ElementId, FilteredElementCollector, ViewSheet, Viewport, View,
    ParameterFilterElement, CopyPasteOptions, ElementTransformUtils, Transform,
    Level, ScheduleSheetInstance, BuiltInCategory, ViewType, ViewPlan,
    FailureProcessingResult, IFailuresPreprocessor, DuplicateTypeAction,
    IDuplicateTypeNamesHandler, XYZ, OpenOptions, DetachFromCentralOption, Element,
    FamilySymbol, Line, StorageType, BuiltInParameter
)
from pyrevit import revit, forms

XAML = os.path.join(os.path.dirname(__file__), 'ui.xaml')
app = __revit__.Application

CREATE_NEW_LEVEL = u"<Tạo level mới cùng tên>"


def elem_name(el):
    try:
        return el.Name
    except Exception:
        pass
    try:
        return Element.Name.GetValue(el)
    except Exception:
        pass
    for bip in (BuiltInParameter.ALL_MODEL_TYPE_NAME, BuiltInParameter.SYMBOL_NAME_PARAM):
        try:
            p = el.get_Parameter(bip)
            if p is not None:
                return p.AsString()
        except Exception:
            pass
    return u""


class TypeNameHandler(IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self, args):
        return DuplicateTypeAction.UseDestinationTypes


class FailPre(IFailuresPreprocessor):
    def PreprocessFailures(self, failuresAccessor):
        try:
            failuresAccessor.DeleteAllWarnings()
        except Exception:
            pass
        return FailureProcessingResult.Continue


def collect_sheets(src):
    sheets = list(FilteredElementCollector(src).OfClass(ViewSheet)
                  .WhereElementIsNotElementType().ToElements())
    sheets.sort(key=lambda s: s.SheetNumber or u"")
    return sheets


def get_viewports(src, sheet):
    out = []
    try:
        vp_ids = list(sheet.GetAllViewports())
    except Exception:
        vp_ids = []
    for vpid in vp_ids:
        vp = src.GetElement(vpid)
        if vp is None:
            continue
        v = src.GetElement(vp.ViewId)
        out.append((vp, v))
    return out


def get_schedule_instances(src, sheet):
    out = []
    try:
        col = FilteredElementCollector(src).OfClass(ScheduleSheetInstance)\
            .WhereElementIsNotElementType()
        for inst in col:
            if inst.OwnerViewId == sheet.Id:
                out.append(inst)
    except Exception:
        pass
    return out


def view_level(v):
    try:
        if isinstance(v, ViewPlan):
            return v.GenLevel
    except Exception:
        pass
    return None


def build_closure(src, sheet_list, include_parents, warnings):
    """Collect all elements needed to recreate the sheets in another doc."""
    views = {}          # int id -> View
    filters = {}        # int id -> ParameterFilterElement
    sheet_views = {}    # int sheet id -> [int view id]
    sheet_scheds = {}   # int sheet id -> [int schedule id]
    queue = []

    for sh in sheet_list:
        vids = []
        for vp, v in get_viewports(src, sh):
            if v is None:
                continue
            if v.ViewType == ViewType.Legend:
                warnings.append(u"Sheet {}: bỏ qua Legend view '{}' (Revit API không copy được Legend)"
                                .format(sh.SheetNumber, elem_name(v)))
                continue
            queue.append(v)
            vids.append(v.Id.IntegerValue)
        sheet_views[sh.Id.IntegerValue] = vids
        sids = []
        for inst in get_schedule_instances(src, sh):
            sch = src.GetElement(inst.ScheduleId)
            if sch is not None:
                queue.append(sch)
                sids.append(sch.Id.IntegerValue)
        sheet_scheds[sh.Id.IntegerValue] = sids

    i = 0
    while i < len(queue):
        v = queue[i]
        i += 1
        vid = v.Id.IntegerValue
        if vid in views:
            continue
        if v.ViewType == ViewType.Legend:
            continue
        views[vid] = v
        # view template
        try:
            tid = v.ViewTemplateId
            if tid is not None and tid != ElementId.InvalidElementId:
                t = src.GetElement(tid)
                if t is not None:
                    queue.append(t)
        except Exception:
            pass
        # callout parent view (giu ca parent view)
        if include_parents and hasattr(v, 'GetCalloutParentId'):
            try:
                pid = v.GetCalloutParentId()
                if pid is not None and pid != ElementId.InvalidElementId:
                    pv = src.GetElement(pid)
                    if pv is not None and pv.ViewType != ViewType.Legend:
                        queue.append(pv)
            except Exception:
                pass
        # view filters
        try:
            for fid in v.GetFilters():
                f = src.GetElement(fid)
                if f is not None:
                    filters[fid.IntegerValue] = f
        except Exception:
            pass

    return views, filters, sheet_views, sheet_scheds


def used_levels(views):
    lvls = {}
    for v in views.values():
        l = view_level(v)
        if l is not None:
            lvls[l.Id.IntegerValue] = l
    return lvls


def _element_key(el):
    if isinstance(el, ViewSheet):
        return ('sheet', el.SheetNumber)
    if isinstance(el, ParameterFilterElement):
        return ('filter', elem_name(el))
    if isinstance(el, View):
        try:
            is_t = bool(el.IsTemplate)
        except Exception:
            is_t = False
        try:
            vt = int(el.ViewType)
        except Exception:
            vt = -1
        return ('view', elem_name(el), vt, is_t)
    return ('other', el.GetType().FullName, elem_name(el))


def _match_copied(src, dst, entries, copied_ids, warnings):
    """CopyElements tra ve danh sach id KHONG theo thu tu input -> ghep bang
    khoa (loai + ten / so sheet), fallback ghep theo loai element."""
    idmap = {}
    waiting = {}
    for kind, sid in entries:
        se = src.GetElement(ElementId(sid))
        if se is None:
            continue
        k = _element_key(se)
        waiting.setdefault(k, []).append(sid)
    unmatched = []
    for nid in copied_ids:
        ne = dst.GetElement(ElementId(nid))
        if ne is None:
            continue
        k = _element_key(ne)
        lst = waiting.get(k)
        if lst:
            idmap[lst.pop(0)] = nid
        else:
            unmatched.append((nid, ne))
    if unmatched:
        remaining = {}
        for kind, sid in entries:
            if sid in idmap:
                continue
            remaining.setdefault(kind, []).append(sid)
        for nid, ne in unmatched:
            if isinstance(ne, ViewSheet):
                kind = 'sheet'
            elif isinstance(ne, ParameterFilterElement):
                kind = 'filter'
            elif isinstance(ne, View):
                kind = 'view'
            else:
                kind = 'other'
            lst = remaining.get(kind)
            if lst:
                idmap[lst.pop(0)] = nid
    for kind, sid in entries:
        if sid not in idmap:
            warnings.append(u"Không xác định được bản copy của {} id {}".format(kind, sid))
    return idmap


def _find_titleblock_type(src, dst, src_inst, opts, warnings):
    try:
        sym_id = src_inst.GetTypeId()
    except Exception:
        sym_id = None
    if sym_id is None or sym_id == ElementId.InvalidElementId:
        return ElementId.InvalidElementId
    src_sym = src.GetElement(sym_id)
    if src_sym is None:
        return ElementId.InvalidElementId
    sym_name = elem_name(src_sym)
    fam_name = u""
    try:
        fam_name = src_sym.Family.Name
    except Exception:
        pass
    try:
        for s in FilteredElementCollector(dst).OfClass(FamilySymbol)\
                .OfCategory(BuiltInCategory.OST_TitleBlocks):
            fn = u""
            try:
                fn = s.Family.Name
            except Exception:
                pass
            if elem_name(s) == sym_name and fn == fam_name:
                return s.Id
    except Exception:
        pass
    # not in destination -> copy the symbol
    try:
        ids = List[ElementId]()
        ids.Add(sym_id)
        res = list(ElementTransformUtils.CopyElements(src, ids, dst, Transform.Identity, opts))
        if res:
            return res[0]
    except Exception as ex:
        warnings.append(u"Không copy được title block type '{}': {}".format(sym_name, ex))
    return ElementId.InvalidElementId


def _match_titleblock(src, dst, sh, ns, stb):
    dtb = None
    try:
        for t in FilteredElementCollector(dst, ns.Id)\
                .OfCategory(BuiltInCategory.OST_TitleBlocks).WhereElementIsNotElementType():
            dtb = t
            break
    except Exception:
        pass
    if dtb is None:
        return
    try:
        st = stb.GetTransform()
        dt = dtb.GetTransform()
        ang_s = math.atan2(st.BasisX.Y, st.BasisX.X)
        ang_d = math.atan2(dt.BasisX.Y, dt.BasisX.X)
        delta = ang_s - ang_d
    except Exception:
        delta = 0.0
    pt_s = None
    try:
        pt_s = stb.Location.Point
    except Exception:
        pass
    if abs(delta) > 1e-6:
        try:
            p0 = dtb.Location.Point
            axis = Line.CreateBound(p0, p0 + XYZ(0, 0, 1))
            ElementTransformUtils.RotateElement(dst, dtb.Id, axis, delta)
        except Exception:
            pass
    if pt_s is not None:
        try:
            cur = dtb.Location.Point
            mv = XYZ(pt_s.X - cur.X, pt_s.Y - cur.Y, 0)
            if mv.GetLength() > 1e-6:
                ElementTransformUtils.MoveElement(dst, dtb.Id, mv)
        except Exception:
            pass


def _copy_sheet(src, dst, sh, warnings, opts):
    tb_insts = []
    try:
        tb_insts = list(FilteredElementCollector(src, sh.Id)
                        .OfCategory(BuiltInCategory.OST_TitleBlocks)
                        .WhereElementIsNotElementType().ToElements())
    except Exception:
        pass
    tb_type_id = ElementId.InvalidElementId
    if tb_insts:
        tb_type_id = _find_titleblock_type(src, dst, tb_insts[0], opts, warnings)
        if tb_type_id == ElementId.InvalidElementId:
            warnings.append(u"Sheet {}: không tìm/copy được title block type trong file đích"
                            .format(sh.SheetNumber))
    ns = ViewSheet.Create(dst, tb_type_id)
    if ns is None:
        return None
    try:
        ns.SheetNumber = sh.SheetNumber
    except Exception as ex:
        warnings.append(u"Sheet {}: không đặt được số sheet: {}".format(sh.SheetNumber, ex))
    try:
        ns.Name = elem_name(sh)
    except Exception:
        try:
            ns.Name = elem_name(sh) + u" (copy)"
        except Exception:
            pass
    # copy ghi chu/truong du lieu cua sheet (best effort)
    try:
        for p in sh.Parameters:
            try:
                if p is None or p.Definition is None or p.IsReadOnly:
                    continue
                st = p.StorageType
                if st not in (StorageType.String, StorageType.Integer, StorageType.Double):
                    continue
                dp = None
                try:
                    bid = p.Definition.BuiltInParameter
                    if bid != BuiltInParameter.INVALID:
                        dp = ns.get_Parameter(bid)
                except Exception:
                    dp = None
                if dp is None:
                    try:
                        dp = ns.get_Parameter(p.Definition)
                    except Exception:
                        dp = None
                if dp is None or dp.IsReadOnly or dp.StorageType != st:
                    continue
                if st == StorageType.String:
                    dp.Set(p.AsString())
                elif st == StorageType.Integer:
                    dp.Set(p.AsInteger())
                elif st == StorageType.Double:
                    dp.Set(p.AsDouble())
            except Exception:
                pass
    except Exception:
        pass
    if tb_insts:
        try:
            _match_titleblock(src, dst, sh, ns, tb_insts[0])
        except Exception:
            pass
    return ns


def do_copy(src, dst, sheets, include_parents, level_map, warnings):
    """level_map: {src_level_id_int: dest_level_id_int or 0 (create new by name)}"""
    counts = {'sheets': 0, 'views': 0, 'templates': 0, 'filters': 0, 'schedules': 0}

    views, filters, sheet_views, sheet_scheds = build_closure(
        src, sheets, include_parents, warnings)
    if not views and not sheets:
        return counts

    # Sheet number collision check
    existing_numbers = set()
    for s in FilteredElementCollector(dst).OfClass(ViewSheet).WhereElementIsNotElementType():
        existing_numbers.add(s.SheetNumber)
    sheets_ok = []
    for sh in sheets:
        if sh.SheetNumber in existing_numbers:
            warnings.append(u"Sheet {} '{}' đã có số sheet này trong file đích -> bỏ qua"
                            .format(sh.SheetNumber, elem_name(sh)))
        else:
            sheets_ok.append(sh)
    if not sheets_ok:
        return counts

    # Build copy list for CopyElements: filters, templates, views
    # (sheets are created via ViewSheet.Create so title block comes along)
    entries = []
    for fid_int in filters:
        entries.append(('filter', fid_int))

    tmpl_ids = set()
    for vid, v in views.items():
        try:
            tid = v.ViewTemplateId
            if tid is not None and tid != ElementId.InvalidElementId and tid.IntegerValue in views:
                tmpl_ids.add(tid.IntegerValue)
        except Exception:
            pass
    for tid_int in tmpl_ids:
        entries.append(('view', tid_int))
    for vid in views:
        if vid not in tmpl_ids:
            entries.append(('view', vid))

    ids = List[ElementId]()
    for kind, sid in entries:
        ids.Add(ElementId(sid))

    opts = CopyPasteOptions()
    opts.SetDuplicateTypeNamesHandler(TypeNameHandler())

    # Level rename trick: Revit maps copied view levels by NAME across docs.
    dest_levels_by_id = {}
    for l in FilteredElementCollector(dst).OfClass(Level).WhereElementIsNotElementType():
        dest_levels_by_id[l.Id.IntegerValue] = l
    dest_names = set(l.Name for l in dest_levels_by_id.values())

    renames = []
    desired = {}
    for slid, dlid in (level_map or {}).items():
        if dlid not in dest_levels_by_id:
            continue
        src_lvl = src.GetElement(ElementId(slid))
        if src_lvl is None:
            continue
        dl = dest_levels_by_id[dlid]
        if dl.Name == src_lvl.Name:
            continue
        if src_lvl.Name in dest_names:
            warnings.append(u"Level nguồn '{}' trùng tên một level khác trong file đích; dùng level cùng tên đó."
                            .format(src_lvl.Name))
            continue
        if dlid in desired:
            warnings.append(u"Level '{}' bị map cho nhiều level nguồn; chỉ áp dụng mapping đầu tiên."
                            .format(dl.Name))
            continue
        desired[dlid] = (dl, src_lvl.Name)

    t = Transaction(dst, "Copy Sheets")
    fho = t.GetFailureHandlingOptions()
    fho.SetFailuresPreprocessor(FailPre())
    fho.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(fho)

    t.Start()
    try:
        for dlid, (dl, src_name) in desired.items():
            old = dl.Name
            dl.Name = src_name
            renames.append((dl, old))

        try:
            copied = []
            if len(ids) > 0:
                copied = list(ElementTransformUtils.CopyElements(
                    src, ids, dst, Transform.Identity, opts))
            idmap = _match_copied(src, dst, entries, [x.IntegerValue for x in copied], warnings)

            # --- post-process views: template + filters ---
            for vid, v in views.items():
                nid = idmap.get(vid)
                if nid is None:
                    warnings.append(u"Không copy được view '{}'".format(elem_name(v)))
                    continue
                nv = dst.GetElement(ElementId(nid))
                if nv is None:
                    continue
                counts['views'] += 1
                try:
                    tid = v.ViewTemplateId
                    if tid is not None and tid != ElementId.InvalidElementId:
                        ntid = idmap.get(tid.IntegerValue)
                        if ntid is not None:
                            try:
                                nv.ViewTemplateId = ElementId(ntid)
                            except Exception as ex:
                                warnings.append(u"View '{}': không gán được template '{}': {}"
                                                .format(elem_name(v), elem_name(src.GetElement(tid)), ex))
                except Exception:
                    pass
                try:
                    src_f = [f.IntegerValue for f in v.GetFilters()]
                    cur_f = [f.IntegerValue for f in nv.GetFilters()]
                    wanted = []
                    for sf in src_f:
                        nf = idmap.get(sf)
                        if nf is not None:
                            wanted.append(nf)
                    for cf in cur_f:
                        if cf not in wanted:
                            try:
                                nv.RemoveFilter(ElementId(cf))
                            except Exception:
                                pass
                    for wf in wanted:
                        if wf not in cur_f:
                            try:
                                nv.AddFilter(ElementId(wf))
                            except Exception as ex:
                                warnings.append(u"View '{}': không gán được filter: {}"
                                                .format(elem_name(v), ex))
                except Exception:
                    pass

            counts['templates'] = len(tmpl_ids)
            counts['filters'] = len(filters)

            # --- sheets: create new sheet with title block ---
            for sh in sheets_ok:
                ns = None
                try:
                    ns = _copy_sheet(src, dst, sh, warnings, opts)
                except Exception as ex:
                    warnings.append(u"Sheet {}: không tạo được sheet: {}".format(sh.SheetNumber, ex))
                if ns is None:
                    continue
                counts['sheets'] += 1

                for vp, v in get_viewports(src, sh):
                    if v is None:
                        continue
                    nvid = idmap.get(v.Id.IntegerValue)
                    if nvid is None:
                        if v.ViewType == ViewType.Legend:
                            warnings.append(u"Sheet {}: Legend '{}' không copy được"
                                            .format(sh.SheetNumber, elem_name(v)))
                        continue
                    try:
                        nvp = Viewport.Create(dst, ns.Id, ElementId(nvid), vp.GetBoxCenter())
                        if nvp is not None:
                            try:
                                nvp.Rotation = vp.Rotation
                            except Exception:
                                pass
                            try:
                                nvp.LabelOffset = vp.LabelOffset
                            except Exception:
                                pass
                    except Exception as ex:
                        warnings.append(u"Sheet {}: không đặt được viewport '{}': {}"
                                        .format(sh.SheetNumber, elem_name(v), ex))

                for inst in get_schedule_instances(src, sh):
                    nsch = idmap.get(inst.ScheduleId.IntegerValue)
                    if nsch is None:
                        continue
                    try:
                        origin = None
                        try:
                            origin = inst.Origin
                        except Exception:
                            origin = getattr(inst, 'Point', None)
                        if origin is None:
                            origin = XYZ.Zero
                        nsi = ScheduleSheetInstance.Create(dst, ns.Id, ElementId(nsch), origin)
                        try:
                            nsi.Rotation = inst.Rotation
                        except Exception:
                            pass
                        counts['schedules'] += 1
                    except Exception as ex:
                        warnings.append(u"Sheet {}: không đặt lại được schedule: {}"
                                        .format(sh.SheetNumber, ex))
        finally:
            for dl, old in renames:
                try:
                    dl.Name = old
                except Exception:
                    pass

        t.Commit()
    except Exception:
        tb = traceback.format_exc()
        warnings.append(tb)
        if t.HasStarted() and not t.HasEnded():
            try:
                t.RollBack()
            except Exception:
                pass
        return counts

    return counts


class CopySheetsWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, XAML)
        self.src_doc = None
        self.owned_docs = []      # docs opened by this tool (closed on exit)
        self.all_docs = []
        self.sheets = {}          # int id -> ViewSheet
        self.sheet_checks = []    # list of (int id, CheckBox)
        self.dest_levels = []
        self.level_rows = []      # list of (src_level_id, ComboBox)
        self._updating = False

        self.btnBrowse.Click += self.on_browse
        self.btnCopy.Click += self.on_copy
        self.btnCancel.Click += self.on_close_click
        self.btnAll.Click += self.on_all
        self.btnNone.Click += self.on_none
        self.cmbSource.SelectionChanged += self.on_source_changed
        self.cmbDest.SelectionChanged += self.on_dest_changed
        self.chkParents.Checked += self.on_parents_changed
        self.chkParents.Unchecked += self.on_parents_changed
        self.Closed += self.on_closed

        self.refresh_docs()
        if self.src_doc is not None:
            self.refresh_sheets()

    # ---------- docs ----------
    def all_open_docs(self):
        docs = []
        for d in app.Documents:
            try:
                if d.IsFamilyDocument:
                    continue
                docs.append(d)
            except Exception:
                pass
        return docs

    def doc_label(self, d):
        try:
            return u"{}   ({})".format(d.Title, d.PathName)
        except Exception:
            return u""

    def refresh_docs(self):
        prev = self._updating
        self._updating = True
        try:
            self.all_docs = self.all_open_docs()
            # --- source combo ---
            self.cmbSource.Items.Clear()
            sel = -1
            for i, d in enumerate(self.all_docs):
                self.cmbSource.Items.Add(self.doc_label(d))
                if self.src_doc is not None and d.Equals(self.src_doc):
                    sel = i
            if sel < 0 and self.all_docs:
                # default source = first open doc (usually the active one)
                sel = 0
                self.src_doc = self.all_docs[0]
            if sel >= 0:
                self.cmbSource.SelectedIndex = sel
            # --- destination combo (exclude source) ---
            self.cmbDest.Items.Clear()
            active = revit.doc
            dests = [d for d in self.all_docs
                     if self.src_doc is None or not d.Equals(self.src_doc)]
            dests.sort(key=lambda d: 0 if d.Equals(active) else 1)
            for d in dests:
                self.cmbDest.Items.Add(self.doc_label(d))
            if dests:
                self.cmbDest.SelectedIndex = 0
        finally:
            self._updating = prev

    def source_doc(self):
        idx = self.cmbSource.SelectedIndex
        if idx < 0 or idx >= len(self.all_docs):
            return None
        return self.all_docs[idx]

    def dest_doc(self):
        idx = self.cmbDest.SelectedIndex
        if idx < 0 or idx >= len(self.all_docs):
            return None
        src = self.src_doc
        # rebuild filtered list the same way as refresh_docs
        active = revit.doc
        dests = [d for d in self.all_docs
                 if src is None or not d.Equals(src)]
        dests.sort(key=lambda d: 0 if d.Equals(active) else 1)
        if idx >= len(dests):
            return None
        return dests[idx]

    def on_source_changed(self, sender, args):
        if self._updating:
            return
        d = self.source_doc()
        if d is None:
            return
        if self.src_doc is not None and d.Equals(self.src_doc):
            return
        self.set_source_doc(d)

    def set_source_doc(self, d):
        self.close_owned_docs(keep=d)
        self.src_doc = d
        self.refresh_docs()
        self.refresh_sheets()

    def on_browse(self, sender, args):
        path = forms.pick_file(file_ext='rvt')
        if not path:
            return
        norm = os.path.normcase(os.path.normpath(path))
        target = None
        for d in self.all_open_docs():
            try:
                if d.PathName and os.path.normcase(os.path.normpath(d.PathName)) == norm:
                    target = d
                    break
            except Exception:
                pass
        if target is None:
            opts = OpenOptions()
            try:
                opts.DetachFromCentralOption = DetachFromCentralOption.DetachAndDiscardWorksets
            except Exception:
                pass
            try:
                target = app.OpenDocumentFile(path, opts)
            except Exception as ex:
                forms.alert(u"Không mở được file nguồn:\n{}".format(ex))
                return
            self.owned_docs.append(target)
        self.set_source_doc(target)

    def close_owned_docs(self, keep=None):
        rest = []
        for d in self.owned_docs:
            if keep is not None and d.Equals(keep):
                rest.append(d)
                continue
            try:
                d.Close(False)
            except Exception:
                pass
        self.owned_docs = rest

    # ---------- source sheets ----------
    def refresh_sheets(self):
        self.spSheets.Children.Clear()
        self.sheet_checks = []
        self.sheets = {}
        if self.src_doc is None:
            return
        try:
            sheets = collect_sheets(self.src_doc)
        except Exception:
            sheets = []
        for sh in sheets:
            sid = sh.Id.IntegerValue
            self.sheets[sid] = sh
            cb = CheckBox()
            try:
                vp_count = len(list(sh.GetAllViewports()))
            except Exception:
                vp_count = 0
            cb.Content = u"{}  —  {}  [{} view]".format(sh.SheetNumber, elem_name(sh), vp_count)
            cb.Tag = sid
            cb.Margin = Thickness(0, 2, 0, 2)
            cb.IsChecked = False
            cb.Checked += self.on_sheet_toggle
            cb.Unchecked += self.on_sheet_toggle
            self.spSheets.Children.Add(cb)
            self.sheet_checks.append((sid, cb))
        self.refresh_levels()

    def selected_sheets(self):
        out = []
        for sid, cb in self.sheet_checks:
            if cb.IsChecked:
                sh = self.sheets.get(sid)
                if sh is not None:
                    out.append(sh)
        return out

    def on_sheet_toggle(self, sender, args):
        self.refresh_levels()

    def on_all(self, sender, args):
        for sid, cb in self.sheet_checks:
            cb.IsChecked = True
        self.refresh_levels()

    def on_none(self, sender, args):
        for sid, cb in self.sheet_checks:
            cb.IsChecked = False
        self.refresh_levels()

    def on_parents_changed(self, sender, args):
        self.refresh_levels()

    # ---------- levels ----------
    def refresh_dest_levels(self):
        self.dest_levels = []
        dst = self.dest_doc()
        if dst is None:
            return
        try:
            lvls = list(FilteredElementCollector(dst).OfClass(Level)
                        .WhereElementIsNotElementType().ToElements())
            lvls.sort(key=lambda l: l.Elevation)
            self.dest_levels = lvls
        except Exception:
            self.dest_levels = []

    def dest_level_index_by_name(self, name):
        for i, l in enumerate(self.dest_levels):
            if elem_name(l) == name:
                return i
        return None

    def refresh_levels(self):
        prev = {}
        for sid, cmb in self.level_rows:
            try:
                lvl = self.src_doc.GetElement(ElementId(sid)) if self.src_doc else None
                if lvl is not None and cmb.SelectedIndex >= 0:
                    prev[elem_name(lvl)] = cmb.SelectedIndex
            except Exception:
                pass

        self.spLevels.Children.Clear()
        self.level_rows = []
        self.txtStatus.Text = u""

        if self.src_doc is None:
            return
        self.refresh_dest_levels()
        if not self.dest_levels:
            return
        checked = self.selected_sheets()
        if not checked:
            return

        warnings = []
        include_parents = bool(self.chkParents.IsChecked)
        try:
            views, filters, _, _ = build_closure(self.src_doc, checked, include_parents, warnings)
        except Exception:
            return
        lvls = used_levels(views)
        if not lvls:
            tb = TextBlock()
            tb.Text = u"Không có view plan nào cần đồng bộ level."
            self.spLevels.Children.Add(tb)
            return

        ordered = sorted(lvls.values(), key=lambda l: l.Elevation)
        dest_names = set(elem_name(l) for l in self.dest_levels)
        for lvl in ordered:
            name = elem_name(lvl)
            row = StackPanel()
            row.Orientation = Orientation.Horizontal
            row.Margin = Thickness(0, 2, 0, 2)
            tb = TextBlock()
            tb.Text = name
            tb.Width = 240
            row.Children.Add(tb)

            cmb = ComboBox()
            cmb.Width = 320
            for dl in self.dest_levels:
                cmb.Items.Add(elem_name(dl))
            cmb.Items.Add(CREATE_NEW_LEVEL)

            if name in prev:
                cmb.SelectedIndex = prev[name]
            elif name in dest_names:
                cmb.SelectedIndex = self.dest_level_index_by_name(name)
            else:
                cmb.SelectedIndex = len(self.dest_levels)  # create new by name

            row.Children.Add(cmb)
            self.spLevels.Children.Add(row)
            self.level_rows.append((lvl.Id.IntegerValue, cmb))

    def on_dest_changed(self, sender, args):
        if self._updating:
            return
        if self.src_doc is not None:
            self.refresh_levels()

    def collect_level_map(self):
        lmap = {}
        for sid, cmb in self.level_rows:
            idx = cmb.SelectedIndex
            if idx < 0 or idx >= len(self.dest_levels):
                lmap[sid] = 0  # create new level with same name
            else:
                lmap[sid] = self.dest_levels[idx].Id.IntegerValue
        return lmap

    # ---------- copy ----------
    def on_copy(self, sender, args):
        if self.src_doc is None:
            forms.alert(u"Chưa chọn file nguồn.")
            return
        dst = self.dest_doc()
        if dst is None:
            forms.alert(u"Chưa chọn file đích (cần ít nhất 2 file đang mở, hoặc Browse file nguồn).")
            return
        if dst.Equals(self.src_doc):
            forms.alert(u"File đích phải khác file nguồn.")
            return
        sheets = self.selected_sheets()
        if not sheets:
            forms.alert(u"Chưa tick Sheet nào để copy.")
            return
        include_parents = bool(self.chkParents.IsChecked)
        self.refresh_dest_levels()
        lmap = self.collect_level_map()

        warnings = []
        try:
            counts = do_copy(self.src_doc, dst, sheets, include_parents, lmap, warnings)
        except Exception:
            warnings.append(traceback.format_exc())
            counts = {'sheets': 0, 'views': 0, 'templates': 0, 'filters': 0, 'schedules': 0}

        msg = (u"Đã copy {} sheet, {} view ({} template), {} filter, {} schedule."
               .format(counts.get('sheets', 0), counts.get('views', 0),
                       counts.get('templates', 0), counts.get('filters', 0),
                       counts.get('schedules', 0)))
        if warnings:
            shown = warnings[:25]
            msg += u"\n\nCảnh báo ({}):\n".format(len(warnings)) + u"\n".join(
                u"- " + w for w in shown)
            if len(warnings) > 25:
                msg += u"\n... và {} cảnh báo nữa".format(len(warnings) - 25)
        forms.alert(msg, title=u"Copy Sheets", warn_icon=bool(warnings))
        if counts.get('sheets', 0) > 0:
            self.Close()

    # ---------- cleanup ----------
    def on_close_click(self, sender, args):
        self.Close()

    def on_closed(self, sender, args):
        self.close_owned_docs()


def main():
    win = CopySheetsWindow()
    win.show_dialog()


if __name__ == '__main__':
    main()
