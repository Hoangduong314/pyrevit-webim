# -*- coding: utf-8 -*-
__title__ = "RFA\nto BVO"
__author__ = 'WeBIM'
__context__ = 'zero-doc'
__doc__ = """Chuyển Revit family (.rfa) thành Vật thể WeBIM (.bvo v2) để nạp vào WeBuild (app.webim.vn).

Lấy được:
- Tên, category → lớp IFC (theo "Export to IFC As" nếu có), kiểu đặt (theo tường / sàn / trần / tự do).
- Mọi tham số (Loại / đối tượng), giá trị theo từng Loại, đổi sang mét / độ.
- Công thức: dịch sang cú pháp WeBIM rồi đối chiếu với giá trị Revit ở mọi Loại; sai lệch → giữ giá trị.
- Family mô hình: hình 3D dạng lưới tam giác (theo Loại đầu tiên) + nét symbolic trên mặt bằng.
- Family chú thích (đầu trục, đầu mức, tag…): nét, vòng tròn, cung, vùng tô, chữ, label — đơn vị mm giấy.

Nguồn family:
1. Đang mở một family trong Family Editor → chuyển family đó.
2. Đang mở project → chọn các đối tượng (cửa, cột…) → chuyển family của chúng.
3. Chọn nhiều file .rfa → mở nền, chuyển, đóng lại (không lưu gì vào file .rfa).

File .bvo ghi cạnh file .rfa (hoặc vào thư mục chọn). Trong WeBuild: Project Browser → Vật thể → Nạp vật thể….
Xuất lại cùng family → WeBuild nạp lại sẽ cập nhật, không nhân đôi."""

import io
import os
import sys
import traceback
from datetime import datetime

from pyrevit import DB, forms, revit, script

sys.path.insert(0, os.path.dirname(__file__))
import webim_bvo  # noqa: E402

output = script.get_output()
logger = script.get_logger()
uiapp = __revit__  # noqa: F821
app = uiapp.Application


# ───────────────────────────── kiểu tham số ─────────────────────────────

def _strip_version(type_id):
    return type_id.split('-')[0] if type_id else ''


def _spec_table():
    """TypeId (bỏ số phiên bản) → tên kiểu của webim_bvo. Dựng lúc chạy để hợp mọi bản Revit."""
    table = {}
    try:
        spec = DB.SpecTypeId
        pairs = [
            ('length', spec.Length), ('angle', spec.Angle), ('area', spec.Area), ('volume', spec.Volume),
            ('number', spec.Number), ('yesno', spec.Boolean.YesNo), ('integer', spec.Int.Integer),
            ('text', spec.String.Text), ('text', spec.String.MultilineText), ('text', spec.String.Url),
            ('material', spec.Reference.Material),
        ]
        for name, tid in pairs:
            table[_strip_version(tid.TypeId)] = name
    except Exception:
        logger.debug(traceback.format_exc())
    return table


SPECS = _spec_table()


def param_spec(fp):
    d = fp.Definition
    try:
        tid = d.GetDataType().TypeId
        return SPECS.get(_strip_version(tid), 'other')
    except Exception:
        pass
    try:  # Revit < 2022
        pt = str(d.ParameterType)
        return {'Length': 'length', 'Angle': 'angle', 'Area': 'area', 'Volume': 'volume', 'Number': 'number',
                'YesNo': 'yesno', 'Integer': 'integer', 'Text': 'text', 'Material': 'material'}.get(pt, 'other')
    except Exception:
        return 'other'


# ───────────────────────────── đọc giá trị ─────────────────────────────

def read_value(doc, ftype, fp):
    if not ftype.HasValue(fp):
        return None
    st = fp.StorageType
    if st == DB.StorageType.Double:
        return ftype.AsDouble(fp)
    if st == DB.StorageType.Integer:
        return ftype.AsInteger(fp)
    if st == DB.StorageType.String:
        return ftype.AsString(fp) or ''
    if st == DB.StorageType.ElementId:
        eid = ftype.AsElementId(fp)
        el = doc.GetElement(eid) if eid and eid != DB.ElementId.InvalidElementId else None
        return el.Name if el is not None else ''
    return None


def id_value(eid):
    """ElementId → số nguyên: .Value (Revit 2024+) hoặc .IntegerValue (bản cũ; bị bỏ từ 2026)."""
    try:
        return eid.Value
    except AttributeError:
        return eid.IntegerValue


def category_info(fam):
    cat = fam.FamilyCategory
    builtin = ''
    try:
        builtin = str(cat.BuiltInCategory)
    except Exception:
        try:
            builtin = str(DB.BuiltInCategory(id_value(cat.Id)))
        except Exception:
            pass
    return {'builtin': builtin, 'name': cat.Name, 'type': str(cat.CategoryType)}


def ifc_export_as(fam):
    for getter in (lambda: fam.get_Parameter(DB.BuiltInParameter.IFC_EXPORT_ELEMENT_AS),
                   lambda: fam.LookupParameter('IfcExportAs'),
                   lambda: fam.LookupParameter('Export to IFC As')):
        try:
            p = getter()
            if p is not None and p.AsString():
                return p.AsString().strip()
        except Exception:
            pass
    return None


def hosting(fam):
    try:
        p = fam.get_Parameter(DB.BuiltInParameter.FAMILY_HOSTING_BEHAVIOR)
        return p.AsInteger() if p is not None else 0
    except Exception:
        return 0


# ───────────────────────────── hình học ─────────────────────────────

def _xy(p):
    return [p.X, p.Y]


def curve_shape(c):
    """DB.Curve → hình 2D (ft) trên mặt phẳng XY."""
    if isinstance(c, DB.Line):
        return {'shape': 'line', 'from': _xy(c.GetEndPoint(0)), 'to': _xy(c.GetEndPoint(1))}
    if isinstance(c, DB.Arc):
        center, r = c.Center, c.Radius
        if not c.IsBound:
            return {'shape': 'circle', 'center': _xy(center), 'radius': r}
        import math
        a0, a1 = c.GetEndPoint(0), c.GetEndPoint(1)
        start = math.degrees(math.atan2(a0.Y - center.Y, a0.X - center.X))
        sweep = math.degrees(c.Length / r)
        if c.Normal.Z < 0:
            sweep = -sweep
        return {'shape': 'arc', 'center': _xy(center), 'radius': r, 'start': start, 'sweep': sweep}
    pts = [_xy(p) for p in c.Tessellate()]
    return {'shape': 'polyline', 'points': pts, 'closed': False}


class MeshBuilder(object):
    def __init__(self):
        self.positions = []
        self.indices = []
        self._index = {}

    def vertex(self, p):
        key = (round(p.X, 6), round(p.Y, 6), round(p.Z, 6))
        i = self._index.get(key)
        if i is None:
            i = len(self.positions) // 3
            self._index[key] = i
            self.positions.extend(key)
        return i

    def add_mesh(self, mesh, transform=None):
        for k in range(mesh.NumTriangles):
            tri = mesh.get_Triangle(k)
            ids = []
            for j in range(3):
                p = tri.get_Vertex(j)
                ids.append(self.vertex(transform.OfPoint(p) if transform else p))
            if len(set(ids)) == 3:
                self.indices.extend(ids)

    def add(self, geom, transform=None):
        if geom is None:
            return
        for g in geom:
            if isinstance(g, DB.Solid):
                if g.Volume <= 1e-9:
                    continue
                for face in g.Faces:
                    try:
                        self.add_mesh(face.Triangulate(0.4), transform)
                    except Exception:
                        logger.debug(traceback.format_exc())
            elif isinstance(g, DB.Mesh):
                self.add_mesh(g, transform)
            elif isinstance(g, DB.GeometryInstance):
                self.add(g.GetInstanceGeometry(), transform)


def is_void_form(el):
    try:
        return isinstance(el, DB.GenericForm) and not el.IsSolid
    except Exception:
        return False


def model_mesh(doc):
    opt = DB.Options()
    opt.DetailLevel = DB.ViewDetailLevel.Fine
    opt.ComputeReferences = False
    opt.IncludeNonVisibleObjects = False
    builder = MeshBuilder()
    for el in DB.FilteredElementCollector(doc).WhereElementIsNotElementType():
        if isinstance(el, (DB.ReferencePlane, DB.Dimension, DB.CurveElement, DB.SketchPlane)) or is_void_form(el):
            continue
        try:
            builder.add(el.get_Geometry(opt))
        except Exception:
            logger.debug(traceback.format_exc())
    return {'positions': builder.positions, 'indices': builder.indices}


def plan_symbol(doc):
    """Nét symbolic (hiện trên mặt bằng) của family mô hình."""
    shapes = []
    for el in DB.FilteredElementCollector(doc).OfClass(DB.CurveElement):
        try:
            if el.CurveElementType == DB.CurveElementType.SymbolicCurve:
                shapes.append(curve_shape(el.GeometryCurve))
        except Exception:
            logger.debug(traceback.format_exc())
    return shapes


def text_height(el):
    try:
        t = el.Document.GetElement(el.GetTypeId())
        return t.get_Parameter(DB.BuiltInParameter.TEXT_SIZE).AsDouble()
    except Exception:
        return 2.5 / 304.8


def annotation_shapes(doc):
    """Nét, vùng tô, chữ, label của family chú thích (ft giấy)."""
    shapes = []
    for el in DB.FilteredElementCollector(doc).WhereElementIsNotElementType():
        try:
            if isinstance(el, DB.CurveElement):
                if el.CurveElementType in (DB.CurveElementType.DetailCurve, DB.CurveElementType.SymbolicCurve):
                    shapes.append(curve_shape(el.GeometryCurve))
            elif isinstance(el, DB.FilledRegion):
                for loop in el.GetBoundaries():
                    pts = []
                    for c in loop:
                        pts.extend(_xy(p) for p in c.Tessellate()[:-1])
                    if len(pts) >= 3:
                        shapes.append({'shape': 'polyline', 'points': pts, 'closed': True, 'fill': 'solid'})
            elif isinstance(el, DB.TextElement):
                is_label = not isinstance(el, DB.TextNote)
                shapes.append({'shape': 'label', 'center': _xy(el.Coord), 'height': text_height(el),
                               'text': el.Text or '', 'isLabel': is_label})
        except Exception:
            logger.debug(traceback.format_exc())
    return shapes


# ───────────────────────────── trích family ─────────────────────────────

def dump_family(doc):
    fam = doc.OwnerFamily
    fm = doc.FamilyManager
    category = category_info(fam)
    fparams = list(fm.Parameters)
    params = []
    for fp in fparams:
        try:
            formula = fp.Formula if fp.CanAssignFormula else None
        except Exception:
            formula = None
        params.append({
            'name': fp.Definition.Name,
            'storage': str(fp.StorageType),
            'spec': param_spec(fp),
            'isInstance': fp.IsInstance,
            'isReporting': fp.IsReporting,
            'formula': formula,
        })

    dump = {'dumpVersion': webim_bvo.DUMP_VERSION,
            'family': {'name': fam.Name or os.path.splitext(doc.Title)[0], 'category': category,
                       'host': hosting(fam), 'ifcExportAs': ifc_export_as(fam)},
            'params': params, 'types': []}

    ftypes = sorted(list(fm.Types), key=lambda t: t.Name or '')
    is_annotation = category['type'] == 'Annotation'
    # Đổi Loại hiện hành để Revit tính lại công thức + hình học, rồi hoàn tác: family không bị sửa
    t = DB.Transaction(doc, 'WeBIM: đọc family')
    t.Start()
    try:
        for i, ftype in enumerate(ftypes or [fm.CurrentType]):
            if ftype is None:
                continue
            try:
                if fm.CurrentType is None or fm.CurrentType.Name != ftype.Name:
                    fm.CurrentType = ftype
                doc.Regenerate()
            except Exception:
                logger.debug(traceback.format_exc())
            cur = fm.CurrentType or ftype
            values = {}
            for fp in fparams:
                try:
                    values[fp.Definition.Name] = read_value(doc, cur, fp)
                except Exception:
                    values[fp.Definition.Name] = None
            dump['types'].append({'name': ftype.Name or fam.Name, 'values': values})
            if i == 0:
                if is_annotation:
                    dump['annotation'] = annotation_shapes(doc)
                else:
                    dump['mesh'] = model_mesh(doc)
                    dump['meshType'] = ftype.Name
                    dump['planSymbol'] = plan_symbol(doc)
    finally:
        t.RollBack()
    if not dump['types']:
        dump['types'].append({'name': dump['family']['name'], 'values': {}})
    return dump


def convert_doc(doc, target_folder, base_name):
    dump = dump_family(doc)
    bvo, warnings = webim_bvo.convert(dump, datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S.000Z'))
    name = base_name or dump['family']['name']
    safe = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in name).strip() or 'vat-the'
    path = os.path.join(target_folder, safe + '.bvo')
    with io.open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(webim_bvo.to_json(bvo))
    return path, bvo, warnings


# ───────────────────────────── giao diện ─────────────────────────────

def report(path, bvo, warnings):
    obj = bvo['object']
    kind = 'chú thích ({0})'.format(obj['annotation']['usage']) if obj['category'] == 'annotation' else \
        'mô hình ({0})'.format(obj['model']['ifcClass'])
    n_formula = len([p for p in obj['params'] if 'formula' in p])
    output.print_md('### ✅ {0}'.format(obj['name']))
    output.print_md('- Loại vật thể: **{0}** · {1} tham số ({2} có công thức) · {3} Loại'.format(
        kind, len(obj['params']), n_formula, len(obj['types'])))
    if obj['category'] == 'model':
        output.print_md('- Hình 3D: {0} tam giác'.format(len(obj['model']['mesh']['indices']) // 3))
    output.print_md('- File: `{0}`'.format(path))
    for w in warnings:
        output.print_md('  - ⚠️ {0}'.format(w))


def report_error(label, err):
    output.print_md('### ❌ {0}'.format(label))
    output.print_md('  - {0}'.format(err))
    logger.debug(traceback.format_exc())


def from_family_doc(doc):
    folder = os.path.dirname(doc.PathName) if doc.PathName else None
    if not folder:
        folder = forms.pick_folder(title='Chọn thư mục lưu file .bvo')
        if not folder:
            script.exit()
    try:
        report(*convert_doc(doc, folder, None))
    except Exception as err:
        report_error(doc.Title, err)


def from_project(doc):
    families = {}
    for el in revit.get_selection().elements:
        sym = None
        if isinstance(el, DB.FamilyInstance):
            sym = el.Symbol
        elif isinstance(el, DB.FamilySymbol):
            sym = el
        elif isinstance(el, DB.IndependentTag):
            try:
                sym = doc.GetElement(el.GetTypeId())
            except Exception:
                sym = None
        if sym is not None and isinstance(sym, DB.FamilySymbol):
            fam = sym.Family
            if not fam.IsInPlace and fam.IsEditable:
                families[id_value(fam.Id)] = fam
    if not families:
        return False
    folder = forms.pick_folder(title='Chọn thư mục lưu file .bvo')
    if not folder:
        script.exit()
    for fam in families.values():
        fdoc = None
        try:
            fdoc = doc.EditFamily(fam)
            report(*convert_doc(fdoc, folder, fam.Name))
        except Exception as err:
            report_error(fam.Name, err)
        finally:
            if fdoc is not None:
                fdoc.Close(False)
    return True


def from_files():
    paths = forms.pick_file(file_ext='rfa', multi_file=True, title='Chọn family (.rfa) cần chuyển sang .bvo')
    if not paths:
        script.exit()
    same = forms.alert('Lưu file .bvo ở đâu?', options=['Cạnh file .rfa', 'Chọn thư mục…'])
    if not same:
        script.exit()
    folder = None
    if same != 'Cạnh file .rfa':
        folder = forms.pick_folder(title='Chọn thư mục lưu file .bvo')
        if not folder:
            script.exit()
    opened = dict((d.PathName.lower(), d) for d in app.Documents if d.PathName)
    with forms.ProgressBar(title='RFA → BVO ({value}/{max_value})', cancellable=True) as pb:
        for i, path in enumerate(paths):
            if pb.cancelled:
                break
            pb.update_progress(i, len(paths))
            fdoc, close = opened.get(path.lower()), False
            try:
                if fdoc is None:
                    fdoc, close = app.OpenDocumentFile(path), True
                if not fdoc.IsFamilyDocument:
                    raise webim_bvo.ConvertError('Không phải file family')
                report(*convert_doc(fdoc, folder or os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]))
            except Exception as err:
                report_error(os.path.basename(path), err)
            finally:
                if close and fdoc is not None:
                    fdoc.Close(False)


def main():
    output.set_title('RFA → BVO')
    doc = revit.doc if uiapp.ActiveUIDocument is not None else None
    if doc is not None and doc.IsFamilyDocument:
        from_family_doc(doc)
    elif doc is not None and from_project(doc):
        pass
    else:
        from_files()
    output.print_md('---\nNạp vào WeBuild: **Project Browser → Vật thể → Nạp vật thể…**')


main()
