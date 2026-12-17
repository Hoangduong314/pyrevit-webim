# -*- coding: utf-8 -*-
"""Duplicate the picked face material and rotate UV texture(s) independently.

Workflow:
- Pick a planar face in any view, including 3D.
- Duplicate its Material so all material/identity/thermal/physical/graphics
  properties remain synchronized with the source at creation time.
- Duplicate its AppearanceAsset so UV edits do not affect the source material.
- Add the requested angle to all writable bitmap/procedural texture angle
  properties in the copied asset.
- Paint only the picked face with the new material.

The new material is intentionally independent after creation. Revit has no live
"linked duplicate material except UV" relationship; rerunning the command from
the source face creates another synchronized snapshot.
"""

__title__ = "Rotate\nUV"

import math
import re

from pyrevit import revit, DB, UI, forms, script


doc = revit.doc
uidoc = revit.uidoc

TITLE = "Rotate Texture UV"
INVALID_ID = DB.ElementId.InvalidElementId

try:
    from Autodesk.Revit.DB import Visual
except Exception:
    Visual = DB.Visual


ANGLE_NAMES = set([
    "texture_WAngle",
    "texture_angle",
])

# Schema constants exposed by Revit. Values are property-name strings.
for schema_type in (
    getattr(Visual, "UnifiedBitmap", None),
    getattr(Visual, "BumpMap", None),
    getattr(Visual, "Checker", None),
    getattr(Visual, "Gradient", None),
    getattr(Visual, "Tile", None),
    getattr(Visual, "Marble", None),
    getattr(Visual, "Noise", None),
    getattr(Visual, "Speckle", None),
    getattr(Visual, "Wave", None),
    getattr(Visual, "Wood", None),
):
    if schema_type is None:
        continue
    for member_name in ("TextureWAngle", "TextureAngle"):
        try:
            ANGLE_NAMES.add(str(getattr(schema_type, member_name)))
        except Exception:
            pass


def alert(message):
    forms.alert(message, title=TITLE, warn_icon=True)


def sanitize_name(value):
    value = re.sub(r"[{}\[\]|;<>?`~]", "_", value)
    return value.strip() or "Material"


def unique_element_name(base_name, element_class):
    base_name = sanitize_name(base_name)
    names = set()
    for element in DB.FilteredElementCollector(doc).OfClass(element_class):
        try:
            names.add(element.Name)
        except Exception:
            pass

    if base_name not in names:
        return base_name

    index = 2
    while True:
        candidate = "{0}_{1}".format(base_name, index)
        if candidate not in names:
            return candidate
        index += 1


def normalize_angle(angle):
    """Normalize equivalent angles to one stable value in [0, 360)."""
    normalized = angle % 360.0
    if abs(normalized) < 1e-7 or abs(normalized - 360.0) < 1e-7:
        return 0.0
    return round(normalized, 6)


def angle_label(angle):
    text = ("{0:.6f}".format(normalize_angle(angle))).rstrip("0").rstrip(".")
    return text.replace("-", "m").replace(".", "p")


def variant_material_name(source_material, normalized_angle):
    """Deterministic name used to find/reuse an existing UV variant."""
    return sanitize_name(
        "{0}_UV_{1}_SRC_{2}".format(
            source_material.Name,
            angle_label(normalized_angle),
            source_material.Id.IntegerValue,
        )
    )


def find_existing_variant(source_material, normalized_angle):
    expected_name = variant_material_name(source_material, normalized_angle)
    for candidate in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        try:
            if candidate.Name != expected_name:
                continue
            if candidate.AppearanceAssetId == INVALID_ID:
                continue
            if doc.GetElement(candidate.AppearanceAssetId) is None:
                continue
            return candidate
        except Exception:
            pass
    return None


def pick_planar_face():
    try:
        reference = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Face,
            "Pick mặt cần tạo Material UV riêng",
        )
    except UI.Exceptions.OperationCanceledException:
        script.exit()

    element = doc.GetElement(reference.ElementId)
    face = element.GetGeometryObjectFromReference(reference)
    if not isinstance(face, DB.PlanarFace):
        alert("Công cụ hiện chỉ hỗ trợ mặt phẳng (Planar Face).")
        script.exit()

    return reference, element, face


def get_face_material(face):
    material_id = face.MaterialElementId
    if material_id == INVALID_ID:
        return None
    return doc.GetElement(material_id)


def duplicate_material_and_asset(source_material, normalized_angle):
    suffix = "_UV_{0}".format(angle_label(normalized_angle))
    material_name = variant_material_name(source_material, normalized_angle)
    new_material = source_material.Duplicate(material_name)
    if new_material is None:
        raise Exception("Revit không duplicate được Material nguồn.")

    source_asset_id = source_material.AppearanceAssetId
    if source_asset_id == INVALID_ID:
        raise Exception("Material nguồn không có Appearance Asset.")

    source_asset_element = doc.GetElement(source_asset_id)
    if source_asset_element is None:
        raise Exception("Không tìm thấy Appearance Asset của Material nguồn.")

    asset_name = unique_element_name(
        source_asset_element.Name + suffix,
        Visual.AppearanceAssetElement,
    )
    new_asset_element = source_asset_element.Duplicate(asset_name)
    if new_asset_element is None:
        raise Exception("Revit không duplicate được Appearance Asset.")

    # Material.Duplicate keeps graphics, identity and physical/thermal asset
    # associations. Only replace its appearance association with an independent
    # duplicate whose UV values can be edited safely.
    new_material.AppearanceAssetId = new_asset_element.Id
    return new_material, new_asset_element


def iter_asset_properties(asset):
    """Recursively yield properties and connected texture assets."""
    visited = set()

    def walk(container):
        try:
            count = container.Size
        except Exception:
            count = 0

        for index in range(count):
            try:
                prop = container[index]
            except Exception:
                continue

            yield prop

            try:
                connected_count = prop.NumberOfConnectedProperties
            except Exception:
                connected_count = 0

            for connected_index in range(connected_count):
                try:
                    connected = prop.GetConnectedProperty(connected_index)
                except Exception:
                    continue

                try:
                    key = connected.GetHashCode()
                except Exception:
                    key = id(connected)
                if key in visited:
                    continue
                visited.add(key)

                for child in walk(connected):
                    yield child

    for item in walk(asset):
        yield item


def is_angle_property(prop):
    try:
        name = str(prop.Name)
    except Exception:
        return False

    if name in ANGLE_NAMES:
        return True

    lower_name = name.lower()
    return lower_name in (
        "texture_wangle",
        "texture_angle",
        "unifiedbitmap_wangle",
    )


def rotate_asset_textures(asset_element_id, angle_degrees):
    edit_scope = Visual.AppearanceAssetEditScope(doc)
    editable_asset = edit_scope.Start(asset_element_id)
    changed = []

    try:
        for prop in iter_asset_properties(editable_asset):
            if not is_angle_property(prop):
                continue
            if not isinstance(prop, Visual.AssetPropertyDouble):
                continue

            old_value = float(prop.Value)

            # Revit texture angle properties are documented in degrees, but
            # some asset schemas/providers expose radians. Choose the unit from
            # the observed range without changing unrelated numeric fields.
            if abs(old_value) <= (2.0 * math.pi + 1e-6):
                new_value = (old_value + math.radians(angle_degrees)) % (
                    2.0 * math.pi
                )
                unit = "rad"
            else:
                new_value = (old_value + angle_degrees) % 360.0
                unit = "deg"

            prop.Value = new_value
            changed.append((str(prop.Name), old_value, new_value, unit))

        if not changed:
            edit_scope.Cancel()
            return []

        edit_scope.Commit(True)
        return changed

    except Exception:
        try:
            edit_scope.Cancel()
        except Exception:
            pass
        raise


picked_reference, picked_element, face = pick_planar_face()

angle_text = forms.ask_for_string(
    default="90",
    prompt=(
        "Nhập góc xoay UV/texture theo độ.\n\n"
        "Công cụ sẽ duplicate Material và Appearance Asset, sau đó Paint "
        "vật liệu mới lên đúng mặt vừa pick."
    ),
    title=TITLE,
)
if angle_text is None:
    script.exit()

try:
    angle_degrees = float(angle_text.strip().replace(",", "."))
except Exception:
    alert("Góc không hợp lệ. Ví dụ: 30, -45 hoặc 90")
    script.exit()

normalized_angle = normalize_angle(angle_degrees)
if abs(normalized_angle) < 1e-9:
    forms.alert(
        "Góc tương đương 0° nên không có thay đổi.", title=TITLE
    )
    script.exit()

source_material = get_face_material(face)
if source_material is None:
    alert(
        "Không xác định được Material của mặt này. Hãy gán hoặc Paint một "
        "Material có Appearance Texture rồi chạy lại."
    )
    script.exit()

new_material = find_existing_variant(source_material, normalized_angle)
new_asset_element = None
changed_properties = []
reused_existing = new_material is not None

group = DB.TransactionGroup(doc, TITLE)
group.Start()

try:
    if not reused_existing:
        duplicate_tx = DB.Transaction(doc, "Duplicate Material và Appearance")
        duplicate_tx.Start()
        new_material, new_asset_element = duplicate_material_and_asset(
            source_material, normalized_angle
        )
        duplicate_tx.Commit()

        uv_tx = DB.Transaction(doc, "Xoay UV Texture")
        uv_tx.Start()
        changed_properties = rotate_asset_textures(
            new_asset_element.Id, normalized_angle
        )
        if not changed_properties:
            raise Exception(
                "Không tìm thấy thuộc tính Angle có thể chỉnh trong Appearance "
                "Asset. Asset có thể không dùng bitmap/procedural texture được "
                "Revit API hỗ trợ."
            )
        uv_tx.Commit()
    else:
        new_asset_element = doc.GetElement(new_material.AppearanceAssetId)

    paint_tx = DB.Transaction(doc, "Paint Material UV lên mặt")
    paint_tx.Start()
    doc.Paint(picked_element.Id, face, new_material.Id)
    doc.Regenerate()
    paint_tx.Commit()

    group.Assimilate()

except Exception as error:
    try:
        group.RollBack()
    except Exception:
        pass
    alert("Không thể tạo hoặc dùng lại Material UV:\n\n" + str(error))
    script.exit()

if reused_existing:
    forms.alert(
        (
            "Đã tìm thấy Material UV có sẵn và dùng lại, không tạo bản sao mới.\n\n"
            "Material nguồn: {0}\n"
            "Material dùng lại: {1}\n"
            "Góc chuẩn hóa: {2:g}°"
        ).format(
            source_material.Name,
            new_material.Name,
            normalized_angle,
        ),
        title=TITLE,
    )
else:
    property_lines = []
    for name, old_value, new_value, unit in changed_properties:
        property_lines.append(
            "• {0}: {1:.4g} → {2:.4g} {3}".format(
                name, old_value, new_value, unit
            )
        )

    forms.alert(
        (
            "Đã tạo Material riêng và Paint lên mặt được chọn.\n\n"
            "Material nguồn: {0}\n"
            "Material mới: {1}\n"
            "Appearance mới: {2}\n"
            "Góc chuẩn hóa: {3:g}°\n\n"
            "Thuộc tính UV đã đổi:\n{4}\n\n"
            "Các thông số khác được sao chép từ Material nguồn tại thời điểm tạo; "
            "Material mới không tự đồng bộ nếu nguồn thay đổi về sau."
        ).format(
            source_material.Name,
            new_material.Name,
            new_asset_element.Name,
            normalized_angle,
            "\n".join(property_lines),
        ),
        title=TITLE,
    )
