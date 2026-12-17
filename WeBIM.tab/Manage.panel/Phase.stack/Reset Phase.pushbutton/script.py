# -*- coding: utf-8 -*-
"""Reset Phase Filters in selected Revit projects to Revit's 6 default filters."""
__title__ = "Reset Phase"
__author__ = "WeBIM"
__context__ = "zero-doc"

import os
import shutil
from datetime import datetime
from pyrevit import DB, forms, script

try:
    STRING_TYPES = (basestring,)
    to_text = unicode
except NameError:
    STRING_TYPES = (str,)
    to_text = str

STATUSES = (
    DB.ElementOnPhaseStatus.New,
    DB.ElementOnPhaseStatus.Existing,
    DB.ElementOnPhaseStatus.Demolished,
    DB.ElementOnPhaseStatus.Temporary,
)

BY_CATEGORY = DB.PhaseStatusPresentation.ShowByCategory
OVERRIDDEN = DB.PhaseStatusPresentation.ShowOverriden
NOT_DISPLAYED = DB.PhaseStatusPresentation.DontShow

# Bo 6 Phase Filters mac dinh chuan cua Revit theo thu tu:
# (New, Existing, Demolished, Temporary)
DEFAULT_FILTERS = (
    ("Show All", (BY_CATEGORY, OVERRIDDEN, OVERRIDDEN, OVERRIDDEN)),
    ("Show Complete", (BY_CATEGORY, BY_CATEGORY, NOT_DISPLAYED, NOT_DISPLAYED)),
    ("Show Demo + New", (BY_CATEGORY, NOT_DISPLAYED, OVERRIDDEN, NOT_DISPLAYED)),
    ("Show New", (BY_CATEGORY, NOT_DISPLAYED, NOT_DISPLAYED, NOT_DISPLAYED)),
    ("Show Previous + Demo", (NOT_DISPLAYED, OVERRIDDEN, OVERRIDDEN, NOT_DISPLAYED)),
    ("Show Previous + New", (BY_CATEGORY, OVERRIDDEN, NOT_DISPLAYED, NOT_DISPLAYED)),
)

DEFAULT_MAP = dict((name.lower(), (name, pres)) for name, pres in DEFAULT_FILTERS)

OPT_DELETE_EXTRA = u"Xoa het Phase Filter thua (chuyen view dang dung ve Show All)"
OPT_KEEP_EXTRA = u"Giu Phase Filter thua khong trung ten cac Phase Filter mac dinh"

MODE_OPEN = u"File dang mo"
MODE_DISK = u"Chon nhieu file RVT tren o dia"


def eid_val(element_id):
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


def path_key(path):
    return os.path.normcase(os.path.abspath(path)) if path else None


def filters(document):
    return list(DB.FilteredElementCollector(document).OfClass(DB.PhaseFilter))


class Target(forms.TemplateListItem):
    @property
    def name(self):
        return u"{} | {}".format(self.item.Title,
                                 self.item.PathName or u"Chua luu")


class RollbackFailures(DB.IFailuresPreprocessor):
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, accessor):
        messages = list(accessor.GetFailureMessages())
        if messages:
            self.messages.extend(m.GetDescriptionText() for m in messages)
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def reset_phase_filters(document, delete_extra):
    if document.IsReadOnly or document.IsModifiable:
        raise Exception(u"File chi doc hoac dang co transaction khac.")

    by_lower = dict((f.Name.lower(), f) for f in filters(document))
    created, updated, unchanged, deleted, kept_extra, reassigned_views = 0, 0, 0, 0, 0, 0
    failures = RollbackFailures()
    transaction = DB.Transaction(document, "WeBIM - Reset Phase Filters")
    try:
        if transaction.Start() != DB.TransactionStatus.Started:
            raise Exception("Cannot start transaction.")
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)

        for name, presentations in DEFAULT_FILTERS:
            target = by_lower.get(name.lower())
            if target is None:
                target = DB.PhaseFilter.Create(document, name)
                for status, value in zip(STATUSES, presentations):
                    target.SetPhaseStatusPresentation(status, value)
                created += 1
            else:
                same_name = target.Name == name
                same_pres = all(
                    target.GetPhaseStatusPresentation(status) == value
                    for status, value in zip(STATUSES, presentations)
                )
                if same_name and same_pres:
                    unchanged += 1
                else:
                    if not same_name:
                        target.Name = name
                    for status, value in zip(STATUSES, presentations):
                        target.SetPhaseStatusPresentation(status, value)
                    updated += 1

        current_filters = filters(document)
        extras = [f for f in current_filters if f.Name.lower() not in DEFAULT_MAP]

        if delete_extra:
            if extras:
                show_all = next(
                    (f for f in current_filters if f.Name.lower() == "show all"),
                    None
                )
                if show_all is None:
                    raise Exception(u"Khong tim thay Phase Filter 'Show All'.")
                extra_id_vals = set(eid_val(f.Id) for f in extras)
                for view in DB.FilteredElementCollector(document).OfClass(DB.View):
                    param = view.get_Parameter(DB.BuiltInParameter.VIEW_PHASE_FILTER)
                    if param is not None and not param.IsReadOnly:
                        current_id = param.AsElementId()
                        if current_id is not None and eid_val(current_id) in extra_id_vals:
                            param.Set(show_all.Id)
                            reassigned_views += 1
                for extra in extras:
                    document.Delete(extra.Id)
                    deleted += 1
        else:
            kept_extra = len(extras)

        document.Regenerate()

        after_filters = filters(document)
        for name, presentations in DEFAULT_FILTERS:
            matches = [f for f in after_filters if f.Name == name]
            if len(matches) != 1 or any(
                    matches[0].GetPhaseStatusPresentation(status) != value
                    for status, value in zip(STATUSES, presentations)):
                raise Exception(u"Kiem tra khong khop sau khi reset: {}".format(name))
        if delete_extra:
            remaining_extra = [f for f in after_filters if f.Name.lower() not in DEFAULT_MAP]
            if remaining_extra:
                raise Exception(u"Van con filter thua chua xoa duoc: {}".format(
                    u", ".join(f.Name for f in remaining_extra)))

        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Rollback: {}".format(
                u"; ".join(failures.messages) or u"Transaction khong commit"))

        return created, updated, unchanged, deleted, kept_extra, reassigned_views
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        raise
    finally:
        transaction.Dispose()


def has_changes(result):
    created, updated, _unchanged, deleted, _kept_extra, reassigned_views = result
    return bool(created or updated or deleted or reassigned_views)


def format_result(result, delete_extra):
    created, updated, unchanged, deleted, kept_extra, reassigned_views = result
    if delete_extra:
        return u"Tao {}; sua {}; giu {}; xoa thua {} (chuyen {} view ve Show All)".format(
            created, updated, unchanged, deleted, reassigned_views
        )
    return u"Tao {}; sua {}; giu {}; giu filter thua {}".format(
        created, updated, unchanged, kept_extra
    )


def process_file(app, path, delete_extra):
    document = None
    backup = None
    saved = False
    info = DB.BasicFileInfo.Extract(path)
    try:
        if info.IsWorkshared:
            raise Exception(u"File workshared: hay mo local trong Revit va chon che do file dang mo.")
        if str(app.VersionNumber) not in str(info.Format):
            raise Exception(u"Khac phien ban Revit ({}); khong tu nang cap file.".format(info.Format))
    finally:
        info.Dispose()
    try:
        backup = path + ".resetphasefilters-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".bak"
        with open(path, "rb") as source_stream:
            descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_BINARY)
            with os.fdopen(descriptor, "wb") as backup_stream:
                shutil.copyfileobj(source_stream, backup_stream)
        model_path = DB.ModelPathUtils.ConvertUserVisiblePathToModelPath(path)
        open_options = DB.OpenOptions()
        try:
            document = app.OpenDocumentFile(model_path, open_options)
        finally:
            open_options.Dispose()
        if document.IsFamilyDocument or document.IsLinked or document.IsWorkshared:
            raise Exception(u"Chi ho tro project RVT doc lap.")
        result = reset_phase_filters(document, delete_extra)
        if has_changes(result):
            document.Save()
            saved = True
        return result, backup
    except Exception as error:
        raise Exception(u"{} | Backup: {} | Da luu: {}".format(error, backup or "-", saved))
    finally:
        if document is not None:
            if not document.Close(False):
                raise Exception(u"Khong dong duoc file; hay kiem tra trong Revit. Backup: {}".format(backup))


def main():
    uiapp = __revit__  # noqa: F821
    app = uiapp.Application

    extra_option = forms.CommandSwitchWindow.show(
        [OPT_DELETE_EXTRA, OPT_KEEP_EXTRA],
        message=u"Chon cach xu ly cac Phase Filter thua (ngoai 6 filter mac dinh)"
    )
    if not extra_option:
        return
    delete_extra = extra_option == OPT_DELETE_EXTRA

    mode = forms.CommandSwitchWindow.show(
        [MODE_OPEN, MODE_DISK],
        message=u"Chon loai file RVT can reset Phase Filters"
    )
    if not mode:
        return

    opened = [d for d in app.Documents if not d.IsLinked]
    is_disk = mode == MODE_DISK

    if is_disk:
        picked = forms.pick_file(
            file_ext="rvt",
            multi_file=True,
            title=u"Chon cac file RVT can reset Phase Filters (khong workshared)"
        )
        if not picked:
            return
        if isinstance(picked, STRING_TYPES):
            picked = [picked]
        targets = []
        seen = set()
        open_paths = set(path_key(d.PathName) for d in opened if d.PathName)
        for path in picked:
            key = path_key(path)
            if key not in seen:
                targets.append(path)
                seen.add(key)
        if any(path_key(p) in open_paths for p in targets):
            forms.alert(
                u"Co file dang mo trong Revit nam trong danh sach da chon.\n"
                u"Hay bo file do khoi danh sach o dia, hoac dung che do 'File dang mo'.",
                exitscript=True
            )
    else:
        candidates = [
            Target(d) for d in opened
            if not d.IsFamilyDocument and not d.IsReadOnly
        ]
        if not candidates:
            forms.alert(
                u"Khong co project RVT nao dang mo (hoac tat ca deu la Family / Read-Only).",
                exitscript=True
            )
        targets = forms.SelectFromList.show(
            candidates,
            multiselect=True,
            title=u"Chon project dang mo can reset Phase Filters",
            button_name=u"Reset cac file da chon"
        )
        if not targets:
            return

    default_names = u", ".join(name for name, _ in DEFAULT_FILTERS)
    extra_notice = (
        u"XOA HET cac Phase Filter thua ngoai danh sach mac dinh "
        u"(cac View/View Template dang dung filter bi xoa se chuyen ve 'Show All')."
        if delete_extra else
        u"GIU NGUYEN cac Phase Filter thua khong trung ten mac dinh."
    )
    file_notice = (
        u"File tren o dia: sao luu .bak, reset va luu tung file. "
        u"Bo qua workshared / khac phien ban."
        if is_disk else
        u"File dang mo: chi cap nhat trong Revit, KHONG tu Save/Sync Central."
    )

    if not forms.alert(
            u"Reset Phase Filters ve 6 filter mac dinh cua Revit:\n"
            u"  ({})\n\n"
            u"- So luong file: {}\n"
            u"- Tuy chon filter thua: {}\n"
            u"- Che do file: {}\n\n"
            u"Tiep tuc?".format(
                default_names, len(targets), extra_notice, file_notice),
            yes=True, no=True):
        return

    output = script.get_output()
    rows = []
    with forms.ProgressBar(title=u"Reset Phase Filters {value}/{max_value}", cancellable=True) as progress:
        for index, target in enumerate(targets):
            if progress.cancelled:
                rows.append([u"Con lai", u"DA HUY", u"Chua xu ly", "-"])
                break
            label = target if is_disk else (target.PathName or target.Title)
            try:
                if is_disk:
                    result, backup = process_file(app, target, delete_extra)
                    state = u"DA LUU" if has_changes(result) else u"KHONG DOI"
                else:
                    result = reset_phase_filters(target, delete_extra)
                    backup = "-"
                    state = u"CHUA LUU" if has_changes(result) else u"KHONG DOI"
                rows.append([label, state, format_result(result, delete_extra), backup])
            except Exception as error:
                rows.append([label, u"LOI / BO QUA", to_text(error), "-"])
            progress.update_progress(index + 1, len(targets))

    output.print_table(
        table_data=rows,
        columns=[u"File", u"Trang thai", u"Ket qua", u"Backup"],
        title="Reset Phase Filters"
    )
    forms.alert(
        u"Da ket thuc. Xem bang ket qua tung file trong pyRevit Output.\n"
        u"File dang mo can tu Save / Sync Central."
    )


if __name__ == "__main__":
    main()
