# -*- coding: utf-8 -*-
"""Bulk-edit phases of editable selected elements and group members."""
__title__ = "Bulk\nPhase"
__doc__ = u"Sửa phase của vùng chọn hỗn hợp và thành viên group. Tự bỏ qua đối tượng không sửa được; báo ID, Category, lý do và cho chọn lại đối tượng lỗi."

from pyrevit import DB, forms, revit, script
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException
from phase_logic import collect_members, plan_phases
from selection_logic import expand_selection, classify_targets
from System.Collections.Generic import List


def id_value(element_id):
    try:
        return element_id.Value
    except AttributeError:
        return element_id.IntegerValue


def set_phases(element, created_id, demolished_id, invalid_id):
    """Clear demolition before moving creation to avoid transient invalid pairs."""
    old_created = id_value(element.CreatedPhaseId)
    old_demolished = id_value(element.DemolishedPhaseId)
    created = id_value(created_id)
    demolished = id_value(demolished_id)
    invalid = id_value(invalid_id)
    if old_created == created and old_demolished == demolished:
        return False
    cleared = old_created != created and old_demolished != demolished and old_demolished != invalid
    if cleared:
        element.DemolishedPhaseId = invalid_id
    if old_created != created:
        element.CreatedPhaseId = created_id
    if demolished != (invalid if cleared else old_demolished):
        element.DemolishedPhaseId = demolished_id
    return True


class ElementFilter(ISelectionFilter):
    def AllowElement(self, element):
        return element is not None and not isinstance(element, DB.ElementType)

    def AllowReference(self, reference, point):
        return False


class SafeFailures(DB.IFailuresPreprocessor):
    """Never suppress group consistency warnings or let Revit ungroup elements."""
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, accessor):
        failures = list(accessor.GetFailureMessages())
        if failures:
            for failure in failures:
                self.messages.append(failure.GetDescriptionText())
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def choose_phase(phases, title, allow_none=False):
    choices = [u"Giữ nguyên"]
    mapping = {choices[0]: None}
    if allow_none:
        choices.append(u"Không phá dỡ (None)")
        mapping[choices[-1]] = id_value(DB.ElementId.InvalidElementId)
    for index, phase in enumerate(phases):
        label = u"{0}. {1}".format(index + 1, phase.Name)
        choices.append(label)
        mapping[label] = id_value(phase.Id)
    selected = forms.SelectFromList.show(choices, title=title, multiselect=False, button_name=u"Chọn", width=500)
    if selected is None:
        script.exit()
    return mapping[selected]


class BatchVerificationError(Exception):
    pass


def verify_phase(element, created, demolished):
    if not element.IsValidObject or id_value(element.CreatedPhaseId) != id_value(created) or id_value(element.DemolishedPhaseId) != id_value(demolished):
        raise ValueError(u"Revit không giữ phase yêu cầu")


def apply_one(doc, element, created, demolished, invalid):
    transaction = DB.Transaction(doc, "BVP - Bulk Phase {0}".format(id_value(element.Id)))
    failures = SafeFailures()
    try:
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        set_phases(element, created, demolished, invalid)
        doc.Regenerate()
        verify_phase(element, created, demolished)
        status = transaction.Commit()
        if status != DB.TransactionStatus.Committed:
            raise ValueError(u"; ".join(failures.messages) or u"Transaction bị Revit hoàn tác")
        try:
            verify_phase(element, created, demolished)
        except Exception as error:
            raise BatchVerificationError(u"Sai phase sau commit: {0}".format(error))
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        raise
    finally:
        transaction.Dispose()


def description(element):
    try:
        category = element.Category.Name if element.Category else u"Không Category"
    except Exception:
        category = u"Không Category"
    try:
        name = element.Name or u""
    except Exception:
        name = element.GetType().Name
    return category, name


def report_skipped(output, uidoc, skipped):
    if not skipped:
        return
    output.print_md(u"### Đối tượng không sửa được")
    for element, reason in skipped:
        category, name = description(element)
        # linkify generates a Revit select/show hyperlink; do not embed user data as markdown.
        output.print_md(output.linkify(element.Id))
        print(u"ID {0} | {1} | {2} | {3}".format(id_value(element.Id), category, name, reason))
    if forms.alert(u"Có {0} đối tượng bị bỏ qua/lỗi. Chọn lại các đối tượng này trong model?".format(len(skipped)), yes=True, no=True):
        ids = List[DB.ElementId]()
        seen = set()
        for element, reason in skipped:
            if element.IsValidObject and id_value(element.Id) not in seen:
                seen.add(id_value(element.Id))
                ids.Add(element.Id)
        uidoc.Selection.SetElementIds(ids)


def main():
    doc = revit.doc
    uidoc = revit.uidoc
    if doc is None or doc.IsFamilyDocument:
        forms.alert(u"Hãy mở một Revit project để sử dụng tool.", exitscript=True)
    selected = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    if not selected:
        try:
            references = uidoc.Selection.PickObjects(ObjectType.Element, ElementFilter(), u"Chọn các đối tượng hoặc group cần đổi phase, rồi bấm Finish.")
        except OperationCanceledException:
            return
        selected = [doc.GetElement(r.ElementId) for r in references]
    if not selected:
        return
    output = script.get_output()
    elements = []
    expansion_errors = []
    seen = set()
    # A damaged group must not prevent processing other selected elements.
    for selected_element in selected:
        if selected_element is None:
            continue
        try:
            expanded = expand_selection([selected_element], doc.GetElement, lambda e: isinstance(e, DB.Group), lambda e: id_value(e.Id), collect_members)
        except Exception as error:
            expansion_errors.append((selected_element, u"Không đọc được thành viên group: {0}".format(error)))
            continue
        for element in expanded:
            key = id_value(element.Id)
            if key not in seen:
                seen.add(key)
                elements.append(element)
    phases = list(doc.Phases)
    phase_ids = [id_value(p.Id) for p in phases]
    phase_map = dict((id_value(p.Id), p.Id) for p in phases)
    invalid_id = DB.ElementId.InvalidElementId
    invalid = id_value(invalid_id)
    phase_map[invalid] = invalid_id
    requested_created = choose_phase(phases, u"Bulk Phase - Phase Created")
    requested_demolished = choose_phase(phases, u"Bulk Phase - Phase Demolished", True)
    if requested_created is None and requested_demolished is None:
        forms.alert(u"Cả hai phase đều giữ nguyên; không có thay đổi.")
        return
    plans, skipped, unchanged = classify_targets(elements, requested_created, requested_demolished, phase_ids, invalid, plan_phases, lambda e: id_value(e.Id))
    skipped = expansion_errors + skipped
    if not plans:
        forms.alert(u"Không có đối tượng cần sửa. {0} đã đúng phase; {1} bị bỏ qua.".format(len(unchanged), len(skipped)))
        report_skipped(output, uidoc, skipped)
        return
    if not forms.alert(u"Đã kiểm tra {0} đối tượng (gồm thành viên group).\nCần đổi: {1} | Đã đúng: {2} | Không sửa được: {3}.\n\nMỗi đối tượng được thử riêng; lỗi sẽ được hoàn tác và đối tượng khác tiếp tục. Không ungroup/regroup.\nNên lưu model trước khi chạy. Tiếp tục?".format(len(elements), len(plans), len(unchanged), len(skipped)), yes=True, no=True):
        return
    changed = []
    batch = DB.TransactionGroup(doc, "BVP - Bulk Phase")
    batch.Start()
    try:
        with forms.ProgressBar(title=u"Bulk Phase {value}/{max_value}", cancellable=True) as progress:
            for index, (element, created, demolished) in enumerate(plans):
                if progress.cancelled:
                    raise BatchVerificationError(u"Đã hủy; hoàn tác toàn bộ lượt chạy.")
                progress.update_progress(index + 1, len(plans))
                try:
                    # Earlier edits can alter a host/dependent element's phase; verify live state.
                    if id_value(element.CreatedPhaseId) == created and id_value(element.DemolishedPhaseId) == demolished:
                        unchanged.append(element)
                        continue
                    apply_one(doc, element, phase_map[created], phase_map[demolished], invalid_id)
                    changed.append((element, created, demolished))
                except BatchVerificationError:
                    raise
                except Exception as error:
                    skipped.append((element, u"Revit từ chối: {0}".format(error)))
        # Later edits must not invalidate earlier successes (host/dependent propagation).
        for element, created, demolished in changed:
            try:
                verify_phase(element, phase_map[created], phase_map[demolished])
            except Exception as error:
                raise BatchVerificationError(u"Đối tượng {0} đổi phase ngoài dự kiến; hoàn tác toàn bộ: {1}".format(id_value(element.Id), error))
        if batch.Assimilate() != DB.TransactionStatus.Committed:
            raise BatchVerificationError(u"Không thể hoàn tất TransactionGroup.")
    except Exception as error:
        if batch.GetStatus() == DB.TransactionStatus.Started:
            batch.RollBack()
        forms.alert(u"Không lưu thay đổi của lượt chạy: {0}".format(error))
        return
    finally:
        batch.Dispose()
    output.print_md(u"## Bulk Phase - kết quả")
    print(u"Đã sửa: {0} | Đã đúng phase: {1} | Bỏ qua/lỗi: {2}".format(len(changed), len(unchanged), len(skipped)))
    forms.alert(u"Đã sửa {0} đối tượng.\n{1} đã đúng phase; {2} bị bỏ qua/lỗi.\nXem ID, Category và lý do trong Output. Undo bằng một lần Ctrl+Z.".format(len(changed), len(unchanged), len(skipped)))
    report_skipped(output, uidoc, skipped)


if __name__ == "__main__":
    main()
