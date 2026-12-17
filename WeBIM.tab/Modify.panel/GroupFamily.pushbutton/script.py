# -*- coding: utf-8 -*-
"""Two-way converter between Model Group and Family."""

__title__ = "Group/Family"
__doc__ = u"""Chuyển đổi hai chiều giữa Model Group và Family.

Tool tự động nhận diện đối tượng đang chọn:
- Chọn Model Group     -> chuyển thành Family (.rfa) và thay thế trực tiếp trong dự án.
- Chọn Family Instance -> chuyển thành Model Group (có tùy chọn áp dụng cho tất cả instance cùng Type)."""

import os
import re
import clr
import sys
import tempfile
import uuid

# Try loading Revit API references and pyrevit libraries
try:
    clr.AddReference('RevitAPI')
    clr.AddReference('RevitAPIUI')
    from Autodesk.Revit.DB import *
    from Autodesk.Revit.DB.Structure import StructuralType
    from Autodesk.Revit.UI import *

    from pyrevit import forms
    from pyrevit import script
    from System.Collections.Generic import List
except Exception as e:
    import traceback
    # Show error via native python stdout/stderr if Revit UI cannot load yet
    sys.stdout.write("Error importing libraries:\n" + str(e) + "\n")
    sys.stdout.flush()
    raise

# Get current Revit document safely
try:
    uidoc = __revit__.ActiveUIDocument
    doc = uidoc.Document
except Exception as e:
    import traceback
    TaskDialog.Show("Error", u"Không thể lấy document hiện tại của Revit:\n" + unicode(traceback.format_exc()))
    raise


class FamilyOption(IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        return True, True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        return True, source, True


# Native Revit UI helper functions (avoiding pyRevit styling/CSS issues)
def alert(message, title=u"Thông báo"):
    TaskDialog.Show(title, message)


def confirm(message, title=u"Xác nhận"):
    dialog = TaskDialog(title)
    dialog.MainInstruction = message
    dialog.CommonButtons = TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No
    dialog.DefaultButton = TaskDialogResult.Yes
    result = dialog.Show()
    return result == TaskDialogResult.Yes


def elem_id_int(eid):
    if eid is None:
        return -1
    try:
        return int(eid.Value)
    except AttributeError:
        return int(eid.IntegerValue)


def is_inplace_instance(elem):
    if not isinstance(elem, FamilyInstance):
        return False
    try:
        symbol = elem.Symbol
        if symbol and symbol.Family and symbol.Family.IsInPlace:
            return True
    except Exception:
        pass
    return False


def get_fallback_material_id(elem):
    try:
        p = elem.get_Parameter(BuiltInParameter.STRUCTURAL_MATERIAL_PARAM)
        if p and p.HasValue and p.AsElementId() != ElementId.InvalidElementId:
            return p.AsElementId()
    except Exception:
        pass
    try:
        p = elem.get_Parameter(BuiltInParameter.MATERIAL_ID_PARAM)
        if p and p.HasValue and p.AsElementId() != ElementId.InvalidElementId:
            return p.AsElementId()
    except Exception:
        pass
    return ElementId.InvalidElementId


def extract_solid_info(doc, solid, source_elem):
    mat_counts = {}
    face_materials = []

    for face in solid.Faces:
        mid = face.MaterialElementId
        if mid and mid != ElementId.InvalidElementId:
            m_int = elem_id_int(mid)
            area = 1.0
            try:
                area = max(face.Area, 1e-4)
            except Exception:
                pass
            mat_counts[m_int] = (mat_counts.get(m_int, (0.0, mid))[0] + area, mid)
            try:
                uv_box = face.GetBoundingBox()
                uv_mid = (uv_box.Min + uv_box.Max) / 2.0
                pt = face.Evaluate(uv_mid)
                norm = face.ComputeNormal(uv_mid)
                face_materials.append((pt, norm, mid))
            except Exception:
                pass

    primary_mat_id = ElementId.InvalidElementId
    if mat_counts:
        best_area = -1.0
        for m_int, (tot_area, mid_obj) in mat_counts.items():
            if tot_area > best_area:
                best_area = tot_area
                primary_mat_id = mid_obj
    else:
        primary_mat_id = get_fallback_material_id(source_elem)

    subcat_name = None
    try:
        gs_id = solid.GraphicsStyleId
        if gs_id and gs_id != ElementId.InvalidElementId:
            gs = doc.GetElement(gs_id)
            if isinstance(gs, GraphicsStyle) and gs.GraphicsStyleCategory:
                cat = gs.GraphicsStyleCategory
                if cat.Parent is not None:
                    subcat_name = cat.Name
    except Exception:
        pass

    return {
        "type": "solid",
        "geom": solid,
        "primary_mat_id": primary_mat_id,
        "face_materials": face_materials,
        "subcategory_name": subcat_name
    }


def extract_element_geometry_items(doc, elem):
    items = []
    opts = Options()
    opts.DetailLevel = ViewDetailLevel.Fine
    opts.ComputeReferences = True
    opts.IncludeNonVisibleObjects = False

    geom_elem = elem.get_Geometry(opts)
    if not geom_elem:
        return items

    def process_geom(g_iterable):
        for g_obj in g_iterable:
            if isinstance(g_obj, Solid):
                if g_obj.Faces.Size > 0 and g_obj.Volume > 1e-9:
                    items.append(extract_solid_info(doc, g_obj, elem))
            elif isinstance(g_obj, GeometryInstance):
                inst_geom = g_obj.GetInstanceGeometry()
                if inst_geom:
                    process_geom(inst_geom)
            elif isinstance(g_obj, Mesh):
                if g_obj.NumTriangles > 0:
                    items.append({
                        "type": "mesh",
                        "geom": g_obj,
                        "primary_mat_id": get_fallback_material_id(elem),
                        "face_materials": [],
                        "subcategory_name": None
                    })

    process_geom(geom_elem)
    return items


def copy_materials_to_family_doc(doc, fam_doc, mat_ids):
    mapping = {}
    valid_ids = []
    seen = set()

    for mid in mat_ids:
        if mid is None or mid == ElementId.InvalidElementId:
            continue
        m_int = elem_id_int(mid)
        if m_int not in seen:
            seen.add(m_int)
            valid_ids.append(mid)

    if not valid_ids:
        return mapping

    existing_by_name = {}
    for m in FilteredElementCollector(fam_doc).OfClass(Material):
        existing_by_name[m.Name.lower()] = m.Id

    ids_to_copy = List[ElementId]()
    for mid in valid_ids:
        doc_mat = doc.GetElement(mid)
        if not isinstance(doc_mat, Material):
            continue
        m_name_lower = doc_mat.Name.lower()
        if m_name_lower in existing_by_name:
            mapping[elem_id_int(mid)] = existing_by_name[m_name_lower]
        else:
            ids_to_copy.Add(mid)

    if ids_to_copy.Count > 0:
        try:
            ElementTransformUtils.CopyElements(doc, ids_to_copy, fam_doc, Transform.Identity, CopyPasteOptions())
        except Exception:
            for single_id in ids_to_copy:
                try:
                    ElementTransformUtils.CopyElements(
                        doc, List[ElementId]([single_id]), fam_doc, Transform.Identity, CopyPasteOptions()
                    )
                except Exception:
                    pass

        existing_by_name = {}
        for m in FilteredElementCollector(fam_doc).OfClass(Material):
            existing_by_name[m.Name.lower()] = m.Id

        for mid in valid_ids:
            m_int = elem_id_int(mid)
            if m_int not in mapping:
                doc_mat = doc.GetElement(mid)
                if isinstance(doc_mat, Material) and doc_mat.Name.lower() in existing_by_name:
                    mapping[m_int] = existing_by_name[doc_mat.Name.lower()]

    return mapping


def get_or_create_subcategory(fam_doc, subcat_name):
    if not subcat_name:
        return None
    try:
        fam_cat = fam_doc.OwnerFamily.FamilyCategory
        if not fam_cat:
            return None
        subcats = fam_cat.SubCategories
        if subcats.Contains(subcat_name):
            return subcats.get_Item(subcat_name)
        return fam_doc.Settings.Categories.NewSubcategory(fam_cat, subcat_name)
    except Exception:
        return None


def create_geometry_items_in_family_doc(doc, fam_doc, geom_items, transform):
    all_mat_ids = []
    for item in geom_items:
        if item["primary_mat_id"] and item["primary_mat_id"] != ElementId.InvalidElementId:
            all_mat_ids.append(item["primary_mat_id"])
        for _, _, f_mid in item.get("face_materials", []):
            if f_mid and f_mid != ElementId.InvalidElementId:
                all_mat_ids.append(f_mid)

    mat_map = copy_materials_to_family_doc(doc, fam_doc, all_mat_ids)
    created_count = 0

    for item in geom_items:
        g_type = item["type"]
        geom_obj = item["geom"]
        primary_mid = item["primary_mat_id"]
        fam_primary_mid = mat_map.get(elem_id_int(primary_mid), ElementId.InvalidElementId)

        if g_type == "solid":
            try:
                trans_solid = SolidUtils.CreateTransformed(geom_obj, transform)
            except Exception:
                continue

            created_ff = None
            try:
                created_ff = FreeFormElement.Create(fam_doc, trans_solid)
            except Exception:
                created_ff = None

            if created_ff is not None:
                created_count += 1
                if fam_primary_mid != ElementId.InvalidElementId:
                    try:
                        mat_param = created_ff.get_Parameter(BuiltInParameter.MATERIAL_ID_PARAM)
                        if mat_param and not mat_param.IsReadOnly:
                            mat_param.Set(fam_primary_mid)
                    except Exception:
                        pass

                subcat_name = item.get("subcategory_name")
                if subcat_name:
                    subcat = get_or_create_subcategory(fam_doc, subcat_name)
                    if subcat:
                        try:
                            created_ff.Subcategory = subcat
                        except Exception:
                            pass

                face_mats = item.get("face_materials", [])
                distinct_mats = set(elem_id_int(m) for _, _, m in face_mats if m != ElementId.InvalidElementId)
                if len(distinct_mats) > 1:
                    try:
                        fam_doc.Regenerate()
                        ff_opts = Options()
                        ff_opts.ComputeReferences = True
                        ff_geom = created_ff.get_Geometry(ff_opts)
                        if ff_geom:
                            for fg in ff_geom:
                                if isinstance(fg, Solid):
                                    for ff_face in fg.Faces:
                                        uv_b = ff_face.GetBoundingBox()
                                        uv_c = (uv_b.Min + uv_b.Max) / 2.0
                                        f_pt = ff_face.Evaluate(uv_c)
                                        best_m = None
                                        best_d = 0.05
                                        for orig_pt, _, orig_mid in face_mats:
                                            t_pt = transform.OfPoint(orig_pt)
                                            d = f_pt.DistanceTo(t_pt)
                                            if d < best_d:
                                                best_d = d
                                                best_m = orig_mid
                                        if best_m is not None:
                                            fam_m = mat_map.get(elem_id_int(best_m), ElementId.InvalidElementId)
                                            if fam_m != ElementId.InvalidElementId and fam_m != fam_primary_mid:
                                                try:
                                                    fam_doc.Paint(created_ff.Id, ff_face, fam_m)
                                                except Exception:
                                                    pass
                    except Exception:
                        pass
            else:
                try:
                    cat_id = fam_doc.OwnerFamily.FamilyCategory.Id if fam_doc.OwnerFamily.FamilyCategory else ElementId(BuiltInCategory.OST_GenericModel)
                    ds = DirectShape.CreateElement(fam_doc, cat_id)
                    ds.SetShape(List[GeometryObject]([trans_solid]))
                    created_count += 1
                except Exception:
                    pass

        elif g_type == "mesh":
            try:
                trans_mesh = geom_obj.get_Transformed(transform)
                cat_id = fam_doc.OwnerFamily.FamilyCategory.Id if fam_doc.OwnerFamily.FamilyCategory else ElementId(BuiltInCategory.OST_GenericModel)
                ds = DirectShape.CreateElement(fam_doc, cat_id)
                ds.SetShape(List[GeometryObject]([trans_mesh]))
                created_count += 1
            except Exception:
                pass

    return created_count


# ---------------------------------------------------------------------------
# GROUP  ->  FAMILY
# ---------------------------------------------------------------------------

def find_generic_model_template(doc):
    program_data = os.environ.get("ProgramData", "C:\\ProgramData")
    try:
        program_data = unicode(program_data)
    except NameError:
        pass

    version = doc.Application.VersionNumber

    # Check specific paths instead of scanning all of C:\ProgramData\Autodesk
    search_dirs = []

    # 1. Prioritize current Revit version template folder
    search_dirs.append(os.path.join(program_data, u"Autodesk", u"RVT " + version, u"Family Templates"))

    # 2. Check other typical Revit versions
    for yr in [u"2027", u"2026", u"2025", u"2024", u"2023", u"2022", u"2021", u"2020"]:
        if yr != version:
            search_dirs.append(os.path.join(program_data, u"Autodesk", u"RVT " + yr, u"Family Templates"))

    templates = []
    for sdir in search_dirs:
        if os.path.exists(sdir):
            for root, dirs, files in os.walk(sdir):
                for file in files:
                    fname = file.lower()
                    if fname.endswith(".rft") and "generic model" in fname:
                        # Exclude adaptive, pattern based, mass, or host-based templates
                        if not any(kw in fname for kw in ["adaptive", "pattern", "based", "mass"]):
                            templates.append(os.path.join(root, file))
            if templates:
                break

    if templates:
        # Prioritize Metric templates
        for path in templates:
            if "metric" in path.lower():
                return path
        return templates[0]

    return None


def get_unique_family_name(doc, base_name):
    # Filtered element collector for Family class
    existing_families = FilteredElementCollector(doc).OfClass(Family)
    existing_names = {f.Name.lower() for f in existing_families}

    name = base_name
    counter = 1
    while name.lower() in existing_names:
        name = "{}_{}".format(base_name, counter)
        counter += 1
    return name


def group_to_family(group):
    member_ids = group.GetMemberIds()

    if not member_ids:
        alert(u"Group được chọn không chứa đối tượng nào.", title=u"Group rỗng")
        return

    # List categories for user reference in case of error
    categories = set()
    for eid in member_ids:
        el = doc.GetElement(eid)
        if el and el.Category:
            categories.add(el.Category.Name)

    # Find Family Template
    template_path = find_generic_model_template(doc)
    if not template_path:
        alert(
            u"Không tìm thấy file Family Template mặc định (Metric Generic Model.rft) trong thư mục ProgramData.\n"
            u"Vui lòng chọn file template thủ công ở bước tiếp theo.",
            title=u"Thông báo"
        )
        template_path = forms.pick_file(file_ext='rft', files_filter='Revit Family Template (*.rft)|*.rft')
        if not template_path:
            alert(u"Không có template, tool dừng hoạt động.", title=u"Lỗi")
            return

    # Determine Temp RFA File Path
    group_type = group.GroupType
    if not group_type:
        alert(u"Không tìm thấy GroupType của Group này.", title=u"Lỗi Group Type")
        return
    default_name = Element.Name.__get__(group_type)
    # Clean filename from invalid characters
    default_name = re.sub(r'[\\/*?:"<>|]', u"", default_name)

    temp_dir = tempfile.gettempdir()
    temp_filepath = os.path.join(temp_dir, default_name + u".rfa")

    # Try to delete if exists
    if os.path.exists(temp_filepath):
        try:
            os.remove(temp_filepath)
        except Exception:
            # If the file is locked, append a short random suffix to make it unique
            temp_filepath = os.path.join(temp_dir, u"{}_{}.rfa".format(default_name, uuid.uuid4().hex[:8]))

    # Open family template document in memory
    app = doc.Application
    try:
        fam_doc = app.NewFamilyDocument(template_path)
    except Exception as e:
        alert(u"Không thể mở Family Template:\n{}".format(unicode(e)), title=u"Lỗi mở Template")
        return

    # Determine Group Origin and Rotation
    group_origin = None
    group_rotation = 0.0
    if group.Location and isinstance(group.Location, LocationPoint):
        group_origin = group.Location.Point
        try:
            group_rotation = group.Location.Rotation
        except Exception:
            pass

    if not group_origin:
        bbox = group.get_BoundingBox(None)
        if bbox:
            group_origin = (bbox.Min + bbox.Max) / 2.0
        else:
            group_origin = XYZ.Zero

    # Translate elements to center them at (0,0,0) and rotate them to align with the family's default axes
    t_trans = Transform.CreateTranslation(-group_origin)
    t_rot = Transform.CreateRotation(XYZ.BasisZ, -group_rotation)
    transform = t_rot.Multiply(t_trans)

    # Filter member ids to copy: exclude view-specific elements, levels, grids, groups
    direct_copy_ids = List[ElementId]()
    fallback_elements = []
    valid_count = 0
    for eid in member_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        if el.ViewSpecific:
            continue
        if isinstance(el, (Level, Grid, Group)):
            continue
        valid_count += 1
        if is_inplace_instance(el):
            fallback_elements.append(el)
        else:
            direct_copy_ids.Add(eid)

    if valid_count == 0:
        alert(u"Group không chứa đối tượng model 3D nào hợp lệ để chuyển thành Family.", title=u"Lỗi đối tượng")
        fam_doc.Close(False)
        return

    # Copy elements into family doc (with per-element & geometry extraction fallback for system/in-place elements)
    copy_success = False
    fam_tx = Transaction(fam_doc, "Copy Group Elements")
    fam_tx.Start()
    try:
        copy_options = CopyPasteOptions()
        copied_any = False

        if direct_copy_ids.Count > 0:
            try:
                ElementTransformUtils.CopyElements(doc, direct_copy_ids, fam_doc, transform, copy_options)
                copied_any = True
            except Exception:
                # Try copying one by one; elements that cannot be copied between Project and Family fall back to Solid/Mesh extraction
                for eid in direct_copy_ids:
                    try:
                        ElementTransformUtils.CopyElements(
                            doc, List[ElementId]([eid]), fam_doc, transform, CopyPasteOptions()
                        )
                        copied_any = True
                    except Exception:
                        el_obj = doc.GetElement(eid)
                        if el_obj:
                            fallback_elements.append(el_obj)

        if fallback_elements:
            all_geom_items = []
            for fb_el in fallback_elements:
                all_geom_items.extend(extract_element_geometry_items(doc, fb_el))
            if all_geom_items:
                cnt = create_geometry_items_in_family_doc(doc, fam_doc, all_geom_items, transform)
                if cnt > 0:
                    copied_any = True

        if not copied_any:
            fam_tx.RollBack()
            fam_doc.Close(False)
            cat_str = u", ".join(list(categories))
            alert(
                u"Không thể copy hoặc trích xuất hình học từ các đối tượng trong Group.\n\n"
                u"Các category trong Group của bạn:\n{}".format(cat_str),
                title=u"Lỗi chuyển đổi"
            )
            return

        fam_tx.Commit()
        copy_success = True
    except Exception as e:
        fam_tx.RollBack()
        fam_doc.Close(False)

        # Build list of categories inside group for helpful error message
        cat_str = u", ".join(list(categories))
        alert(
            u"Lỗi khi copy các đối tượng vào Family:\n{}\n\n"
            u"Các category trong Group của bạn:\n{}".format(unicode(e), cat_str),
            title=u"Lỗi chuyển đổi"
        )
        return

    # Save and close family document
    if copy_success:
        try:
            save_options = SaveAsOptions()
            save_options.OverwriteExistingFile = True
            fam_doc.SaveAs(temp_filepath, save_options)
            fam_doc.Close(True)
        except Exception as e:
            if fam_doc:
                fam_doc.Close(False)
            alert(u"Không thể lưu file Family tạm thời:\n{}".format(unicode(e)), title=u"Lỗi lưu file")
            return

    # Load the family and replace the group in a transaction on the main project document
    try:
        proj_tx = Transaction(doc, "Replace Group with Family")
        proj_tx.Start()
        try:
            # Load family
            family_ref = clr.Reference[Family]()
            load_success = doc.LoadFamily(temp_filepath, FamilyOption(), family_ref)

            if not load_success:
                proj_tx.RollBack()
                alert(u"Không thể load Family vào dự án.", title=u"Lỗi Load Family")
                return

            family = family_ref.Value

            # If the family has a different name (e.g. because of random suffix), rename it to default_name
            actual_name = family.Name
            if actual_name != default_name:
                try:
                    unique_name = get_unique_family_name(doc, default_name)
                    family.Name = unique_name
                except Exception:
                    pass

            symbol_ids = list(family.GetFamilySymbolIds())
            if not symbol_ids:
                proj_tx.RollBack()
                alert(u"Family được load không chứa bất kỳ Type nào.", title=u"Lỗi Family Type")
                return

            symbol = doc.GetElement(symbol_ids[0])
            if not symbol.IsActive:
                symbol.Activate()
                doc.Regenerate()

            # Place new family instance
            creation_doc = doc.FamilyCreate if doc.IsFamilyDocument else doc.Create
            level_id = group.LevelId
            new_inst = None
            if level_id and level_id != ElementId.InvalidElementId and not doc.IsFamilyDocument:
                level = doc.GetElement(level_id)
                new_inst = creation_doc.NewFamilyInstance(group_origin, symbol, level, StructuralType.NonStructural)
            else:
                new_inst = creation_doc.NewFamilyInstance(group_origin, symbol, StructuralType.NonStructural)

            if new_inst:
                # Rotate the family instance to match the group's original rotation
                if abs(group_rotation) > 1e-5:
                    try:
                        axis_pt2 = XYZ(group_origin.X, group_origin.Y, group_origin.Z + 1.0)
                        axis = Line.CreateBound(group_origin, axis_pt2)
                        ElementTransformUtils.RotateElement(doc, new_inst.Id, axis, group_rotation)
                    except Exception:
                        pass

                # Delete original group instance
                doc.Delete(group.Id)
                proj_tx.Commit()
                alert(u"Đã chuyển đổi Group thành Family và thay thế thành công!", title=u"Hoàn tất")
            else:
                proj_tx.RollBack()
                alert(u"Không thể tạo Family Instance tại vị trí của Group.", title=u"Lỗi đặt đối tượng")

        except Exception as e:
            proj_tx.RollBack()
            alert(u"Có lỗi xảy ra khi thay thế Group bằng Family:\n{}".format(unicode(e)), title=u"Lỗi thay thế")
    finally:
        # Clean up the temporary file
        if temp_filepath and os.path.exists(temp_filepath):
            try:
                os.remove(temp_filepath)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# FAMILY  ->  GROUP
# ---------------------------------------------------------------------------

def family_to_group(selected_elem):
    if selected_elem.GroupId != ElementId.InvalidElementId:
        alert(u"Family này đã nằm trong một Group (This family is already in a group).", title=u"Lỗi")
        return

    if not isinstance(selected_elem.Location, LocationPoint):
        alert(u"Chỉ hỗ trợ family chèn theo điểm (Only point-based families are supported).", title=u"Lỗi")
        return

    family_symbol = selected_elem.Symbol

    # Ask whether to convert every instance of the same type as well
    convert_all = confirm(
        u"Bạn có muốn convert TẤT CẢ các family cùng loại (cùng Type) thành Group giống nhau không?\n\n"
        u"(Do you want to convert ALL instances of this type to the identical group?)",
        title=u"Convert Family to Group"
    )

    instances_to_replace = []
    skipped_mirrored = 0
    if convert_all:
        collector = FilteredElementCollector(doc)\
                      .OfClass(FamilyInstance)\
                      .WhereElementIsNotElementType()
        for inst in collector:
            if inst.Symbol.Id == family_symbol.Id and inst.Id != selected_elem.Id:
                if inst.GroupId == ElementId.InvalidElementId:
                    if isinstance(inst.Location, LocationPoint):
                        if inst.FacingFlipped != selected_elem.FacingFlipped or inst.HandFlipped != selected_elem.HandFlipped:
                            skipped_mirrored += 1
                            continue
                        instances_to_replace.append(inst)

    tx = Transaction(doc, "Convert Family to Group")
    tx.Start()
    try:
        p1 = selected_elem.Location.Point
        r1 = selected_elem.Location.Rotation

        ids = List[ElementId]()
        ids.Add(selected_elem.Id)

        first_group = doc.Create.NewGroup(ids)
        group_type = first_group.GroupType

        # Try to rename the group
        try:
            group_name = "{} - {}".format(family_symbol.Family.Name, family_symbol.Name)
            group_type.Name = group_name
        except Exception:
            pass

        if convert_all and instances_to_replace:
            g1 = first_group.Location.Point

            for inst in instances_to_replace:
                p2 = inst.Location.Point
                r2 = inst.Location.Rotation

                # Delete original instance
                doc.Delete(inst.Id)

                # Calculate new group location: g2 = g1 + (p2 - p1)
                g2 = g1.Add(p2.Subtract(p1))
                new_group = doc.Create.PlaceGroup(g2, group_type)

                # Rotate new group around p2
                angle_diff = r2 - r1
                if abs(angle_diff) > 1e-5:
                    axis = Line.CreateBound(p2, p2.Add(XYZ.BasisZ))
                    ElementTransformUtils.RotateElement(doc, new_group.Id, axis, angle_diff)

        tx.Commit()
    except Exception as e:
        tx.RollBack()
        alert(u"Có lỗi xảy ra khi chuyển Family thành Group:\n{}".format(unicode(e)), title=u"Lỗi chuyển đổi")
        return

    if skipped_mirrored > 0:
        alert(
            u"Đã chuyển đổi xong.\n\n"
            u"Đã bỏ qua {} family bị mirror (Skipped {} mirrored instances because groups cannot be mirrored)."
            .format(skipped_mirrored, skipped_mirrored),
            title=u"Hoàn tất"
        )
    else:
        alert(u"Đã chuyển đổi Family thành Group thành công!", title=u"Hoàn tất")


# ---------------------------------------------------------------------------
# AUTO-DETECT DISPATCHER
# ---------------------------------------------------------------------------

def main():
    selection = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
    selection = [el for el in selection if el is not None]

    if not selection:
        alert(
            u"Vui lòng chọn 1 Model Group hoặc 1 Family Instance trước khi chạy tool.\n\n"
            u"- Chọn Group  -> chuyển thành Family\n"
            u"- Chọn Family -> chuyển thành Group",
            title=u"Chưa chọn đối tượng"
        )
        return

    groups = [el for el in selection if isinstance(el, Group)]
    # A Group is never a FamilyInstance, so these two lists cannot overlap
    instances = [el for el in selection if isinstance(el, FamilyInstance)]

    if groups and instances:
        # Ambiguous selection: let the user pick the direction
        if confirm(
            u"Bạn đang chọn cả Group và Family.\n\n"
            u"Chọn [Yes] để chuyển Group -> Family.\n"
            u"Chọn [No] để chuyển Family -> Group.",
            title=u"Chọn hướng chuyển đổi"
        ):
            group_to_family(groups[0])
        else:
            family_to_group(instances[0])
        return

    if groups:
        group_to_family(groups[0])
        return

    if instances:
        if len(instances) > 1:
            alert(
                u"Vui lòng chọn chính xác 1 Family Instance (Please select exactly one Family Instance).",
                title=u"Chọn quá nhiều Family"
            )
            return
        family_to_group(instances[0])
        return

    alert(
        u"Đối tượng đang chọn không phải Model Group hay Family Instance.\n\n"
        u"Vui lòng chọn 1 Model Group (để chuyển thành Family) "
        u"hoặc 1 Family Instance (để chuyển thành Group).",
        title=u"Đối tượng không hợp lệ"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        TaskDialog.Show("Fatal Error", u"Đã xảy ra lỗi nghiêm trọng:\n" + unicode(traceback.format_exc()) + u"\n\nVui lòng báo lại người phát triển.")
