# -*- coding: utf-8 -*-
"""Pure-python phase helpers for GroupPhase tool.

IronPython 2.7 compatible: no annotations, no f-strings, no Revit imports.
Element/ID handling is delegated through injected accessor functions.
"""


def plan_phases(current_created, current_demolished,
                requested_created, requested_demolished,
                phase_ids, invalid_id):
    created = current_created
    if requested_created is not None:
        created = requested_created
    demolished = current_demolished
    if requested_demolished is not None:
        demolished = requested_demolished
    if created not in phase_ids:
        raise ValueError('created phase id %s not in phase list' % created)
    if demolished != invalid_id:
        if demolished not in phase_ids:
            raise ValueError(
                'demolished phase id %s not in phase list' % demolished)
        if phase_ids.index(demolished) < phase_ids.index(created):
            raise ValueError(
                'demolished phase %s must come after created phase %s'
                % (demolished, created))
    return (created, demolished)


def collect_members(group, get_element, is_group, get_id):
    result = []
    visited = set()
    visited.add(get_id(group))
    _collect_into(group, get_element, is_group, get_id, result, visited)
    return result


def _collect_into(group, get_element, is_group, get_id, result, visited):
    for member_id in group.GetMemberIds():
        element = get_element(member_id)
        if element is None:
            raise ValueError('group member %s could not be resolved' % member_id)
        element_id = get_id(element)
        if element_id in visited:
            continue
        visited.add(element_id)
        result.append(element)
        if is_group(element):
            _collect_into(element, get_element, is_group, get_id, result,
                          visited)
