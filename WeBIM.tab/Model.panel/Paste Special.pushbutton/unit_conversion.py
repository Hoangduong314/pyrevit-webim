# -*- coding: utf-8 -*-
"""Pure unit conversion helpers shared by the pyRevit command and tests."""

CAD_UNIT_CHOICES = (
    u"Milimét (mm)",
    u"Centimét (cm)",
    u"Mét (m)",
    u"Inch (in)",
    u"Feet (ft)",
)

_UNIT_ALIASES = {
    "mm": "mm",
    "cm": "cm",
    "m": "m",
    "in": "in",
    "ft": "ft",
    u"Milimét (mm)": "mm",
    u"Centimét (cm)": "cm",
    u"Mét (m)": "m",
    u"Inch (in)": "in",
    u"Feet (ft)": "ft",
}

_METERS_PER_UNIT = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "in": 0.0254,
    "ft": 0.3048,
}

_REVIT_IMPORT_UNIT_NAMES = {
    "mm": "Millimeter",
    "cm": "Centimeter",
    "m": "Meter",
    "in": "Inch",
    "ft": "Foot",
}


def _unit_key(unit):
    try:
        return _UNIT_ALIASES[unit]
    except KeyError:
        raise ValueError("Unsupported CAD unit: {0}".format(unit))


def get_scale_factor(source_unit, target_unit):
    """Return the numerical scale from source coordinates to target units."""
    source_key = _unit_key(source_unit)
    target_key = _unit_key(target_unit)
    return _METERS_PER_UNIT[source_key] / _METERS_PER_UNIT[target_key]


def get_import_unit_name(selected_unit):
    """Return the Revit DB.ImportUnit member name for a popup selection."""
    return _REVIT_IMPORT_UNIT_NAMES[_unit_key(selected_unit)]


def choose_cad_unit(forms_module):
    """Ask which unit the copied CAD coordinates use; return None on cancel."""
    return forms_module.SelectFromList.show(
        list(CAD_UNIT_CHOICES),
        title=u"Chọn đơn vị file CAD",
        button_name=u"Paste CAD",
        multiselect=False,
    )


def configure_import_unit(options, import_unit_enum, selected_unit):
    """Set DWGImportOptions.Unit from the unit selected in the popup."""
    options.Unit = getattr(import_unit_enum, get_import_unit_name(selected_unit))
