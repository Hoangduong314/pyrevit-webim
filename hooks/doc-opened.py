# -*- coding: utf-8 -*-
"""Hook doc-opened: nạp ngầm catalog Command Palette khi mở file Revit.

Chỉ đọc KeyboardShortcuts.xml + enum PostableCommand và ghi cache
(%APPDATA%/pyRevit/command_palette_catalog.json) — không đụng tới tài liệu,
không sửa document. Nhờ vậy lần đầu mở Command Palette trong phiên
không phải dựng lại catalog.
"""
import os
import traceback

from pyrevit import HOST_APP

_PALETTE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    u"WeBIM.tab", u"Manage.panel", u"Command Palette.pushbutton")
_ERROR_LOG = os.path.join(os.environ.get('APPDATA', ''), 'pyRevit',
                          'command_palette_error.log')


def _log(msg):
    try:
        with open(_ERROR_LOG, "a") as f:
            f.write(u"hook doc-opened: {}\n".format(msg))
    except Exception:
        pass


def _load_palette_module(script_path):
    # Python 3 (pyRevit CPython engine) không còn module imp
    try:
        import importlib.util as ilu
        spec = ilu.spec_from_file_location("webim_command_palette", script_path)
        mod = ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except ImportError:
        import imp
        return imp.load_source("webim_command_palette", script_path)


def _warm_catalog():
    script_path = os.path.join(_PALETTE_DIR, "script.py")
    if not os.path.exists(script_path):
        return
    mod = _load_palette_module(script_path)
    try:
        ks_file = mod.find_keyboard_shortcuts_file(HOST_APP.uiapp)
    except Exception:
        ks_file = None
    postable = None
    try:
        import System
        from Autodesk.Revit.UI import PostableCommand
        postable = [(str(e), e) for e in System.Enum.GetValues(PostableCommand)]
    except Exception:
        pass
    mod.warm_catalog(ks_file, postable)


try:
    _warm_catalog()
except Exception:
    _log(traceback.format_exc())
