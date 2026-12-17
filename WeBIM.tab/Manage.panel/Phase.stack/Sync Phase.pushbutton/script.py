# -*- coding: utf-8 -*-
"""Copy named phase-filter presentations and phase graphic overrides; never change view phase assignments."""
__title__ = "Sync Phase"
__author__ = "WeBIM"

import os
import shutil
from datetime import datetime
from pyrevit import DB, forms, revit, script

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

OVERRIDE_STATUSES = (
    DB.ElementOnPhaseStatus.Existing,
    DB.ElementOnPhaseStatus.Demolished,
    DB.ElementOnPhaseStatus.New,
    DB.ElementOnPhaseStatus.Temporary,
)

MODE_OPEN = u"File dang mo"
MODE_LINK = u"File link cua file dang mo"
MODE_DISK = u"Chon nhieu file RVT tren o dia"

_PHASING_NATIVE_API = None


def eid_val(element_id):
    if element_id is None:
        return -1
    try:
        return int(element_id.Value)
    except AttributeError:
        return int(element_id.IntegerValue)


def make_eid(val):
    val = int(val)
    if val == -1:
        return DB.ElementId.InvalidElementId
    try:
        import System
        return DB.ElementId(System.Int64(val))
    except Exception:
        return DB.ElementId(int(val))


def elem_name(elem):
    try:
        return elem.Name
    except Exception:
        return DB.Element.Name.__get__(elem)


def path_key(path):
    return os.path.normcase(os.path.abspath(path)) if path else None


def filters(document):
    return list(DB.FilteredElementCollector(document).OfClass(DB.PhaseFilter))


class Target(forms.TemplateListItem):
    @property
    def name(self):
        return u"{} | {}".format(self.item.Title,
                                 self.item.PathName or u"Chua luu")


class LinkTarget(forms.TemplateListItem):
    @property
    def name(self):
        status = u"Dang load" if self.item["loaded"] else u"Chua load"
        return u"{} ({}) | {}".format(
            self.item["title"], status, self.item["path"]
        )


class RollbackFailures(DB.IFailuresPreprocessor):
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, accessor):
        messages = list(accessor.GetFailureMessages())
        if messages:
            self.messages.extend(m.GetDescriptionText() for m in messages)
            # Do not delete consistency warnings to force a commit.
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _get_phasing_native_api():
    global _PHASING_NATIVE_API
    if _PHASING_NATIVE_API is not None:
        return _PHASING_NATIVE_API

    import clr
    import System
    from System.Reflection import (
        BindingFlags, MethodAttributes, CallingConventions,
        MethodImplAttributes, TypeAttributes, AssemblyName
    )
    from System.Reflection.Emit import DynamicMethod, OpCodes, AssemblyBuilderAccess
    from System.Runtime.InteropServices import CallingConvention, CharSet, Marshal

    flags = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public
    doc_t = clr.GetClrType(DB.Document)
    ogs_t = clr.GetClrType(DB.OverrideGraphicSettings)
    intptr_t = clr.GetClrType(System.IntPtr)
    str_t = clr.GetClrType(System.String)
    obj_t = clr.GetClrType(System.Object)

    m_doc_proxy = doc_t.GetMethod("getProxyAsDocumentProxy", flags)
    if m_doc_proxy is None:
        raise Exception(u"Khong tim thay Document.getProxyAsDocumentProxy")
    m_ccda = m_doc_proxy.ReturnType.GetMethod(
        "getNativeObjectAsControlledConstDocAccess", flags
    )
    if m_ccda is None:
        raise Exception(
            u"Khong tim thay DocumentProxy.getNativeObjectAsControlledConstDocAccess"
        )
    dm_doc = DynamicMethod(
        "GetDocCCDA", intptr_t, System.Array[System.Type]([doc_t]), doc_t, True
    )
    il_doc = dm_doc.GetILGenerator()
    il_doc.Emit(OpCodes.Ldarg_0)
    il_doc.Emit(OpCodes.Call, m_doc_proxy)
    il_doc.Emit(OpCodes.Call, m_ccda)
    il_doc.Emit(OpCodes.Conv_I)
    il_doc.Emit(OpCodes.Ret)
    fn_get_ccda = dm_doc.CreateDelegate(
        clr.GetClrType(System.Func[DB.Document, System.IntPtr])
    )

    m_ogs_proxy = ogs_t.GetMethod("getProxyAsOverrideGraphicSettingsProxy", flags)
    if m_ogs_proxy is None:
        raise Exception(
            u"Khong tim thay OverrideGraphicSettings.getProxyAsOverrideGraphicSettingsProxy"
        )
    m_ogs_ptr = (
        m_ogs_proxy.ReturnType.GetMethod(
            "getNativeObjectAsOverrideGraphicSettings", flags
        )
        or m_ogs_proxy.ReturnType.GetMethod("getNativeObject", flags)
    )
    if m_ogs_ptr is None:
        raise Exception(
            u"Khong tim thay OverrideGraphicSettingsProxy.getNativeObjectAsOverrideGraphicSettings"
        )
    dm_ogs = DynamicMethod(
        "GetOgsPtr", intptr_t, System.Array[System.Type]([ogs_t]), ogs_t, True
    )
    il_ogs = dm_ogs.GetILGenerator()
    il_ogs.Emit(OpCodes.Ldarg_0)
    il_ogs.Emit(OpCodes.Call, m_ogs_proxy)
    il_ogs.Emit(OpCodes.Call, m_ogs_ptr)
    il_ogs.Emit(OpCodes.Conv_I)
    il_ogs.Emit(OpCodes.Ret)
    fn_get_ogs_ptr = dm_ogs.CreateDelegate(
        clr.GetClrType(System.Func[DB.OverrideGraphicSettings, System.IntPtr])
    )

    nl_type = intptr_t.Assembly.GetType(
        "System.Runtime.InteropServices.NativeLibrary"
    )
    if nl_type is not None:
        m_load = nl_type.GetMethod("Load", System.Array[System.Type]([str_t]))
        m_get = nl_type.GetMethod(
            "GetExport", System.Array[System.Type]([intptr_t, str_t])
        )
    else:
        an = AssemblyName("K32SyncPhaseAsm")
        ab = System.AppDomain.CurrentDomain.DefineDynamicAssembly(
            an, AssemblyBuilderAccess.Run
        )
        mb = ab.DefineDynamicModule("K32SyncPhaseMod")
        tb = mb.DefineType("K32SyncPhase", TypeAttributes.Public)
        pm1 = tb.DefinePInvokeMethod(
            "LoadLibraryW", "kernel32.dll", "LoadLibraryW",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.PinvokeImpl,
            CallingConventions.Standard, intptr_t,
            System.Array[System.Type]([str_t]),
            CallingConvention.Winapi, CharSet.Unicode
        )
        pm1.SetImplementationFlags(
            pm1.GetMethodImplementationFlags() | MethodImplAttributes.PreserveSig
        )
        pm2 = tb.DefinePInvokeMethod(
            "GetProcAddress", "kernel32.dll", "GetProcAddress",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.PinvokeImpl,
            CallingConventions.Standard, intptr_t,
            System.Array[System.Type]([intptr_t, str_t]),
            CallingConvention.Winapi, CharSet.Ansi
        )
        pm2.SetImplementationFlags(
            pm2.GetMethodImplementationFlags() | MethodImplAttributes.PreserveSig
        )
        k32_t = tb.CreateType()
        m_load = k32_t.GetMethod("LoadLibraryW")
        m_get = k32_t.GetMethod("GetProcAddress")

    h_db = m_load.Invoke(None, System.Array[System.Object](["RevitDB.dll"]))

    def get_export(sym):
        ptr = m_get.Invoke(None, System.Array[System.Object]([h_db, sym]))
        if ptr == System.IntPtr.Zero:
            raise Exception(u"Khong tim thay symbol trong RevitDB.dll: " + to_text(sym))
        return ptr

    def make_calli(name, fn_ptr, ret_py_type, arg_py_types, del_py_type):
        ret_t = (
            clr.GetClrType(ret_py_type)
            if ret_py_type is not None
            else clr.GetClrType(System.Void)
        )
        arg_ts = System.Array[System.Type]([clr.GetClrType(t) for t in arg_py_types])
        dm = DynamicMethod(name, ret_t, arg_ts, obj_t, True)
        il = dm.GetILGenerator()
        for i in range(len(arg_py_types)):
            il.Emit(OpCodes.Ldarg, i)
        il.Emit(OpCodes.Ldc_I8, fn_ptr.ToInt64())
        il.Emit(OpCodes.Conv_I)
        il.EmitCalli(OpCodes.Calli, CallingConvention.Winapi, ret_t, arg_ts)
        il.Emit(OpCodes.Ret)
        return dm.CreateDelegate(clr.GetClrType(del_py_type))

    fn_get_all_phases = make_calli(
        "getAllProjectPhasesElement",
        get_export("?getAllProjectPhasesElement@AllProjectPhases@@SAPEBV1@AEBVControlledConstDocAccess@@@Z"),
        System.IntPtr, [System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr]
    )
    fn_get_po = make_calli(
        "getPhasingOverrides",
        get_export("?getPhasingOverrides@AllProjectPhases@@QEBAPEBVPhasingOverrides@@W4Enum@ElementPhaseStatus@@@Z"),
        System.IntPtr, [System.IntPtr, System.Int32],
        System.Func[System.IntPtr, System.Int32, System.IntPtr]
    )
    fn_get_po_ogs = make_calli(
        "getOverrideGraphicSettings",
        get_export("?getOverrideGraphicSettings@PhasingOverrides@@QEBAAEBVOverrideGraphicSettings@@XZ"),
        System.IntPtr, [System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr]
    )
    fn_get_po_ogs_fw = make_calli(
        "getOverrideGraphicSettingsFW",
        get_export("?getOverrideGraphicSettingsFW@PhasingOverrides@@QEAAAEAVOverrideGraphicSettings@@XZ"),
        System.IntPtr, [System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr]
    )
    fn_get_po_gmat = make_calli(
        "getGMaterialOverrider",
        get_export("?getGMaterialOverrider@PhasingOverrides@@QEBAAEBVGMaterialOverrider@@XZ"),
        System.IntPtr, [System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr]
    )
    fn_get_po_gmat_fw = make_calli(
        "getGMaterialOverriderFW",
        get_export("?getGMaterialOverriderFW@PhasingOverrides@@QEAAAEAVGMaterialOverrider@@XZ"),
        System.IntPtr, [System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr]
    )
    fn_assign_ogs = make_calli(
        "assignOgs",
        get_export("?assign@OverrideGraphicSettings@@QEAAXAEBV1@@Z"),
        None, [System.IntPtr, System.IntPtr],
        System.Action[System.IntPtr, System.IntPtr]
    )
    fn_po_copy_ctor = make_calli(
        "poCopyCtor",
        get_export("??0PhasingOverrides@@QEAA@AEBV0@@Z"),
        System.IntPtr, [System.IntPtr, System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr, System.IntPtr]
    )
    fn_po_dtor = make_calli(
        "poDtor",
        get_export("??1PhasingOverrides@@QEAA@XZ"),
        None, [System.IntPtr],
        System.Action[System.IntPtr]
    )
    fn_po_is_equal = make_calli(
        "poIsEqual",
        get_export("?isEqual@PhasingOverrides@@QEBA_NAEBV1@@Z"),
        System.Byte, [System.IntPtr, System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr, System.Byte]
    )
    fn_set_po = make_calli(
        "setPhasingOverrides",
        get_export("?setPhasingOverrides@AllProjectPhases@@QEAA?AW4Err@@PEBVPhasingOverrides@@@Z"),
        System.Int32, [System.IntPtr, System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr, System.Int32]
    )

    _PHASING_NATIVE_API = {
        "System": System,
        "Marshal": Marshal,
        "get_ccda": fn_get_ccda,
        "get_ogs_ptr": fn_get_ogs_ptr,
        "get_all_phases": fn_get_all_phases,
        "get_po": fn_get_po,
        "get_po_ogs": fn_get_po_ogs,
        "get_po_ogs_fw": fn_get_po_ogs_fw,
        "get_po_gmat": fn_get_po_gmat,
        "get_po_gmat_fw": fn_get_po_gmat_fw,
        "assign_ogs": fn_assign_ogs,
        "po_copy_ctor": fn_po_copy_ctor,
        "po_dtor": fn_po_dtor,
        "po_is_equal": fn_po_is_equal,
        "set_po": fn_set_po,
    }
    return _PHASING_NATIVE_API


def _capture_color(color):
    if color is not None and color.IsValid:
        return (int(color.Red), int(color.Green), int(color.Blue))
    return None


def _colors_equal(color, rgb_tuple):
    cur = _capture_color(color)
    return cur == rgb_tuple


def _capture_line_pattern_info(doc, pat_id):
    val = eid_val(pat_id)
    if val <= 0:
        return None
    elem = doc.GetElement(pat_id)
    if elem is None or not isinstance(elem, DB.LinePatternElement):
        return None
    return {
        "id_val": val,
        "name": elem_name(elem),
        "line_pattern": elem.GetLinePattern(),
    }


def _capture_fill_pattern_info(doc, pat_id):
    val = eid_val(pat_id)
    if val <= 0:
        return None
    elem = doc.GetElement(pat_id)
    if elem is None or not isinstance(elem, DB.FillPatternElement):
        return None
    fp = elem.GetFillPattern()
    return {
        "id_val": val,
        "name": elem_name(elem),
        "is_solid": bool(fp.IsSolidFill),
        "target": fp.Target,
        "fill_pattern": DB.FillPattern(fp),
    }


def _capture_material_info(doc, mat_id_val):
    if mat_id_val <= 0:
        return None
    elem = doc.GetElement(make_eid(mat_id_val))
    if elem is None or not isinstance(elem, DB.Material):
        return None
    return {
        "id": elem.Id,
        "id_val": mat_id_val,
        "name": elem_name(elem),
        "color": _capture_color(elem.Color),
        "transparency": int(elem.Transparency),
        "shininess": int(elem.Shininess),
        "smoothness": int(elem.Smoothness),
        "use_render_appearance": bool(elem.UseRenderAppearanceForShading),
        "surf_fg_pat": _capture_fill_pattern_info(doc, elem.SurfaceForegroundPatternId),
        "surf_fg_color": _capture_color(elem.SurfaceForegroundPatternColor),
        "surf_bg_pat": _capture_fill_pattern_info(doc, elem.SurfaceBackgroundPatternId),
        "surf_bg_color": _capture_color(elem.SurfaceBackgroundPatternColor),
        "cut_fg_pat": _capture_fill_pattern_info(doc, elem.CutForegroundPatternId),
        "cut_fg_color": _capture_color(elem.CutForegroundPatternColor),
        "cut_bg_pat": _capture_fill_pattern_info(doc, elem.CutBackgroundPatternId),
        "cut_bg_color": _capture_color(elem.CutBackgroundPatternColor),
    }


def capture_graphic_overrides(source_doc):
    api = _get_phasing_native_api()
    Marshal = api["Marshal"]
    System = api["System"]
    ccda_ptr = api["get_ccda"](source_doc)
    if ccda_ptr == System.IntPtr.Zero:
        raise Exception(u"Khong truy cap duoc ControlledConstDocAccess cua file mau.")
    all_phases_ptr = api["get_all_phases"](ccda_ptr)
    if all_phases_ptr == System.IntPtr.Zero:
        raise Exception(u"Khong tim thay AllProjectPhases trong file mau.")

    go_snapshot = []
    for status in OVERRIDE_STATUSES:
        po_ptr = api["get_po"](all_phases_ptr, int(status))
        if po_ptr == System.IntPtr.Zero:
            raise Exception(u"Khong doc duoc PhasingOverrides cho trang thai: {}".format(status))
        ogs = DB.OverrideGraphicSettings()
        api["assign_ogs"](api["get_ogs_ptr"](ogs), api["get_po_ogs"](po_ptr))
        gmat_ptr = api["get_po_gmat"](po_ptr)
        mat_id_val = int(Marshal.ReadInt64(gmat_ptr, 8))
        go_snapshot.append({
            "status": status,
            "ogs": ogs,
            "proj_line_pat": _capture_line_pattern_info(source_doc, ogs.ProjectionLinePatternId),
            "cut_line_pat": _capture_line_pattern_info(source_doc, ogs.CutLinePatternId),
            "surf_fg_pat": _capture_fill_pattern_info(source_doc, ogs.SurfaceForegroundPatternId),
            "surf_bg_pat": _capture_fill_pattern_info(source_doc, ogs.SurfaceBackgroundPatternId),
            "cut_fg_pat": _capture_fill_pattern_info(source_doc, ogs.CutForegroundPatternId),
            "cut_bg_pat": _capture_fill_pattern_info(source_doc, ogs.CutBackgroundPatternId),
            "material": _capture_material_info(source_doc, mat_id_val),
        })
    return go_snapshot


def _resolve_line_pattern_id(target_doc, info, lp_cache):
    if info is None:
        return DB.ElementId.InvalidElementId
    name = info["name"]
    if name in lp_cache:
        return lp_cache[name]
    found_id = None
    try:
        elem = DB.LinePatternElement.GetLinePatternElementByName(target_doc, name)
        if elem is not None:
            found_id = elem.Id
    except Exception:
        pass
    if found_id is None:
        for elem in DB.FilteredElementCollector(target_doc).OfClass(DB.LinePatternElement):
            if elem_name(elem).lower() == name.lower():
                found_id = elem.Id
                break
    if found_id is None:
        created_elem = DB.LinePatternElement.Create(target_doc, info["line_pattern"])
        found_id = created_elem.Id
    lp_cache[name] = found_id
    return found_id


def _resolve_fill_pattern_id(target_doc, info, fp_cache):
    if info is None:
        return DB.ElementId.InvalidElementId
    key = (int(info["target"]), info["is_solid"], info["name"])
    if key in fp_cache:
        return fp_cache[key]
    found_id = None
    if info["is_solid"]:
        for elem in DB.FilteredElementCollector(target_doc).OfClass(DB.FillPatternElement):
            try:
                fp = elem.GetFillPattern()
                if fp is not None and fp.IsSolidFill and fp.Target == info["target"]:
                    found_id = elem.Id
                    break
            except Exception:
                pass
    if found_id is None:
        try:
            elem = DB.FillPatternElement.GetFillPatternElementByName(
                target_doc, info["target"], info["name"]
            )
            if elem is not None:
                found_id = elem.Id
        except Exception:
            pass
    if found_id is None:
        for elem in DB.FilteredElementCollector(target_doc).OfClass(DB.FillPatternElement):
            if elem_name(elem).lower() == info["name"].lower():
                try:
                    fp = elem.GetFillPattern()
                    if fp is not None and fp.Target == info["target"]:
                        found_id = elem.Id
                        break
                except Exception:
                    pass
    if found_id is None:
        created_elem = DB.FillPatternElement.Create(target_doc, info["fill_pattern"])
        found_id = created_elem.Id
    fp_cache[key] = found_id
    return found_id


def _apply_material_graphics(target_doc, mat_elem, mat_info, fp_cache):
    changed = False
    if mat_info["color"] is not None:
        if not _colors_equal(mat_elem.Color, mat_info["color"]):
            mat_elem.Color = DB.Color(*mat_info["color"])
            changed = True
    if int(mat_elem.Transparency) != mat_info["transparency"]:
        mat_elem.Transparency = mat_info["transparency"]
        changed = True
    if int(mat_elem.Shininess) != mat_info["shininess"]:
        mat_elem.Shininess = mat_info["shininess"]
        changed = True
    if int(mat_elem.Smoothness) != mat_info["smoothness"]:
        mat_elem.Smoothness = mat_info["smoothness"]
        changed = True
    if bool(mat_elem.UseRenderAppearanceForShading) != mat_info["use_render_appearance"]:
        mat_elem.UseRenderAppearanceForShading = mat_info["use_render_appearance"]
        changed = True

    pat_specs = (
        ("SurfaceForegroundPatternId", "SurfaceForegroundPatternColor", "surf_fg_pat", "surf_fg_color"),
        ("SurfaceBackgroundPatternId", "SurfaceBackgroundPatternColor", "surf_bg_pat", "surf_bg_color"),
        ("CutForegroundPatternId", "CutForegroundPatternColor", "cut_fg_pat", "cut_fg_color"),
        ("CutBackgroundPatternId", "CutBackgroundPatternColor", "cut_bg_pat", "cut_bg_color"),
    )
    for id_attr, col_attr, pat_key, col_key in pat_specs:
        target_pat_id = _resolve_fill_pattern_id(target_doc, mat_info[pat_key], fp_cache)
        cur_pat_id = getattr(mat_elem, id_attr)
        if eid_val(cur_pat_id) != eid_val(target_pat_id):
            setattr(mat_elem, id_attr, target_pat_id)
            changed = True
        rgb = mat_info[col_key]
        if rgb is not None and not _colors_equal(getattr(mat_elem, col_attr), rgb):
            setattr(mat_elem, col_attr, DB.Color(*rgb))
            changed = True
    return changed


def _resolve_material_id(target_doc, mat_info, source_doc, fp_cache, mat_cache):
    if mat_info is None:
        return -1, False
    name = mat_info["name"]
    if name in mat_cache:
        return mat_cache[name], False

    target_mat = None
    for m in DB.FilteredElementCollector(target_doc).OfClass(DB.Material):
        if elem_name(m) == name:
            target_mat = m
            break
    if target_mat is None:
        for m in DB.FilteredElementCollector(target_doc).OfClass(DB.Material):
            if elem_name(m).lower() == name.lower():
                target_mat = m
                break

    created_or_updated = False
    if target_mat is None:
        if source_doc is not None and source_doc.IsValidObject and not source_doc.Equals(target_doc):
            try:
                from System.Collections.Generic import List
                ids = List[DB.ElementId]([mat_info["id"]])
                copied = DB.ElementTransformUtils.CopyElements(
                    source_doc, ids, target_doc, None, DB.CopyPasteOptions()
                )
                if copied and len(copied) > 0:
                    target_mat = target_doc.GetElement(copied[0])
                    created_or_updated = True
            except Exception:
                target_mat = None
        if target_mat is None:
            new_id = DB.Material.Create(target_doc, name)
            target_mat = target_doc.GetElement(new_id)
            created_or_updated = True

    if _apply_material_graphics(target_doc, target_mat, mat_info, fp_cache):
        created_or_updated = True

    resolved_val = eid_val(target_mat.Id)
    mat_cache[name] = resolved_val
    return resolved_val, created_or_updated


def _build_target_ogs(target_doc, entry, lp_cache, fp_cache):
    target_ogs = DB.OverrideGraphicSettings(entry["ogs"])
    if entry["proj_line_pat"] is not None:
        target_ogs.SetProjectionLinePatternId(
            _resolve_line_pattern_id(target_doc, entry["proj_line_pat"], lp_cache)
        )
    if entry["cut_line_pat"] is not None:
        target_ogs.SetCutLinePatternId(
            _resolve_line_pattern_id(target_doc, entry["cut_line_pat"], lp_cache)
        )
    if entry["surf_fg_pat"] is not None:
        target_ogs.SetSurfaceForegroundPatternId(
            _resolve_fill_pattern_id(target_doc, entry["surf_fg_pat"], fp_cache)
        )
    if entry["surf_bg_pat"] is not None:
        target_ogs.SetSurfaceBackgroundPatternId(
            _resolve_fill_pattern_id(target_doc, entry["surf_bg_pat"], fp_cache)
        )
    if entry["cut_fg_pat"] is not None:
        target_ogs.SetCutForegroundPatternId(
            _resolve_fill_pattern_id(target_doc, entry["cut_fg_pat"], fp_cache)
        )
    if entry["cut_bg_pat"] is not None:
        target_ogs.SetCutBackgroundPatternId(
            _resolve_fill_pattern_id(target_doc, entry["cut_bg_pat"], fp_cache)
        )
    return target_ogs


def _sync_graphic_overrides_in_tx(target_doc, go_snapshot, source_doc):
    api = _get_phasing_native_api()
    Marshal = api["Marshal"]
    System = api["System"]
    ccda_ptr = api["get_ccda"](target_doc)
    if ccda_ptr == System.IntPtr.Zero:
        raise Exception(u"Khong truy cap duoc ControlledConstDocAccess cua file dich.")
    all_phases_ptr = api["get_all_phases"](ccda_ptr)
    if all_phases_ptr == System.IntPtr.Zero:
        raise Exception(u"Khong tim thay AllProjectPhases trong file dich.")

    lp_cache = {}
    fp_cache = {}
    mat_cache = {}
    go_updated, go_unchanged = 0, 0
    expected_states = []

    for entry in go_snapshot:
        status = entry["status"]
        cur_po_ptr = api["get_po"](all_phases_ptr, int(status))
        if cur_po_ptr == System.IntPtr.Zero:
            raise Exception(u"Khong doc duoc PhasingOverrides dich: {}".format(status))

        target_ogs = _build_target_ogs(target_doc, entry, lp_cache, fp_cache)
        mapped_mat_val, mat_changed = _resolve_material_id(
            target_doc, entry["material"], source_doc, fp_cache, mat_cache
        )

        po_buf = Marshal.AllocHGlobal(32)
        constructed = False
        try:
            api["po_copy_ctor"](po_buf, cur_po_ptr)
            constructed = True
            api["assign_ogs"](api["get_po_ogs_fw"](po_buf), api["get_ogs_ptr"](target_ogs))
            Marshal.WriteInt64(
                api["get_po_gmat_fw"](po_buf), 8, System.Int64(mapped_mat_val)
            )
            same_po = bool(api["po_is_equal"](cur_po_ptr, po_buf))
            if same_po and not mat_changed:
                go_unchanged += 1
            else:
                if not same_po:
                    err = int(api["set_po"](all_phases_ptr, po_buf))
                    if err != 0:
                        raise Exception(
                            u"Khong cap nhat duoc Graphic Overrides cho {}: ma loi {}".format(
                                status, err
                            )
                        )
                go_updated += 1
            expected_states.append((status, target_ogs, mapped_mat_val))
        finally:
            if constructed:
                api["po_dtor"](po_buf)
            Marshal.FreeHGlobal(po_buf)

    return go_updated, go_unchanged, expected_states


def _verify_graphic_overrides(target_doc, expected_states):
    api = _get_phasing_native_api()
    Marshal = api["Marshal"]
    System = api["System"]
    ccda_ptr = api["get_ccda"](target_doc)
    all_phases_ptr = api["get_all_phases"](ccda_ptr)
    for status, target_ogs, mapped_mat_val in expected_states:
        cur_po_ptr = api["get_po"](all_phases_ptr, int(status))
        po_buf = Marshal.AllocHGlobal(32)
        constructed = False
        try:
            api["po_copy_ctor"](po_buf, cur_po_ptr)
            constructed = True
            api["assign_ogs"](api["get_po_ogs_fw"](po_buf), api["get_ogs_ptr"](target_ogs))
            Marshal.WriteInt64(
                api["get_po_gmat_fw"](po_buf), 8, System.Int64(mapped_mat_val)
            )
            if not api["po_is_equal"](cur_po_ptr, po_buf):
                raise Exception(
                    u"Kiem tra Graphic Overrides khong khop: {}".format(status)
                )
        finally:
            if constructed:
                api["po_dtor"](po_buf)
            Marshal.FreeHGlobal(po_buf)


def synchronize(document, snapshot, go_snapshot, source_doc=None):
    if document.IsReadOnly or document.IsModifiable:
        raise Exception(u"File chi doc hoac dang co transaction khac.")
    existing = dict((f.Name, f) for f in filters(document))
    created, updated, unchanged = 0, 0, 0
    failures = RollbackFailures()
    transaction = DB.Transaction(document, "WeBIM - Sync Phase Filters & Graphic Overrides")
    try:
        if transaction.Start() != DB.TransactionStatus.Started:
            raise Exception("Cannot start transaction.")
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        for name, presentations in snapshot:
            target = existing.get(name)
            if target is None:
                target = DB.PhaseFilter.Create(document, name)
                created += 1
            elif all(target.GetPhaseStatusPresentation(status) == value
                     for status, value in zip(STATUSES, presentations)):
                unchanged += 1
                continue
            else:
                updated += 1
            for status, value in zip(STATUSES, presentations):
                target.SetPhaseStatusPresentation(status, value)

        go_updated, go_unchanged, expected_go = _sync_graphic_overrides_in_tx(
            document, go_snapshot, source_doc
        )

        document.Regenerate()
        for name, presentations in snapshot:
            matches = [f for f in filters(document) if f.Name == name]
            if len(matches) != 1 or any(
                    matches[0].GetPhaseStatusPresentation(status) != value
                    for status, value in zip(STATUSES, presentations)):
                raise Exception(u"Kiem tra khong khop: {}".format(name))
        _verify_graphic_overrides(document, expected_go)

        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Rollback: {}".format(
                u"; ".join(failures.messages) or u"Transaction khong commit"))
        return created, updated, unchanged, go_updated, go_unchanged
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        raise
    finally:
        transaction.Dispose()


def has_changes(result):
    created, updated, _unchanged, go_updated, _go_unchanged = result
    return bool(created or updated or go_updated)


def format_result(result):
    created, updated, unchanged, go_updated, go_unchanged = result
    return u"Filter: tao {}, sua {}, giu {} | Override: sua {}, giu {}".format(
        created, updated, unchanged, go_updated, go_unchanged
    )


def get_link_type_path(host_doc, link_type, inst_path_map=None):
    try:
        ext_ref = link_type.GetExternalFileReference()
        if ext_ref is not None:
            model_path = ext_ref.GetAbsolutePath()
            if model_path is not None and not model_path.ServerPath:
                user_path = DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(model_path)
                if user_path:
                    return user_path
    except Exception:
        pass
    if inst_path_map is not None:
        mapped = inst_path_map.get(eid_val(link_type.Id))
        if mapped:
            return mapped
    return None


def collect_linked_targets(source_doc):
    inst_path_map = {}
    for inst in DB.FilteredElementCollector(source_doc).OfClass(DB.RevitLinkInstance):
        try:
            link_doc = inst.GetLinkDocument()
            if link_doc is not None and link_doc.PathName:
                inst_path_map[eid_val(inst.GetTypeId())] = link_doc.PathName
        except Exception:
            pass

    source_key = path_key(source_doc.PathName)
    seen = set()
    items = []
    link_types = sorted(
        DB.FilteredElementCollector(source_doc).OfClass(DB.RevitLinkType),
        key=lambda lt: elem_name(lt).lower()
    )
    for lt in link_types:
        try:
            if lt.IsNestedLink:
                continue
        except Exception:
            pass
        path = get_link_type_path(source_doc, lt, inst_path_map)
        if not path:
            continue
        key = path_key(path)
        if not key or key == source_key or key in seen:
            continue
        seen.add(key)
        is_loaded = False
        try:
            is_loaded = bool(DB.RevitLinkType.IsLoaded(source_doc, lt.Id))
        except Exception:
            pass
        items.append({
            "title": elem_name(lt),
            "path": path,
            "loaded": is_loaded,
        })
    return items


def _unload_single_link(host_doc, link_type):
    if not DB.RevitLinkType.IsLoaded(host_doc, link_type.Id):
        return None
    if host_doc.IsWorkshared:
        try:
            if link_type.UnloadLocally(None):
                return "local"
        except Exception:
            pass
    link_type.Unload(None)
    return "global"


def _reload_single_link(link_type, unload_mode):
    if unload_mode == "local":
        try:
            link_type.RevertLocalUnloadStatus()
            return
        except Exception:
            pass
    link_type.Reload()


def _unload_links_for_path(app, target_path):
    target_key = path_key(target_path)
    unloaded = []
    if not target_key:
        return unloaded

    host_docs = [
        d for d in app.Documents
        if not d.IsLinked and not d.IsFamilyDocument and not d.IsReadOnly
    ]
    for host_doc in host_docs:
        inst_path_map = {}
        for inst in DB.FilteredElementCollector(host_doc).OfClass(DB.RevitLinkInstance):
            try:
                ldoc = inst.GetLinkDocument()
                if ldoc is not None and ldoc.PathName:
                    inst_path_map[eid_val(inst.GetTypeId())] = ldoc.PathName
            except Exception:
                pass
        for lt in DB.FilteredElementCollector(host_doc).OfClass(DB.RevitLinkType):
            try:
                if lt.IsNestedLink:
                    continue
                if not DB.RevitLinkType.IsLoaded(host_doc, lt.Id):
                    continue
                lt_path = get_link_type_path(host_doc, lt, inst_path_map)
                if path_key(lt_path) == target_key:
                    mode = _unload_single_link(host_doc, lt)
                    if mode:
                        unloaded.append((lt, mode))
            except Exception:
                pass

    # If still loaded as a nested link inside a top-level link, unload top-level links holding it.
    still_linked = any(
        d.IsLinked and path_key(d.PathName) == target_key for d in app.Documents
    )
    if still_linked:
        for host_doc in host_docs:
            for lt in DB.FilteredElementCollector(host_doc).OfClass(DB.RevitLinkType):
                try:
                    if lt.IsNestedLink or not DB.RevitLinkType.IsLoaded(host_doc, lt.Id):
                        continue
                    mode = _unload_single_link(host_doc, lt)
                    if mode:
                        unloaded.append((lt, mode))
                    if not any(
                        d.IsLinked and path_key(d.PathName) == target_key
                        for d in app.Documents
                    ):
                        break
                except Exception:
                    pass
    return unloaded


def process_file(app, path, snapshot, go_snapshot, source_doc=None):
    if not path or not os.path.isfile(path):
        raise Exception(u"Khong tim thay file tren o dia: {}".format(path or "-"))
    document = None
    backup = None
    saved = False
    unloaded_links = []
    reloaded = False
    info = DB.BasicFileInfo.Extract(path)
    try:
        if info.IsWorkshared:
            raise Exception(u"File workshared: hay mo local trong Revit va chon che do file dang mo.")
        if str(app.VersionNumber) not in str(info.Format):
            raise Exception(u"Khac phien ban Revit ({}); khong tu nang cap file.".format(info.Format))
    finally:
        info.Dispose()
    try:
        unloaded_links = _unload_links_for_path(app, path)
        if any(d.IsLinked and path_key(d.PathName) == path_key(path) for d in app.Documents):
            raise Exception(
                u"File dang duoc load lam link trong mot file chi doc hoac khong the unload."
            )

        # Use an exclusive destination: never overwrite an existing backup.
        backup = path + ".phasefilters-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".bak"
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
        result = synchronize(document, snapshot, go_snapshot, source_doc)
        if has_changes(result):
            document.Save()
            saved = True
        return result, backup, bool(unloaded_links)
    except Exception as error:
        raise Exception(u"{} | Backup: {} | Da luu: {}".format(to_text(error), backup or "-", saved))
    finally:
        close_error = None
        if document is not None and not document.IsLinked:
            try:
                if not document.Close(False):
                    close_error = u"Khong dong duoc file; hay kiem tra trong Revit. Backup: {}".format(backup)
            except Exception as close_exc:
                close_error = u"Loi khi dong file ({}); Backup: {}".format(to_text(close_exc), backup)
        for lt, mode in reversed(unloaded_links):
            try:
                _reload_single_link(lt, mode)
                reloaded = True
            except Exception:
                pass
        if close_error:
            raise Exception(close_error)


def main():
    source = revit.doc
    if source is None or source.IsFamilyDocument:
        forms.alert(u"Hay mo project RVT mau truoc.", exitscript=True)
    available = sorted(filters(source), key=lambda f: f.Name.lower())
    selected = forms.SelectFromList.show(
        available, name_attr="Name", multiselect=True,
        title=u"Chon Phase Filters tu file mau: " + source.Title,
        button_name=u"Dung cac filter da chon")
    if not selected:
        return
    snapshot = [(f.Name, tuple(f.GetPhaseStatusPresentation(s) for s in STATUSES))
                for f in selected]
    go_snapshot = capture_graphic_overrides(source)

    mode = forms.CommandSwitchWindow.show(
        [MODE_OPEN, MODE_LINK, MODE_DISK],
        message=u"Chon loai file dich")
    if not mode:
        return
    app = source.Application
    opened = [d for d in app.Documents if not d.IsLinked]
    open_paths = set(path_key(d.PathName) for d in opened if d.PathName)
    is_disk = mode == MODE_DISK
    is_link = mode == MODE_LINK

    if is_disk:
        picked = forms.pick_file(file_ext="rvt", multi_file=True,
                                 title=u"Chon file dich (khong workshared)")
        if not picked:
            return
        if isinstance(picked, STRING_TYPES):
            picked = [picked]
        targets = []
        seen = set()
        for path in picked:
            key = path_key(path)
            if key not in seen:
                targets.append(path)
                seen.add(key)
        if any(path_key(p) in open_paths for p in targets):
            forms.alert(u"Co file dang mo (co the la file mau). Hay bo file do khoi danh sach, "
                        u"hoac dung che do File dang mo.", exitscript=True)
    elif is_link:
        link_items = collect_linked_targets(source)
        if not link_items:
            forms.alert(
                u"File dang mo khong co file Revit Link (RVT) nao tren o dia.",
                exitscript=True
            )
        selected_links = forms.SelectFromList.show(
            [LinkTarget(item) for item in link_items],
            multiselect=True,
            title=u"Chon file Revit Link cua: " + source.Title,
            button_name=u"Dong bo cac file link da chon"
        )
        if not selected_links:
            return
        targets = [item["path"] for item in selected_links]
        if any(path_key(p) in open_paths for p in targets):
            forms.alert(
                u"Co file link dang duoc mo truc tiep trong Revit.\n"
                u"Hay dong tab file do hoac dung che do 'File dang mo'.",
                exitscript=True
            )
    else:
        candidates = [Target(d) for d in opened
                      if not d.Equals(source) and not d.IsFamilyDocument and not d.IsReadOnly]
        if not candidates:
            forms.alert(
                u"Khong co project RVT nao khac dang mo (hoac tat ca deu la Family / Read-Only).",
                exitscript=True
            )
        targets = forms.SelectFromList.show(
            candidates, multiselect=True, title=u"Chon project dich dang mo",
            button_name=u"Chon file dich")
        if not targets:
            return

    if is_link:
        notice = (
            u"File link: tam unload link, sao luu .bak, cap nhat, luu file va reload link. "
            u"Bo qua workshared / khac phien ban."
        )
    elif is_disk:
        notice = (
            u"File tren o dia: sao luu .bak, cap nhat va luu tung file "
            u"(tu unload/reload neu dang la file link). Bo qua workshared / khac phien ban."
        )
    else:
        notice = u"File dang mo: chi cap nhat trong Revit, KHONG tu Save/Sync Central."

    if not forms.alert(
            u"Nguon: {}\n{} Phase Filters + Graphic Overrides -> {} files.\n{}\n"
            u"Ghi de 4 trang thai cua filter trung ten; tao filter thieu; "
            u"dong bo Graphic Overrides (Lines, Patterns, Halftone, Material).\n"
            u"Khong xoa filter du, khong doi Phase/Phase Filter cua view. Tiep tuc?".format(
                source.Title, len(snapshot), len(targets), notice), yes=True, no=True):
        return
    output = script.get_output()
    rows = []
    with forms.ProgressBar(title=u"Sync Phase {value}/{max_value}", cancellable=True) as progress:
        for index, target in enumerate(targets):
            if progress.cancelled:
                rows.append([u"Con lai", u"DA HUY", u"Chua xu ly", "-"])
                break
            label = target if (is_disk or is_link) else (target.PathName or target.Title)
            try:
                if is_disk or is_link:
                    result, backup, was_reloaded = process_file(
                        app, target, snapshot, go_snapshot, source
                    )
                    if has_changes(result):
                        state = u"DA LUU & RELOAD" if was_reloaded else u"DA LUU"
                    else:
                        state = u"KHONG DOI (DA RELOAD)" if was_reloaded else u"KHONG DOI"
                else:
                    result = synchronize(target, snapshot, go_snapshot, source)
                    backup = "-"
                    state = u"CHUA LUU" if has_changes(result) else u"KHONG DOI"
                rows.append([label, state, format_result(result), backup])
            except Exception as error:
                rows.append([label, u"LOI / BO QUA", to_text(error), "-"])
            progress.update_progress(index + 1, len(targets))
    output.print_table(table_data=rows,
                       columns=[u"File", u"Trang thai", u"Ket qua", u"Backup"],
                       title="Sync Phase Filters & Graphic Overrides")
    forms.alert(u"Da ket thuc. Xem bang ket qua tung file trong pyRevit Output.\n"
                u"File dang mo can tu Save / Sync Central.")


if __name__ == "__main__":
    main()
