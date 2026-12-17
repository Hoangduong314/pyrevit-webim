# -*- coding: utf-8 -*-
"""Chuyển dữ liệu một Revit family (.rfa) thành Vật thể WeBIM (.bvo v2).

Thư viện thuần Python, KHÔNG import Revit API: nhận "bản trích" (dump) do nút pyRevit
"RFA → BVO" đọc ra từ family, trả về nội dung file .bvo + danh sách cảnh báo.
Chạy được trên IronPython 2.7 (pyRevit mặc định) lẫn CPython 3 — nên không dùng f-string.

Dump (đơn vị nội bộ của Revit: feet, radian):
{
  "dumpVersion": 1,
  "family": {"name", "category": {"builtin": "OST_Doors", "name": "Doors", "type": "Model" | "Annotation"},
             "host": 0..5 (FAMILY_HOSTING_BEHAVIOR), "ifcExportAs": "IfcDoor" | null},
  "params": [{"name", "storage": "Double|Integer|String|ElementId", "spec": "length|angle|area|volume|number|
              yesno|integer|text|material|other", "isInstance", "isReporting", "formula": str | null}],
  "types": [{"name", "values": {"<tên tham số>": giá trị thô (ft/rad/số/chữ) | null}}],
  "mesh": {"positions": [x, y, z (ft), ...], "indices": [...]},          # family mô hình
  "planSymbol": [hình 2D (ft)],                                          # nét symbolic trên mặt bằng
  "annotation": [hình 2D (ft, kích thước giấy)]                          # family chú thích
}
Hình 2D: {"shape": "line", "from": [x, y], "to": [x, y]} | {"shape": "circle", "center", "radius"}
 | {"shape": "arc", "center", "radius", "start" (độ), "sweep" (độ)} | {"shape": "polyline", "points", "closed", "fill"}
 | {"shape": "label", "center", "height", "text", "param": tên tham số | null}
"""
from __future__ import division, unicode_literals

import hashlib
import json
import math
import re

DUMP_VERSION = 1
BVO_VERSION = 2

FT_TO_M = 0.3048
FT_TO_MM = 304.8

try:  # IronPython 2.7
    text_type = unicode  # noqa: F821
except NameError:
    text_type = str


# ───────────────────────────── lớp IFC theo category ─────────────────────────────

IFC_BY_CATEGORY = {
    'OST_Doors': 'IfcDoor',
    'OST_Windows': 'IfcWindow',
    'OST_Columns': 'IfcColumn',
    'OST_StructuralColumns': 'IfcColumn',
    'OST_StructuralFraming': 'IfcBeam',
    'OST_StructuralFoundation': 'IfcFooting',
    'OST_Furniture': 'IfcFurniture',
    'OST_FurnitureSystems': 'IfcFurniture',
    'OST_Casework': 'IfcFurniture',
    'OST_PlumbingFixtures': 'IfcSanitaryTerminal',
    'OST_LightingFixtures': 'IfcLightFixture',
    'OST_LightingDevices': 'IfcSwitchingDevice',
    'OST_ElectricalFixtures': 'IfcOutlet',
    'OST_ElectricalEquipment': 'IfcElectricDistributionBoard',
    'OST_MechanicalEquipment': 'IfcUnitaryEquipment',
    'OST_DuctTerminal': 'IfcAirTerminal',
    'OST_Sprinklers': 'IfcFireSuppressionTerminal',
    'OST_Railings': 'IfcRailing',
    'OST_StairsRailing': 'IfcRailing',
    'OST_Stairs': 'IfcStair',
    'OST_Roofs': 'IfcRoof',
    'OST_Planting': 'IfcGeographicElement',
    'OST_CurtainWallPanels': 'IfcPlate',
    'OST_CurtainWallMullions': 'IfcMember',
}
DEFAULT_IFC = 'IfcBuildingElementProxy'

HOST_BY_BEHAVIOR = {0: 'none', 1: 'wall', 2: 'floor', 3: 'ceiling', 4: 'none', 5: 'none'}

IFC_CLASS_RE = re.compile(r'^Ifc[A-Z][A-Za-z]*$')


class ConvertError(Exception):
    """Family không chuyển được (thông báo tiếng Việt)."""


# ───────────────────────────── GUID kiểu IFC ─────────────────────────────

_GUID_CHARS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$'


def _encode(value, length):
    out = ''
    for _ in range(length):
        out = _GUID_CHARS[value % 64] + out
        value //= 64
    return out


def compress_guid(hex32):
    """Chuỗi hex 32 ký tự → IFC GUID 22 ký tự (khớp ifcopenshell.guid.compress)."""
    b = [int(hex32[i:i + 2], 16) for i in range(0, 32, 2)]
    out = _encode(b[0], 2)
    for i in range(1, 16, 3):
        out += _encode((b[i] << 16) + (b[i + 1] << 8) + b[i + 2], 4)
    return out


def source_id_for(family_name, category_builtin):
    """sourceId cố định theo tên + category: xuất lại cùng family → WeBIM nạp lại thì cập nhật, không nhân đôi."""
    key = '{0}|{1}'.format(family_name, category_builtin).encode('utf-8')
    return compress_guid(hashlib.md5(key).hexdigest())


# ───────────────────────────── tên tham số ─────────────────────────────

RESERVED = set(['min', 'max', 'abs', 'round', 'floor', 'ceil', 'sqrt', 'sin', 'cos', 'tan', 'asin', 'acos',
                'atan', 'atan2', 'exp', 'ln', 'log', 'if', 'pi', 'true', 'false', 'and', 'or', 'not'])
_NON_WORD = re.compile(r'[^\w]+', re.UNICODE)


def identifier_for(name, taken):
    """Tên Revit (có dấu cách, ký tự lạ) → tên dùng được trong công thức WeBIM, không trùng."""
    ident = _NON_WORD.sub('_', name.strip()).strip('_') or 'p'
    if ident[0].isdigit():
        ident = '_' + ident
    if ident.lower() in RESERVED:
        ident += '_'
    base, n = ident, 2
    while ident in taken:
        ident = '{0}_{1}'.format(base, n)
        n += 1
    taken.add(ident)
    return ident


# ───────────────────────────── công thức Revit → WeBIM ─────────────────────────────

_REVIT_FUNCS = {
    'if': 'if', 'and': 'and', 'or': 'or', 'not': 'not', 'abs': 'abs', 'sqrt': 'sqrt', 'round': 'round',
    'roundup': 'ceil', 'rounddown': 'floor', 'exp': 'exp', 'ln': 'ln', 'log': 'log', 'sin': 'sin',
    'cos': 'cos', 'tan': 'tan', 'asin': 'asin', 'acos': 'acos', 'atan': 'atan', 'pi': 'pi',
}
_LENGTH_UNITS = {'mm': 0.001, 'cm': 0.01, 'm': 1.0, 'ft': FT_TO_M, "'": FT_TO_M, 'in': 0.0254, '"': 0.0254}
_FEET_INCH = re.compile(r'(\d+(?:\.\d+)?)\s*\'\s*-?\s*(\d+(?:\.\d+)?)\s*"')
_NUMBER = re.compile(r'(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?')
_UNIT = re.compile(r'\s*(mm|cm|ft|in|m|\'|"|°)(?![\w])', re.UNICODE)


def _fmt(v):
    s = repr(round(v, 12))
    return s[:-2] if s.endswith('.0') else s


def translate_formula(formula, name_map):
    """Dịch công thức Revit sang cú pháp WeBIM. name_map: tên Revit → tên WeBIM.
    Trả về chuỗi, hoặc ném ConvertError nếu có phần không hỗ trợ (size_lookup, chuỗi…)."""
    names = sorted(name_map.keys(), key=len, reverse=True)
    out = []
    i, n = 0, len(formula)
    while i < n:
        c = formula[i]
        if c.isspace():
            i += 1
            continue
        if c == '"' and not out:
            raise ConvertError('công thức chữ')
        # hàm Revit: tên + "("
        m = re.match(r'([A-Za-z_]+)\s*\(', formula[i:])
        if m and m.group(1).lower() in _REVIT_FUNCS and not any(formula.startswith(nm, i) and len(nm) > len(m.group(1)) for nm in names):
            out.append(_REVIT_FUNCS[m.group(1).lower()] + '(')
            i += len(m.group(0))
            continue
        if m and m.group(1).lower() == 'size_lookup':
            raise ConvertError('size_lookup chưa hỗ trợ')
        hit = None
        for nm in names:
            if formula.startswith(nm, i):
                end = i + len(nm)
                # tên phải dừng ở ranh giới (không dính tiếp chữ/số)
                if end < n and (formula[end].isalnum() or formula[end] == '_') and (nm[-1].isalnum() or nm[-1] == '_'):
                    continue
                hit = nm
                break
        if hit is not None:
            out.append(name_map[hit])
            i += len(hit)
            continue
        fi = _FEET_INCH.match(formula, i)
        if fi:
            out.append(_fmt(float(fi.group(1)) * FT_TO_M + float(fi.group(2)) * 0.0254))
            i = fi.end()
            continue
        num = _NUMBER.match(formula, i)
        if num:
            value = float(num.group(0))
            i = num.end()
            unit = _UNIT.match(formula, i)
            if unit:
                u = unit.group(1)
                if u != '°':
                    value *= _LENGTH_UNITS[u]
                i = unit.end()
            out.append(_fmt(value))
            continue
        if c == '=':
            out.append('==')
            i += 1
            continue
        if c in '+-*/^(),<>':
            out.append(c)
            i += 1
            continue
        raise ConvertError('không hiểu "{0}"'.format(formula[i:i + 12]))
    return ' '.join(out).replace('( ', '(').replace(' )', ')').replace(' ,', ',')


# ───── bộ tính công thức WeBIM (bản Python của src/core/expr.ts, để đối chiếu với giá trị Revit) ─────

class ExprError(Exception):
    pass


_TOKEN = re.compile(r'\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([^\W\d]\w*)|(<=|>=|==|!=|&&|\|\||[-+*/%^(),<>!]))', re.UNICODE)

_FUNCS = {
    'min': min, 'max': max, 'abs': abs, 'sqrt': math.sqrt,
    'round': lambda x: math.floor(x + 0.5), 'floor': math.floor, 'ceil': math.ceil,
    'sin': lambda x: math.sin(math.radians(x)), 'cos': lambda x: math.cos(math.radians(x)),
    'tan': lambda x: math.tan(math.radians(x)), 'asin': lambda x: math.degrees(math.asin(x)),
    'acos': lambda x: math.degrees(math.acos(x)), 'atan': lambda x: math.degrees(math.atan(x)),
    'atan2': lambda y, x: math.degrees(math.atan2(y, x)), 'exp': math.exp, 'ln': math.log,
    'log': math.log10, 'pi': lambda: math.pi,
}
_CONSTS = {'pi': math.pi, 'true': 1.0, 'false': 0.0}


def _tokens(src):
    pos, out = 0, []
    src = src.rstrip()
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if not m or m.end() == pos:
            raise ExprError('ký tự không hợp lệ')
        num, ident, op = m.groups()
        if num is not None:
            out.append(('num', float(num)))
        elif ident is not None:
            out.append(('op', ident) if ident in ('and', 'or', 'not') else ('id', ident))
        else:
            out.append(('op', {'&&': 'and', '||': 'or', '!': 'not'}.get(op, op)))
        pos = m.end()
    return out


def evaluate(src, env):
    """Tính công thức WeBIM với env: tên → số. Cùng ngữ nghĩa với src/core/expr.ts."""
    toks = _tokens(src)
    st = {'p': 0}

    def peek():
        return toks[st['p']] if st['p'] < len(toks) else (None, None)

    def is_op(v):
        t = peek()
        return t[0] == 'op' and t[1] == v

    def take():
        t = toks[st['p']]
        st['p'] += 1
        return t

    def expect(v):
        if not is_op(v):
            raise ExprError('thiếu "{0}"'.format(v))
        st['p'] += 1

    def args_until_close():
        args = []
        if not is_op(')'):
            args.append(lambda_or())
            while is_op(','):
                st['p'] += 1
                args.append(lambda_or())
        expect(')')
        return args

    # Trả về hàm thunk () -> số để if/and/or tính lười
    def primary():
        if st['p'] >= len(toks):
            raise ExprError('công thức bị cụt')
        kind, v = take()
        if kind == 'num':
            return lambda: v
        if kind == 'id':
            if is_op('('):
                st['p'] += 1
                args = args_until_close()
                if v == 'if':
                    if len(args) != 3:
                        raise ExprError('if cần 3 đối số')
                    return lambda: args[1]() if args[0]() != 0 else args[2]()
                if v not in _FUNCS:
                    raise ExprError('không có hàm ' + v)
                f = _FUNCS[v]
                return lambda: float(f(*[a() for a in args]))
            if v in _CONSTS:
                return lambda: _CONSTS[v]
            if v not in env:
                raise ExprError('không có "{0}"'.format(v))
            return lambda: env[v]
        if v == 'not' and is_op('('):
            st['p'] += 1
            a = lambda_or()
            expect(')')
            return lambda: 0.0 if a() != 0 else 1.0
        if v in ('and', 'or') and is_op('('):
            st['p'] += 1
            args = args_until_close()
            if v == 'and':
                return lambda: 1.0 if all(a() != 0 for a in args) else 0.0
            return lambda: 1.0 if any(a() != 0 for a in args) else 0.0
        if v == '(':
            e = lambda_or()
            expect(')')
            return e
        raise ExprError('không mong đợi ' + text_type(v))

    def power():
        a = primary()
        if is_op('^'):
            st['p'] += 1
            b = unary()
            return lambda: a() ** b()
        return a

    def unary():
        if is_op('-'):
            st['p'] += 1
            a = unary()
            return lambda: -a()
        if is_op('+'):
            st['p'] += 1
            return unary()
        return power()

    def binary(nxt, ops, apply):
        def rule():
            a = nxt()
            while peek()[0] == 'op' and peek()[1] in ops:
                op = take()[1]
                b = nxt()
                a = (lambda a, b, op: lambda: apply(op, a, b))(a, b, op)
            return a
        return rule

    def arith(op, a, b):
        x, y = a(), b()
        if op in '/%' and y == 0:
            raise ExprError('chia cho 0')
        return {'+': lambda: x + y, '-': lambda: x - y, '*': lambda: x * y,
                '/': lambda: x / y, '%': lambda: math.fmod(x, y)}[op]()

    def compare(op, a, b):
        x, y = a(), b()
        eq = abs(x - y) < 1e-9
        return 1.0 if {'<': x < y, '<=': x <= y, '>': x > y, '>=': x >= y, '==': eq, '!=': not eq}[op] else 0.0

    def logic(op, a, b):
        if op == 'and':
            return 1.0 if a() != 0 and b() != 0 else 0.0
        return 1.0 if a() != 0 or b() != 0 else 0.0

    mul = binary(unary, ('*', '/', '%'), arith)
    add = binary(mul, ('+', '-'), arith)
    cmp_ = binary(add, ('<', '<=', '>', '>=', '==', '!='), compare)

    def not_():
        if is_op('not'):
            st['p'] += 1
            a = not_()
            return lambda: 0.0 if a() != 0 else 1.0
        return cmp_()

    land = binary(not_, ('and',), logic)

    def lambda_or():
        return binary(land, ('or',), logic)()

    if not toks:
        raise ExprError('công thức rỗng')
    root = lambda_or()
    if st['p'] < len(toks):
        raise ExprError('thừa ' + text_type(toks[st['p']][1]))
    try:
        v = root()
    except (ValueError, OverflowError, ZeroDivisionError) as err:
        raise ExprError(text_type(err))
    if math.isnan(v) or math.isinf(v):
        raise ExprError('kết quả không hữu hạn')
    return v


# ───────────────────────────── chuyển đổi ─────────────────────────────

_KIND_BY_SPEC = {
    'length': 'length', 'angle': 'angle', 'area': 'number', 'volume': 'number', 'number': 'number',
    'yesno': 'boolean', 'integer': 'integer', 'text': 'text', 'material': 'text',
}


def _value(kind, spec, raw):
    """Giá trị thô Revit → giá trị WeBIM (m, độ, m², m³…)."""
    if raw is None:
        return None
    if kind == 'text':
        return text_type(raw)
    if kind == 'boolean':
        return bool(raw)
    if kind == 'integer':
        return int(raw)
    v = float(raw)
    if spec == 'length':
        return round(v * FT_TO_M, 9)
    if spec == 'angle':
        return round(math.degrees(v), 9)
    if spec == 'area':
        return round(v * FT_TO_M ** 2, 9)
    if spec == 'volume':
        return round(v * FT_TO_M ** 3, 9)
    return v


def _num(v):
    return 1.0 if v is True else 0.0 if v is False else float(v)


def _shape(s, scale, where, warnings):
    """Hình 2D (ft) → hình WeBIM với hệ số đổi đơn vị `scale`."""
    def p(q):
        return [round(q[0] * scale, 6), round(q[1] * scale, 6)]

    kind = s.get('shape')
    if kind == 'line':
        return {'shape': 'line', 'from': p(s['from']), 'to': p(s['to'])}
    if kind == 'circle':
        return {'shape': 'circle', 'center': p(s['center']), 'radius': round(s['radius'] * scale, 6), 'fill': s.get('fill', 'none')}
    if kind == 'arc':
        return {'shape': 'arc', 'center': p(s['center']), 'radius': round(s['radius'] * scale, 6),
                'start': round(s['start'], 6), 'sweep': round(s['sweep'], 6)}
    if kind == 'polyline':
        if len(s.get('points', [])) < 2:
            return None
        out = {'shape': 'polyline', 'points': [p(q) for q in s['points']], 'closed': bool(s.get('closed'))}
        if s.get('fill') in ('paper', 'solid'):
            out['fill'] = s['fill']
        return out
    if kind == 'label':
        return {'shape': 'label', 'center': p(s['center']), 'height': round(s['height'] * scale, 6), 'text': s.get('text') or ''}
    warnings.append('{0}: bỏ hình "{1}" chưa hỗ trợ'.format(where, kind))
    return None


def _mesh(mesh):
    pos = mesh.get('positions') or []
    idx = mesh.get('indices') or []
    if not pos or not idx:
        return None
    return {'positions': [round(v * FT_TO_M, 5) for v in pos], 'indices': [int(i) for i in idx]}


def annotation_usage(category):
    b = category.get('builtin') or ''
    if b == 'OST_GridHeads':
        return 'grid-head'
    if b == 'OST_LevelHeads':
        return 'level-head'
    if b.endswith('Tags') or (category.get('name') or '').lower().endswith('tags'):
        return 'tag'
    return 'symbol'


def convert(dump, saved_at):
    """Bản trích family → (dict nội dung .bvo v2, danh sách cảnh báo tiếng Việt)."""
    if dump.get('dumpVersion') != DUMP_VERSION:
        raise ConvertError('Bản trích không đúng phiên bản (cần {0})'.format(DUMP_VERSION))
    fam = dump['family']
    name = (fam.get('name') or '').strip()
    if not name:
        raise ConvertError('Family không có tên')
    category = fam.get('category') or {}
    is_annotation = category.get('type') == 'Annotation'
    warnings = []

    # ── tham số ──
    taken = set()
    params = []      # (revit param dict, webim param dict)
    name_map = {}
    for rp in dump.get('params', []):
        pname = rp['name']
        if rp.get('isReporting'):
            warnings.append('Bỏ tham số báo cáo "{0}" (đo từ hình học, không tái tạo được)'.format(pname))
            continue
        kind = _KIND_BY_SPEC.get(rp.get('spec'))
        if kind is None:
            if rp.get('storage') == 'Double':
                kind = 'number'
                warnings.append('Tham số "{0}": kiểu "{1}" chưa hỗ trợ, giữ số theo đơn vị nội bộ Revit'.format(pname, rp.get('spec')))
            else:
                warnings.append('Bỏ tham số "{0}": kiểu "{1}" chưa hỗ trợ'.format(pname, rp.get('spec')))
                continue
        ident = identifier_for(pname, taken)
        name_map[pname] = ident
        wp = {'name': ident, 'kind': kind, 'scope': 'instance' if rp.get('isInstance') else 'type'}
        if ident != pname:
            wp['label'] = pname
        params.append((rp, wp))

    types_in = dump.get('types') or []
    if not types_in:
        raise ConvertError('Family không có Loại nào')

    # Giá trị đã đổi đơn vị theo từng Loại: {tên WeBIM: giá trị}
    type_values = []
    for t in types_in:
        vals = {}
        for rp, wp in params:
            v = _value(wp['kind'], rp.get('spec'), t.get('values', {}).get(rp['name']))
            if v is not None:
                vals[wp['name']] = v
        type_values.append(vals)

    # mặc định = giá trị ở Loại đầu tiên có giá trị
    for rp, wp in params:
        default = None
        for vals in type_values:
            if wp['name'] in vals:
                default = vals[wp['name']]
                break
        if default is None:
            default = {'text': '', 'boolean': False, 'integer': 0}.get(wp['kind'], 0.0)
        wp['default'] = default

    # ── công thức: dịch rồi đối chiếu với giá trị Revit tính ra ở mọi Loại ──
    kinds = dict((wp['name'], wp['kind']) for _, wp in params)
    candidate = {}
    for rp, wp in params:
        f = rp.get('formula')
        if not f or not f.strip():
            continue
        if wp['kind'] == 'text':
            warnings.append('Tham số "{0}": bỏ công thức chữ, giữ giá trị'.format(rp['name']))
            continue
        try:
            candidate[wp['name']] = translate_formula(f, name_map)
        except ConvertError as err:
            warnings.append('Tham số "{0}": bỏ công thức "{1}" ({2}), giữ giá trị theo Loại'.format(rp['name'], f, err))

    def resolve(vals, formulas):
        env = {}
        for k, v in vals.items():
            if kinds.get(k) != 'text':
                env[k] = _num(v)
        for k in formulas:
            env.pop(k, None)
        pending = dict(formulas)
        for _ in range(len(pending) + 1):
            progressed = False
            for k, e in list(pending.items()):
                try:
                    v = evaluate(e, env)
                except ExprError:
                    continue
                if kinds[k] == 'integer':
                    v = float(round(v))
                env[k] = v
                del pending[k]
                progressed = True
            if not progressed:
                break
        return env, pending

    def check(formulas):
        """Tham số có công thức cho kết quả khác Revit ở ít nhất một Loại."""
        bad = set()
        for vals in type_values:
            env, pending = resolve(vals, formulas)
            bad.update(pending)
            for k in formulas:
                if k in pending or k not in vals:
                    continue
                want = _num(vals[k])
                if abs(env[k] - want) > 1e-6 * max(1.0, abs(want)):
                    bad.add(k)
        return bad

    formulas = dict(candidate)
    for _ in range(len(formulas) + 1):
        bad = check(formulas)
        if not bad:
            break
        for k in bad:
            warnings.append('Tham số "{0}": công thức "{1}" cho kết quả khác Revit, giữ giá trị theo Loại'.format(
                next(rp['name'] for rp, wp in params if wp['name'] == k), formulas.pop(k)))
    # Tham số Loại không tính từ tham số đối tượng; vòng lặp đã bị check() loại (không tính được)
    scope = dict((wp['name'], wp['scope']) for _, wp in params)
    changed = True
    while changed:
        changed = False
        for k, e in list(formulas.items()):
            if scope[k] != 'type':
                continue
            used = set(t[1] for t in _tokens(e) if t[0] == 'id')
            if any(scope.get(u) == 'instance' for u in used):
                warnings.append('Tham số Loại "{0}": công thức dùng tham số đối tượng, giữ giá trị theo Loại'.format(k))
                del formulas[k]
                changed = True
    for _, wp in params:
        if wp['name'] in formulas:
            wp['formula'] = formulas[wp['name']]

    # ── Loại: chỉ tham số Loại, không công thức ──
    type_names = set()
    types = []
    for t, vals in zip(types_in, type_values):
        tname = (t.get('name') or '').strip() or name
        base, n = tname, 2
        while tname in type_names:
            tname = '{0} ({1})'.format(base, n)
            n += 1
        type_names.add(tname)
        kept = {}
        for _, wp in params:
            if wp['scope'] == 'type' and 'formula' not in wp and wp['name'] in vals:
                kept[wp['name']] = vals[wp['name']]
        types.append({'name': tname, 'values': kept})

    obj = {
        'sourceId': source_id_for(name, category.get('builtin') or category.get('name') or ''),
        'name': name,
        'category': 'annotation' if is_annotation else 'model',
        'params': [wp for _, wp in params],
    }

    # ── hình học ──
    if is_annotation:
        usage = annotation_usage(category)
        shapes = []
        for s in dump.get('annotation') or []:
            if s.get('shape') == 'label' and (s.get('param') or s.get('isLabel')):
                # Label (chữ lấy từ tham số): đầu trục/đầu mức → tên của trục/mức
                pname = s.get('param') or ''
                if usage in ('grid-head', 'level-head'):
                    key = 'name'
                elif pname in name_map:
                    key = name_map[pname]
                else:
                    key = identifier_for(pname or 'value', set())
                s = dict(s, text='{' + key + '}')
            w = _shape(s, FT_TO_MM, 'Ký hiệu', warnings)
            if w is not None:
                shapes.append(w)
        if not shapes:
            raise ConvertError('Family chú thích không có nét/chữ nào để chuyển')
        obj['annotation'] = {'usage': usage, 'symbol': shapes}
    else:
        ifc = fam.get('ifcExportAs')
        if ifc and not IFC_CLASS_RE.match(ifc):
            warnings.append('"Export to IFC As" = "{0}" không phải lớp IFC, dùng theo category'.format(ifc))
            ifc = None
        if ifc and ifc.endswith('Type'):
            ifc = ifc[:-4]
        if not ifc:
            ifc = IFC_BY_CATEGORY.get(category.get('builtin'), DEFAULT_IFC)
            if category.get('builtin') not in IFC_BY_CATEGORY:
                warnings.append('Category "{0}" chưa có lớp IFC tương ứng, dùng {1}'.format(category.get('name'), DEFAULT_IFC))
        model = {'ifcClass': ifc, 'host': HOST_BY_BEHAVIOR.get(fam.get('host') or 0, 'none'), 'planes': {}, 'solids': [], 'hotspots': []}
        mesh = _mesh(dump.get('mesh') or {})
        if mesh is None:
            raise ConvertError('Family mô hình không có hình 3D (không có khối đặc nào hiện)')
        model['mesh'] = mesh
        if len(types) > 1:
            warnings.append('Hình 3D lấy theo Loại "{0}" (mesh tĩnh, chưa đổi theo tham số)'.format(dump.get('meshType') or types[0]['name']))
        plan = []
        for s in dump.get('planSymbol') or []:
            w = _shape(s, FT_TO_M, 'Ký hiệu mặt bằng', warnings)
            if w is not None and w['shape'] != 'label':
                plan.append(w)
        if plan:
            model['symbol2d'] = {'coarse': plan}
        obj['model'] = model

    obj['types'] = types
    bvo = {'format': 'bvo', 'version': BVO_VERSION, 'app': 'WeBIM', 'savedAt': saved_at, 'object': obj}
    return bvo, warnings


def to_json(bvo):
    data = json.dumps(bvo, ensure_ascii=False, indent=2, sort_keys=False)
    if isinstance(data, bytes):
        data = data.decode('utf-8')
    return data + '\n'
