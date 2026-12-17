# -*- coding: utf-8 -*-
"""Revit Material Editor core utilities (IronPython 2.7 / Revit 2020-2025+)."""

import os
import re
import clr

clr.AddReference("System")
clr.AddReference("System.Drawing")
clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")

import System
from System.Drawing import Bitmap, Graphics, Drawing2D
from Autodesk.Revit import DB, UI
from Autodesk.Revit.DB import (
    AppearanceAssetElement,
    BuiltInParameter,
    ElementId,
    FillPatternElement,
    FillPatternTarget,
    FilteredElementCollector,
    Material,
    Transaction,
)
from Autodesk.Revit.DB.Visual import (
    AppearanceAssetEditScope,
    AssetProperty,
    AssetPropertyDoubleArray4d,
    AssetPropertyString,
    AssetType,
)

try:
    unicode
except NameError:
    unicode = str


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".tga")

PBR_RULES = [
    ("diffuse", {
        "keywords": ["albedo", "basecolor", "base_color", "diffuse", "diff", "color", "col", "base"],
        "slot": "generic_diffuse",
        "is_bump": False,
    }),
    ("bump", {
        "keywords": ["normal", "norm", "nrm", "bump", "height", "disp", "displacement"],
        "slot": "generic_bump_map",
        "is_bump": True,
    }),
    ("gloss", {
        "keywords": ["glossiness", "gloss", "roughness", "rough", "specular", "spec"],
        "slot": "generic_glossiness",
        "is_bump": False,
    }),
    ("reflectivity", {
        "keywords": ["metallic", "metalness", "metal", "reflectivity", "refl"],
        "slot": "generic_reflectivity_at_0deg",
        "is_bump": False,
    }),
]

DIFFUSE_SLOT_CANDIDATES = [
    "generic_diffuse",
    "wallpaint_color",
    "masonry_color",
    "wood_color",
    "metal_color",
    "ceramic_color",
    "stone_color",
    "concrete_color",
    "plasticvinyl_color",
    "glazing_transmittance_color",
    "solidglass_transmittance_color",
    "water_tint_color",
    "layered_diffuse",
]


def get_id_int(eid):
    """Return integer value of ElementId across Revit <=2023 (.IntegerValue) and 2024+ (.Value)."""
    if eid is None:
        return -1
    if hasattr(eid, "Value"):
        return int(eid.Value)
    return int(eid.IntegerValue)


def make_element_id(id_int):
    """Create ElementId from integer across Revit <=2023 and 2024+."""
    try:
        return ElementId(System.Int64(id_int))
    except Exception:
        return ElementId(int(id_int))


def to_unicode(val):
    if val is None:
        return u""
    if isinstance(val, unicode):
        return val
    try:
        return val.decode("utf-8")
    except Exception:
        try:
            return unicode(str(val))
        except Exception:
            return u""


def _get_param(elem, bip_names, fallback_names):
    for bip_name in bip_names:
        bip = getattr(BuiltInParameter, bip_name, None)
        if bip is not None:
            try:
                p = elem.get_Parameter(bip)
                if p is not None:
                    return p
            except Exception:
                pass
    for name in fallback_names:
        try:
            p = elem.LookupParameter(name)
            if p is not None:
                return p
        except Exception:
            pass
    return None


def get_param_str(elem, bip_names, fallback_names):
    p = _get_param(elem, bip_names, fallback_names)
    if p is None or not p.HasValue:
        return u""
    try:
        val = p.AsString()
        if val is None:
            val = p.AsValueString()
        return to_unicode(val)
    except Exception:
        return u""


def set_param_str(elem, bip_names, fallback_names, value):
    p = _get_param(elem, bip_names, fallback_names)
    if p is None or p.IsReadOnly:
        return False
    try:
        p.Set(to_unicode(value))
        return True
    except Exception:
        return False


IDENTITY_FIELDS = {
    "Manufacturer": (["ALL_MODEL_MANUFACTURER"], ["Manufacturer"]),
    "Model": (["ALL_MODEL_MODEL"], ["Model"]),
    "Keynote": (["KEYNOTE_PARAM"], ["Keynote"]),
    "Mark": (["ALL_MODEL_MARK"], ["Mark"]),
    "Description": (["ALL_MODEL_DESCRIPTION"], ["Description"]),
    "Comments": (["ALL_MODEL_INSTANCE_COMMENTS"], ["Comments"]),
}


def get_material_identity(mat):
    data = {}
    for key, (bips, names) in IDENTITY_FIELDS.items():
        data[key] = get_param_str(mat, bips, names)
    return data


def set_material_identity(mat, data_dict):
    updated = 0
    for key, (bips, names) in IDENTITY_FIELDS.items():
        if key in data_dict and data_dict[key] is not None:
            if set_param_str(mat, bips, names, data_dict[key]):
                updated += 1
    return updated


def get_revit_texture_search_paths(doc):
    """Collect candidate base directories where Revit stores or searches textures."""
    paths = []
    common_tex = r"C:\Program Files (x86)\Common Files\Autodesk Shared\Materials\Textures"
    if os.path.isdir(common_tex):
        paths.append(common_tex)
        for sub in ("1", "2", "3"):
            mats_dir = os.path.join(common_tex, sub, "Mats")
            if os.path.isdir(mats_dir):
                paths.append(mats_dir)

    try:
        if doc and doc.PathName:
            doc_dir = os.path.dirname(doc.PathName)
            if doc_dir and os.path.isdir(doc_dir):
                paths.append(doc_dir)
    except Exception:
        pass

    return paths


def resolve_texture_path(raw_path, search_paths):
    """Resolve a Revit unifiedbitmap_Bitmap string (which may contain '|' or relative paths)."""
    if not raw_path:
        return None
    # Revit may store fallback paths separated by '|'
    candidates = [p.strip() for p in raw_path.split("|") if p.strip()]
    for cand in candidates:
        norm = cand.replace("/", os.sep)
        if os.path.isabs(norm) and os.path.isfile(norm):
            return norm
        for base in search_paths:
            joined = os.path.join(base, norm)
            if os.path.isfile(joined):
                return joined
            # Also try basename directly in search folder
            base_only = os.path.join(base, os.path.basename(norm))
            if os.path.isfile(base_only):
                return base_only
    return None


def _iter_asset_properties(asset_or_prop):
    """Yield all nested AssetProperty objects inside an Asset or AssetProperty."""
    if asset_or_prop is None:
        return
    try:
        size = asset_or_prop.Size
    except Exception:
        size = 0
    for i in range(size):
        try:
            prop = asset_or_prop[i]
            yield prop
        except Exception:
            continue


def _collect_bitmap_props_recursive(asset_node, results, visited_names):
    """Recursively collect (slot_name, prop_obj, raw_path) for UnifiedBitmap properties."""
    if asset_node is None:
        return
    for prop in _iter_asset_properties(asset_node):
        prop_name = getattr(prop, "Name", "")
        if prop_name in ("unifiedbitmap_Bitmap", "UnifiedBitmap_Bitmap"):
            try:
                val = to_unicode(prop.Value)
            except Exception:
                val = u""
            if val:
                results.append((getattr(asset_node, "Name", "Bitmap"), prop, val))
        try:
            n_conn = prop.NumberOfConnectedProperties
        except Exception:
            n_conn = 0
        for idx in range(n_conn):
            try:
                conn = prop.GetConnectedProperty(idx)
                _collect_bitmap_props_recursive(conn, results, visited_names)
            except Exception:
                pass


def get_material_texture_paths(doc, mat, search_paths=None):
    """Return list of (slot_name, raw_path, resolved_path_or_None) for a Material."""
    if search_paths is None:
        search_paths = get_revit_texture_search_paths(doc)
    if mat.AppearanceAssetId == ElementId.InvalidElementId:
        return []
    asset_elem = doc.GetElement(mat.AppearanceAssetId)
    if asset_elem is None:
        return []
    try:
        asset = asset_elem.GetRenderingAsset()
    except Exception:
        return []
    if asset is None:
        return []

    raw_items = []
    _collect_bitmap_props_recursive(asset, raw_items, set())
    out = []
    for slot_name, _prop, raw_val in raw_items:
        resolved = resolve_texture_path(raw_val, search_paths)
        out.append((slot_name, raw_val, resolved))
    return out


def compute_image_average_rgb(image_path):
    """Fast average RGB (0..255) using System.Drawing.Bitmap downsampled to 24x24."""
    bmp = None
    small = None
    try:
        bmp = Bitmap(image_path)
        w, h = 24, 24
        small = Bitmap(w, h)
        g = Graphics.FromImage(small)
        try:
            g.InterpolationMode = Drawing2D.InterpolationMode.HighQualityBilinear
            g.DrawImage(bmp, 0, 0, w, h)
        finally:
            g.Dispose()

        r_sum = 0
        g_sum = 0
        b_sum = 0
        count = w * h
        for x in range(w):
            for y in range(h):
                px = small.GetPixel(x, y)
                r_sum += px.R
                g_sum += px.G
                b_sum += px.B
        return (
            int(round(float(r_sum) / count)),
            int(round(float(g_sum) / count)),
            int(round(float(b_sum) / count)),
        )
    finally:
        if small is not None:
            small.Dispose()
        if bmp is not None:
            bmp.Dispose()


def _extract_color_from_prop(prop):
    """Extract (r, g, b) 0..255 from AssetPropertyDoubleArray4d."""
    if prop is None:
        return None
    try:
        if isinstance(prop, AssetPropertyDoubleArray4d) or hasattr(prop, "GetValueAsDoubles"):
            vals = prop.GetValueAsDoubles()
            if vals and vals.Count >= 3:
                r = max(0, min(255, int(round(vals[0] * 255.0))))
                g = max(0, min(255, int(round(vals[1] * 255.0))))
                b = max(0, min(255, int(round(vals[2] * 255.0))))
                return (r, g, b)
    except Exception:
        pass
    return None


def _blend_with_tint(rgb, asset):
    """If common_Tint_toggle is enabled on the asset, multiply-blend with common_Tint_color."""
    try:
        tint_toggle = asset.FindByName("common_Tint_toggle")
        if tint_toggle is not None and bool(tint_toggle.Value):
            tint_prop = asset.FindByName("common_Tint_color")
            tint_rgb = _extract_color_from_prop(tint_prop)
            if tint_rgb is not None:
                return (
                    int(round(rgb[0] * (tint_rgb[0] / 255.0))),
                    int(round(rgb[1] * (tint_rgb[1] / 255.0))),
                    int(round(rgb[2] * (tint_rgb[2] / 255.0))),
                )
    except Exception:
        pass
    return rgb


def get_appearance_average_rgb(doc, mat, search_paths=None):
    """Compute representative RGB (0..255) from Material's Appearance texture or color/tint.

    Returns (rgb_tuple_or_None, source_description).
    """
    if search_paths is None:
        search_paths = get_revit_texture_search_paths(doc)
    if mat.AppearanceAssetId == ElementId.InvalidElementId:
        return None, u"Không có Appearance Asset"

    asset_elem = doc.GetElement(mat.AppearanceAssetId)
    if asset_elem is None:
        return None, u"Appearance Asset không tồn tại"

    try:
        asset = asset_elem.GetRenderingAsset()
    except Exception:
        return None, u"Không đọc được Rendering Asset"
    if asset is None:
        return None, u"Rendering Asset rỗng"

    # 1. Check diffuse/albedo slot texture first
    for slot_name in DIFFUSE_SLOT_CANDIDATES:
        prop = asset.FindByName(slot_name)
        if prop is None:
            continue
        try:
            if prop.NumberOfConnectedProperties > 0:
                bitmaps = []
                _collect_bitmap_props_recursive(prop.GetConnectedProperty(0), bitmaps, set())
                for _sname, _p, raw_val in bitmaps:
                    resolved = resolve_texture_path(raw_val, search_paths)
                    if resolved:
                        rgb = compute_image_average_rgb(resolved)
                        rgb = _blend_with_tint(rgb, asset)
                        return rgb, u"Texture ({})".format(os.path.basename(resolved))
        except Exception:
            pass

    # 2. Check any connected bitmap in the asset as fallback
    all_bitmaps = []
    _collect_bitmap_props_recursive(asset, all_bitmaps, set())
    for _sname, _p, raw_val in all_bitmaps:
        resolved = resolve_texture_path(raw_val, search_paths)
        if resolved:
            rgb = compute_image_average_rgb(resolved)
            rgb = _blend_with_tint(rgb, asset)
            return rgb, u"Texture ({})".format(os.path.basename(resolved))

    # 3. Fallback to diffuse color property or tint color
    for slot_name in DIFFUSE_SLOT_CANDIDATES:
        prop = asset.FindByName(slot_name)
        rgb = _extract_color_from_prop(prop)
        if rgb is not None:
            rgb = _blend_with_tint(rgb, asset)
            return rgb, u"Appearance Color ({})".format(slot_name)

    tint_prop = asset.FindByName("common_Tint_color")
    tint_rgb = _extract_color_from_prop(tint_prop)
    if tint_rgb is not None:
        return tint_rgb, u"Tint Color"

    return None, u"Không tìm thấy màu/texture"


def sync_shading_from_appearance(doc, materials, disable_use_render_appearance=True):
    """Sync Graphics Shading Color from Appearance average texture/color."""
    search_paths = get_revit_texture_search_paths(doc)
    synced = 0
    skipped = 0
    details = []
    with Transaction(doc, "Sync Graphics Color from Appearance") as t:
        t.Start()
        for mat in materials:
            rgb, src = get_appearance_average_rgb(doc, mat, search_paths)
            if rgb is None:
                skipped += 1
                details.append((mat.Name, False, src))
                continue
            mat.Color = DB.Color(rgb[0], rgb[1], rgb[2])
            if disable_use_render_appearance:
                try:
                    mat.UseRenderAppearanceForShading = False
                except Exception:
                    pass
            synced += 1
            details.append((mat.Name, True, u"RGB({},{},{}) <- {}".format(rgb[0], rgb[1], rgb[2], src)))
        t.Commit()
    return synced, skipped, details


def get_fill_patterns(doc):
    """Return (all_patterns, drafting_patterns) sorted by name."""
    all_pats = []
    drafting_pats = []
    col = FilteredElementCollector(doc).OfClass(FillPatternElement)
    for fpe in col:
        try:
            fp = fpe.GetFillPattern()
            item = (fpe.Name, get_id_int(fpe.Id), fp.Target)
            all_pats.append(item)
            if fp.Target == FillPatternTarget.Drafting:
                drafting_pats.append(item)
        except Exception:
            pass
    all_pats.sort(key=lambda x: x[0].lower())
    drafting_pats.sort(key=lambda x: x[0].lower())
    return all_pats, drafting_pats


def batch_apply_hatch(doc, materials, settings):
    """Apply Surface/Cut Foreground & Background patterns and colors to materials.

    settings keys:
      surf_fg_pat_id, surf_fg_color, surf_bg_pat_id, surf_bg_color,
      cut_fg_pat_id, cut_fg_color, cut_bg_pat_id, cut_bg_color
    Any key omitted or None is left untouched.
    """
    updated = 0
    with Transaction(doc, "Batch Apply Material Hatch Patterns") as t:
        t.Start()
        for mat in materials:
            changed = False
            if settings.get("surf_fg_pat_id") is not None:
                eid = make_element_id(settings["surf_fg_pat_id"]) if settings["surf_fg_pat_id"] != -1 else ElementId.InvalidElementId
                if hasattr(mat, "SurfaceForegroundPatternId"):
                    mat.SurfaceForegroundPatternId = eid
                else:
                    mat.SurfacePatternId = eid
                changed = True
            if settings.get("surf_fg_color") is not None:
                r, g, b = settings["surf_fg_color"]
                c = DB.Color(r, g, b)
                if hasattr(mat, "SurfaceForegroundPatternColor"):
                    mat.SurfaceForegroundPatternColor = c
                else:
                    mat.SurfacePatternColor = c
                changed = True

            if settings.get("surf_bg_pat_id") is not None and hasattr(mat, "SurfaceBackgroundPatternId"):
                eid = make_element_id(settings["surf_bg_pat_id"]) if settings["surf_bg_pat_id"] != -1 else ElementId.InvalidElementId
                mat.SurfaceBackgroundPatternId = eid
                changed = True
            if settings.get("surf_bg_color") is not None and hasattr(mat, "SurfaceBackgroundPatternColor"):
                r, g, b = settings["surf_bg_color"]
                mat.SurfaceBackgroundPatternColor = DB.Color(r, g, b)
                changed = True

            if settings.get("cut_fg_pat_id") is not None:
                eid = make_element_id(settings["cut_fg_pat_id"]) if settings["cut_fg_pat_id"] != -1 else ElementId.InvalidElementId
                if hasattr(mat, "CutForegroundPatternId"):
                    mat.CutForegroundPatternId = eid
                else:
                    mat.CutPatternId = eid
                changed = True
            if settings.get("cut_fg_color") is not None:
                r, g, b = settings["cut_fg_color"]
                c = DB.Color(r, g, b)
                if hasattr(mat, "CutForegroundPatternColor"):
                    mat.CutForegroundPatternColor = c
                else:
                    mat.CutPatternColor = c
                changed = True

            if settings.get("cut_bg_pat_id") is not None and hasattr(mat, "CutBackgroundPatternId"):
                eid = make_element_id(settings["cut_bg_pat_id"]) if settings["cut_bg_pat_id"] != -1 else ElementId.InvalidElementId
                mat.CutBackgroundPatternId = eid
                changed = True
            if settings.get("cut_bg_color") is not None and hasattr(mat, "CutBackgroundPatternColor"):
                r, g, b = settings["cut_bg_color"]
                mat.CutBackgroundPatternColor = DB.Color(r, g, b)
                changed = True

            if changed:
                updated += 1
        t.Commit()
    return updated


def batch_rename_materials(doc, materials, prefix=u"", suffix=u"", find_text=u"", replace_text=u""):
    """Rename materials with Find/Replace + Prefix + Suffix, avoiding duplicate names."""
    existing_names = set(m.Name for m in FilteredElementCollector(doc).OfClass(Material))
    renamed = 0
    errors = []
    with Transaction(doc, "Batch Rename Materials") as t:
        t.Start()
        for mat in materials:
            old_name = mat.Name
            new_name = old_name
            if find_text:
                new_name = new_name.replace(find_text, replace_text)
            new_name = u"{}{}{}".format(prefix or u"", new_name, suffix or u"")
            if new_name == old_name or not new_name.strip():
                continue
            if new_name in existing_names:
                errors.append((old_name, u"Tên '{}' đã tồn tại".format(new_name)))
                continue
            try:
                mat.Name = new_name
                existing_names.discard(old_name)
                existing_names.add(new_name)
                renamed += 1
            except Exception as ex:
                errors.append((old_name, to_unicode(ex)))
        t.Commit()
    return renamed, errors


def find_used_material_ids(doc):
    """Deep scan of all elements, painted faces, compound structures, categories, and parameters."""
    all_mat_ids = set(get_id_int(m.Id) for m in FilteredElementCollector(doc).OfClass(Material))
    used_ids = set()

    # 1. Instances and Types: GetMaterialIds(False/True), CompoundStructure, ElementId Parameters
    for is_type in (False, True):
        col = FilteredElementCollector(doc)
        col = col.WhereElementIsElementType() if is_type else col.WhereElementIsNotElementType()
        for elem in col:
            if isinstance(elem, Material):
                continue
            try:
                for mid in elem.GetMaterialIds(False):
                    used_ids.add(get_id_int(mid))
            except Exception:
                pass
            try:
                for mid in elem.GetMaterialIds(True):
                    used_ids.add(get_id_int(mid))
            except Exception:
                pass
            try:
                if hasattr(elem, "GetCompoundStructure"):
                    cs = elem.GetCompoundStructure()
                    if cs is not None:
                        for layer in cs.GetLayers():
                            lid = get_id_int(layer.MaterialId)
                            if lid in all_mat_ids:
                                used_ids.add(lid)
            except Exception:
                pass
            try:
                for p in elem.Parameters:
                    if p.StorageType == DB.StorageType.ElementId and p.HasValue:
                        pid = get_id_int(p.AsElementId())
                        if pid in all_mat_ids:
                            used_ids.add(pid)
            except Exception:
                pass

    # 2. Categories & SubCategories (Object Styles)
    def _scan_cats(cat_collection):
        if cat_collection is None:
            return
        for cat in cat_collection:
            try:
                if cat.Material is not None:
                    used_ids.add(get_id_int(cat.Material.Id))
            except Exception:
                pass
            try:
                _scan_cats(cat.SubCategories)
            except Exception:
                pass

    try:
        _scan_cats(doc.Settings.Categories)
    except Exception:
        pass

    return used_ids


def find_missing_textures(doc):
    """Return list of dicts for materials with missing texture files."""
    search_paths = get_revit_texture_search_paths(doc)
    missing = []
    for mat in FilteredElementCollector(doc).OfClass(Material):
        tex_list = get_material_texture_paths(doc, mat, search_paths)
        for slot_name, raw_path, resolved in tex_list:
            if resolved is None:
                missing.append({
                    "material_id": get_id_int(mat.Id),
                    "material_name": mat.Name,
                    "slot": slot_name,
                    "raw_path": raw_path,
                })
    return missing


def relink_missing_textures(doc, folder_path):
    """Search folder_path recursively for missing texture filenames and relink them."""
    file_index = {}
    for root, _dirs, files in os.walk(folder_path):
        for fname in files:
            if fname.lower().endswith(IMAGE_EXTENSIONS):
                key = fname.lower()
                if key not in file_index:
                    file_index[key] = os.path.join(root, fname)

    if not file_index:
        return 0, 0

    search_paths = get_revit_texture_search_paths(doc)
    relinked_count = 0
    materials_updated = 0

    with Transaction(doc, "Relink Missing Material Textures") as t:
        t.Start()
        for mat in FilteredElementCollector(doc).OfClass(Material):
            if mat.AppearanceAssetId == ElementId.InvalidElementId:
                continue
            tex_list = get_material_texture_paths(doc, mat, search_paths)
            needs_fix = [item for item in tex_list if item[2] is None]
            if not needs_fix:
                continue

            # Check if any missing filename exists in file_index
            any_match = False
            for _slot, raw_val, _res in needs_fix:
                first_cand = raw_val.split("|")[0].strip().replace("/", os.sep)
                if os.path.basename(first_cand).lower() in file_index:
                    any_match = True
                    break
            if not any_match:
                continue

            try:
                with AppearanceAssetEditScope(doc) as scope:
                    editable = scope.Start(mat.AppearanceAssetId)
                    props = []
                    _collect_bitmap_props_recursive(editable, props, set())
                    changed_this_mat = False
                    for _slot, prop, raw_val in props:
                        if resolve_texture_path(raw_val, search_paths) is not None:
                            continue
                        first_cand = raw_val.split("|")[0].strip().replace("/", os.sep)
                        bname = os.path.basename(first_cand).lower()
                        if bname in file_index:
                            prop.Value = file_index[bname]
                            relinked_count += 1
                            changed_this_mat = True
                    if changed_this_mat:
                        scope.Commit(True)
                        materials_updated += 1
                    else:
                        scope.Cancel()
            except Exception:
                pass
        t.Commit()
    return relinked_count, materials_updated


def purge_materials(doc, material_ids):
    """Delete given material IDs safely, returning (deleted_count, failed_names)."""
    deleted = 0
    failed = []
    with Transaction(doc, "Purge Unused Materials") as t:
        t.Start()
        for mid in material_ids:
            eid = make_element_id(mid)
            mat = doc.GetElement(eid)
            mname = mat.Name if mat else str(mid)
            try:
                res = doc.Delete(eid)
                if res and res.Count > 0:
                    deleted += 1
                else:
                    failed.append(mname)
            except Exception:
                failed.append(mname)
        t.Commit()
    return deleted, failed


def detect_pbr_role(filename):
    """Identify PBR role from filename using PBR_RULES."""
    fname_lower = os.path.splitext(filename)[0].lower()
    for role, rule in PBR_RULES:
        for kw in rule["keywords"]:
            if kw in fname_lower:
                return role
    return None


def scan_pbr_folder(folder_path, scan_subfolders=False):
    """Scan folder (or subfolders) and return list of dicts: {name, maps: {role: filepath}}."""
    groups = []
    if not os.path.isdir(folder_path):
        return groups

    def _scan_single_dir(dir_path):
        maps = {}
        try:
            entries = sorted(os.listdir(dir_path))
        except Exception:
            return maps
        for fname in entries:
            full = os.path.join(dir_path, fname)
            if not os.path.isfile(full):
                continue
            if not fname.lower().endswith(IMAGE_EXTENSIONS):
                continue
            role = detect_pbr_role(fname)
            if role and role not in maps:
                maps[role] = full
        return maps

    if scan_subfolders:
        for root, _dirs, _files in os.walk(folder_path):
            maps = _scan_single_dir(root)
            if maps:
                mat_name = os.path.basename(root)
                groups.append({"name": mat_name, "folder": root, "maps": maps})
    else:
        maps = _scan_single_dir(folder_path)
        if maps:
            groups.append({
                "name": os.path.basename(folder_path.rstrip("\\/")),
                "folder": folder_path,
                "maps": maps,
            })
    return groups


def _get_generic_asset_template(doc):
    assets = doc.Application.GetAssets(AssetType.Appearance)
    for asset in assets:
        if asset.Name == "Generic":
            return asset
    for asset in assets:
        return asset
    return None


def _connect_bitmap_to_slot(editable_asset, slot_name, image_path, is_bump=False, bump_amount=0.3):
    asset_prop = editable_asset.FindByName(slot_name)
    if asset_prop is None:
        return False

    if asset_prop.NumberOfConnectedProperties == 0:
        try:
            asset_prop.AddConnectedAsset("UnifiedBitmap")
        except Exception:
            pass

    if asset_prop.NumberOfConnectedProperties == 0:
        return False

    bitmap_node = asset_prop.GetConnectedProperty(0)
    if bitmap_node is None:
        return False

    path_prop = bitmap_node.FindByName("unifiedbitmap_Bitmap")
    if path_prop is None:
        path_prop = bitmap_node.FindByName("UnifiedBitmap_Bitmap")
    if path_prop is None:
        return False

    path_prop.Value = image_path

    if is_bump:
        bump_on = editable_asset.FindByName(slot_name + "_on")
        if bump_on is not None:
            try:
                bump_on.Value = True
            except Exception:
                pass
        bump_amt = editable_asset.FindByName(slot_name + "_amount")
        if bump_amt is None:
            bump_amt = editable_asset.FindByName("generic_bump_amount")
        if bump_amt is not None:
            try:
                bump_amt.Value = float(bump_amount)
            except Exception:
                pass
    return True


def create_pbr_materials(doc, pbr_groups, prefix=u"", bump_amount=0.3, sync_shading=True):
    """Create Revit Materials + AppearanceAssets from scanned PBR groups."""
    template = _get_generic_asset_template(doc)
    if template is None:
        raise RuntimeError(u"Không tìm thấy Generic Appearance Asset template trong Revit.")

    existing_names = set(m.Name for m in FilteredElementCollector(doc).OfClass(Material))
    rule_lookup = dict(PBR_RULES)
    created = []
    skipped = []

    with Transaction(doc, "Create PBR Materials") as t:
        t.Start()
        for grp in pbr_groups:
            mat_name = u"{}{}".format(prefix or u"", grp["name"])
            if mat_name in existing_names:
                skipped.append((mat_name, u"Tên vật liệu đã tồn tại"))
                continue

            new_mat_id = Material.Create(doc, mat_name)
            new_mat = doc.GetElement(new_mat_id)
            asset_name = mat_name + "_Appearance"
            # Ensure unique asset name
            existing_assets = set(a.Name for a in FilteredElementCollector(doc).OfClass(AppearanceAssetElement))
            if asset_name in existing_assets:
                idx = 1
                while u"{}_{}".format(asset_name, idx) in existing_assets:
                    idx += 1
                asset_name = u"{}_{}".format(asset_name, idx)

            new_asset_elem = AppearanceAssetElement.Create(doc, asset_name, template)
            new_mat.AppearanceAssetId = new_asset_elem.Id

            loaded_slots = []
            with AppearanceAssetEditScope(doc) as scope:
                editable = scope.Start(new_asset_elem.Id)
                for role, img_path in grp["maps"].items():
                    rule = rule_lookup.get(role)
                    if not rule:
                        continue
                    ok = _connect_bitmap_to_slot(
                        editable,
                        rule["slot"],
                        img_path,
                        is_bump=rule.get("is_bump", False),
                        bump_amount=bump_amount,
                    )
                    if ok:
                        loaded_slots.append(role)
                scope.Commit(True)

            if sync_shading and "diffuse" in grp["maps"]:
                try:
                    rgb = compute_image_average_rgb(grp["maps"]["diffuse"])
                    new_mat.Color = DB.Color(rgb[0], rgb[1], rgb[2])
                    new_mat.UseRenderAppearanceForShading = False
                except Exception:
                    pass
            else:
                try:
                    new_mat.UseRenderAppearanceForShading = True
                except Exception:
                    pass

            existing_names.add(mat_name)
            created.append((get_id_int(new_mat.Id), mat_name, loaded_slots))
        t.Commit()
    return created, skipped


def pick_material_from_face(uidoc, doc):
    """Prompt user to pick a face and resolve its Material ID (Painted -> Face -> Category)."""
    ref = uidoc.Selection.PickObject(
        UI.Selection.ObjectType.Face,
        u"Chọn một mặt trên mô hình để hút vật liệu (ESC để hủy)",
    )
    if not ref:
        return None, u"Đã hủy chọn"

    elem = doc.GetElement(ref)
    if elem is None:
        return None, u"Không lấy được Element"

    face = elem.GetGeometryObjectFromReference(ref)
    mat_id = ElementId.InvalidElementId
    source = u""

    if face is not None:
        try:
            if doc.IsPainted(elem.Id, face):
                mat_id = doc.GetPaintedMaterial(elem.Id, face)
                source = u"Paint"
        except Exception:
            pass

        if mat_id == ElementId.InvalidElementId:
            try:
                mat_id = face.MaterialElementId
                if mat_id != ElementId.InvalidElementId:
                    source = u"Face"
            except Exception:
                pass

    if mat_id == ElementId.InvalidElementId:
        try:
            if elem.Category is not None and elem.Category.Material is not None:
                mat_id = elem.Category.Material.Id
                source = u"Category ({})".format(elem.Category.Name)
        except Exception:
            pass

    if mat_id == ElementId.InvalidElementId:
        return None, u"Mặt được chọn không có vật liệu (<By Category> chưa gán hoặc Nested Family)."

    return get_id_int(mat_id), source


STANDARD_SLOT_LABELS = [
    ("generic_diffuse", u"Diffuse / Albedo"),
    ("generic_bump_map", u"Bump / Normal"),
    ("generic_glossiness", u"Glossiness / Roughness"),
    ("generic_reflectivity_at_0deg", u"Reflectivity / Metallic"),
    ("generic_transparency_map", u"Transparency / Opacity"),
    ("generic_cutout_opacity", u"Cutout / Alpha"),
]


def get_primary_diffuse_filename(doc, mat, search_paths=None):
    """Return (basename_or_empty, is_missing) for the material's main texture."""
    tex_list = get_material_texture_paths(doc, mat, search_paths)
    if not tex_list:
        return u"", False
    # Prefer diffuse/color slot if present
    chosen = tex_list[0]
    for slot_name, raw_val, resolved in tex_list:
        sl = slot_name.lower()
        if "diffuse" in sl or "color" in sl or "albedo" in sl:
            chosen = (slot_name, raw_val, resolved)
            break
    raw_first = chosen[1].split("|")[0].strip().replace("/", os.sep)
    bname = os.path.basename(raw_first)
    any_missing = any(res is None for _s, _r, res in tex_list)
    return bname, any_missing


def get_material_appearance_details(doc, mat, search_paths=None):
    """Return structured appearance asset info and texture slots for UI display."""
    if search_paths is None:
        search_paths = get_revit_texture_search_paths(doc)

    info = {
        "has_asset": False,
        "asset_name": u"<Chưa có Appearance Asset>",
        "slots": [],
    }
    if mat.AppearanceAssetId == ElementId.InvalidElementId:
        return info

    asset_elem = doc.GetElement(mat.AppearanceAssetId)
    if asset_elem is None:
        return info

    info["has_asset"] = True
    info["asset_name"] = to_unicode(asset_elem.Name)
    try:
        asset = asset_elem.GetRenderingAsset()
    except Exception:
        asset = None
    if asset is None:
        return info

    seen_slots = set()
    # 1. Inspect standard slots present on this shader
    for slot_name, label in STANDARD_SLOT_LABELS:
        prop = asset.FindByName(slot_name)
        if prop is None:
            continue
        seen_slots.add(slot_name)
        raw_path = u""
        resolved = None
        if getattr(prop, "NumberOfConnectedProperties", 0) > 0:
            bitmaps = []
            _collect_bitmap_props_recursive(prop.GetConnectedProperty(0), bitmaps, set())
            if bitmaps:
                raw_path = bitmaps[0][2]
                resolved = resolve_texture_path(raw_path, search_paths)
        status = u"Empty" if not raw_path else (u"OK" if resolved else u"Missing")
        info["slots"].append({
            "slot_name": slot_name,
            "label": label,
            "raw_path": raw_path,
            "resolved_path": resolved,
            "status": status,
        })

    # 2. Also include any other connected bitmap props (e.g., Masonry/Wood/Concrete shaders)
    extra_bitmaps = []
    _collect_bitmap_props_recursive(asset, extra_bitmaps, set())
    for sname, _p, raw_val in extra_bitmaps:
        # Check if already covered
        if any(s["raw_path"] == raw_val for s in info["slots"]):
            continue
        resolved = resolve_texture_path(raw_val, search_paths)
        info["slots"].append({
            "slot_name": sname,
            "label": to_unicode(sname),
            "raw_path": raw_val,
            "resolved_path": resolved,
            "status": u"OK" if resolved else u"Missing",
        })

    return info


def set_material_slot_texture(doc, mat, slot_name, image_path):
    """Set or clear (when image_path is None) a texture on a specific Appearance slot."""
    with Transaction(doc, "Update Material Texture") as t:
        t.Start()
        if mat.AppearanceAssetId == ElementId.InvalidElementId:
            template = _get_generic_asset_template(doc)
            if template is None:
                t.RollBack()
                return False, u"Không tìm thấy Generic Appearance Asset template."
            asset_name = mat.Name + "_Appearance"
            existing_assets = set(a.Name for a in FilteredElementCollector(doc).OfClass(AppearanceAssetElement))
            if asset_name in existing_assets:
                idx = 1
                while u"{}_{}".format(asset_name, idx) in existing_assets:
                    idx += 1
                asset_name = u"{}_{}".format(asset_name, idx)
            new_asset = AppearanceAssetElement.Create(doc, asset_name, template)
            mat.AppearanceAssetId = new_asset.Id

        with AppearanceAssetEditScope(doc) as scope:
            editable = scope.Start(mat.AppearanceAssetId)
            if image_path:
                is_bump = "bump" in slot_name.lower()
                ok = _connect_bitmap_to_slot(editable, slot_name, image_path, is_bump=is_bump, bump_amount=0.3)
                if not ok:
                    scope.Cancel()
                    t.RollBack()
                    return False, u"Slot '{}' không hỗ trợ gắn UnifiedBitmap trên shader này.".format(slot_name)
            else:
                prop = editable.FindByName(slot_name)
                if prop is not None and getattr(prop, "NumberOfConnectedProperties", 0) > 0:
                    try:
                        prop.RemoveConnectedAsset()
                    except Exception:
                        pass
                if "bump" in slot_name.lower():
                    bump_on = editable.FindByName(slot_name + "_on")
                    if bump_on is not None:
                        try:
                            bump_on.Value = False
                        except Exception:
                            pass
            scope.Commit(True)
        t.Commit()
    return True, u"Đã cập nhật texture."


def save_single_material(doc, mat, changes):
    """Save edited properties of a single Material in one Transaction.

    changes dict may include:
      name, material_class, color (r,g,b), use_render_appearance (bool),
      surf_fg_pat_id, surf_fg_color, cut_fg_pat_id, cut_fg_color,
      identity (dict of Manufacturer, Model, Keynote, Mark, Description)
    """
    new_name = (changes.get("name") or u"").strip()
    if new_name and new_name != mat.Name:
        existing = set(m.Name for m in FilteredElementCollector(doc).OfClass(Material) if get_id_int(m.Id) != get_id_int(mat.Id))
        if new_name in existing:
            return False, u"Tên vật liệu '{}' đã tồn tại.".format(new_name)

    with Transaction(doc, "Edit Material Properties") as t:
        t.Start()
        if new_name and new_name != mat.Name:
            mat.Name = new_name
        if "material_class" in changes:
            try:
                mat.MaterialClass = to_unicode(changes["material_class"])
            except Exception:
                pass
        if changes.get("color") is not None:
            r, g, b = changes["color"]
            mat.Color = DB.Color(r, g, b)
        if changes.get("use_render_appearance") is not None:
            try:
                mat.UseRenderAppearanceForShading = bool(changes["use_render_appearance"])
            except Exception:
                pass

        if changes.get("surf_fg_pat_id") is not None:
            eid = make_element_id(changes["surf_fg_pat_id"]) if changes["surf_fg_pat_id"] != -1 else ElementId.InvalidElementId
            if hasattr(mat, "SurfaceForegroundPatternId"):
                mat.SurfaceForegroundPatternId = eid
            else:
                mat.SurfacePatternId = eid
        if changes.get("surf_fg_color") is not None:
            r, g, b = changes["surf_fg_color"]
            c = DB.Color(r, g, b)
            if hasattr(mat, "SurfaceForegroundPatternColor"):
                mat.SurfaceForegroundPatternColor = c
            else:
                mat.SurfacePatternColor = c

        if changes.get("cut_fg_pat_id") is not None:
            eid = make_element_id(changes["cut_fg_pat_id"]) if changes["cut_fg_pat_id"] != -1 else ElementId.InvalidElementId
            if hasattr(mat, "CutForegroundPatternId"):
                mat.CutForegroundPatternId = eid
            else:
                mat.CutPatternId = eid
        if changes.get("cut_fg_color") is not None:
            r, g, b = changes["cut_fg_color"]
            c = DB.Color(r, g, b)
            if hasattr(mat, "CutForegroundPatternColor"):
                mat.CutForegroundPatternColor = c
            else:
                mat.CutPatternColor = c

        if changes.get("identity"):
            set_material_identity(mat, changes["identity"])
        t.Commit()
    return True, u"Đã lưu vật liệu '{}'.".format(mat.Name)


def _get_all_solids(geometry_element):
    """Recursively collect all non-empty Solid objects from a GeometryElement."""
    solids = []
    if geometry_element is None:
        return solids
    for geo_obj in geometry_element:
        if isinstance(geo_obj, DB.Solid):
            if geo_obj.Faces.Size > 0 and geo_obj.Volume >= 0:
                solids.append(geo_obj)
        elif isinstance(geo_obj, DB.GeometryInstance):
            try:
                inst_geo = geo_obj.GetInstanceGeometry()
                solids.extend(_get_all_solids(inst_geo))
            except Exception:
                pass
    return solids


def paint_all_faces(doc, elements, mat_id):
    """Paint all paintable faces on the given elements with mat_id."""
    opt = DB.Options()
    opt.DetailLevel = DB.ViewDetailLevel.Fine
    opt.ComputeReferences = True

    count_elements = 0
    count_faces = 0

    with Transaction(doc, "Paint All Faces") as t:
        t.Start()
        for elem in elements:
            try:
                geo_elem = elem.get_Geometry(opt)
                if not geo_elem:
                    continue
                solids = _get_all_solids(geo_elem)
                if not solids:
                    continue
                painted_this = False
                for solid in solids:
                    for face in solid.Faces:
                        if face.Reference:
                            try:
                                doc.Paint(elem.Id, face, mat_id)
                                count_faces += 1
                                painted_this = True
                            except Exception:
                                pass
                if painted_this:
                    count_elements += 1
            except Exception:
                pass
        t.Commit()
    return count_elements, count_faces


def scan_pbr_files(file_paths):
    """Group multi-selected PBR image files into a single PBR group dict."""
    if not file_paths:
        return []
    maps = {}
    for fp in file_paths:
        if not os.path.isfile(fp):
            continue
        fname = os.path.basename(fp)
        role = detect_pbr_role(fname)
        if role and role not in maps:
            maps[role] = fp
    if not maps:
        return []
    base = os.path.splitext(os.path.basename(file_paths[0]))[0]
    clean_name = re.sub(r"[_\-](diff|diffuse|albedo|basecolor|base_color|col|color|bump|nrm|norm|normal|height|disp|gloss|glossiness|rough|roughness|spec|metal|metallic|refl).*", "", base, flags=re.IGNORECASE)
    if not clean_name:
        clean_name = base
    return [{"name": clean_name, "folder": os.path.dirname(file_paths[0]), "maps": maps}]



