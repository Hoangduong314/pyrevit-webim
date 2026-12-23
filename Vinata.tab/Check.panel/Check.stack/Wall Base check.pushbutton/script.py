# -*- coding: utf-8 -*-
"""Highlight walls whose base is not fully supported by elements below."""

from collections import OrderedDict

import clr

from pyrevit import revit, DB, forms, script
from System.Collections.Generic import List

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

MM_TO_FT = 1.0 / 304.8
CONTACT_XY_TOLERANCE = 20.0 * MM_TO_FT
CONTACT_Z_TOLERANCE = 20.0 * MM_TO_FT
BOTTOM_ALIGNMENT_TOLERANCE = 5.0 * MM_TO_FT
BASE_LEVEL_TOLERANCE = 5.0 * MM_TO_FT
LINE_DIRECTION_TOLERANCE = 0.02
MIN_SIDE_OVERLAP = 1.0 * MM_TO_FT
SECTION_BOX_OFFSET = 800.0 * MM_TO_FT
HIGHLIGHT_VIEW_NAME = "Wall Base Check"
MAX_AUTO_SELECT_COUNT = 200
MM_FORMAT_PRECISION = 1

NON_WALL_SUPPORT_CATEGORY_NAMES = (
    "OST_Floors",
    "OST_StructuralFoundation",
    "OST_StructuralFraming",
    "OST_StructuralColumns",
    "OST_Columns",
    "OST_Roofs",
    "OST_Stairs",
    "OST_Ramps",
    "OST_GenericModel",
)

WALL_SUPPORT_CATEGORY_NAME = "OST_Walls"


def get_built_in_category_ids(category_names):
    """Resolve built-in category names to integer ids."""
    category_ids = set()

    for category_name in category_names:
        category = getattr(DB.BuiltInCategory, category_name, None)
        if category is None:
            continue
        category_ids.add(int(category))

    return category_ids


NON_WALL_SUPPORT_CATEGORY_IDS = get_built_in_category_ids(NON_WALL_SUPPORT_CATEGORY_NAMES)
WALL_SUPPORT_CATEGORY_IDS = get_built_in_category_ids((WALL_SUPPORT_CATEGORY_NAME,))
ALL_SUPPORT_CATEGORY_IDS = NON_WALL_SUPPORT_CATEGORY_IDS.union(WALL_SUPPORT_CATEGORY_IDS)
LINKED_ELEMENT_CATEGORY_CACHE = {}
LOADED_LINK_SUPPORT_RECORDS = []


def format_exception_message(ex):
    """Build a short, readable error label for grouped reporting."""
    error_type = type(ex).__name__
    error_message = str(ex).strip()

    if error_message:
        return u"{}: {}".format(error_type, error_message)

    return u"{}".format(error_type)


def get_element_name_safe(element, fallback=u"<Khong doc duoc ten>"):
    """Read Element.Name defensively for IronPython/Revit edge cases."""
    if element is None:
        return fallback

    try:
        return DB.Element.Name.GetValue(element)
    except Exception:
        pass

    try:
        return element.Name
    except Exception:
        pass

    parameter_ids = [
        DB.BuiltInParameter.ALL_MODEL_TYPE_NAME,
        DB.BuiltInParameter.SYMBOL_NAME_PARAM,
    ]

    for parameter_id in parameter_ids:
        try:
            parameter = element.get_Parameter(parameter_id)
            if not parameter:
                continue

            if parameter.StorageType == DB.StorageType.String:
                value = parameter.AsString()
            else:
                value = parameter.AsValueString()

            if value:
                return value
        except Exception:
            pass

    try:
        return u"Element {}".format(element.Id.IntegerValue)
    except Exception:
        pass

    return fallback


def get_wall_display_data(wall):
    """Return stable display labels for report tables."""
    wall_type = None

    try:
        wall_type = wall.Document.GetElement(wall.GetTypeId())
    except Exception:
        wall_type = None

    type_name = get_element_name_safe(wall_type, u"<Khong doc duoc kieu tuong>")
    wall_name = get_element_name_safe(wall, type_name)

    return wall_name, type_name


def get_3d_view(current_doc):
    """Retrieve a non-template 3D view for ray casting."""
    view_collector = DB.FilteredElementCollector(current_doc).OfClass(DB.View3D)
    fallback_view = None

    for view in view_collector:
        if view.IsTemplate or view.IsPerspective:
            continue

        if view.Name == "{3D}":
            return view

        if fallback_view is None:
            fallback_view = view

    return fallback_view


def has_loaded_revit_links(current_doc):
    """Return True when the current model has at least one loaded Revit link instance."""
    try:
        link_instances = (
            DB.FilteredElementCollector(current_doc)
            .OfClass(DB.RevitLinkInstance)
            .WhereElementIsNotElementType()
        )
    except Exception:
        return False

    for link_instance in link_instances:
        try:
            if link_instance.GetLinkDocument():
                return True
        except Exception:
            pass

    return False


def get_loaded_link_support_records(current_doc):
    """Collect loaded Revit links and cache the data needed for fallback support checks."""
    records = []
    support_filter = build_category_filter(NON_WALL_SUPPORT_CATEGORY_NAMES + (WALL_SUPPORT_CATEGORY_NAME,))
    if support_filter is None:
        return records

    try:
        link_instances = (
            DB.FilteredElementCollector(current_doc)
            .OfClass(DB.RevitLinkInstance)
            .WhereElementIsNotElementType()
        )
    except Exception:
        return records

    for link_instance in link_instances:
        try:
            link_doc = link_instance.GetLinkDocument()
        except Exception:
            link_doc = None

        if not link_doc:
            continue

        try:
            transform = link_instance.GetTotalTransform()
            inverse_transform = transform.Inverse
        except Exception:
            continue

        records.append(
            {
                "instance": link_instance,
                "doc": link_doc,
                "inverse_transform": inverse_transform,
                "support_filter": support_filter,
            }
        )

    return records


def get_section_box_view(current_doc):
    """Use the active 3D view if possible, otherwise fall back to an existing 3D view."""
    active_view = current_doc.ActiveView
    if isinstance(active_view, DB.View3D) and not active_view.IsTemplate and not active_view.IsPerspective:
        return active_view

    for view in DB.FilteredElementCollector(current_doc).OfClass(DB.View3D):
        if view.IsTemplate or view.IsPerspective:
            continue
        if view.Name == HIGHLIGHT_VIEW_NAME:
            return view

    fallback_view = get_3d_view(current_doc)
    if fallback_view:
        return fallback_view

    view_family_type = None
    for candidate in DB.FilteredElementCollector(current_doc).OfClass(DB.ViewFamilyType):
        if candidate.ViewFamily == DB.ViewFamily.ThreeDimensional:
            view_family_type = candidate
            break

    if view_family_type is None:
        return None

    transaction = DB.Transaction(current_doc, "Create Wall Base Check View")
    transaction.Start()
    try:
        target_view = DB.View3D.CreateIsometric(current_doc, view_family_type.Id)
        target_view.Name = HIGHLIGHT_VIEW_NAME
        transaction.Commit()
        return target_view
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        return None


def get_element_bounding_box(element, view):
    """Read element bounding box in view space, then model space as fallback."""
    bbox = None

    try:
        bbox = element.get_BoundingBox(view)
    except Exception:
        bbox = None

    if bbox:
        return bbox

    try:
        return element.get_BoundingBox(None)
    except Exception:
        return None


def apply_section_box_to_element(target_view, element, offset):
    """Apply a padded section box around the selected element."""
    bbox = get_element_bounding_box(element, target_view)
    if not bbox:
        bbox = get_element_bounding_box(element, None)

    if not bbox:
        raise Exception("Element khong co bounding box kha dung.")

    section_box = DB.BoundingBoxXYZ()
    section_box.Min = DB.XYZ(
        bbox.Min.X - offset,
        bbox.Min.Y - offset,
        bbox.Min.Z - offset,
    )
    section_box.Max = DB.XYZ(
        bbox.Max.X + offset,
        bbox.Max.Y + offset,
        bbox.Max.Z + offset,
    )
    target_view.SetSectionBox(section_box)
    target_view.IsSectionBoxActive = True


def to_mm(length_in_feet):
    """Convert Revit internal feet to millimeters."""
    return length_in_feet / MM_TO_FT


def format_length_mm(length_in_feet):
    """Format a length in millimeters for report output."""
    return u"{0:.{1}f}".format(to_mm(length_in_feet), MM_FORMAT_PRECISION)


def create_bbox(min_point, max_point):
    """Create a BoundingBoxXYZ from two XYZ points."""
    bbox = DB.BoundingBoxXYZ()
    bbox.Min = min_point
    bbox.Max = max_point
    return bbox


def get_bbox_corners(bbox):
    """Return the 8 corners of a bounding box."""
    return [
        DB.XYZ(x, y, z)
        for x in (bbox.Min.X, bbox.Max.X)
        for y in (bbox.Min.Y, bbox.Max.Y)
        for z in (bbox.Min.Z, bbox.Max.Z)
    ]


def transform_bounding_box(bbox, transform):
    """Transform an axis-aligned bounding box and return the new axis-aligned bounds."""
    if not bbox or not transform:
        return None

    transformed_points = []
    for point in get_bbox_corners(bbox):
        try:
            transformed_points.append(transform.OfPoint(point))
        except Exception:
            return None

    min_x = min(point.X for point in transformed_points)
    min_y = min(point.Y for point in transformed_points)
    min_z = min(point.Z for point in transformed_points)
    max_x = max(point.X for point in transformed_points)
    max_y = max(point.Y for point in transformed_points)
    max_z = max(point.Z for point in transformed_points)

    return create_bbox(DB.XYZ(min_x, min_y, min_z), DB.XYZ(max_x, max_y, max_z))


def build_outline_from_bbox(bbox, xy_padding, z_padding):
    """Create an Outline from a bounding box with optional padding."""
    if not bbox:
        return None

    return DB.Outline(
        DB.XYZ(bbox.Min.X - xy_padding, bbox.Min.Y - xy_padding, bbox.Min.Z - z_padding),
        DB.XYZ(bbox.Max.X + xy_padding, bbox.Max.Y + xy_padding, bbox.Max.Z + z_padding),
    )


def bounding_boxes_intersect(bbox_a, bbox_b, xy_tolerance=0.0, z_tolerance=0.0):
    """Check whether two axis-aligned bounding boxes intersect within tolerance."""
    if not bbox_a or not bbox_b:
        return False

    if bbox_a.Max.X + xy_tolerance < bbox_b.Min.X:
        return False
    if bbox_b.Max.X + xy_tolerance < bbox_a.Min.X:
        return False
    if bbox_a.Max.Y + xy_tolerance < bbox_b.Min.Y:
        return False
    if bbox_b.Max.Y + xy_tolerance < bbox_a.Min.Y:
        return False
    if bbox_a.Max.Z + z_tolerance < bbox_b.Min.Z:
        return False
    if bbox_b.Max.Z + z_tolerance < bbox_a.Min.Z:
        return False

    return True


def get_element_bottom_elevation(element):
    """Return the bottom elevation of an element from its bounding box."""
    bbox = get_element_bounding_box(element, None)
    if not bbox:
        return None

    return bbox.Min.Z


def get_element_top_elevation(element):
    """Return the top elevation of an element from its bounding box."""
    bbox = get_element_bounding_box(element, None)
    if not bbox:
        return None

    return bbox.Max.Z


def get_level_elevation_from_param(element, parameter_id):
    """Resolve the referenced level elevation from a built-in parameter."""
    try:
        parameter = element.get_Parameter(parameter_id)
    except Exception:
        parameter = None

    if not parameter:
        return None

    try:
        level_id = parameter.AsElementId()
    except Exception:
        level_id = DB.ElementId.InvalidElementId

    if not level_id or level_id == DB.ElementId.InvalidElementId:
        return None

    try:
        level = element.Document.GetElement(level_id)
    except Exception:
        level = None

    if not level:
        return None

    try:
        return level.Elevation
    except Exception:
        return None


def get_element_base_level_elevation(element):
    """Return the base level elevation used for same-level filtering."""
    if element is None:
        return None

    if isinstance(element, DB.Wall):
        elevation = get_level_elevation_from_param(element, DB.BuiltInParameter.WALL_BASE_CONSTRAINT)
        if elevation is not None:
            return elevation

    parameter_candidates = [
        DB.BuiltInParameter.LEVEL_PARAM,
        DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM,
    ]

    for parameter_id in parameter_candidates:
        elevation = get_level_elevation_from_param(element, parameter_id)
        if elevation is not None:
            return elevation

    try:
        level_id = element.LevelId
    except Exception:
        level_id = DB.ElementId.InvalidElementId

    if not level_id or level_id == DB.ElementId.InvalidElementId:
        return None

    try:
        level = element.Document.GetElement(level_id)
    except Exception:
        level = None

    if not level:
        return None

    try:
        return level.Elevation
    except Exception:
        return None


def base_levels_match(reference_elevation, candidate_elevation):
    """Return True when two base level elevations are effectively the same."""
    if reference_elevation is None or candidate_elevation is None:
        return False

    return abs(reference_elevation - candidate_elevation) <= BASE_LEVEL_TOLERANCE


def get_wall_bottom_elevation(wall):
    """Return the actual wall underside elevation when possible."""
    bbox_bottom = get_element_bottom_elevation(wall)
    base_elevation = get_wall_base_elevation(wall)

    if bbox_bottom is None:
        return base_elevation
    if base_elevation is None:
        return bbox_bottom

    return min(bbox_bottom, base_elevation)


def get_loaded_link_records(current_doc):
    """Collect loaded Revit links for linked-floor checks."""
    records = []

    try:
        link_instances = (
            DB.FilteredElementCollector(current_doc)
            .OfClass(DB.RevitLinkInstance)
            .WhereElementIsNotElementType()
        )
    except Exception:
        return records

    for link_instance in link_instances:
        try:
            link_doc = link_instance.GetLinkDocument()
        except Exception:
            link_doc = None

        if not link_doc:
            continue

        try:
            transform = link_instance.GetTotalTransform()
            inverse_transform = transform.Inverse
        except Exception:
            continue

        records.append(
            {
                "instance": link_instance,
                "doc": link_doc,
                "transform": transform,
                "inverse_transform": inverse_transform,
            }
        )

    return records


def get_floor_reference_text(floor, link_instance=None):
    """Build a compact floor reference label for reports."""
    if link_instance is None:
        return u"Host:{}".format(floor.Id.IntegerValue)

    link_name = get_element_name_safe(link_instance, u"Link")
    return u"{}:{}".format(link_name, floor.Id.IntegerValue)


def build_floor_record(floor, bbox, source_text, top_profiles=None):
    """Serialize floor data needed for comparison and reporting."""
    return {
        "floor": floor,
        "bbox": bbox,
        "bottom_z": bbox.Min.Z,
        "top_z": bbox.Max.Z,
        "source": source_text,
        "top_profiles": top_profiles or [],
        "outer_loops": [],
        "select_ids": [],
    }


def get_wall_base_xy_points(wall):
    """Return 5 representative base points: 4 corners plus 1 midpoint."""
    points = list(build_sample_points(wall))

    if hasattr(wall.Location, "Curve") and wall.Location.Curve:
        loc_curve = wall.Location.Curve
        midpoint = loc_curve.Evaluate(0.5, True)
        true_z = get_wall_base_elevation(wall)

        if true_z is not None:
            midpoint = DB.XYZ(midpoint.X, midpoint.Y, true_z)

        points.append(midpoint)

    if points:
        return points

    wall_bbox = get_element_bounding_box(wall, None)
    if not wall_bbox:
        return []

    return [
        DB.XYZ(wall_bbox.Min.X, wall_bbox.Min.Y, wall_bbox.Min.Z),
        DB.XYZ(wall_bbox.Min.X, wall_bbox.Max.Y, wall_bbox.Min.Z),
        DB.XYZ(wall_bbox.Max.X, wall_bbox.Min.Y, wall_bbox.Min.Z),
        DB.XYZ(wall_bbox.Max.X, wall_bbox.Max.Y, wall_bbox.Min.Z),
        DB.XYZ(
            0.5 * (wall_bbox.Min.X + wall_bbox.Max.X),
            0.5 * (wall_bbox.Min.Y + wall_bbox.Max.Y),
            wall_bbox.Min.Z,
        ),
    ]


def points_close_xy(point_a, point_b, tolerance):
    """Return True when two XY points are coincident within tolerance."""
    if not point_a or not point_b:
        return False

    return (
        abs(point_a.X - point_b.X) <= tolerance
        and abs(point_a.Y - point_b.Y) <= tolerance
    )


def xy_length(point_a, point_b):
    """Return XY distance between two points."""
    dx = point_b.X - point_a.X
    dy = point_b.Y - point_a.Y
    return (dx * dx + dy * dy) ** 0.5


def xy_unit_direction(point_a, point_b):
    """Return normalized XY direction and segment length."""
    length = xy_length(point_a, point_b)
    if length <= 1e-9:
        return None, 0.0

    return (
        (point_b.X - point_a.X) / length,
        (point_b.Y - point_a.Y) / length,
    ), length


def point_line_distance_xy(point, line_start, unit_dir):
    """Return perpendicular XY distance from a point to an infinite line."""
    if not point or not line_start or unit_dir is None:
        return None

    dx = point.X - line_start.X
    dy = point.Y - line_start.Y
    return abs(dx * unit_dir[1] - dy * unit_dir[0])


def compute_loop_signed_area_xy(loop_points):
    """Return signed XY area of a closed loop."""
    if not loop_points or len(loop_points) < 3:
        return 0.0

    area = 0.0
    count = len(loop_points)
    for index in range(count):
        point_a = loop_points[index]
        point_b = loop_points[(index + 1) % count]
        area += point_a.X * point_b.Y - point_b.X * point_a.Y

    return 0.5 * area


def tessellate_edge_loop_xy(edge_loop, transform=None):
    """Convert an edge loop into host-space XY polyline points."""
    points = []

    for edge in edge_loop:
        try:
            tessellated = list(edge.AsCurve().Tessellate())
        except Exception:
            tessellated = []

        for point in tessellated:
            try:
                host_point = transform.OfPoint(point) if transform else point
            except Exception:
                host_point = point

            if points and points_close_xy(points[-1], host_point, CONTACT_XY_TOLERANCE * 0.25):
                continue
            points.append(host_point)

    if len(points) > 1 and points_close_xy(points[0], points[-1], CONTACT_XY_TOLERANCE * 0.25):
        points.pop()

    return points


def collect_polyline_segments(points):
    """Return consecutive non-degenerate segments of a polyline."""
    segments = []
    if not points or len(points) < 2:
        return segments

    for index in range(len(points) - 1):
        start_point = points[index]
        end_point = points[index + 1]
        if xy_length(start_point, end_point) <= MIN_SIDE_OVERLAP:
            continue
        segments.append((start_point, end_point))

    return segments


def loop_to_segments(loop_points):
    """Return non-degenerate closed-loop segments."""
    segments = []
    if not loop_points or len(loop_points) < 3:
        return segments

    for index in range(len(loop_points)):
        start_point = loop_points[index]
        end_point = loop_points[(index + 1) % len(loop_points)]
        if xy_length(start_point, end_point) <= MIN_SIDE_OVERLAP:
            continue
        segments.append((start_point, end_point))

    return segments


def segments_colinear_overlap_xy(start_a, end_a, start_b, end_b):
    """Return True when two XY segments lie on the same line and overlap by a segment."""
    dir_a, length_a = xy_unit_direction(start_a, end_a)
    dir_b, length_b = xy_unit_direction(start_b, end_b)
    if dir_a is None or dir_b is None or length_a <= MIN_SIDE_OVERLAP or length_b <= MIN_SIDE_OVERLAP:
        return False

    cross_dirs = abs(dir_a[0] * dir_b[1] - dir_a[1] * dir_b[0])
    if cross_dirs > LINE_DIRECTION_TOLERANCE:
        return False

    dist_b0 = point_line_distance_xy(start_b, start_a, dir_a)
    dist_b1 = point_line_distance_xy(end_b, start_a, dir_a)
    if dist_b0 is None or dist_b1 is None:
        return False
    if dist_b0 > CONTACT_XY_TOLERANCE or dist_b1 > CONTACT_XY_TOLERANCE:
        return False

    proj_b0 = (start_b.X - start_a.X) * dir_a[0] + (start_b.Y - start_a.Y) * dir_a[1]
    proj_b1 = (end_b.X - start_a.X) * dir_a[0] + (end_b.Y - start_a.Y) * dir_a[1]

    overlap_start = max(0.0, min(proj_b0, proj_b1))
    overlap_end = min(length_a, max(proj_b0, proj_b1))
    return (overlap_end - overlap_start) >= MIN_SIDE_OVERLAP


def point_on_segment_xy(point, start_point, end_point, tolerance):
    """Return True when the XY point lies on a segment within tolerance."""
    direction, seg_length = xy_unit_direction(start_point, end_point)
    if direction is None:
        return points_close_xy(point, start_point, tolerance)

    distance = point_line_distance_xy(point, start_point, direction)
    if distance is None or distance > tolerance:
        return False

    projection = (
        (point.X - start_point.X) * direction[0]
        + (point.Y - start_point.Y) * direction[1]
    )
    return -tolerance <= projection <= seg_length + tolerance


def point_in_loop_xy(point, loop_points, tolerance):
    """Return True when a point lies inside or on the boundary of a closed loop."""
    if not point or not loop_points or len(loop_points) < 3:
        return False

    total_points = len(loop_points)
    for index in range(total_points):
        start_point = loop_points[index]
        end_point = loop_points[(index + 1) % total_points]
        if point_on_segment_xy(point, start_point, end_point, tolerance):
            return True

    inside = False
    point_x = point.X
    point_y = point.Y

    for index in range(total_points):
        start_point = loop_points[index]
        end_point = loop_points[(index + 1) % total_points]

        if (start_point.Y > point_y) == (end_point.Y > point_y):
            continue

        delta_y = end_point.Y - start_point.Y
        if abs(delta_y) <= 1e-12:
            continue

        intersect_x = start_point.X + (point_y - start_point.Y) * (end_point.X - start_point.X) / delta_y
        if intersect_x >= point_x - tolerance:
            inside = not inside

    return inside


def get_wall_midpoint(wall):
    """Return the wall midpoint on its base elevation."""
    if hasattr(wall.Location, "Curve") and wall.Location.Curve:
        try:
            midpoint = wall.Location.Curve.Evaluate(0.5, True)
            true_z = get_wall_base_elevation(wall)
            if true_z is not None:
                midpoint = DB.XYZ(midpoint.X, midpoint.Y, true_z)
            return midpoint
        except Exception:
            pass

    wall_bbox = get_element_bounding_box(wall, None)
    if not wall_bbox:
        return None

    return DB.XYZ(
        0.5 * (wall_bbox.Min.X + wall_bbox.Max.X),
        0.5 * (wall_bbox.Min.Y + wall_bbox.Max.Y),
        wall_bbox.Min.Z,
    )


def wall_midpoint_inside_floor_outline(wall, floor_record):
    """Return True when the wall midpoint lies inside or on the outer floor boundary."""
    if not wall or not floor_record:
        return False

    midpoint = get_wall_midpoint(wall)
    if midpoint is None:
        return False

    outer_loops = floor_record.get("outer_loops") or []
    for loop_points in outer_loops:
        if point_in_loop_xy(midpoint, loop_points, CONTACT_XY_TOLERANCE):
            return True

    return False


def get_same_level_host_floors_near_wall(wall_bbox, wall_base_level):
    """Collect same-level host floors near the wall without requiring side adjacency."""
    outline = build_outline_from_bbox(wall_bbox, CONTACT_XY_TOLERANCE, CONTACT_Z_TOLERANCE)
    if outline is None:
        return []

    floor_filter = build_category_filter(("OST_Floors",))
    if floor_filter is None:
        return []

    bbox_filter = DB.BoundingBoxIntersectsFilter(outline)
    results = []

    try:
        candidates = (
            DB.FilteredElementCollector(doc)
            .WhereElementIsNotElementType()
            .WherePasses(floor_filter)
            .WherePasses(bbox_filter)
        )
    except Exception:
        return results

    for floor in candidates:
        floor_base_level = get_element_base_level_elevation(floor)
        if not base_levels_match(wall_base_level, floor_base_level):
            continue

        floor_bbox = get_element_bounding_box(floor, None)
        if not bounding_boxes_intersect(wall_bbox, floor_bbox, CONTACT_XY_TOLERANCE, CONTACT_Z_TOLERANCE):
            continue

        floor_record = build_floor_record(
            floor,
            floor_bbox,
            get_floor_reference_text(floor),
            get_floor_top_profiles(floor),
        )
        floor_record["outer_loops"] = get_floor_exterior_loops(floor)
        results.append(floor_record)

    return results


def get_same_level_linked_floors_near_wall(wall_bbox, wall_base_level, link_records):
    """Collect same-level linked floors near the wall without requiring side adjacency."""
    if not link_records:
        return []

    floor_filter = build_category_filter(("OST_Floors",))
    if floor_filter is None:
        return []

    results = []
    for link_record in link_records:
        link_wall_bbox = transform_bounding_box(wall_bbox, link_record["inverse_transform"])
        if not link_wall_bbox:
            continue

        outline = build_outline_from_bbox(link_wall_bbox, CONTACT_XY_TOLERANCE, CONTACT_Z_TOLERANCE)
        if outline is None:
            continue

        bbox_filter = DB.BoundingBoxIntersectsFilter(outline)

        try:
            candidates = (
                DB.FilteredElementCollector(link_record["doc"])
                .WhereElementIsNotElementType()
                .WherePasses(floor_filter)
                .WherePasses(bbox_filter)
            )
        except Exception:
            continue

        for floor in candidates:
            floor_base_level = get_element_base_level_elevation(floor)
            if not base_levels_match(wall_base_level, floor_base_level):
                continue

            floor_bbox_link = get_element_bounding_box(floor, None)
            if not bounding_boxes_intersect(
                link_wall_bbox,
                floor_bbox_link,
                CONTACT_XY_TOLERANCE,
                CONTACT_Z_TOLERANCE,
            ):
                continue

            floor_bbox_host = transform_bounding_box(floor_bbox_link, link_record["transform"])
            if not floor_bbox_host:
                continue

            floor_record = build_floor_record(
                floor,
                floor_bbox_host,
                get_floor_reference_text(floor, link_record["instance"]),
                get_floor_top_profiles(
                    floor,
                    link_record["transform"],
                    link_record["inverse_transform"],
                ),
            )
            floor_record["outer_loops"] = get_floor_exterior_loops(floor, link_record["transform"])
            results.append(floor_record)

    return results


def wall_midpoint_supported_by_any_same_level_floor(wall, link_records):
    """Return True when the wall midpoint lies on the real top face of any same-level floor."""
    wall_bbox = get_element_bounding_box(wall, None)
    if not wall_bbox:
        return False

    wall_base_level = get_element_base_level_elevation(wall)
    if wall_base_level is None:
        return False

    midpoint = get_wall_midpoint(wall)
    if midpoint is None:
        return False

    nearby_floors = get_same_level_host_floors_near_wall(wall_bbox, wall_base_level)
    nearby_floors.extend(get_same_level_linked_floors_near_wall(wall_bbox, wall_base_level, link_records))

    for floor_record in nearby_floors:
        top_profiles = floor_record.get("top_profiles") or []
        if top_profiles and point_inside_floor_top_profile(midpoint, top_profiles):
            return True
        if wall_midpoint_inside_floor_outline(wall, floor_record):
            return True

    return False


def wall_bottom_matches_any_same_level_floor(wall, link_records):
    """Return True when the wall bottom matches any nearby same-level floor bottom."""
    wall_bbox = get_element_bounding_box(wall, None)
    if not wall_bbox:
        return False

    wall_base_level = get_element_base_level_elevation(wall)
    if wall_base_level is None:
        return False

    wall_bottom = get_wall_bottom_elevation(wall)
    if wall_bottom is None:
        return False

    nearby_floors = get_same_level_host_floors_near_wall(wall_bbox, wall_base_level)
    nearby_floors.extend(get_same_level_linked_floors_near_wall(wall_bbox, wall_base_level, link_records))

    for floor_record in nearby_floors:
        if abs(wall_bottom - floor_record["bottom_z"]) <= BOTTOM_ALIGNMENT_TOLERANCE:
            return True

    return False


def get_element_solids(element):
    """Extract non-empty solids from an element geometry tree."""
    solids = []

    options = DB.Options()
    options.IncludeNonVisibleObjects = True
    options.DetailLevel = DB.ViewDetailLevel.Fine

    try:
        geometry = element.get_Geometry(options)
    except Exception:
        geometry = None

    if not geometry:
        return solids

    def collect(geometry_element):
        if not geometry_element:
            return

        for geometry_object in geometry_element:
            if isinstance(geometry_object, DB.Solid):
                try:
                    if geometry_object.Volume > 1e-9 and geometry_object.Faces.Size > 0:
                        solids.append(geometry_object)
                except Exception:
                    pass
            elif isinstance(geometry_object, DB.GeometryInstance):
                try:
                    collect(geometry_object.GetInstanceGeometry())
                except Exception:
                    try:
                        collect(geometry_object.SymbolGeometry)
                    except Exception:
                        pass

    collect(geometry)
    return solids


def get_floor_top_profiles(floor, transform=None, inverse_transform=None):
    """Return upward planar top faces with transforms needed for point projection."""
    profiles = []

    for solid in get_element_solids(floor):
        try:
            faces = solid.Faces
        except Exception:
            continue

        for face in faces:
            if not isinstance(face, DB.PlanarFace):
                continue

            try:
                normal = face.FaceNormal
                if transform:
                    normal = transform.OfVector(normal)
            except Exception:
                continue

            normal = normalize_or_none(normal)
            if normal is None or normal.Z < 0.99:
                continue

            try:
                origin = transform.OfPoint(face.Origin) if transform else face.Origin
            except Exception:
                origin = face.Origin

            profiles.append(
                {
                    "elevation": origin.Z,
                    "face": face,
                    "transform": transform,
                    "inverse_transform": inverse_transform,
                }
            )

    return profiles


def get_floor_exterior_loops(floor, transform=None):
    """Return outer boundary loops of upward planar top faces in host coordinates."""
    outer_loops = []

    for solid in get_element_solids(floor):
        try:
            faces = solid.Faces
        except Exception:
            continue

        for face in faces:
            if not isinstance(face, DB.PlanarFace):
                continue

            try:
                normal = face.FaceNormal
                if transform:
                    normal = transform.OfVector(normal)
            except Exception:
                continue

            normal = normalize_or_none(normal)
            if normal is None or normal.Z < 0.99:
                continue

            try:
                edge_loops = face.EdgeLoops
            except Exception:
                edge_loops = None

            if edge_loops is None or edge_loops.Size == 0:
                continue

            best_loop = None
            best_area = 0.0
            for edge_loop in edge_loops:
                loop_points = tessellate_edge_loop_xy(edge_loop, transform)
                if len(loop_points) < 3:
                    continue

                area = abs(compute_loop_signed_area_xy(loop_points))
                if area > best_area:
                    best_area = area
                    best_loop = loop_points

            if best_loop:
                outer_loops.append(best_loop)

    return outer_loops


def get_wall_exterior_polyline(wall):
    """Return a polyline approximation of the wall exterior face in host coordinates."""
    if not hasattr(wall.Location, "Curve"):
        return []

    loc_curve = wall.Location.Curve
    if not loc_curve:
        return []

    try:
        half_width = 0.5 * wall.Width
    except Exception:
        half_width = 0.0

    if half_width <= 1e-9:
        return []

    try:
        curve_length = loc_curve.Length
    except Exception:
        curve_length = 0.0

    sample_count = max(2, min(12, int(curve_length / (1000.0 * MM_TO_FT)) + 2))
    points = []

    for index in range(sample_count):
        param = 0.0 if sample_count == 1 else float(index) / float(sample_count - 1)
        try:
            center_point = loc_curve.Evaluate(param, True)
        except Exception:
            continue

        side_dir = get_wall_side_direction(loc_curve, wall, param)
        if side_dir is None:
            continue

        exterior_point = center_point + side_dir.Multiply(half_width)
        if points and points_close_xy(points[-1], exterior_point, CONTACT_XY_TOLERANCE * 0.25):
            continue
        points.append(exterior_point)

    return points


def z_ranges_overlap(bbox_a, bbox_b, tolerance):
    """Return True when two bounding boxes overlap in Z within tolerance."""
    if not bbox_a or not bbox_b:
        return False

    return min(bbox_a.Max.Z, bbox_b.Max.Z) >= max(bbox_a.Min.Z, bbox_b.Min.Z) - tolerance


def has_exterior_side_adjacency(wall, wall_bbox, floor_record):
    """Return True when the wall exterior side overlaps a floor outer boundary segment."""
    if not floor_record:
        return False

    floor_bbox = floor_record.get("bbox")
    if not z_ranges_overlap(wall_bbox, floor_bbox, CONTACT_Z_TOLERANCE):
        return False

    wall_segments = collect_polyline_segments(get_wall_exterior_polyline(wall))
    if not wall_segments:
        return False

    outer_loops = floor_record.get("outer_loops") or []
    if not outer_loops:
        return False

    for wall_start, wall_end in wall_segments:
        for loop_points in outer_loops:
            for floor_start, floor_end in loop_to_segments(loop_points):
                if segments_colinear_overlap_xy(wall_start, wall_end, floor_start, floor_end):
                    return True

    return False


def point_inside_floor_top_profile(point, top_profiles):
    """Return True when the point projects onto a real top face of the floor."""
    if not point or not top_profiles:
        return False

    for profile in top_profiles:
        if abs(point.Z - profile["elevation"]) > CONTACT_Z_TOLERANCE:
            continue

        try:
            local_point = (
                profile["inverse_transform"].OfPoint(point)
                if profile.get("inverse_transform") else point
            )
        except Exception:
            local_point = point

        try:
            projection = profile["face"].Project(local_point)
        except Exception:
            projection = None

        if projection is None:
            continue

        projected_point = getattr(projection, "XYZPoint", None)
        if projected_point is None:
            continue

        try:
            host_projected_point = (
                profile["transform"].OfPoint(projected_point)
                if profile.get("transform") else projected_point
            )
        except Exception:
            host_projected_point = projected_point

        if abs(point.Z - host_projected_point.Z) <= CONTACT_Z_TOLERANCE:
            return True

    return False


def is_wall_completely_on_floor(wall, wall_bottom, floor_record):
    """Return True when the whole wall base sits on the top face of the floor."""
    if wall_bottom is None or not floor_record:
        return False

    top_profiles = floor_record.get("top_profiles") or []
    if not top_profiles:
        return False

    wall_points = get_wall_base_xy_points(wall)
    if not wall_points:
        return False

    return all(point_inside_floor_top_profile(point, top_profiles) for point in wall_points)


def get_touching_host_floors(wall, wall_bbox, wall_base_level):
    """Return host floors whose outer boundary is adjacent to the wall exterior."""
    outline = build_outline_from_bbox(wall_bbox, CONTACT_XY_TOLERANCE, CONTACT_Z_TOLERANCE)
    if outline is None:
        return []

    floor_filter = build_category_filter(("OST_Floors",))
    if floor_filter is None:
        return []

    bbox_filter = DB.BoundingBoxIntersectsFilter(outline)
    results = []

    try:
        candidates = (
            DB.FilteredElementCollector(doc)
            .WhereElementIsNotElementType()
            .WherePasses(floor_filter)
            .WherePasses(bbox_filter)
        )
    except Exception:
        return results

    for floor in candidates:
        floor_base_level = get_element_base_level_elevation(floor)
        if not base_levels_match(wall_base_level, floor_base_level):
            continue

        floor_bbox = get_element_bounding_box(floor, None)
        if not bounding_boxes_intersect(wall_bbox, floor_bbox, CONTACT_XY_TOLERANCE, CONTACT_Z_TOLERANCE):
            continue

        floor_record = build_floor_record(
            floor,
            floor_bbox,
            get_floor_reference_text(floor),
        )
        floor_record["outer_loops"] = get_floor_exterior_loops(floor)
        floor_record["select_ids"] = [floor.Id]
        if has_exterior_side_adjacency(wall, wall_bbox, floor_record):
            results.append(floor_record)

    return results


def get_touching_linked_floors(wall, wall_bbox, wall_base_level, link_records):
    """Return linked floors whose outer boundary is adjacent to the wall exterior."""
    if not link_records:
        return []

    results = []
    floor_filter = build_category_filter(("OST_Floors",))
    if floor_filter is None:
        return results

    for link_record in link_records:
        link_wall_bbox = transform_bounding_box(wall_bbox, link_record["inverse_transform"])
        if not link_wall_bbox:
            continue

        outline = build_outline_from_bbox(link_wall_bbox, CONTACT_XY_TOLERANCE, CONTACT_Z_TOLERANCE)
        if outline is None:
            continue

        bbox_filter = DB.BoundingBoxIntersectsFilter(outline)

        try:
            candidates = (
                DB.FilteredElementCollector(link_record["doc"])
                .WhereElementIsNotElementType()
                .WherePasses(floor_filter)
                .WherePasses(bbox_filter)
            )
        except Exception:
            continue

        for floor in candidates:
            floor_base_level = get_element_base_level_elevation(floor)
            if not base_levels_match(wall_base_level, floor_base_level):
                continue

            floor_bbox_link = get_element_bounding_box(floor, None)
            if not bounding_boxes_intersect(
                link_wall_bbox,
                floor_bbox_link,
                CONTACT_XY_TOLERANCE,
                CONTACT_Z_TOLERANCE,
            ):
                continue

            floor_bbox_host = transform_bounding_box(floor_bbox_link, link_record["transform"])
            if not floor_bbox_host:
                continue

            floor_record = build_floor_record(
                floor,
                floor_bbox_host,
                get_floor_reference_text(floor, link_record["instance"]),
            )
            floor_record["outer_loops"] = get_floor_exterior_loops(floor, link_record["transform"])
            floor_record["select_ids"] = [link_record["instance"].Id]
            if has_exterior_side_adjacency(wall, wall_bbox, floor_record):
                results.append(floor_record)

    return results


def get_touching_floors(wall, link_records):
    """Collect floors whose outer boundary is adjacent to the wall exterior."""
    wall_bbox = get_element_bounding_box(wall, None)
    if not wall_bbox:
        return []

    wall_base_level = get_element_base_level_elevation(wall)
    if wall_base_level is None:
        return []

    touching_floors = get_touching_host_floors(wall, wall_bbox, wall_base_level)
    touching_floors.extend(get_touching_linked_floors(wall, wall_bbox, wall_base_level, link_records))
    return touching_floors


def check_wall_floor_alignment(wall, link_records):
    """Return report data when exterior-adjacent floors have a different bottom elevation."""
    wall_bottom = get_wall_bottom_elevation(wall)
    if wall_bottom is None:
        return None
    wall_top = get_element_top_elevation(wall)

    if wall_bottom_matches_any_same_level_floor(wall, link_records):
        return None

    if wall_midpoint_supported_by_any_same_level_floor(wall, link_records):
        return None

    touching_floors = get_touching_floors(wall, link_records)
    if not touching_floors:
        return None

    if wall_top is not None:
        for floor_record in touching_floors:
            if wall_top <= floor_record["top_z"] + BOTTOM_ALIGNMENT_TOLERANCE:
                return None

    matching_floors = [
        floor_record
        for floor_record in touching_floors
        if abs(wall_bottom - floor_record["bottom_z"]) <= BOTTOM_ALIGNMENT_TOLERANCE
    ]
    if matching_floors:
        return None

    target_floor = min(touching_floors, key=lambda item: item["bottom_z"])
    delta = wall_bottom - target_floor["bottom_z"]

    if abs(delta) <= BOTTOM_ALIGNMENT_TOLERANCE:
        return None

    return {
        "wall": wall,
        "wall_bottom": wall_bottom,
        "lowest_floor_bottom": target_floor["bottom_z"],
        "delta": delta,
        "floor_source": target_floor["source"],
        "floor_group_key": target_floor["source"],
        "floor_select_ids": list(target_floor.get("select_ids") or []),
        "touching_floor_count": len(touching_floors),
        "select_ids": [wall.Id] + list(target_floor.get("select_ids") or []),
    }


def build_category_filter(category_names):
    """Create a category filter while tolerating version-specific enums."""
    categories = List[DB.BuiltInCategory]()

    for category_name in category_names:
        category = getattr(DB.BuiltInCategory, category_name, None)
        if category is not None:
            categories.Add(category)

    if categories.Count == 0:
        return None

    if categories.Count == 1:
        return DB.ElementCategoryFilter(categories[0])

    return DB.ElementMulticategoryFilter(categories)


def create_reference_intersector(view3d, element_filter=None, include_links=True):
    """Create a reusable intersector for the requested element filter."""
    if element_filter is None:
        if include_links:
            element_filter = DB.ElementClassFilter(clr.GetClrType(DB.RevitLinkInstance))
        else:
            element_filter = build_category_filter(NON_WALL_SUPPORT_CATEGORY_NAMES + (WALL_SUPPORT_CATEGORY_NAME,))

    if element_filter is None:
        raise Exception("Khong tao duoc category filter cho ReferenceIntersector.")

    intersector = DB.ReferenceIntersector(element_filter, DB.FindReferenceTarget.Face, view3d)

    intersector.FindReferencesInRevitLinks = include_links
    return intersector


def normalize_or_none(vector):
    """Return a normalized vector, or None for zero-length vectors."""
    if not vector:
        return None

    length = vector.GetLength()
    if length < 1e-9:
        return None

    return vector.Normalize()


def get_wall_side_direction(loc_curve, wall, param):
    """Get the local left/right direction across the wall thickness."""
    tangent = None

    try:
        derivatives = loc_curve.ComputeDerivatives(param, True)
        tangent = normalize_or_none(derivatives.BasisX)
    except Exception:
        tangent = None

    if tangent:
        side = DB.XYZ.BasisZ.CrossProduct(tangent)
        side = normalize_or_none(side)
        if side:
            return side

    try:
        return normalize_or_none(wall.Orientation)
    except Exception:
        return None


def get_wall_base_elevation(wall):
    """Return the actual wall base elevation when it can be resolved."""
    try:
        base_level_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT)
        base_offset_param = wall.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET)

        if not base_level_param or not base_offset_param:
            return None

        level = wall.Document.GetElement(base_level_param.AsElementId())
        if not level:
            return None

        return level.Elevation + base_offset_param.AsDouble()
    except Exception:
        return None


def build_sample_points(wall):
    """Return the 4 base-corner sample points of the wall."""
    if not hasattr(wall.Location, "Curve"):
        return []

    loc_curve = wall.Location.Curve
    if not loc_curve:
        return []

    half_width = 0.0
    try:
        half_width = 0.5 * wall.Width
    except Exception:
        half_width = 0.0

    true_z = get_wall_base_elevation(wall)

    sample_points = []
    for param in (0.0, 1.0):
        center_point = loc_curve.Evaluate(param, True)

        if true_z is not None:
            center_point = DB.XYZ(center_point.X, center_point.Y, true_z)

        side_dir = get_wall_side_direction(loc_curve, wall, param)

        if side_dir and half_width > 1e-9:
            sample_points.append(center_point + side_dir.Multiply(-half_width))
            sample_points.append(center_point + side_dir.Multiply(half_width))
        else:
            sample_points.append(center_point)

    return sample_points


def is_host_wall_self_reference(reference, wall_id):
    """Return True when the hit points back to the same host wall."""
    if reference is None:
        return False

    try:
        linked_element_id = reference.LinkedElementId
    except Exception:
        linked_element_id = DB.ElementId.InvalidElementId

    if linked_element_id != DB.ElementId.InvalidElementId:
        return False

    try:
        return reference.ElementId == wall_id
    except Exception:
        return False


def get_reference_linked_element(reference):
    """Resolve a linked element from an intersector reference."""
    if reference is None:
        return None

    try:
        linked_element_id = reference.LinkedElementId
    except Exception:
        linked_element_id = DB.ElementId.InvalidElementId

    if linked_element_id == DB.ElementId.InvalidElementId:
        return None

    try:
        link_instance = doc.GetElement(reference.ElementId)
    except Exception:
        link_instance = None

    if not isinstance(link_instance, DB.RevitLinkInstance):
        return None

    try:
        link_doc = link_instance.GetLinkDocument()
    except Exception:
        link_doc = None

    if not link_doc:
        return None

    try:
        return link_doc.GetElement(linked_element_id)
    except Exception:
        return None


def get_linked_reference_category_id(reference):
    """Resolve and cache the category id for a linked element reference."""
    if reference is None:
        return None

    try:
        link_instance_id = reference.ElementId.IntegerValue
        linked_element_id = reference.LinkedElementId.IntegerValue
    except Exception:
        return None

    cache_key = (link_instance_id, linked_element_id)
    if cache_key in LINKED_ELEMENT_CATEGORY_CACHE:
        return LINKED_ELEMENT_CATEGORY_CACHE[cache_key]

    linked_element = get_reference_linked_element(reference)
    category_id = get_element_category_id(linked_element)
    LINKED_ELEMENT_CATEGORY_CACHE[cache_key] = category_id
    return category_id


def get_element_category_id(element):
    """Return the integer category id for an element."""
    if element is None:
        return None

    try:
        category = element.Category
    except Exception:
        category = None

    if category is None:
        return None

    try:
        return category.Id.IntegerValue
    except Exception:
        return None


def point_has_bbox_support_in_links(point):
    """Fallback support check against loaded links using linked-element bounding boxes."""
    if not LOADED_LINK_SUPPORT_RECORDS:
        return False

    min_z = point.Z - CONTACT_TOLERANCE
    max_z = point.Z + RAY_START_OFFSET + CONTACT_TOLERANCE

    for record in LOADED_LINK_SUPPORT_RECORDS:
        try:
            link_point = record["inverse_transform"].OfPoint(point)
        except Exception:
            continue

        outline = DB.Outline(
            DB.XYZ(
                link_point.X - LINK_XY_SEARCH_TOLERANCE,
                link_point.Y - LINK_XY_SEARCH_TOLERANCE,
                link_point.Z - CONTACT_TOLERANCE,
            ),
            DB.XYZ(
                link_point.X + LINK_XY_SEARCH_TOLERANCE,
                link_point.Y + LINK_XY_SEARCH_TOLERANCE,
                link_point.Z + RAY_START_OFFSET + CONTACT_TOLERANCE,
            ),
        )

        bbox_filter = DB.BoundingBoxIntersectsFilter(outline)

        try:
            candidates = (
                DB.FilteredElementCollector(record["doc"])
                .WhereElementIsNotElementType()
                .WherePasses(record["support_filter"])
                .WherePasses(bbox_filter)
            )
        except Exception:
            continue

        for candidate in candidates:
            try:
                bbox = candidate.get_BoundingBox(None)
            except Exception:
                bbox = None

            if not bbox:
                continue

            if bbox.Min.X - LINK_XY_SEARCH_TOLERANCE > link_point.X:
                continue
            if bbox.Max.X + LINK_XY_SEARCH_TOLERANCE < link_point.X:
                continue
            if bbox.Min.Y - LINK_XY_SEARCH_TOLERANCE > link_point.Y:
                continue
            if bbox.Max.Y + LINK_XY_SEARCH_TOLERANCE < link_point.Y:
                continue

            top_z = bbox.Max.Z
            if min_z <= top_z <= max_z:
                return True

    return False


def has_supported_linked_hit(link_intersector, ray_origin, down):
    """Return True when the ray finds a supported element inside a Revit link."""
    if link_intersector:
        for hit in link_intersector.Find(ray_origin, down):
            if hit.Proximity > CONTACT_SEARCH_DISTANCE:
                break

            reference = hit.GetReference()
            category_id = get_linked_reference_category_id(reference)
            if category_id is None:
                continue

            if category_id in ALL_SUPPORT_CATEGORY_IDS:
                return True

    return point_has_bbox_support_in_links(ray_origin - DB.XYZ(0, 0, RAY_START_OFFSET))


def point_has_support(point, wall, non_wall_intersector, wall_intersector, link_intersector, down):
    """Check whether a sampled base point is supported within tolerance."""
    ray_origin = point + DB.XYZ(0, 0, RAY_START_OFFSET)

    if non_wall_intersector:
        non_wall_hit = non_wall_intersector.FindNearest(ray_origin, down)
        if non_wall_hit and non_wall_hit.Proximity <= CONTACT_SEARCH_DISTANCE:
            return True

    if not wall_intersector:
        return has_supported_linked_hit(link_intersector, ray_origin, down)

    wall_hit = wall_intersector.FindNearest(ray_origin, down)
    if not wall_hit or wall_hit.Proximity > CONTACT_SEARCH_DISTANCE:
        return has_supported_linked_hit(link_intersector, ray_origin, down)

    nearest_reference = wall_hit.GetReference()
    if not is_host_wall_self_reference(nearest_reference, wall.Id):
        return True

    for candidate_hit in wall_intersector.Find(ray_origin, down):
        if candidate_hit.Proximity > CONTACT_SEARCH_DISTANCE:
            break

        candidate_reference = candidate_hit.GetReference()
        if is_host_wall_self_reference(candidate_reference, wall.Id):
            continue

        return True

    return has_supported_linked_hit(link_intersector, ray_origin, down)


def check_wall_base(wall, non_wall_intersector, wall_intersector, link_intersector):
    """
    Check the 4 wall-base corners against the nearest support below.
    Returns gap points when any corner is not touching.
    """
    points = build_sample_points(wall)
    if not points:
        return []

    down = DB.XYZ(0, 0, -1)
    for point in points:
        if not point_has_support(point, wall, non_wall_intersector, wall_intersector, link_intersector, down):
            return [point]

    return []


def print_issue_report(issue_rows):
    """Print the wall-floor alignment report."""
    if not issue_rows:
        return

    output.print_md(u"# DANH SACH TUONG CO DAY LECH SO VOI SAN TIEP GIAP MAT NGOAI")
    output.print_md("---")
    output.print_md(
        u"Tim thay **{}** tuong co mat ngoai tiep giap mat ngoai san, nhung cao do day khong bang nhau.".format(
            len(issue_rows)
        )
    )

    grouped_issues = OrderedDict()
    for issue in issue_rows:
        group_key = issue.get("floor_group_key") or issue["floor_source"]
        if group_key not in grouped_issues:
            grouped_issues[group_key] = []
        grouped_issues[group_key].append(issue)

    for group_key, group_rows in grouped_issues.items():
        first_issue = group_rows[0]
        floor_select_ids = first_issue.get("floor_select_ids") or []
        group_select_ids = []
        seen_ids = set()

        for element_id in list(floor_select_ids) + [issue["wall"].Id for issue in group_rows]:
            try:
                id_value = element_id.IntegerValue
            except Exception:
                id_value = None

            if id_value is None or id_value in seen_ids:
                continue

            seen_ids.add(id_value)
            group_select_ids.append(element_id)

        header_text = u"### San tham chieu: `{}` | {} tuong".format(group_key, len(group_rows))
        if floor_select_ids:
            header_text += u" | {}".format(output.linkify(floor_select_ids, title="Select Floor"))
        if group_select_ids:
            header_text += u" | {}".format(output.linkify(group_select_ids, title="Select Group"))
        output.print_md(header_text)

        table_data = []
        for issue in group_rows:
            wall = issue["wall"]
            wall_name, type_name = get_wall_display_data(wall)
            table_data.append(
                [
                    output.linkify(issue["select_ids"], title="Select"),
                    output.linkify(wall.Id),
                    wall_name,
                    type_name,
                    format_length_mm(issue["wall_bottom"]),
                    format_length_mm(issue["lowest_floor_bottom"]),
                    format_length_mm(issue["delta"]),
                    issue["touching_floor_count"],
                ]
            )

        output.print_table(
            table_data=table_data,
            columns=[
                "Select Wall+Floor",
                "ID (Click to Select)",
                u"Ten tuong",
                u"Kieu tuong",
                u"Day tuong (mm)",
                u"Day san tham chieu (mm)",
                u"Chenh lech (mm)",
                u"So san tiep xuc",
            ],
        )


def print_skipped_report(skipped_walls):
    """Print grouped error tables for walls that could not be processed."""
    if not skipped_walls:
        return

    output.print_md(u"## NHOM TUONG KHONG KIEM TRA DUOC")
    for error_text, walls in skipped_walls.items():
        output.print_md(u"### {} tuong".format(len(walls)))
        output.print_md(u"**Loi:** `{}`".format(error_text))

        table_data = []
        for wall in walls:
            wall_name, type_name = get_wall_display_data(wall)
            table_data.append([
                output.linkify(wall.Id),
                wall_name,
                type_name,
            ])

        output.print_table(
            table_data=table_data,
            columns=["ID (Click to Select)", u"Ten tuong", u"Kieu tuong"],
        )


def main():
    LINKED_ELEMENT_CATEGORY_CACHE.clear()
    del LOADED_LINK_SUPPORT_RECORDS[:]

    all_walls = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.Wall)
        .WhereElementIsNotElementType()
        .ToElements()
    )

    if not all_walls:
        forms.alert(u"Khong tim thay tuong nao trong du an.", title=u"Ket qua", exitscript=True)

    link_records = get_loaded_link_records(doc)
    issue_rows = []
    skipped_walls = OrderedDict()

    with forms.ProgressBar(title=u"Dang doi chieu day tuong voi day san...", total=len(all_walls), cancellable=True) as pb:
        for index, wall in enumerate(all_walls):
            if pb.cancelled:
                break

            pb.update_progress(index + 1, len(all_walls))

            try:
                issue = check_wall_floor_alignment(wall, link_records)
                if issue:
                    issue_rows.append(issue)
            except Exception as ex:
                error_key = format_exception_message(ex)
                if error_key not in skipped_walls:
                    skipped_walls[error_key] = []
                skipped_walls[error_key].append(wall)

    if issue_rows:
        issue_rows.sort(key=lambda item: abs(item["delta"]), reverse=True)
        count = len(issue_rows)
        print_issue_report(issue_rows)

        if count <= MAX_AUTO_SELECT_COUNT:
            selection_ids = List[DB.ElementId]([issue["wall"].Id for issue in issue_rows])
            uidoc.Selection.SetElementIds(selection_ids)
            output.print_md(u"**Da chon san {} tuong trong Revit.**".format(count))
        else:
            output.print_md(
                u"**Khong tu dong chon {} tuong** de tranh cham Revit. Hay chon tu bang ket qua neu can.".format(count)
            )

        forms.alert(
            u"Da kiem tra xong. Tim thay {} tuong co day lech so voi san tiep giap mat ngoai.".format(count),
            title=u"Hoan tat",
        )
    else:
        forms.alert(u"Khong tim thay tuong nao co day lech so voi san tiep giap mat ngoai.", title=u"Hoan tat")

    print_skipped_report(skipped_walls)


if __name__ == "__main__":
    main()
