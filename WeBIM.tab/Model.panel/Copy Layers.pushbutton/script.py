# -*- coding: utf-8 -*-
__title__ = "Copy Layers"
__doc__ = """Creates a new Floor / Ceiling / Roof type whose compound layers
(layer thickness + layer material) are copied from a Wall, Floor, Ceiling or
Roof - either the selected element or a type picked from a list.

Usage:
1. Select one Wall / Floor / Ceiling / Roof in the model.
   (Nothing selected -> pick the source type from the list.)
2. Pick the target category: Floor, Ceiling, Roof or all three.
3. The new type "%SourceTypeName% - Floor/Ceiling/Roof" is created with the
   same layers, the same thicknesses and the same materials."""
import traceback
import clr

clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')

from System.Collections.Generic import List
from Autodesk.Revit.DB import (
    Transaction, ElementId, FilteredElementCollector, Material,
    WallType, FloorType, CeilingType, RoofType, WallKind,
    CompoundStructure, CompoundStructureLayer, MaterialFunctionAssignment,
    Element, BuiltInParameter,
)
from pyrevit import revit, forms

doc = revit.doc
uidoc = revit.uidoc

FT_TO_MM = 304.8
MIN_LAYER_FT = 1.0 / 304.8  # Revit does not accept a layer thinner than 1 mm

# Source categories offered in the list (order = list order)
TYPE_SPECS = [
    (FloorType, 'floor', u'S\u00e0n'),
    (CeilingType, 'ceiling', u'Tr\u1ea7n'),
    (RoofType, 'roof', u'M\u00e1i'),
    (WallType, 'wall', u'T\u01b0\u1eddng'),
]

KIND_CLASS = {
    'floor': FloorType,
    'ceiling': CeilingType,
    'roof': RoofType,
    'wall': WallType,
}

KIND_LABEL = {
    'floor': u'S\u00e0n',
    'ceiling': u'Tr\u1ea7n',
    'roof': u'M\u00e1i',
    'wall': u'T\u01b0\u1eddng',
}

KIND_SUFFIX = {
    'floor': u'Floor',
    'ceiling': u'Ceiling',
    'roof': u'Roof',
}

# (dialog button, target kinds to create)
TARGET_OPTIONS = [
    (u'S\u00e0n (Floor)', ['floor']),
    (u'Tr\u1ea7n (Ceiling)', ['ceiling']),
    (u'M\u00e1i (Roof)', ['roof']),
    (u'C\u1ea3 ba: S\u00e0n + Tr\u1ea7n + M\u00e1i', ['floor', 'ceiling', 'roof']),
]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _id_int(eid):
    try:
        return eid.Value
    except Exception:
        return eid.IntegerValue


def _is_valid_id(eid):
    return eid is not None and _id_int(eid) != -1


def _el_name(el):
    """Safe name for elements AND element types.

    IronPython + Revit quirk: reading ElementType.Name raises
    AttributeError ("Name") because the setter hides the getter, so fall
    back to the Element.Name property getter, then to the 'Type Name' param.
    """
    if el is None:
        return u''
    try:
        nm = el.Name
        if nm:
            return u"{}".format(nm)
    except Exception:
        pass
    try:
        nm = Element.Name.GetValue(el)
        if nm:
            return u"{}".format(nm)
    except Exception:
        pass
    try:
        prm = el.get_Parameter(BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if prm is not None:
            nm = prm.AsString()
            if nm:
                return u"{}".format(nm)
    except Exception:
        pass
    try:
        return u"{}".format(el)
    except Exception:
        return u''


def _kind_of_type(type_el):
    if isinstance(type_el, FloorType):
        return 'floor'
    if isinstance(type_el, CeilingType):
        return 'ceiling'
    if isinstance(type_el, RoofType):
        return 'roof'
    if isinstance(type_el, WallType):
        return 'wall'
    return None


def _cs_layers(type_el):
    """Layers of the type's compound structure, or None when not usable."""
    try:
        cs = type_el.GetCompoundStructure()
        if cs is None:
            return None
        layers = list(cs.GetLayers())
        if not layers:
            return None
        return layers
    except Exception:
        return None


def _is_curtain_wall_type(type_el):
    try:
        return isinstance(type_el, WallType) and type_el.Kind == WallKind.Curtain
    except Exception:
        return False


def source_from_selection():
    """Return (type_el, layers, kind) when exactly 1 usable element is selected."""
    try:
        ids = list(uidoc.Selection.GetElementIds())
    except Exception:
        return None
    if len(ids) != 1:
        return None
    inst = doc.GetElement(ids[0])
    if inst is None:
        return None
    try:
        type_el = doc.GetElement(inst.GetTypeId())
    except Exception:
        return None
    if type_el is None:
        return None
    kind = _kind_of_type(type_el)
    if kind is None:
        return None
    if _is_curtain_wall_type(type_el):
        return None
    layers = _cs_layers(type_el)
    if layers is None:
        return None
    return type_el, layers, kind


def source_entries():
    """All host types in the document that have a usable compound structure."""
    entries = []
    for order, (cls, kind, cat_label) in enumerate(TYPE_SPECS):
        try:
            types = list(FilteredElementCollector(doc).OfClass(cls))
        except Exception:
            continue
        for t in types:
            if _is_curtain_wall_type(t):
                continue
            layers = _cs_layers(t)
            if layers is None:
                continue
            total_mm = sum(_layer_width(l) for l in layers) * FT_TO_MM
            entries.append((order, _el_name(t), cat_label, len(layers), total_mm, t, layers, kind))
    entries.sort(key=lambda e: (e[0], (e[1] or u'').lower()))
    return entries


def _layer_width(lyr):
    try:
        w = lyr.Width
        return float(w or 0.0)
    except Exception:
        return 0.0


def _default_material_id():
    """First material of the document - only used when a layer has no material."""
    try:
        mats = list(FilteredElementCollector(doc).OfClass(Material))
        if mats:
            mats.sort(key=lambda m: _el_name(m).lower())
            return mats[0].Id
    except Exception:
        pass
    return ElementId.InvalidElementId


def _layer_specs(src_layers, target_kind, default_mat_id):
    """Turn source layers into neutral (width, function, material) specs
    valid for the target category."""
    specs = []
    for lyr in src_layers:
        w = _layer_width(lyr)
        if w < 0.0:
            w = 0.0
        try:
            fn = lyr.Function
        except Exception:
            fn = MaterialFunctionAssignment.Substrate
        # Revit only allows a 0 thickness for membrane layers
        if w < MIN_LAYER_FT and fn != MaterialFunctionAssignment.Membrane:
            w = MIN_LAYER_FT
        try:
            mid = lyr.MaterialId
        except Exception:
            mid = None
        if not _is_valid_id(mid):
            mid = default_mat_id
        deck_src = None
        if fn == MaterialFunctionAssignment.StructuralDeck:
            if target_kind == 'floor':
                # keep the deck (profile, embedding...) through a copied layer
                deck_src = lyr
            else:
                # ceilings / roofs do not accept a structural deck layer
                fn = MaterialFunctionAssignment.Structure
        specs.append({'w': w, 'fn': fn, 'mid': mid, 'deck_src': deck_src})

    # A compound structure accepts only one Structure layer.
    struct_idxs = [i for i, s in enumerate(specs)
                   if s['fn'] == MaterialFunctionAssignment.Structure and s['deck_src'] is None]
    has_deck = any(s['fn'] == MaterialFunctionAssignment.StructuralDeck for s in specs)
    if len(struct_idxs) > 1:
        for i in struct_idxs[1:]:
            specs[i]['fn'] = MaterialFunctionAssignment.Substrate
    elif not struct_idxs and not has_deck:
        # no structural layer at all -> promote the thickest layer
        thick = 0
        for i, s in enumerate(specs):
            if s['w'] > specs[thick]['w']:
                thick = i
        specs[thick]['fn'] = MaterialFunctionAssignment.Structure
    return specs


def _build_compound_structure(specs):
    layer_list = List[CompoundStructureLayer]()
    for s in specs:
        lyr = None
        if s['deck_src'] is not None:
            try:
                lyr = CompoundStructureLayer(s['deck_src'])
                lyr.Width = s['w']
                if _is_valid_id(s['mid']):
                    lyr.MaterialId = s['mid']
            except Exception:
                lyr = None
        if lyr is None:
            fn = s['fn']
            if fn == MaterialFunctionAssignment.StructuralDeck:
                fn = MaterialFunctionAssignment.Structure
            lyr = CompoundStructureLayer(s['w'], fn, s['mid'])
        layer_list.Add(lyr)
    return CompoundStructure.CreateSimpleCompoundStructure(layer_list)


def _base_type(cls, kind):
    """An existing type of the target category used as duplication template."""
    candidates = []
    for t in FilteredElementCollector(doc).OfClass(cls):
        if kind == 'floor' and getattr(t, 'IsFoundationSlab', False):
            continue
        if _cs_layers(t) is None:
            continue
        if not getattr(t, 'CanBeCopied', True):
            continue
        candidates.append(t)
    if not candidates:
        return None
    candidates.sort(key=lambda t: _el_name(t).lower())
    return candidates[0]


def _unique_type_name(cls, base_name):
    used = set()
    for t in FilteredElementCollector(doc).OfClass(cls):
        try:
            used.add(_el_name(t).lower())
        except Exception:
            pass
    name = base_name
    i = 2
    while name.lower() in used:
        name = u"{} ({})".format(base_name, i)
        i += 1
    return name


def create_target_type(kind, src_type, specs):
    """Create the new type (must be called inside an open transaction).
    Returns (new_type, error_message)."""
    cls = KIND_CLASS[kind]
    label = KIND_LABEL[kind]
    base = _base_type(cls, kind)
    if base is None:
        return None, u"Kh\u00f4ng c\u00f3 lo\u1ea1i {} n\u00e0o trong m\u00f4 h\u00ecnh \u0111\u1ec3 l\u00e0m m\u1eabu nh\u00e2n b\u1ea3n.".format(label)
    base_name = u"{} - {}".format(_el_name(src_type), KIND_SUFFIX[kind])
    new_name = _unique_type_name(cls, base_name)
    dup = base.Duplicate(new_name)
    if dup is None:
        return None, u"Kh\u00f4ng nh\u00e2n b\u1ea3n \u0111\u01b0\u1ee3c lo\u1ea1i {} t\u1eeb '{}'.".format(label, _el_name(base))
    new_type = doc.GetElement(dup.Id)
    if new_type is None:
        return None, u"Kh\u00f4ng t\u00ecm th\u1ea5y lo\u1ea1i {} v\u1eeba nh\u00e2n b\u1ea3n.".format(label)
    new_cs = _build_compound_structure(specs)
    new_type.SetCompoundStructure(new_cs)
    return new_type, None


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main():
    src = source_from_selection()
    if src is not None:
        src_type, src_layers, src_kind = src
    else:
        entries = source_entries()
        if not entries:
            forms.alert(u"Kh\u00f4ng t\u00ecm th\u1ea5y lo\u1ea1i T\u01b0\u1eddng / S\u00e0n / Tr\u1ea7n / M\u00e1i n\u00e0o c\u00f3 c\u1ea5u t\u1ea1o l\u1edbp \u0111\u1ec3 sao ch\u00e9p.",
                        title=u"Copy Layers")
            return
        displays = []
        by_display = {}
        for idx, e in enumerate(entries):
            order, tname, cat_label, n_layer, total_mm, t, layers, kind = e
            text = u"{:02d}. [{}] {}  |  {} l\u1edbp, {:.0f} mm".format(
                idx + 1, cat_label, tname, n_layer, total_mm)
            displays.append(text)
            by_display[text] = (t, layers, kind)
        chosen = forms.SelectFromList.show(
            displays,
            title=u"Ch\u1ecdn c\u1ea5u t\u1ea1o ngu\u1ed3n (T\u01b0\u1eddng / S\u00e0n / Tr\u1ea7n / M\u00e1i)",
            button_name=u"Ti\u1ebfp",
            multiselect=False,
            width=620,
        )
        if not chosen:
            return
        src_type, src_layers, src_kind = by_display[chosen]

    src_name = _el_name(src_type)
    src_total_mm = sum(_layer_width(l) for l in src_layers) * FT_TO_MM
    options = [o[0] for o in TARGET_OPTIONS]
    choice = forms.CommandSwitchWindow.show(
        options,
        message=u"T\u1ea1o lo\u1ea1i m\u1edbi t\u1eeb c\u1ea5u t\u1ea1o c\u1ee7a: " + src_name,
        submessage=u"{} l\u1edbp  |  {:.0f} mm".format(len(src_layers), src_total_mm),
    )
    if not choice:
        return
    kinds = dict(TARGET_OPTIONS)[choice]

    default_mat = _default_material_id()
    created = []
    errors = []

    for kind in kinds:
        label = KIND_LABEL[kind]
        trans = Transaction(doc, u"T\u1ea1o lo\u1ea1i {} t\u1eeb '{}'".format(label, src_name))
        try:
            specs = _layer_specs(src_layers, kind, default_mat)
            trans.Start()
            new_type, err = create_target_type(kind, src_type, specs)
            if err:
                if trans.HasStarted() and not trans.HasEnded():
                    trans.RollBack()
                errors.append(u"{}: {}".format(label, err))
                continue
            doc.Regenerate()
            trans.Commit()
            created.append((label, _el_name(new_type)))
        except Exception as ex:
            tb = traceback.format_exc()
            if trans.HasStarted() and not trans.HasEnded():
                trans.RollBack()
            errors.append(u"{}: {}".format(label, ex))

    lines = []
    if created:
        lines.append(u"\u0110\u00e3 t\u1ea1o {} lo\u1ea1i m\u1edbi t\u1eeb '{}' ({} l\u1edbp, {:.0f} mm):".format(
            len(created), src_name, len(src_layers), src_total_mm))
        for label, nm in created:
            lines.append(u"  \u2022 {}: {}".format(label, nm))
    if errors:
        lines.append(u"")
        lines.append(u"L\u1ed7i:")
        for e in errors:
            lines.append(u"  \u2022 " + e)
    if lines:
        forms.alert(u"\n".join(lines), title=u"Copy Layers")


if __name__ == '__main__':
    main()
