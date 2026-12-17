# -*- coding: utf-8 -*-
"""Batch upgrade Revit files (.rvt, .rfa, .rte) to the active Revit version.

Author: WeBIM
Context: zero-doc (Runs with or without an active document)
"""

__title__ = "Batch\nUpgrade"
__author__ = "WeBIM"
__context__ = 'zero-doc'
__doc__ = u"""Nâng cấp hàng loạt file Revit (.rvt, .rfa, .rte) lên phiên bản Revit đang chạy.

Mỗi file được mở ngầm (background mode), tự động nâng cấp sang phiên bản Revit hiện tại,
Audit kiểm tra sửa lỗi cấu trúc, Compact nén file và lưu lại.

Tool chạy được ngay cả khi không mở project nào (zero-doc) nên bạn có thể bật Revit lên
và nâng cấp ngay mà không cần tải model nặng vào giao diện.
"""

import os
import re
import sys
import time
import traceback
from contextlib import contextmanager

try:
    unicode
except NameError:
    unicode = str

try:
    import clr
    clr.AddReference('RevitAPI')
    clr.AddReference('RevitAPIUI')
    from Autodesk.Revit.DB import (
        BasicFileInfo,
        DetachFromCentralOption,
        FailureProcessingResult,
        ModelPathUtils,
        OpenOptions,
        SaveAsOptions,
        SaveOptions,
        WorksharingSaveAsOptions,
        WorksetConfiguration,
        WorksetConfigurationOption
    )
    from Autodesk.Revit.DB.Events import FailuresProcessingEventArgs
    from Autodesk.Revit.UI.Events import DialogBoxShowingEventArgs, TaskDialogShowingEventArgs
    from Autodesk.Revit.UI import TaskDialogResult
    from System import EventHandler
    from pyrevit import forms, script
except Exception as err:
    sys.stdout.write("Error importing libraries:\n" + str(err) + "\n")
    sys.stdout.flush()
    raise

output = script.get_output()
config = script.get_config()
uiapp = __revit__                                          # noqa: F821
app = uiapp.Application

CURRENT_REVIT_VERSION = unicode(app.VersionNumber or u'')
CURRENT_REVIT_NAME = unicode(app.VersionName or (u"Revit " + CURRENT_REVIT_VERSION))
try:
    CURRENT_REVIT_YEAR = int(CURRENT_REVIT_VERSION)
except Exception:
    CURRENT_REVIT_YEAR = 0

SUPPORTED_EXTENSIONS = ('.rvt', '.rfa', '.rte')


# ----------------------------------------------------------- Đọc thông tin file --
def extract_file_info(path):
    """Đọc phiên bản và workshared mà không cần mở file qua BasicFileInfo."""
    try:
        size_mb = os.path.getsize(path) / (1024.0 * 1024.0)
    except Exception:
        size_mb = 0.0

    try:
        info = BasicFileInfo.Extract(path)
    except Exception:
        return u"Không rõ", None, False, size_mb

    try:
        if getattr(info, 'IsSavedInCurrentVersion', False):
            is_ws = bool(getattr(info, 'IsWorkshared', False))
            return CURRENT_REVIT_VERSION, CURRENT_REVIT_YEAR, is_ws, size_mb
    except Exception:
        pass

    raw_ver = u""
    for attr in ('SavedInVersion', 'Format'):
        try:
            val = getattr(info, attr)
            if val:
                raw_ver = unicode(val)
                break
        except Exception:
            continue

    m = re.search(r'20\d\d', raw_ver)
    if m:
        year_int = int(m.group(0))
        ver_str = unicode(year_int)
    else:
        ver_clean = raw_ver.replace(u'Autodesk Revit ', u'').strip()
        ver_str = ver_clean if ver_clean else u"Không rõ"
        year_int = None

    try:
        is_ws = bool(info.IsWorkshared)
    except Exception:
        is_ws = False

    return ver_str, year_int, is_ws, size_mb


def pick_folder(title):
    """Hỗ trợ chọn thư mục an toàn trên các phiên bản pyRevit."""
    try:
        return forms.pick_folder(title=title)
    except TypeError:
        return forms.pick_folder()


def scan_folder(folder, recursive):
    """Quét toàn bộ file Revit trong thư mục, tự động bỏ qua file backup .0001."""
    found = []
    for root, dirs, files in os.walk(folder):
        for name in files:
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            stem = os.path.splitext(name)[0]
            tail = os.path.splitext(stem)[1][1:]
            if len(tail) == 4 and tail.isdigit():          # file backup của Revit
                continue
            found.append(os.path.join(root, name))
        if not recursive:
            break
    return sorted(found)


def find_backups_for_file(file_path):
    """Tìm các file backup dạng <name>.0001.rvt trong cùng thư mục."""
    folder = os.path.dirname(file_path)
    base_name = os.path.splitext(os.path.basename(file_path))[0]
    ext = os.path.splitext(file_path)[1].lower()
    if not os.path.isdir(folder):
        return set()
    backups = set()
    prefix = base_name + u"."
    try:
        for f in os.listdir(folder):
            if f.lower().startswith(prefix.lower()) and f.lower().endswith(ext):
                tail = f[len(prefix):-len(ext)]
                if len(tail) == 4 and tail.isdigit():
                    backups.add(os.path.normcase(os.path.join(folder, f)))
    except Exception:
        pass
    return backups


# ------------------------------------------------------------------ Dòng UI --
class FileRow(forms.Reactive):
    """Model hiển thị một file trong bảng DataGrid WPF."""

    def __init__(self, path):
        forms.Reactive.__init__(self)
        self._path = path
        self._name = os.path.basename(path)
        self._folder = os.path.dirname(path)
        ext = os.path.splitext(path)[1].lower()
        self._ext = ext.replace('.', '').upper()

        ver_str, year_int, is_ws, size_mb = extract_file_info(path)
        self._version = ver_str
        self._year_int = year_int
        self._workshared = u"Có" if is_ws else u"Không"
        self._is_workshared_bool = is_ws
        self._size_str = u"{:.1f} MB".format(size_mb) if size_mb > 0 else u"-"

        if year_int is not None and CURRENT_REVIT_YEAR > 0:
            if year_int < CURRENT_REVIT_YEAR:
                self._status_text = u"Sẵn sàng (-> {})".format(CURRENT_REVIT_VERSION)
            elif year_int == CURRENT_REVIT_YEAR:
                self._status_text = u"Đã là " + CURRENT_REVIT_VERSION
            else:
                self._status_text = u"File mới hơn (" + ver_str + u")"
        else:
            self._status_text = u"Sẵn sàng"

    @property
    def path(self):
        return self._path

    @property
    def name(self):
        return self._name

    @property
    def folder(self):
        return self._folder

    @property
    def ext(self):
        return self._ext

    @property
    def version(self):
        return self._version

    @property
    def year_int(self):
        return self._year_int

    @property
    def status_text(self):
        return self._status_text

    @property
    def workshared(self):
        return self._workshared

    @property
    def is_workshared_bool(self):
        return self._is_workshared_bool

    @property
    def size_str(self):
        return self._size_str


# ------------------------------------------------------ Xử lý hộp thoại / lỗi --
class DialogSilencer(object):
    """Tự động đóng và trả lời OK/Close các hộp thoại để không làm nghẽn tiến trình."""

    def __init__(self):
        self._dialog = EventHandler[DialogBoxShowingEventArgs](self._on_dialog)
        self._failure = EventHandler[FailuresProcessingEventArgs](self._on_failure)
        self._active = False
        self.auto_answer = True
        self.seen = []

    def _on_dialog(self, sender, args):
        if not self._active or not self.auto_answer:
            return
        try:
            dialog_id = unicode(getattr(args, 'DialogId', u'') or u'')
        except Exception:
            dialog_id = u'?'
        if dialog_id and dialog_id not in self.seen:
            self.seen.append(dialog_id)

        if isinstance(args, TaskDialogShowingEventArgs):
            # Mã kết quả phổ biến: 1001 (TaskDialogResult.Ok), 1 (IDOK), 6 (Yes), 8 (Close)
            for code in (1001, 1, 6, 8):
                try:
                    args.OverrideResult(code)
                    return
                except Exception:
                    pass
        else:
            try:
                args.OverrideResult(1)                      # IDOK Win32
            except Exception:
                pass

    def _on_failure(self, sender, args):
        if not self._active:
            return
        try:
            accessor = args.GetFailuresAccessor()
            accessor.DeleteAllWarnings()
            args.SetProcessingResult(FailureProcessingResult.Continue)
        except Exception:
            pass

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


# ------------------------------------------------------------- Logic nâng cấp --
def upgrade_single_file(source_path, target_path, cfg, log):
    """Mở ngầm 1 file Revit, nâng cấp lên phiên bản hiện tại và lưu lại."""
    name = os.path.basename(source_path)
    ext = os.path.splitext(source_path)[1].lower()

    ver_str, year_int, is_ws, _ = extract_file_info(source_path)

    # 1. Kiểm tra nếu file từ phiên bản tương lai
    if year_int and CURRENT_REVIT_YEAR and year_int > CURRENT_REVIT_YEAR:
        return 'skip', u"File Revit {} mới hơn Revit hiện tại ({}) - không thể mở".format(
            ver_str, CURRENT_REVIT_VERSION)

    # 2. Kiểm tra nếu file đã ở phiên bản hiện tại
    if cfg['skip_same'] and year_int and CURRENT_REVIT_YEAR and year_int == CURRENT_REVIT_YEAR:
        return 'skip', u"File đã ở phiên bản Revit {}".format(CURRENT_REVIT_VERSION)

    # 3. Tạo thư mục đích nếu cần
    target_dir = os.path.dirname(target_path)
    if not os.path.isdir(target_dir):
        try:
            os.makedirs(target_dir)
        except Exception as dir_err:
            return 'fail', u"Không thể tạo thư mục đích: {}".format(dir_err)

    # Ghi nhận các file backup đã có trước đó
    pre_backups = find_backups_for_file(target_path) if cfg['delete_backups'] else set()

    # 4. Thiết lập OpenOptions
    open_opts = OpenOptions()
    open_opts.Audit = cfg['audit']

    if is_ws and ext == '.rvt':
        open_opts.DetachFromCentralOption = DetachFromCentralOption.DetachAndPreserveWorksets
        try:
            ws_config = WorksetConfiguration(WorksetConfigurationOption.OpenAllWorksets)
            open_opts.SetOpenWorksetsConfiguration(ws_config)
        except Exception:
            pass

    # 5. Mở Document
    model_path = ModelPathUtils.ConvertUserVisiblePathToModelPath(source_path)
    doc = None
    try:
        doc = app.OpenDocumentFile(model_path, open_opts)
    except Exception as open_err:
        return 'fail', u"Lỗi khi mở file: {}".format(open_err)

    if not doc:
        return 'fail', u"Revit không thể tạo Document đối tượng."

    # 6. Lưu file
    try:
        is_same_file = bool(doc.PathName and os.path.normcase(os.path.abspath(target_path)) == os.path.normcase(os.path.abspath(doc.PathName)))

        if is_same_file:
            # Ghi đè file đang mở (file không workshared, mở trực tiếp)
            save_opts = SaveOptions()
            save_opts.Compact = cfg['compact']
            doc.Save(save_opts)
        else:
            # Lưu sang vị trí mới hoặc lưu file workshared vừa detach
            save_as_opts = SaveAsOptions()
            save_as_opts.OverwriteExistingFile = True
            save_as_opts.Compact = cfg['compact']
            save_as_opts.MaximumBackups = max(int(cfg['max_backups']), 1)

            if doc.IsWorkshared and cfg['workshared_central']:
                ws_save_opts = WorksharingSaveAsOptions()
                ws_save_opts.SaveAsCentral = True
                save_as_opts.SetWorksharingSaveAsOptions(ws_save_opts)

            target_model_path = ModelPathUtils.ConvertUserVisiblePathToModelPath(target_path)
            doc.SaveAs(target_model_path, save_as_opts)
    except Exception as save_err:
        return 'fail', u"Lỗi khi lưu file: {}".format(save_err)
    finally:
        try:
            doc.Close(False)
        except Exception:
            pass

    # 7. Tự động dọn dẹp các file backup mới sinh ra (.0001.rvt)
    if cfg['delete_backups']:
        try:
            time.sleep(0.2)
            post_backups = find_backups_for_file(target_path)
            new_backups = post_backups - pre_backups
            for b in new_backups:
                try:
                    os.remove(b)
                except Exception:
                    pass
        except Exception:
            pass

    if not os.path.isfile(target_path):
        return 'fail', u"Không tìm thấy file sau khi lưu."

    try:
        new_size = os.path.getsize(target_path) / (1024.0 * 1024.0)
        size_info = u" ({:.1f} MB)".format(new_size)
    except Exception:
        size_info = u""

    return 'ok', u"Nâng cấp thành công lên Revit {}{}".format(CURRENT_REVIT_VERSION, size_info)


# ---------------------------------------------------------------- Cửa sổ UI --
class BatchUpgradeWindow(forms.WPFWindow):

    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)
        self.rows = []
        self.pending = None

        self.txt_revit_ver.Text = u"Revit: " + CURRENT_REVIT_NAME
        self.load_settings()
        self.refresh()

    def load_settings(self):
        self.opt_audit.IsChecked = config.get_option('audit', True)
        self.opt_compact.IsChecked = config.get_option('compact', True)
        self.opt_skip_same.IsChecked = config.get_option('skip_same', True)
        self.opt_delete_backups.IsChecked = config.get_option('delete_backups', True)
        self.opt_auto_answer.IsChecked = config.get_option('auto_answer', True)
        self.opt_workshared_central.IsChecked = config.get_option('workshared_central', True)
        self.keep_subfolders.IsChecked = config.get_option('keep_subfolders', True)
        self.txt_max_backups.Text = unicode(config.get_option('max_backups', 1))

        out_folder = config.get_option('out_folder', '')
        if out_folder:
            self.out_path.Text = out_folder
            self.out_custom.IsChecked = True
        else:
            self.out_overwrite.IsChecked = True

    def save_settings(self, cfg):
        config.audit = cfg['audit']
        config.compact = cfg['compact']
        config.skip_same = cfg['skip_same']
        config.delete_backups = cfg['delete_backups']
        config.auto_answer = cfg['auto_answer']
        config.workshared_central = cfg['workshared_central']
        config.keep_subfolders = cfg['keep_subfolders']
        config.max_backups = cfg['max_backups']
        config.out_folder = cfg['out_folder'] or ''
        script.save_config()

    def refresh(self):
        self.grid.ItemsSource = None
        self.grid.ItemsSource = self.rows
        ready_count = sum(1 for r in self.rows if r.year_int and CURRENT_REVIT_YEAR and r.year_int < CURRENT_REVIT_YEAR)
        same_count = sum(1 for r in self.rows if r.year_int and CURRENT_REVIT_YEAR and r.year_int == CURRENT_REVIT_YEAR)
        self.status.Text = u"Tổng: {} file ({} cần nâng cấp, {} đã đúng version)".format(
            len(self.rows), ready_count, same_count)

    def add_paths(self, paths):
        known = set(os.path.normcase(row.path) for row in self.rows)
        added = 0
        for path in paths:
            key = os.path.normcase(path)
            if key in known or not os.path.isfile(path):
                continue
            ext = os.path.splitext(path)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            known.add(key)
            self.rows.append(FileRow(path))
            added += 1
        self.refresh()

    def add_files(self, sender, args):
        paths = forms.pick_file(
            files_filter='Tất cả file Revit (*.rvt;*.rfa;*.rte)|*.rvt;*.rfa;*.rte|Dự án Revit (*.rvt)|*.rvt|Family Revit (*.rfa)|*.rfa|Template Revit (*.rte)|*.rte',
            multi_file=True
        )
        if paths:
            self.add_paths(list(paths))

    def add_folder(self, sender, args):
        folder = pick_folder(u"Chọn thư mục chứa file Revit")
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

    def output_mode_changed(self, sender, args):
        if self.out_custom.IsChecked and not self.out_path.Text:
            self.pick_output(sender, args)

    def pick_output(self, sender, args):
        folder = pick_folder(u"Chọn thư mục lưu file sau nâng cấp")
        if folder:
            self.out_path.Text = folder
            self.out_custom.IsChecked = True
        elif not self.out_path.Text:
            self.out_overwrite.IsChecked = True

    def close_window(self, sender, args):
        self.Close()

    def collect_config(self):
        out_folder = None
        out_mode = 'overwrite'
        if self.out_custom.IsChecked:
            out_mode = 'custom'
            out_folder = (self.out_path.Text or '').strip()
            if not out_folder:
                forms.alert(u"Vui lòng chọn thư mục lưu file mới.", title=u"Batch Upgrade")
                return None

        try:
            max_backups = int(self.txt_max_backups.Text.strip())
            if max_backups < 1:
                max_backups = 1
        except Exception:
            max_backups = 1

        return {
            'out_mode': out_mode,
            'out_folder': out_folder,
            'keep_subfolders': bool(self.keep_subfolders.IsChecked),
            'audit': bool(self.opt_audit.IsChecked),
            'compact': bool(self.opt_compact.IsChecked),
            'skip_same': bool(self.opt_skip_same.IsChecked),
            'delete_backups': bool(self.opt_delete_backups.IsChecked),
            'auto_answer': bool(self.opt_auto_answer.IsChecked),
            'workshared_central': bool(self.opt_workshared_central.IsChecked),
            'max_backups': max_backups,
        }

    def run_upgrade(self, sender, args):
        if not self.rows:
            forms.alert(u"Chưa có file nào trong danh sách.", title=u"Batch Upgrade")
            return

        cfg = self.collect_config()
        if cfg is None:
            return

        self.save_settings(cfg)
        self.pending = ([row.path for row in self.rows], cfg)
        self.Close()


# ----------------------------------------------------------- Thực thi nâng cấp --
def find_common_root(paths):
    """Tìm thư mục gốc chung nhỏ nhất của danh sách file."""
    if not paths:
        return ""
    try:
        common = os.path.commonprefix([os.path.dirname(os.path.abspath(p)) for p in paths])
        if os.path.isdir(common):
            return common
        return os.path.dirname(common)
    except Exception:
        return ""


def run_batch(paths, cfg):
    output.set_width(1100)
    output.print_md(u"# Batch Upgrade Revit Files")
    output.print_md(u"Phiên bản đích: **{}** ({})".format(CURRENT_REVIT_VERSION, CURRENT_REVIT_NAME))
    output.print_md(u"Chế độ lưu: **{}**".format(
        u"Ghi đè file gốc" if cfg['out_mode'] == 'overwrite' else (u"Lưu sang: " + cfg['out_folder'])))
    output.print_md(u"Tùy chọn: Audit: **{}** | Compact: **{}** | Xóa backup: **{}** | Bỏ qua file cùng ver: **{}**".format(
        cfg['audit'], cfg['compact'], cfg['delete_backups'], cfg['skip_same']))
    output.print_md(u"---")

    common_root = find_common_root(paths) if cfg['out_mode'] == 'custom' else ""

    done, skipped, failed = 0, 0, 0
    start_time = time.time()

    SILENCER.auto_answer = cfg['auto_answer']

    with SILENCER:
        with forms.ProgressBar(title=u"Nâng cấp Revit: {value}/{max_value}", cancellable=True) as progress:
            for index, path in enumerate(paths, 1):
                if progress.cancelled:
                    output.print_md(u"> **Người dùng đã bấm dừng tiến trình.**")
                    break

                progress.update_progress(index, len(paths))
                name = os.path.basename(path)

                # Tính đường dẫn lưu đích
                if cfg['out_mode'] == 'overwrite':
                    target_path = path
                else:
                    if cfg['keep_subfolders'] and common_root and path.lower().startswith(common_root.lower()):
                        rel_dir = os.path.dirname(os.path.relpath(path, common_root))
                        dest_dir = os.path.join(cfg['out_folder'], rel_dir)
                    else:
                        dest_dir = cfg['out_folder']
                    target_path = os.path.join(dest_dir, name)

                def log(msg, _name=name):
                    output.print_md(u"... **{}**: {}".format(_name, msg))

                try:
                    state, msg = upgrade_single_file(path, target_path, cfg, log)
                except Exception as err:
                    failed += 1
                    output.print_md(u":cross_mark: **LỖI** - `{}`: {}".format(name, err))
                    output.print_html(u"<pre>{}</pre>".format(
                        traceback.format_exc().replace('<', '&lt;')))
                    continue

                if state == 'ok':
                    done += 1
                    output.print_md(u":check_mark_button: **OK** - `{}` -> {}".format(name, msg))
                elif state == 'skip':
                    skipped += 1
                    output.print_md(u":warning: **BỎ QUA** - `{}` ({})".format(name, msg))
                else:
                    failed += 1
                    output.print_md(u":cross_mark: **LỖI** - `{}`: {}".format(name, msg))

    elapsed = time.time() - start_time
    minutes = int(elapsed // 60)
    seconds = int(elapsed % 60)

    output.print_md(u"---")
    output.print_md(u"### KẾT QUẢ TỔNG KẾT")
    output.print_md(u"- **Thành công:** {} file".format(done))
    output.print_md(u"- **Bỏ qua:** {} file".format(skipped))
    output.print_md(u"- **Thất bại/Lỗi:** {} file".format(failed))
    output.print_md(u"- **Thời gian xử lý:** {} phút {} giây".format(minutes, seconds))

    if SILENCER.seen:
        output.print_md(u"- **Hộp thoại Revit đã tự động trả lời:** {}".format(
            u", ".join(x or u"(không tên)" for x in SILENCER.seen)))

    forms.alert(
        u"Nâng cấp hoàn tất!\n\n"
        u"- Thành công: {} file\n"
        u"- Bỏ qua: {} file\n"
        u"- Thất bại: {} file\n"
        u"- Thời gian: {}m {}s".format(done, skipped, failed, minutes, seconds),
        title=u"Batch Upgrade Revit"
    )


# ------------------------------------------------------------- Điểm khởi chạy --
if not CURRENT_REVIT_VERSION:
    forms.alert(u"Không phát hiện phiên bản Revit đang chạy.", title=u"Batch Upgrade", exitscript=True)

window = BatchUpgradeWindow(script.get_bundle_file('ui.xaml'))
window.show_dialog()
if window.pending:
    run_batch(*window.pending)
