# -*- coding: utf-8 -*-
"""Batch export IFC from a list of Revit files, without opening them in the UI."""

__title__ = "Batch\nExport IFC"
__author__ = "WeBIM"
__context__ = 'zero-doc'
__doc__ = u"""Export IFC hàng loạt cho nhiều file Revit cùng lúc.

Mỗi file .rvt được mở nền (background - không hiện lên giao diện Revit), export
ra file IFC cùng tên, rồi đóng lại. IFC được ghi vào chính thư mục chứa file
RVT, hoặc vào một thư mục chỉ định.

Tool chạy được kể cả khi không mở project nào (zero-doc), nên có thể bật Revit
lên là export ngay. File nào đang mở sẵn trong Revit thì tool dùng luôn
document đó và không đóng nó.

Cách dùng:
1. Thêm file .rvt (chọn từng file hoặc quét cả thư mục).
2. Chọn nơi lưu IFC + thiết lập IFC (phiên bản, base quantities, view 3D...).
3. Bấm Export - kết quả chi tiết hiện trong cửa sổ Output.

Model workshared sẽ được mở dạng Detach & Preserve Worksets (mở toàn bộ
workset), không đụng gì tới central file."""

import os
import sys
import traceback
from contextlib import contextmanager

try:
    import clr
    clr.AddReference('RevitAPI')
    clr.AddReference('RevitAPIUI')
    from Autodesk.Revit.DB import (BasicFileInfo, DetachFromCentralOption,
                                   FailureProcessingResult,
                                   FilteredElementCollector, IFCExportOptions,
                                   IFCVersion, ModelPathUtils, OpenOptions,
                                   Transaction, View3D, WorksetConfiguration,
                                   WorksetConfigurationOption)
    from Autodesk.Revit.DB.Events import FailuresProcessingEventArgs
    from Autodesk.Revit.UI.Events import DialogBoxShowingEventArgs
    from pyrevit import forms, script
    from System import EventHandler
except Exception as err:
    sys.stdout.write("Error importing libraries:\n" + str(err) + "\n")
    sys.stdout.flush()
    raise


output = script.get_output()
config = script.get_config()
uiapp = __revit__                                          # noqa: F821
app = uiapp.Application


# --------------------------------------------------------------- thiết lập --
# Chỉ giữ những IFCVersion mà bản Revit đang chạy thực sự có.
IFC_VERSIONS = [
    (u"IFC 2x3 Coordination View 2.0", 'IFC2x3CV2'),
    (u"IFC 2x3 Coordination View", 'IFC2x3'),
    (u"IFC 2x3 GSA Concept Design BIM 2010", 'IFCBCA'),
    (u"IFC 2x3 Basic FM Handover View", 'IFC2x3BFM'),
    (u"IFC 2x3 COBie 2.4 Design Deliverable", 'IFC2x3FM'),
    (u"IFC 2x2 Coordination View", 'IFC2x2'),
    (u"IFC 4 Reference View", 'IFC4RV'),
    (u"IFC 4 Design Transfer View", 'IFC4DTV'),
]

SPACE_BOUNDARIES = [(u"Không (None)", 0),
                    (u"Cấp 1 (1st level)", 1),
                    (u"Cấp 2 (2nd level)", 2)]


def available_versions():
    return [(label, name) for label, name in IFC_VERSIONS if hasattr(IFCVersion, name)]


def basic_info(path):
    """(phiên bản lưu file, có workshared hay không) - đọc không cần mở file."""
    try:
        info = BasicFileInfo.Extract(path)
    except Exception:
        return u"?", None
    version = u"?"
    for attr in ('Format', 'SavedInVersion'):
        try:
            value = getattr(info, attr)
        except Exception:
            continue
        if value:
            version = unicode(value).replace(u'Autodesk Revit ', u'')
            break
    try:
        workshared = bool(info.IsWorkshared)
    except Exception:
        workshared = None
    return version, workshared


def pick_folder(title):
    """forms.pick_folder bản pyRevit cũ chưa có tham số title."""
    try:
        return forms.pick_folder(title=title)
    except TypeError:
        return forms.pick_folder()


def scan_folder(folder, recursive):
    """Tất cả file .rvt trong thư mục, bỏ backup dạng ten.0001.rvt."""
    found = []
    for root, dirs, files in os.walk(folder):
        for name in files:
            if not name.lower().endswith('.rvt'):
                continue
            stem = os.path.splitext(name)[0]
            tail = os.path.splitext(stem)[1][1:]
            if len(tail) == 4 and tail.isdigit():          # file backup của Revit
                continue
            found.append(os.path.join(root, name))
        if not recursive:
            break
    return sorted(found)


# ------------------------------------------------------------------ dòng UI --
class FileRow(forms.Reactive):
    """Một file trong danh sách - WPF chỉ bind được vào property của lớp."""

    def __init__(self, path):
        forms.Reactive.__init__(self)
        self._path = path
        self._version, workshared = basic_info(path)
        if workshared is None:
            self._workshared = u"?"
        else:
            self._workshared = u"Có" if workshared else u"Không"

    @property
    def path(self):
        return self._path

    @property
    def name(self):
        return os.path.basename(self._path)

    @property
    def folder(self):
        return os.path.dirname(self._path)

    @property
    def version(self):
        return self._version

    @property
    def workshared(self):
        return self._workshared


# -------------------------------------------------------------- mở / export --
def find_open_document(path):
    """Document đang mở sẵn trong Revit trỏ tới đúng file này (nếu có)."""
    target = os.path.normcase(os.path.abspath(path))
    for doc in app.Documents:
        try:
            if doc.IsLinked or not doc.PathName:
                continue
            if os.path.normcase(os.path.abspath(doc.PathName)) == target:
                return doc
        except Exception:
            continue
    return None


def open_document(path, audit):
    """Mở file nền. Trả về (document, có phải do tool mở hay không)."""
    existing = find_open_document(path)
    if existing:
        return existing, False

    options = OpenOptions()
    options.Audit = audit
    _, workshared = basic_info(path)
    if workshared:
        options.DetachFromCentralOption = \
            DetachFromCentralOption.DetachAndPreserveWorksets
        worksets = WorksetConfiguration(WorksetConfigurationOption.OpenAllWorksets)
        options.SetOpenWorksetsConfiguration(worksets)

    model_path = ModelPathUtils.ConvertUserVisiblePathToModelPath(path)
    return app.OpenDocumentFile(model_path, options), True


def find_3d_view(doc, view_name):
    for view in FilteredElementCollector(doc).OfClass(View3D):
        if not view.IsTemplate and view.Name == view_name:
            return view
    return None


def build_options(cfg, doc):
    """IFCExportOptions cho từng document (FilterViewId phụ thuộc doc)."""
    options = IFCExportOptions()
    options.FileVersion = getattr(IFCVersion, cfg['version'])
    options.SpaceBoundaryLevel = cfg['space_boundary']
    options.ExportBaseQuantities = cfg['quantities']
    options.WallAndColumnSplitting = cfg['split']
    options.AddOption('ExportInternalRevitPropertySets',
                      'true' if cfg['revit_psets'] else 'false')
    options.AddOption('Export2DElements', 'true' if cfg['export_2d'] else 'false')
    options.AddOption('ExportLinkedFiles', 'true' if cfg['links'] else 'false')

    note = u""
    if cfg['view_name']:
        view = find_3d_view(doc, cfg['view_name'])
        if view:
            options.FilterViewId = view.Id
            options.AddOption('VisibleElementsOfCurrentView', 'true')
        else:
            note = u"không tìm thấy view 3D '{}' - export toàn bộ model".format(
                cfg['view_name'])
    return options, note


def unique_target(folder, base_name, used):
    """Tên IFC không đè lên file vừa export trong cùng lượt chạy."""
    name = base_name
    index = 1
    while os.path.normcase(os.path.join(folder, name + '.ifc')) in used:
        name = u"{}_{}".format(base_name, index)
        index += 1
    used.add(os.path.normcase(os.path.join(folder, name + '.ifc')))
    return name


def export_document(doc, folder, name, options):
    """Gọi Document.Export.

    Từ Revit 2019 trở đi, bộ export IFC ghi tạm vào model nên bắt buộc phải có
    transaction đang mở, nếu không sẽ báo "Modifying is forbidden because the
    document has no open transaction".

    Transaction được **Commit**, không RollBack: bộ export IFC tự mở
    sub-transaction riêng bên trong, huỷ ngược transaction ngoài sau khi nó đã
    chạy xong là kiểu thao tác làm Revit văng ngẫu nhiên. Với file do tool mở
    (detach, đóng không lưu) thì commit cũng không ảnh hưởng gì tới file gốc.

    Vài bản Revit cũ lại tự mở transaction riêng và cấm export bên trong
    transaction - trường hợp đó thì gọi thẳng, không bọc.
    """
    transaction = Transaction(doc, 'Batch Export IFC')
    try:
        try:
            transaction.Start()
        except Exception:
            doc.Export(folder, name, options)               # doc read-only...
            return
        try:
            doc.Export(folder, name, options)
        except Exception:
            finish(transaction, commit=False)
            doc.Export(folder, name, options)               # thử lại không bọc
            return
        finish(transaction, commit=True)
    finally:
        finish(transaction, commit=False)
        try:
            transaction.Dispose()
        except Exception:
            pass


def finish(transaction, commit):
    """Đóng transaction nếu nó còn đang mở (IronPython không tự dispose)."""
    try:
        if not transaction.HasStarted() or transaction.HasEnded():
            return
        if commit:
            transaction.Commit()
        else:
            transaction.RollBack()
    except Exception:
        pass


def open_with_retry(path, cfg, log):
    """Mở file; nếu Revit huỷ vì hộp thoại bị tự trả lời thì mở lại thủ công."""
    try:
        return open_document(path, cfg['audit'])
    except Exception as err:
        if 'cancel' not in str(err).lower():
            raise
        log(u"hộp thoại của Revit làm huỷ lần mở đầu - mở lại, "
            u"nếu có hộp thoại hiện lên thì bấm trả lời giúp")
        with SILENCER.suspended():
            return open_document(path, cfg['audit'])


def export_one(path, cfg, used, log):
    """Export 1 file. Trả về (trạng thái, thông điệp)."""
    base_name = os.path.splitext(os.path.basename(path))[0]
    folder = cfg['out_folder'] or os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)

    if cfg['skip_existing'] and os.path.isfile(os.path.join(folder, base_name + '.ifc')):
        return 'skip', u"đã có sẵn IFC"

    name = unique_target(folder, base_name, used)

    doc, opened_here = open_with_retry(path, cfg, log)
    try:
        options, note = build_options(cfg, doc)
        export_document(doc, folder, name, options)
    finally:
        if opened_here:
            try:
                doc.Close(False)
            except Exception:
                pass

    target = os.path.join(folder, name + '.ifc')
    if not os.path.isfile(target):
        return 'fail', u"Revit không báo lỗi nhưng không sinh ra file IFC"

    size_mb = os.path.getsize(target) / (1024.0 * 1024.0)
    message = u"{} ({:.1f} MB)".format(target, size_mb)
    if not opened_here:
        note = u"; ".join(x for x in [note, u"dùng document đang mở sẵn"] if x)
    if note:
        message += u" - " + note
    return 'ok', message


# ------------------------------------------------------ chặn dialog gây kẹt --
class DialogSilencer(object):
    """Tự bấm OK cho mọi hộp thoại và bỏ qua warning trong lúc chạy hàng loạt.

    Hộp thoại nào bị trả lời tự động cũng được ghi lại (DialogId) để in ra cuối
    báo cáo - có hộp thoại trả lời "OK" lại đồng nghĩa với huỷ thao tác đang
    chạy, khi đó cần biết chính xác nó là hộp thoại nào.
    """

    def __init__(self):
        self._dialog = EventHandler[DialogBoxShowingEventArgs](self._on_dialog)
        self._failure = EventHandler[FailuresProcessingEventArgs](self._on_failure)
        self._active = False
        self.auto_answer = False
        self.seen = []

    def _on_dialog(self, sender, args):
        if not self._active or not self.auto_answer:
            return
        try:
            dialog_id = unicode(getattr(args, 'DialogId', u'') or u'')
        except Exception:
            dialog_id = u'?'
        if dialog_id not in self.seen:
            self.seen.append(dialog_id)
        try:
            args.OverrideResult(1)                          # IDOK
        except Exception:
            pass

    def _on_failure(self, sender, args):
        if not self._active:
            return
        try:
            args.GetFailuresAccessor().DeleteAllWarnings()
            args.SetProcessingResult(FailureProcessingResult.Continue)
        except Exception:
            pass

    @contextmanager
    def suspended(self):
        """Tạm nhả quyền trả lời hộp thoại lại cho người dùng."""
        previous = self._active
        self._active = False
        try:
            yield
        finally:
            self._active = previous

    def __enter__(self):
        self.seen = []
        uiapp.DialogBoxShowing += self._dialog
        app.FailuresProcessing += self._failure
        self._active = True
        return self

    def __exit__(self, *_):
        self._active = False
        try:
            uiapp.DialogBoxShowing -= self._dialog
        except Exception:
            pass
        try:
            app.FailuresProcessing -= self._failure
        except Exception:
            pass
        return False


SILENCER = DialogSilencer()


# ------------------------------------------------------------------ cửa sổ --
class BatchExportWindow(forms.WPFWindow):

    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)
        self.rows = []
        self.pending = None
        self.versions = available_versions()

        self.ifc_version.ItemsSource = [label for label, _ in self.versions]
        self.space_boundary.ItemsSource = [label for label, _ in SPACE_BOUNDARIES]
        self.space_boundary.SelectedIndex = 0
        self.load_settings()
        self.refresh()

    # ------------------------------------------------------------ settings --
    def load_settings(self):
        saved = config.get_option('version', 'IFC2x3CV2')
        names = [name for _, name in self.versions]
        self.ifc_version.SelectedIndex = names.index(saved) if saved in names else 0
        self.space_boundary.SelectedIndex = config.get_option('space_boundary', 0)
        self.opt_quantities.IsChecked = config.get_option('quantities', False)
        self.opt_split.IsChecked = config.get_option('split', False)
        self.opt_2d.IsChecked = config.get_option('export_2d', False)
        self.opt_revit_psets.IsChecked = config.get_option('revit_psets', True)
        self.opt_links.IsChecked = config.get_option('links', False)
        self.opt_audit.IsChecked = config.get_option('audit', False)
        self.opt_silence.IsChecked = config.get_option('auto_answer', False)
        self.skip_existing.IsChecked = config.get_option('skip_existing', False)
        self.view_name.Text = config.get_option('view_name', '')
        self.out_path.Text = config.get_option('out_folder', '')
        if self.out_path.Text:
            self.out_custom.IsChecked = True

    def save_settings(self, cfg):
        config.version = cfg['version']
        config.space_boundary = cfg['space_boundary']
        config.quantities = cfg['quantities']
        config.split = cfg['split']
        config.export_2d = cfg['export_2d']
        config.revit_psets = cfg['revit_psets']
        config.links = cfg['links']
        config.audit = cfg['audit']
        config.auto_answer = cfg['auto_answer']
        config.skip_existing = cfg['skip_existing']
        config.view_name = cfg['view_name']
        config.out_folder = cfg['out_folder'] or ''
        script.save_config()

    # ------------------------------------------------------------ danh sách --
    def refresh(self):
        self.grid.ItemsSource = None
        self.grid.ItemsSource = self.rows
        self.status.Text = u"{} file trong danh sách".format(len(self.rows))

    def add_paths(self, paths):
        known = set(os.path.normcase(row.path) for row in self.rows)
        added = 0
        for path in paths:
            key = os.path.normcase(path)
            if key in known or not os.path.isfile(path):
                continue
            known.add(key)
            self.rows.append(FileRow(path))
            added += 1
        self.refresh()
        if added:
            self.status.Text = u"Đã thêm {} file - tổng {}".format(added, len(self.rows))

    def add_files(self, sender, args):
        paths = forms.pick_file(files_filter='Revit Model (*.rvt)|*.rvt',
                                multi_file=True)
        if paths:
            self.add_paths(list(paths))

    def add_folder(self, sender, args):
        folder = pick_folder(u"Chọn thư mục chứa file .rvt")
        if folder:
            self.add_paths(scan_folder(folder, bool(self.scan_subfolders.IsChecked)))

    def remove_selected(self, sender, args):
        selected = set(self.grid.SelectedItems)
        if not selected:
            return
        self.rows = [row for row in self.rows if row not in selected]
        self.refresh()

    def clear_all(self, sender, args):
        self.rows = []
        self.refresh()

    # ------------------------------------------------------------- nơi lưu --
    def output_mode_changed(self, sender, args):
        if self.out_custom.IsChecked and not self.out_path.Text:
            self.pick_output(sender, args)

    def pick_output(self, sender, args):
        folder = pick_folder(u"Chọn thư mục lưu file IFC")
        if folder:
            self.out_path.Text = folder
            self.out_custom.IsChecked = True
        elif not self.out_path.Text:
            self.out_same.IsChecked = True

    def close_window(self, sender, args):
        self.Close()

    # -------------------------------------------------------------- export --
    def collect_config(self):
        out_folder = None
        if self.out_custom.IsChecked:
            out_folder = (self.out_path.Text or '').strip()
            if not out_folder:
                forms.alert(u"Chưa chọn thư mục lưu IFC.", title=u"Batch Export IFC")
                return None
        return {
            'version': self.versions[max(self.ifc_version.SelectedIndex, 0)][1],
            'space_boundary': SPACE_BOUNDARIES[
                max(self.space_boundary.SelectedIndex, 0)][1],
            'quantities': bool(self.opt_quantities.IsChecked),
            'split': bool(self.opt_split.IsChecked),
            'export_2d': bool(self.opt_2d.IsChecked),
            'revit_psets': bool(self.opt_revit_psets.IsChecked),
            'links': bool(self.opt_links.IsChecked),
            'audit': bool(self.opt_audit.IsChecked),
            'auto_answer': bool(self.opt_silence.IsChecked),
            'skip_existing': bool(self.skip_existing.IsChecked),
            'view_name': (self.view_name.Text or '').strip(),
            'out_folder': out_folder,
        }

    def run_export(self, sender, args):
        """Chỉ chốt thiết lập rồi đóng cửa sổ.

        Việc export chạy sau khi cửa sổ đóng hẳn (xem cuối file). Mở/đóng
        document ngay trong handler của cửa sổ modal là chạy API Revit bên
        trong vòng lặp thông điệp của WPF - đây chính là kiểu tái nhập
        (reentrancy) làm Revit văng lúc được lúc không.
        """
        if not self.rows:
            forms.alert(u"Chưa có file nào trong danh sách.", title=u"Batch Export IFC")
            return

        cfg = self.collect_config()
        if cfg is None:
            return
        self.save_settings(cfg)

        self.pending = ([row.path for row in self.rows], cfg)
        self.Close()


# ----------------------------------------------------------- chạy hàng loạt --
def run_batch(paths, cfg):
    output.set_width(1100)
    output.print_md(u"## Batch Export IFC - {} file".format(len(paths)))
    output.print_md(u"Phiên bản IFC: **{}** - nơi lưu: **{}**".format(
        cfg['version'], cfg['out_folder'] or u"cùng thư mục file RVT"))

    used = set()
    done, skipped, failed = 0, 0, 0

    SILENCER.auto_answer = cfg['auto_answer']
    with SILENCER:
        with forms.ProgressBar(title=u"Export IFC - {value}/{max_value}",
                               cancellable=True) as progress:
            for index, path in enumerate(paths, 1):
                if progress.cancelled:
                    output.print_md(u"> Đã dừng theo yêu cầu người dùng.")
                    break
                progress.update_progress(index, len(paths))
                name = os.path.basename(path)

                def log(text, _name=name):
                    output.print_md(u"... {} : {}".format(_name, text))

                try:
                    state, message = export_one(path, cfg, used, log)
                except Exception as err:
                    failed += 1
                    output.print_md(u"**LỖI** - {} : {}".format(name, err))
                    output.print_html(u"<pre>{}</pre>".format(
                        traceback.format_exc().replace('<', '&lt;')))
                    continue
                if state == 'ok':
                    done += 1
                    output.print_md(u"OK - {} -> {}".format(name, message))
                elif state == 'skip':
                    skipped += 1
                    output.print_md(u"Bỏ qua - {} ({})".format(name, message))
                else:
                    failed += 1
                    output.print_md(u"**LỖI** - {} : {}".format(name, message))

    output.print_md(u"### Xong: {} thành công, {} bỏ qua, {} lỗi".format(
        done, skipped, failed))
    if SILENCER.seen:
        output.print_md(u"Hộp thoại Revit đã được tự trả lời OK: {}".format(
            u", ".join(x or u"(không tên)" for x in SILENCER.seen)))
    forms.alert(u"Xong!\n\nThành công: {}\nBỏ qua: {}\nLỗi: {}".format(
        done, skipped, failed), title=u"Batch Export IFC")


if not available_versions():
    forms.alert(u"Bản Revit này không hỗ trợ IFCVersion nào mà tool biết.",
                title=u"Batch Export IFC", exitscript=True)

window = BatchExportWindow(script.get_bundle_file('ui.xaml'))
window.show_dialog()
if window.pending:
    run_batch(*window.pending)
