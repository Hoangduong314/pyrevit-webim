# -*- coding: utf-8 -*-
"""Selection and phase eligibility helpers, compatible with IronPython 2.7."""
try:
    text_type = unicode
except NameError:
    text_type = str


def phase_value(value):
    try:
        return value.Value
    except AttributeError:
        try:
            return value.IntegerValue
        except AttributeError:
            return value


def expand_selection(selected, get_element, is_group, get_id, collect_members):
    result = []
    seen = set()
    for element in selected:
        if element is None:
            continue
        candidates = [element]
        if is_group(element):
            candidates.extend(collect_members(element, get_element, is_group, get_id))
        for candidate in candidates:
            key = get_id(candidate)
            if key not in seen:
                seen.add(key)
                result.append(candidate)
    return result


def classify_targets(elements, requested_created, requested_demolished,
                     phase_ids, invalid_id, plan_phases, get_id):
    plans = []
    skipped = []
    unchanged = []
    for element in elements:
        try:
            if not element.HasPhases():
                skipped.append((element, u"Đối tượng không hỗ trợ phase"))
                continue
            if not element.ArePhasesModifiable():
                skipped.append((element, u"Revit không cho phép chỉnh phase của đối tượng này"))
                continue
            old_created = phase_value(element.CreatedPhaseId)
            old_demolished = phase_value(element.DemolishedPhaseId)
            created, demolished = plan_phases(old_created, old_demolished,
                                             requested_created, requested_demolished,
                                             phase_ids, invalid_id)
            if created == old_created and demolished == old_demolished:
                unchanged.append(element)
            else:
                plans.append((element, created, demolished))
        except Exception as error:
            skipped.append((element, text_type(error)))
    return plans, skipped, unchanged
