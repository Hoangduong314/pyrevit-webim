# -*- coding: utf-8 -*-
__title__ = "Auto Datum"
__doc__ = """
AUTO DATUM:
- Integrates Grid Extent, Level Extent, and Quick Dim into a single tool.
"""
from pyrevit import revit, DB, forms, script
logger = script.get_logger()


def report_error(msg):
    """Chỉ gọi khi CÓ LỖI: ghi log và in ra Output để pyRevit bật cửa sổ báo lỗi."""
    try:
        logger.error(msg)
    except Exception:
        pass
    print(msg)
from System.Collections.Generic import List

doc = revit.doc
uidoc = revit.uidoc

# --- COMMON UTILS ---
def mm_to_ft(mm_val):
    return mm_val / 304.8

def get_id_value(element_id):
    if hasattr(element_id, "Value"):
        return element_id.Value
    return element_id.IntegerValue

def to_view_cs(point, view_transform):
    return view_transform.Inverse.OfPoint(point)

def to_world_cs(point, view_transform):
    return view_transform.OfPoint(point)

def get_view_crop_aligned(view):
    bbox = view.CropBox
    if not bbox:
        return None, None, None
    raw_trans = bbox.Transform
    v_trans = DB.Transform.Identity
    v_trans.Origin = raw_trans.Origin
    v_trans.BasisX = view.RightDirection.Normalize()
    v_trans.BasisY = view.UpDirection.Normalize()
    v_trans.BasisZ = view.ViewDirection.Normalize()

    b_min_raw, b_max_raw = bbox.Min, bbox.Max
    corners_raw = [
        DB.XYZ(b_min_raw.X, b_min_raw.Y, b_min_raw.Z),
        DB.XYZ(b_max_raw.X, b_min_raw.Y, b_min_raw.Z),
        DB.XYZ(b_min_raw.X, b_max_raw.Y, b_min_raw.Z),
        DB.XYZ(b_max_raw.X, b_max_raw.Y, b_min_raw.Z),
        DB.XYZ(b_min_raw.X, b_min_raw.Y, b_max_raw.Z),
        DB.XYZ(b_max_raw.X, b_min_raw.Y, b_max_raw.Z),
        DB.XYZ(b_min_raw.X, b_max_raw.Y, b_max_raw.Z),
        DB.XYZ(b_max_raw.X, b_max_raw.Y, b_max_raw.Z),
    ]
    corners_local = [to_view_cs(raw_trans.OfPoint(c), v_trans) for c in corners_raw]
    b_min = DB.XYZ(
        min(c.X for c in corners_local),
        min(c.Y for c in corners_local),
        min(c.Z for c in corners_local),
    )
    b_max = DB.XYZ(
        max(c.X for c in corners_local),
        max(c.Y for c in corners_local),
        max(c.Z for c in corners_local),
    )
    return v_trans, b_min, b_max

# --- GRID EXTENT SPECIFIC ---
def grid_get_views_smart():
    sel_ids = uidoc.Selection.GetElementIds()
    selected_views = []
    
    def is_target_view(v):
        if v.IsTemplate: return False
        valid_types = [
            DB.ViewType.FloorPlan, DB.ViewType.CeilingPlan, 
            DB.ViewType.EngineeringPlan, DB.ViewType.Section, 
            DB.ViewType.Elevation, DB.ViewType.Detail
        ]
        return v.ViewType in valid_types

    if sel_ids:
        for eid in sel_ids:
            el = doc.GetElement(eid)
            if isinstance(el, DB.Viewport):
                view = doc.GetElement(el.ViewId)
                if view and is_target_view(view): selected_views.append(view)
            elif isinstance(el, DB.View) and is_target_view(el):
                selected_views.append(el)

    if not selected_views:
        if is_target_view(doc.ActiveView):
            selected_views.append(doc.ActiveView)

    return selected_views

def solve_diagonal_intersection(loc_pA, loc_pB, x_min, x_max, y_min, y_max):
    vec_local = loc_pB - loc_pA
    candidates = []
    
    dx = vec_local.X
    dy = vec_local.Y
    
    if abs(dx) < 1e-9: dx = 1e-9
    if abs(dy) < 1e-9: dy = 1e-9

    t_xmin = (x_min - loc_pA.X) / dx
    pt_xmin = DB.XYZ(x_min, loc_pA.Y + t_xmin * dy, loc_pA.Z)
    if y_min - 1e-4 <= pt_xmin.Y <= y_max + 1e-4: candidates.append(pt_xmin)

    t_xmax = (x_max - loc_pA.X) / dx
    pt_xmax = DB.XYZ(x_max, loc_pA.Y + t_xmax * dy, loc_pA.Z)
    if y_min - 1e-4 <= pt_xmax.Y <= y_max + 1e-4: candidates.append(pt_xmax)

    t_ymin = (y_min - loc_pA.Y) / dy
    pt_ymin = DB.XYZ(loc_pA.X + t_ymin * dx, y_min, loc_pA.Z)
    if x_min - 1e-4 <= pt_ymin.X <= x_max + 1e-4: candidates.append(pt_ymin)

    t_ymax = (y_max - loc_pA.Y) / dy
    pt_ymax = DB.XYZ(loc_pA.X + t_ymax * dx, y_max, loc_pA.Z)
    if x_min - 1e-4 <= pt_ymax.X <= x_max + 1e-4: candidates.append(pt_ymax)

    unique_pts = []
    for pt in candidates:
        if not any(pt.DistanceTo(e) < 1e-5 for e in unique_pts):
            unique_pts.append(pt)
            
    if len(unique_pts) < 2: return None, None

    best_start = None
    best_end = None
    max_dist = -1

    for i in range(len(unique_pts)):
        for j in range(i + 1, len(unique_pts)):
            pt_a = unique_pts[i]
            pt_b = unique_pts[j]
            dist = pt_a.DistanceTo(pt_b)
            
            if dist > max_dist:
                max_dist = dist
                if (pt_b - pt_a).DotProduct(vec_local) > 0:
                    best_start, best_end = pt_a, pt_b
                else:
                    best_start, best_end = pt_b, pt_a
                    
    return best_start, best_end

GRID_BUBBLE_DEFAULT_MM = 8.0
GRID_BUBBLE_MIN_MM = 3.0
GRID_BUBBLE_MAX_MM = 20.0
GRID_BUBBLE_CLEARANCE = 1.05   # khoang ho giua 2 bubble (x duong kinh)
GRID_ELBOW_JOG_MM = 3.0        # do dai doan gap tren giay (mm)

def _get_grid_bubble_diameter_ft(grid, view, type_cache):
    """Tra ve duong kinh bubble (don vi model, ft) theo ty le view.
    Doc tu family Grid Head; neu khong hop ly thi dung gia tri mac dinh 8mm."""
    paper_min = mm_to_ft(GRID_BUBBLE_MIN_MM)
    paper_max = mm_to_ft(GRID_BUBBLE_MAX_MM)
    try:
        tid = grid.GetTypeId()
        key = get_id_value(tid) if (tid and tid != DB.ElementId.InvalidElementId) else -1
        if key not in type_cache:
            paper_diam = None
            gtype = doc.GetElement(tid) if key != -1 else None
            sym = None
            if gtype:
                p_sym = gtype.get_Parameter(DB.BuiltInParameter.GRID_HEAD_TAG)
                sym_id = p_sym.AsElementId() if p_sym else DB.ElementId.InvalidElementId
                if sym_id and sym_id != DB.ElementId.InvalidElementId:
                    sym = doc.GetElement(sym_id)
            if sym:
                candidates = []
                for p in sym.Parameters:
                    try:
                        if p.StorageType != DB.StorageType.Double:
                            continue
                        val = p.AsDouble()
                        pname = p.Definition.Name.lower()
                        if "rad" in pname or u"bán kính" in pname or pname == "r":
                            candidates.append(val * 2.0)
                        elif "diam" in pname or u"đường kính" in pname or pname == "d":
                            candidates.append(val)
                    except:
                        pass
                for c in candidates:
                    if paper_min <= c <= paper_max:
                        paper_diam = c
                        break
            if not paper_diam:
                paper_diam = mm_to_ft(GRID_BUBBLE_DEFAULT_MM)
            type_cache[key] = paper_diam
        return type_cache[key] * view.Scale
    except:
        return mm_to_ft(GRID_BUBBLE_DEFAULT_MM) * view.Scale

def _solve_bubble_targets(entries):
    """entries: list dict co 'pos' (toa do ngang cua bubble) va 'diam', da sort theo pos.
    Tra ve list vi tri moi. Chi dich cac bubble thuc su bi chong; uu tien:
      1) it chong lan voi truc lan can nhat
      2) it truc bi be nhat (giu nguyen da so truc)
      3) be ve phia co khoang trong rong hon (phia truc xa hon)."""
    n = len(entries)
    pos = [e["pos"] for e in entries]
    target = list(pos)
    if n < 2:
        return target

    def need(a, b):
        return (entries[a]["diam"] + entries[b]["diam"]) * 0.5 * GRID_BUBBLE_CLEARANCE

    # Tim cac cum truc lien tiep bi chong bubble
    clusters = []
    cur = [0]
    for i in range(1, n):
        if pos[i] - pos[i - 1] < need(i - 1, i):
            cur.append(i)
        else:
            if len(cur) > 1:
                clusters.append(cur)
            cur = [i]
    if len(cur) > 1:
        clusters.append(cur)

    INF = 1e12
    for cl in clusters:
        first, last = cl[0], cl[-1]
        m = len(cl)
        # Khoang trong ben trai / ben phai cum (tinh tu tam bubble ngoai cung toi truc lan can)
        left_gap = (pos[first] - target[first - 1]) if first > 0 else INF
        right_gap = (pos[last + 1] - pos[last]) if last < n - 1 else INF
        prefer_right = right_gap >= left_gap

        best = None
        best_score = None
        for k in range(m):  # k = truc duoc giu thang lam moc
            cand = {cl[j]: pos[cl[j]] for j in range(m)}
            for j in range(k + 1, m):
                a, b = cl[j - 1], cl[j]
                if cand[b] - cand[a] < need(a, b):
                    cand[b] = cand[a] + need(a, b)
            for j in range(k - 1, -1, -1):
                a, b = cl[j], cl[j + 1]
                if cand[b] - cand[a] < need(a, b):
                    cand[a] = cand[b] - need(a, b)

            overflow = 0.0
            if first > 0:
                lim = target[first - 1] + need(first - 1, first)
                if cand[first] < lim:
                    overflow += lim - cand[first]
            if last < n - 1:
                lim = pos[last + 1] - need(last, last + 1)
                if cand[last] > lim:
                    overflow += cand[last] - lim

            moved = 0
            wrong_side = 0
            for idx in cl:
                d = cand[idx] - pos[idx]
                if abs(d) > 1e-6:
                    moved += 1
                    if (d > 0) != prefer_right:
                        wrong_side += 1
            score = (round(overflow, 6), moved, wrong_side)
            if best_score is None or score < best_score:
                best_score = score
                best = cand

        for idx in cl:
            target[idx] = best[idx]
    return target

GRID_ELBOW_DEBUG = False  # tắt: không print debug ra Output khi thành công

def _dbg(msg):
    if GRID_ELBOW_DEBUG:
        try:
            print(msg)
        except:
            pass

def _xyz_on_line(anchor_loc, end_loc, t):
    return anchor_loc + (end_loc - anchor_loc) * t

def _set_grid_leader(grid, end_datum, view, v_trans, end_loc, out_dir, lateral, jog):
    """Tao/cap nhat elbow. Anchor (diem tren truc) do Revit tu tinh - chi doc, KHONG gan.
    End = vi tri bubble moi (lech ngang), Elbow = diem gap nam giua Anchor va End."""
    leader = grid.GetLeader(end_datum, view)
    if leader is None:
        leader = grid.AddLeader(end_datum, view)
        if leader is None:
            return False, "AddLeader tra ve None"
    anchor_loc = to_view_cs(leader.Anchor, v_trans)
    # Khoang cach doc truc tu Anchor toi dau truc (luon >= jog de doan gap ro rang)
    along = (end_loc - anchor_loc).DotProduct(out_dir)
    if along < jog * 1.5:
        along = jog * 2.0
    elbow_loc = end_loc - out_dir * (along * 0.5) + lateral
    new_end_loc = end_loc + lateral
    errs = []
    # Thu 2 thu tu gan vi Revit kiem tra hop le tung buoc
    for order in ("end_first", "elbow_first"):
        try:
            if order == "end_first":
                leader.End = to_world_cs(new_end_loc, v_trans)
                leader.Elbow = to_world_cs(elbow_loc, v_trans)
            else:
                leader.Elbow = to_world_cs(elbow_loc, v_trans)
                leader.End = to_world_cs(new_end_loc, v_trans)
            grid.SetLeader(end_datum, view, leader)
            return True, ""
        except Exception as ex:
            errs.append(str(ex))
            leader = grid.GetLeader(end_datum, view)
            if leader is None:
                break
    return False, " | ".join(errs)

def _straighten_grid_leader(grid, end_datum, view, v_trans, end_loc, out_dir, jog):
    """Dau truc dang co elbow (vd tu lan chay truoc) ma khong bi chong -> nan thang lai."""
    leader = grid.GetLeader(end_datum, view)
    if leader is None:
        return None, ""
    anchor_w = leader.Anchor
    anchor_loc = to_view_cs(anchor_w, v_trans)
    end_w = to_world_cs(end_loc, v_trans)
    errs = []
    # Cach 1: End & Elbow trung Anchor (thu gon hoan toan)
    # Cach 2: End = dau truc, Elbow = trung diem (thang hang)
    attempts = [
        (anchor_w, anchor_w),
        (end_w, to_world_cs(_xyz_on_line(anchor_loc, end_loc, 0.5), v_trans)),
    ]
    for new_end, new_elbow in attempts:
        for order in ("end_first", "elbow_first"):
            try:
                if order == "end_first":
                    leader.End = new_end
                    leader.Elbow = new_elbow
                else:
                    leader.Elbow = new_elbow
                    leader.End = new_end
                grid.SetLeader(end_datum, view, leader)
                return True, ""
            except Exception as ex:
                errs.append(str(ex))
                leader = grid.GetLeader(end_datum, view)
                if leader is None:
                    return False, " | ".join(errs)
    return False, " | ".join(errs)

def _apply_grid_elbow_shifts(items, view, v_trans, is_vertical_grid):
    """Xu ly rieng tung phia dau truc (tren/duoi hoac trai/phai),
    chi xet cac dau truc dang hien bubble."""
    if not items:
        return 0
    jog = mm_to_ft(GRID_ELBOW_JOG_MM * view.Scale)
    tol = mm_to_ft(0.2 * view.Scale)
    n_elbow = 0
    to_mm = 304.8
    paper = 304.8 / view.Scale

    groups = {1.0: [], -1.0: []}
    for it in items:
        grid = it["grid"]
        for end_datum, end_loc, out_sign in it["ends"]:
            try:
                visible = grid.IsBubbleVisibleInView(end_datum, view)
            except:
                visible = False
            if not visible:
                continue
            groups[out_sign].append({
                "grid": grid,
                "end": end_datum,
                "end_loc": end_loc,
                "pos": it["pos"],
                "diam": it["diam"],
            })

    for out_sign, entries in groups.items():
        if not entries:
            continue
        entries.sort(key=lambda e: e["pos"])
        targets = _solve_bubble_targets(entries)
        if is_vertical_grid:
            out_dir = DB.XYZ(0, out_sign, 0)
            side = u"TRÊN" if out_sign > 0 else u"DƯỚI"
        else:
            out_dir = DB.XYZ(out_sign, 0, 0)
            side = u"PHẢI" if out_sign > 0 else u"TRÁI"

        _dbg(u"--- View '{}' | Trục {} | Đầu {} | {} trục có bubble | Ø bubble = {:.1f}mm giấy".format(
            view.Name, u"đứng" if is_vertical_grid else u"ngang", side, len(entries),
            entries[0]["diam"] * paper))

        prev_pos = None
        for e, tp in zip(entries, targets):
            shift = tp - e["pos"]
            gname = getattr(e["grid"], "Name", "?")
            gap_txt = "" if prev_pos is None else u" | cách trục trước {:.0f}mm".format((e["pos"] - prev_pos) * to_mm)
            prev_pos = e["pos"]
            try:
                if abs(shift) > tol:
                    ok, err = _set_grid_leader(e["grid"], e["end"], view, v_trans, e["end_loc"], out_dir,
                                               DB.XYZ(shift, 0, 0) if is_vertical_grid else DB.XYZ(0, shift, 0), jog)
                    if ok:
                        n_elbow += 1
                    _dbg(u"  [{}]{} -> BẺ ELBOW dịch {:.1f}mm giấy: {}".format(
                        gname, gap_txt, shift * paper, u"OK" if ok else u"LỖI: " + err))
                else:
                    res, err = _straighten_grid_leader(e["grid"], e["end"], view, v_trans, e["end_loc"], out_dir, jog)
                    if res is None:
                        _dbg(u"  [{}]{} -> giữ nguyên".format(gname, gap_txt))
                    else:
                        _dbg(u"  [{}]{} -> có elbow cũ, nắn thẳng: {}".format(
                            gname, gap_txt, u"OK" if res else u"LỖI: " + err))
            except Exception as ex:
                _dbg(u"  [{}] -> LỖI: {}".format(gname, ex))
    return n_elbow

def run_grid_extent(sheet_offset_mm, snap_top_zero, auto_elbow=False):
    views = grid_get_views_smart()
    if not views:
        report_error(u"No valid View found for Grid Extent.")
        return

    t = DB.Transaction(doc, "Adjust Grids Extent")
    t.Start()
    try:
        for view in views:
             if not view.CropBoxActive:
                 view.CropBoxActive = True
        doc.Regenerate()

        type_diam_cache = {}

        for view in views:
            v_trans, b_min, b_max = get_view_crop_aligned(view)
            if not v_trans: continue
            
            offset_val = mm_to_ft(sheet_offset_mm * view.Scale)
            
            x_min = b_min.X - offset_val
            x_max = b_max.X + offset_val
            y_min = b_min.Y - offset_val
            y_max = b_max.Y + offset_val
            
            if snap_top_zero and view.ViewType in [DB.ViewType.Section, DB.ViewType.Elevation, DB.ViewType.Detail]:
                 y_max = b_max.Y

            grids = DB.FilteredElementCollector(doc, view.Id).OfClass(DB.Grid).ToElements()
            vert_grid_items = []
            horiz_grid_items = []

            for grid in grids:
                try:
                    p_scope = grid.LookupParameter("Scope Box")
                    if p_scope and p_scope.AsElementId() != DB.ElementId.InvalidElementId:
                          p_scope.Set(DB.ElementId.InvalidElementId)
                    
                    grid.SetDatumExtentType(DB.DatumEnds.End0, view, DB.DatumExtentType.ViewSpecific)
                    grid.SetDatumExtentType(DB.DatumEnds.End1, view, DB.DatumExtentType.ViewSpecific)
                    
                    curves = grid.GetCurvesInView(DB.DatumExtentType.ViewSpecific, view)
                    if not curves or not isinstance(curves[0], DB.Line): continue
                    
                    pA = curves[0].GetEndPoint(0)
                    pB = curves[0].GetEndPoint(1)
                    world_vec = pB - pA
                    
                    loc_pA = to_view_cs(pA, v_trans)
                    loc_pB = to_view_cs(pB, v_trans)
                    loc_vec = loc_pB - loc_pA
                    
                    dx_raw = abs(loc_vec.X)
                    dy_raw = abs(loc_vec.Y)
                    
                    t1, t2 = None, None

                    if dx_raw < 1e-9: 
                        t1 = (y_min - loc_pA.Y) / loc_vec.Y
                        t2 = (y_max - loc_pA.Y) / loc_vec.Y
                    elif dy_raw < 1e-9:
                        t1 = (x_min - loc_pA.X) / loc_vec.X
                        t2 = (x_max - loc_pA.X) / loc_vec.X
                    else:
                        np1, np2 = solve_diagonal_intersection(loc_pA, loc_pB, x_min, x_max, y_min, y_max)
                        if np1 and np2:
                            t1 = (np1.X - loc_pA.X) / loc_vec.X
                            t2 = (np2.X - loc_pA.X) / loc_vec.X

                    if t1 is not None and t2 is not None:
                        w_p1 = pA + world_vec * t1
                        w_p2 = pA + world_vec * t2
                        
                        if w_p1.DistanceTo(w_p2) > mm_to_ft(10):
                            if (w_p2 - w_p1).DotProduct(world_vec) < 0:
                                w_p1, w_p2 = w_p2, w_p1
                            nl = DB.Line.CreateBound(w_p1, w_p2)
                            grid.SetCurveInView(DB.DatumExtentType.ViewSpecific, view, nl)
                            if snap_top_zero and view.ViewType in [DB.ViewType.Section, DB.ViewType.Elevation, DB.ViewType.Detail] and dy_raw > dx_raw:
                                if loc_vec.Y > 0:
                                    bottom_end, top_end = DB.DatumEnds.End0, DB.DatumEnds.End1
                                else:
                                    bottom_end, top_end = DB.DatumEnds.End1, DB.DatumEnds.End0
                                try:
                                    grid.HideBubbleInView(top_end, view)
                                    grid.ShowBubbleInView(bottom_end, view)
                                except:
                                    pass

                            if auto_elbow:
                                new_loc_0 = to_view_cs(w_p1, v_trans)
                                new_loc_1 = to_view_cs(w_p2, v_trans)
                                len_2d = max((dx_raw ** 2 + dy_raw ** 2) ** 0.5, 1e-9)
                                diam_ft = _get_grid_bubble_diameter_ft(grid, view, type_diam_cache)
                                if dy_raw / len_2d >= 0.98:
                                    # Vertical grid
                                    s0 = 1.0 if new_loc_0.Y > new_loc_1.Y else -1.0
                                    s1 = -s0
                                    vert_grid_items.append({
                                        "grid": grid,
                                        "pos": 0.5 * (new_loc_0.X + new_loc_1.X),
                                        "diam": diam_ft,
                                        "ends": [
                                            (DB.DatumEnds.End0, new_loc_0, s0),
                                            (DB.DatumEnds.End1, new_loc_1, s1),
                                        ],
                                    })
                                elif dx_raw / len_2d >= 0.98:
                                    # Horizontal grid
                                    s0 = 1.0 if new_loc_0.X > new_loc_1.X else -1.0
                                    s1 = -s0
                                    horiz_grid_items.append({
                                        "grid": grid,
                                        "pos": 0.5 * (new_loc_0.Y + new_loc_1.Y),
                                        "diam": diam_ft,
                                        "ends": [
                                            (DB.DatumEnds.End0, new_loc_0, s0),
                                            (DB.DatumEnds.End1, new_loc_1, s1),
                                        ],
                                    })
                except: pass

            if auto_elbow:
                doc.Regenerate()
                _apply_grid_elbow_shifts(vert_grid_items, view, v_trans, True)
                _apply_grid_elbow_shifts(horiz_grid_items, view, v_trans, False)
        t.Commit()
    except:
        import traceback
        t.RollBack()
        report_error(u"Error Grid Extent:")
        report_error(u"Traceback: " + traceback.format_exc())

# --- LEVEL EXTENT SPECIFIC ---
def level_get_views_smart():
    sel_ids = uidoc.Selection.GetElementIds()
    selected_views = []
    
    def is_valid_view(v):
        if not v or not isinstance(v, DB.View): return False
        return not v.IsTemplate and v.ViewType in [DB.ViewType.Section, DB.ViewType.Elevation, DB.ViewType.Detail]

    if sel_ids:
        for eid in sel_ids:
            el = doc.GetElement(eid)
            if isinstance(el, DB.Viewport) or hasattr(el, "ViewId"):
                try:
                    view_id = el.ViewId if hasattr(el, "ViewId") else None
                    if view_id and view_id != DB.ElementId.InvalidElementId:
                        view = doc.GetElement(view_id)
                        if view and is_valid_view(view):
                            if view.Id not in [v.Id for v in selected_views]:
                                selected_views.append(view)
                except:
                    pass
            elif isinstance(el, DB.View) and is_valid_view(el):
                if el.Id not in [v.Id for v in selected_views]:
                    selected_views.append(el)
                
    if not selected_views:
        if isinstance(doc.ActiveView, DB.View) and is_valid_view(doc.ActiveView):
            selected_views.append(doc.ActiveView)
            
    return selected_views

def get_primary_view_key(view):
    try:
        pid = view.GetPrimaryViewId()
        if pid and pid != DB.ElementId.InvalidElementId:
            return get_id_value(pid)
    except:
        pass
    return get_id_value(view.Id)

def get_related_dependent_views(view):
    related = []
    try:
        pid = view.GetPrimaryViewId()
        primary = doc.GetElement(pid) if (pid and pid != DB.ElementId.InvalidElementId) else view
        if primary:
            if get_id_value(primary.Id) != get_id_value(view.Id):
                related.append(primary)
            dep_ids = primary.GetDependentViewIds()
            if dep_ids:
                for did in dep_ids:
                    if get_id_value(did) != get_id_value(view.Id):
                        dv = doc.GetElement(did)
                        if dv:
                            related.append(dv)
    except:
        pass
    return related

def run_level_extent(sheet_offset_mm, snap_left_zero=False):
    views = level_get_views_smart()
    if not views:
        report_error(u"No valid View found for Level Extent.")
        return

    t = DB.Transaction(doc, "Adjust Levels")
    t.Start()
    try:
        for view in views:
            if not view.CropBoxActive:
                view.CropBoxActive = True
        doc.Regenerate()

        # Pre-collect levels per view before modifying any curves so extending in View A does not leak into View B
        view_level_Map = []
        for view in views:
            v_trans, b_min, b_max = get_view_crop_aligned(view)
            if not v_trans:
                continue
            tol_y = mm_to_ft(2.0 * view.Scale)
            edge_guard = mm_to_ft((sheet_offset_mm + 2.0) * view.Scale)

            raw_levels = DB.FilteredElementCollector(doc, view.Id).OfClass(DB.Level).ToElements()
            valid_levels = []
            for level in raw_levels:
                try:
                    if level.IsHidden(view):
                        continue
                    curves = level.GetCurvesInView(DB.DatumExtentType.ViewSpecific, view)
                    if not curves:
                        curves = level.GetCurvesInView(DB.DatumExtentType.Model, view)
                    if not curves or not isinstance(curves[0], DB.Line):
                        continue
                    lc = curves[0]
                    loc_a = to_view_cs(lc.GetEndPoint(0), v_trans)
                    loc_b = to_view_cs(lc.GetEndPoint(1), v_trans)
                    mid_y = (loc_a.Y + loc_b.Y) * 0.5
                    if mid_y < b_min.Y - tol_y or mid_y > b_max.Y + tol_y:
                        continue
                    lx_min = min(loc_a.X, loc_b.X)
                    lx_max = max(loc_a.X, loc_b.X)
                    overlap_x = min(lx_max, b_max.X) - max(lx_min, b_min.X)
                    if overlap_x <= 0:
                        continue
                    if lx_min < b_min.X and lx_max <= b_min.X + edge_guard:
                        continue
                    if lx_max > b_max.X and lx_min >= b_max.X - edge_guard:
                        continue
                    valid_levels.append((level, lc))
                except:
                    pass
            view_level_Map.append((view, v_trans, b_min, b_max, valid_levels))

        for view, v_trans, b_min, b_max, valid_levels in view_level_Map:
            view_scale = view.Scale
            offset = mm_to_ft(sheet_offset_mm * view_scale)

            new_x_left = b_min.X if snap_left_zero else (b_min.X - offset)
            new_x_right = b_max.X + offset

            for level, init_curve in valid_levels:
                try:
                    level.SetDatumExtentType(DB.DatumEnds.End0, view, DB.DatumExtentType.ViewSpecific)
                    level.SetDatumExtentType(DB.DatumEnds.End1, view, DB.DatumExtentType.ViewSpecific)

                    curves = level.GetCurvesInView(DB.DatumExtentType.ViewSpecific, view)
                    level_curve = curves[0] if (curves and isinstance(curves[0], DB.Line)) else init_curve

                    pA = level_curve.GetEndPoint(0)
                    pB = level_curve.GetEndPoint(1)
                    world_vec = pB - pA

                    loc_pA = to_view_cs(pA, v_trans)
                    loc_pB = to_view_cs(pB, v_trans)
                    loc_vec = loc_pB - loc_pA

                    if abs(loc_vec.X) < 1e-9:
                        continue

                    t1 = (new_x_left - loc_pA.X) / loc_vec.X
                    t2 = (new_x_right - loc_pA.X) / loc_vec.X

                    w_p1 = pA + world_vec * t1
                    w_p2 = pA + world_vec * t2

                    if w_p1.DistanceTo(w_p2) > mm_to_ft(10):
                        if (w_p2 - w_p1).DotProduct(world_vec) < 0:
                            w_p1, w_p2 = w_p2, w_p1
                        new_line = DB.Line.CreateBound(w_p1, w_p2)
                        try:
                            level.SetCurveInView(DB.DatumExtentType.ViewSpecific, view, new_line)
                        except:
                            try:
                                p_scope = level.get_Parameter(DB.BuiltInParameter.DATUM_VOLUME_OF_INTEREST)
                                if p_scope and not p_scope.IsReadOnly and p_scope.AsElementId() != DB.ElementId.InvalidElementId:
                                    p_scope.Set(DB.ElementId.InvalidElementId)
                                level.SetDatumExtentType(DB.DatumEnds.End0, view, DB.DatumExtentType.ViewSpecific)
                                level.SetDatumExtentType(DB.DatumEnds.End1, view, DB.DatumExtentType.ViewSpecific)
                                level.SetCurveInView(DB.DatumExtentType.ViewSpecific, view, new_line)
                            except:
                                pass

                        if snap_left_zero:
                            if loc_vec.X > 0:
                                left_end, right_end = DB.DatumEnds.End0, DB.DatumEnds.End1
                            else:
                                left_end, right_end = DB.DatumEnds.End1, DB.DatumEnds.End0
                            try:
                                level.HideBubbleInView(left_end, view)
                                level.ShowBubbleInView(right_end, view)
                            except:
                                pass
                except:
                    pass
            doc.Regenerate()
        t.Commit()
    except:
        import traceback
        t.RollBack()
        report_error(u"Error Level Extent:")
        report_error(u"Traceback: " + traceback.format_exc())

# --- QUICK DIM SPECIFIC ---
DEFAULT_LINE_SNAP_MM = 8.0
AXIS_TOLERANCE = 0.95
MIN_DATUM_COUNT = 2

def dim_is_plan_view(view):
    return view and not view.IsTemplate and view.ViewType in [
        DB.ViewType.FloorPlan, DB.ViewType.CeilingPlan,
        DB.ViewType.EngineeringPlan, DB.ViewType.AreaPlan,
    ]

def dim_is_vertical_view(view):
    return view and not view.IsTemplate and view.ViewType in [
        DB.ViewType.Section, DB.ViewType.Elevation, DB.ViewType.Detail,
    ]

def dim_is_supported_view(view):
    return dim_is_plan_view(view) or dim_is_vertical_view(view)

def dim_get_target_views():
    selected_views = []
    seen_ids = set()
    for element_id in uidoc.Selection.GetElementIds():
        element = doc.GetElement(element_id)
        view = None
        if isinstance(element, DB.Viewport):
            view = doc.GetElement(element.ViewId)
        elif isinstance(element, DB.View) and dim_is_supported_view(element):
            view = element
        if view and dim_is_supported_view(view):
            key = get_id_value(view.Id)
            if key not in seen_ids:
                seen_ids.add(key)
                selected_views.append(view)
    if not selected_views and dim_is_supported_view(doc.ActiveView):
        selected_views.append(doc.ActiveView)
    return selected_views

def get_datum_ids(doc):
    grid_ids = {get_id_value(g.Id) for g in DB.FilteredElementCollector(doc).OfClass(DB.Grid).WhereElementIsNotElementType()}
    level_ids = {get_id_value(l.Id) for l in DB.FilteredElementCollector(doc).OfClass(DB.Level).WhereElementIsNotElementType()}
    return grid_ids.union(level_ids)

def get_default_linear_dimension_type():
    try:
        type_id = doc.GetDefaultElementTypeId(DB.ElementTypeGroup.LinearDimensionType)
        if type_id and type_id != DB.ElementId.InvalidElementId:
            dim_type = doc.GetElement(type_id)
            if dim_type: return dim_type
    except Exception: pass
    collector = DB.FilteredElementCollector(doc).OfClass(DB.DimensionType)
    for dim_type in collector:
        try:
            if dim_type.StyleType == DB.DimensionStyleType.Linear: return dim_type
        except Exception: pass
    return None

def get_dimension_line_snap_paper_distance():
    dim_type = get_default_linear_dimension_type()
    if dim_type:
        try:
            parameter = dim_type.get_Parameter(DB.BuiltInParameter.DIM_STYLE_DIM_LINE_SNAP_DIST)
            if parameter:
                value = parameter.AsDouble()
                if value and value > 0: return value
        except Exception: pass
    return mm_to_ft(DEFAULT_LINE_SNAP_MM)

def xyz_average(point_a, point_b):
    return DB.XYZ((point_a.X + point_b.X) * 0.5, (point_a.Y + point_b.Y) * 0.5, (point_a.Z + point_b.Z) * 0.5)

def get_longest_line(curves):
    best_line = None
    best_length = 0.0
    for curve in curves:
        if isinstance(curve, DB.Line):
            length = curve.Length
            if length > best_length:
                best_length = length
                best_line = curve
    return best_line

def get_datum_line_in_view(datum, view):
    for extent_type in [DB.DatumExtentType.ViewSpecific, DB.DatumExtentType.Model]:
        try:
            line = get_longest_line(datum.GetCurvesInView(extent_type, view))
            if line: return line
        except Exception: pass
    return None

def get_datum_reference(datum, line):
    if line is not None and line.Reference is not None:
        return line.Reference
    try: return DB.Reference(datum)
    except Exception: pass
    try:
        if datum.Curve: return datum.Curve.Reference
    except Exception: pass
    return None

def collect_and_build_datums(view, datum_class, crop_transform, crop_min=None, crop_max=None, offset_mm=12.0):
    collector = DB.FilteredElementCollector(doc, view.Id).OfClass(datum_class).WhereElementIsNotElementType()
    items = []
    tol = mm_to_ft(2.0 * view.Scale)
    edge_guard = mm_to_ft((offset_mm + 2.0) * view.Scale)

    for datum in collector:
        try:
            if datum.IsHidden(view):
                continue
        except Exception:
            pass
        line = get_datum_line_in_view(datum, view)
        if not line: continue
        reference = get_datum_reference(datum, line)
        if reference is None: continue
        point_a = to_view_cs(line.GetEndPoint(0), crop_transform)
        point_b = to_view_cs(line.GetEndPoint(1), crop_transform)
        vec_2d = DB.XYZ(point_b.X - point_a.X, point_b.Y - point_a.Y, 0.0)
        if vec_2d.GetLength() < 1e-9: continue
        direction = vec_2d.Normalize()
        midpoint = xyz_average(point_a, point_b)

        seg_min_x = min(point_a.X, point_b.X)
        seg_max_x = max(point_a.X, point_b.X)
        seg_min_y = min(point_a.Y, point_b.Y)
        seg_max_y = max(point_a.Y, point_b.Y)

        overlap_score = vec_2d.GetLength()
        if crop_min is not None and crop_max is not None:
            crop_w = max(crop_max.X - crop_min.X, 1e-6)
            crop_h = max(crop_max.Y - crop_min.Y, 1e-6)
            if abs(direction.X) >= AXIS_TOLERANCE:
                # Horizontal datum (Level in vertical view, or horizontal Grid in plan)
                if midpoint.Y < crop_min.Y - tol or midpoint.Y > crop_max.Y + tol:
                    continue
                ov_x = min(seg_max_x, crop_max.X) - max(seg_min_x, crop_min.X)
                if ov_x <= 0:
                    continue
                if seg_min_x < crop_min.X and seg_max_x <= crop_min.X + edge_guard:
                    continue
                if seg_max_x > crop_max.X and seg_min_x >= crop_max.X - edge_guard:
                    continue
                overlap_score = ov_x
            elif abs(direction.Y) >= AXIS_TOLERANCE:
                # Vertical datum (Vertical Grid)
                if midpoint.X < crop_min.X - tol or midpoint.X > crop_max.X + tol:
                    continue
                ov_y = min(seg_max_y, crop_max.Y) - max(seg_min_y, crop_min.Y)
                if ov_y <= 0:
                    continue
                if seg_min_y < crop_min.Y and seg_max_y <= crop_min.Y + edge_guard:
                    continue
                if seg_max_y > crop_max.Y and seg_min_y >= crop_max.Y - edge_guard:
                    continue
                overlap_score = ov_y

        items.append({
            "element": datum,
            "reference": reference,
            "point_a": point_a,
            "point_b": point_b,
            "midpoint": midpoint,
            "direction": direction,
            "overlap_score": overlap_score,
            "name": getattr(datum, "Name", str(get_id_value(datum.Id))),
        })
    return items

def deduplicate_sorted_datums(items, tol_ft=None):
    if tol_ft is None:
        tol_ft = mm_to_ft(1.0)
    unique = []
    for item in items:
        if not unique or abs(item["sort_value"] - unique[-1]["sort_value"]) > tol_ft:
            unique.append(item)
        else:
            # Keep the datum with greater overlap in the current view's CropBox
            if item.get("overlap_score", 0.0) > unique[-1].get("overlap_score", 0.0):
                unique[-1] = item
    return unique

def make_reference_array(items):
    reference_array = DB.ReferenceArray()
    for item in items: reference_array.Append(item["reference"])
    return reference_array

def make_end_reference_array(items):
    reference_array = DB.ReferenceArray()
    reference_array.Append(items[0]["reference"])
    reference_array.Append(items[-1]["reference"])
    return reference_array

def create_dimension(view, line, reference_array):
    if reference_array.Size < 2: return None
    return doc.Create.NewDimension(view, line, reference_array)

def get_dimension_references(dimension):
    references = []
    try:
        for reference in dimension.References: references.append(reference)
    except Exception: pass
    return references

def is_datum_dimension(dimension, datum_ids):
    if not isinstance(dimension, DB.Dimension): return False
    references = get_dimension_references(dimension)
    if len(references) < 2: return False
    has_datum = False
    for reference in references:
        if reference is None: return False
        if get_id_value(reference.ElementId) in datum_ids: has_datum = True
        else: return False
    return has_datum

def _is_dimension_valid_for_other_view(dimension, view, crop_transform, crop_min, crop_max):
    # 1. If owned by another Dependent View, keep it
    try:
        owner_id = dimension.OwnerViewId
        if owner_id and owner_id != DB.ElementId.InvalidElementId:
            if get_id_value(owner_id) != get_id_value(view.Id):
                owner_view = doc.GetElement(owner_id)
                if owner_view and get_primary_view_key(owner_view) == get_primary_view_key(view):
                    # If owner_view is a sibling dependent view, definitely keep it
                    if owner_view.GetPrimaryViewId() != DB.ElementId.InvalidElementId:
                        return True
    except Exception:
        pass

    if not crop_transform or crop_min is None or crop_max is None:
        return False

    # 2. Geometric check: if a dimension on the left of this view is actually a right-side dimension of an adjacent view (or vice versa), keep it
    try:
        dim_curve = dimension.Curve
        if not dim_curve:
            return False
        loc_dir = crop_transform.Inverse.OfVector(dim_curve.Direction)
        origin_world = dimension.Origin if dimension.Origin is not None else dim_curve.Origin
        loc_pt = to_view_cs(origin_world, crop_transform)

        related_views = get_related_dependent_views(view)
        sibling_crops = []
        for rv in related_views:
            r_trans, r_min_raw, r_max_raw = get_view_crop_aligned(rv)
            if r_trans is not None and r_min_raw is not None and r_max_raw is not None:
                p_min_w = to_world_cs(r_min_raw, r_trans)
                p_max_w = to_world_cs(r_max_raw, r_trans)
                p1 = to_view_cs(p_min_w, crop_transform)
                p2 = to_view_cs(p_max_w, crop_transform)
                r_min = DB.XYZ(min(p1.X, p2.X), min(p1.Y, p2.Y), min(p1.Z, p2.Z))
                r_max = DB.XYZ(max(p1.X, p2.X), max(p1.Y, p2.Y), max(p1.Z, p2.Z))
                sibling_crops.append((rv, r_min, r_max))

        crop_w = crop_max.X - crop_min.X
        crop_h = crop_max.Y - crop_min.Y

        if dim_is_vertical_view(view):
            if abs(loc_dir.Y) >= abs(loc_dir.X):
                # Vertical dimension (Level dimension)
                # In vertical views, standard Level dim is always on the RIGHT side (near crop_max.X).
                # If this dim sits on the LEFT side of current view, check if it belongs to a left sibling view (or is simply on the left half)
                if loc_pt.X < crop_min.X + crop_w * 0.45:
                    if sibling_crops:
                        for _, r_min, r_max in sibling_crops:
                            if abs(loc_pt.X - r_max.X) < abs(loc_pt.X - crop_max.X):
                                return True
                    return True
                # Also check if a sibling view's right edge is much closer to loc_pt.X than current view's right edge
                for _, r_min, r_max in sibling_crops:
                    if abs(loc_pt.X - r_max.X) + mm_to_ft(5.0 * view.Scale) < abs(loc_pt.X - crop_max.X):
                        return True
                # Check if referenced levels belong vertically to an upper/lower sibling view outside current CropBox
                ref_ys = []
                for ref in get_dimension_references(dimension):
                    el = doc.GetElement(ref.ElementId)
                    if isinstance(el, DB.Level):
                        line = get_datum_line_in_view(el, view)
                        if line:
                            pa = to_view_cs(line.GetEndPoint(0), crop_transform)
                            ref_ys.append(pa.Y)
                if ref_ys:
                    avg_y = (min(ref_ys) + max(ref_ys)) * 0.5
                    if avg_y < crop_min.Y or avg_y > crop_max.Y:
                        return True
            else:
                # Horizontal dimension (Grid dimension in vertical view, normally near bottom crop_min.Y)
                if loc_pt.Y > crop_min.Y + crop_h * 0.45:
                    for _, r_min, r_max in sibling_crops:
                        if abs(loc_pt.Y - r_min.Y) < abs(loc_pt.Y - crop_min.Y):
                            return True
                ref_xs = []
                for ref in get_dimension_references(dimension):
                    el = doc.GetElement(ref.ElementId)
                    if isinstance(el, DB.Grid):
                        line = get_datum_line_in_view(el, view)
                        if line:
                            pa = to_view_cs(line.GetEndPoint(0), crop_transform)
                            ref_xs.append(pa.X)
                if ref_xs:
                    avg_x = (min(ref_xs) + max(ref_xs)) * 0.5
                    if avg_x < crop_min.X or avg_x > crop_max.X:
                        return True
        else:
            # Plan view with dependent views
            if sibling_crops:
                if abs(loc_dir.Y) >= abs(loc_dir.X):
                    dist_curr = min(abs(loc_pt.X - crop_min.X), abs(loc_pt.X - crop_max.X))
                    for _, r_min, r_max in sibling_crops:
                        dist_sib = min(abs(loc_pt.X - r_min.X), abs(loc_pt.X - r_max.X))
                        if dist_sib + mm_to_ft(5.0 * view.Scale) < dist_curr:
                            return True
                else:
                    dist_curr = min(abs(loc_pt.Y - crop_min.Y), abs(loc_pt.Y - crop_max.Y))
                    for _, r_min, r_max in sibling_crops:
                        dist_sib = min(abs(loc_pt.Y - r_min.Y), abs(loc_pt.Y - r_max.Y))
                        if dist_sib + mm_to_ft(5.0 * view.Scale) < dist_curr:
                            return True
    except Exception:
        pass
    return False

def delete_existing_datum_dimensions(view, datum_ids, crop_transform=None, crop_min=None, crop_max=None, protected_dim_ids=None):
    deleted_ids = []
    collector = DB.FilteredElementCollector(doc, view.Id).OfClass(DB.Dimension).WhereElementIsNotElementType()
    for dimension in collector:
        dim_key = get_id_value(dimension.Id)
        if protected_dim_ids and dim_key in protected_dim_ids:
            continue
        if is_datum_dimension(dimension, datum_ids):
            if _is_dimension_valid_for_other_view(dimension, view, crop_transform, crop_min, crop_max):
                continue
            deleted_ids.append(dimension.Id)
    if deleted_ids:
        net_list = List[DB.ElementId]()
        for eid in deleted_ids: net_list.Add(eid)
        doc.Delete(net_list)
    return len(deleted_ids)

def get_datum_chain_bounds(items, axis, crop_min=None, crop_max=None, max_ext=None):
    min_x = min(min(item["point_a"].X, item["point_b"].X) for item in items)
    max_x = max(max(item["point_a"].X, item["point_b"].X) for item in items)
    min_y = min(min(item["point_a"].Y, item["point_b"].Y) for item in items)
    max_y = max(max(item["point_a"].Y, item["point_b"].Y) for item in items)
    if crop_min is not None and crop_max is not None and max_ext is not None:
        min_x = max(min_x, crop_min.X - max_ext)
        max_x = min(max_x, crop_max.X + max_ext)
        min_y = max(min_y, crop_min.Y - max_ext)
        max_y = min(max_y, crop_max.Y + max_ext)
    return min_x, max_x, min_y, max_y

def _get_candidate_seed_z_list(view, items, crop_transform):
    candidates = [items[0]["midpoint"].Z]
    try:
        z_orig = to_view_cs(view.Origin, crop_transform).Z
        if all(abs(z_orig - c) > 1e-6 for c in candidates):
            candidates.append(z_orig)
    except:
        pass
    try:
        if view.SketchPlane is not None:
            z_sk = to_view_cs(view.SketchPlane.GetPlane().Origin, crop_transform).Z
            if all(abs(z_sk - c) > 1e-6 for c in candidates):
                candidates.append(z_sk)
    except:
        pass
    return candidates

def _try_create_dim_with_z_candidates(view, start_xy, end_xy, z_candidates, crop_transform, ref_array):
    for sz in z_candidates:
        try:
            p1 = to_world_cs(DB.XYZ(start_xy[0], start_xy[1], sz), crop_transform)
            p2 = to_world_cs(DB.XYZ(end_xy[0], end_xy[1], sz), crop_transform)
            line = DB.Line.CreateBound(p1, p2)
            dim = create_dimension(view, line, ref_array)
            if dim:
                return dim
        except:
            pass
    return None

def _filter_valid_dim_items(view, items, start_xy, end_xy, z_candidates, crop_transform):
    if len(items) <= 2:
        return items
    anchor = None
    anchor_idx = 0
    for idx in range(len(items) - 1):
        test_arr = DB.ReferenceArray()
        test_arr.Append(items[idx]["reference"])
        test_arr.Append(items[idx + 1]["reference"])
        dim = _try_create_dim_with_z_candidates(view, start_xy, end_xy, z_candidates, crop_transform, test_arr)
        if dim is not None:
            try:
                doc.Delete(dim.Id)
            except:
                pass
            anchor = items[idx]
            anchor_idx = idx
            break
    if anchor is None:
        return items
    valid = [anchor]
    for idx, item in enumerate(items):
        if idx == anchor_idx:
            continue
        test_arr = DB.ReferenceArray()
        test_arr.Append(anchor["reference"])
        test_arr.Append(item["reference"])
        dim = _try_create_dim_with_z_candidates(view, start_xy, end_xy, z_candidates, crop_transform, test_arr)
        if dim is not None:
            try:
                doc.Delete(dim.Id)
            except:
                pass
            valid.append(item)
    valid.sort(key=lambda x: x["sort_value"])
    return valid

def create_dimension_pair(view, items, axis, detail_offset, total_offset, label, crop_transform, side=None, crop_min=None, crop_max=None, offset_mm=12.0, protected_dim_ids=None):
    items = deduplicate_sorted_datums(items)
    if len(items) < MIN_DATUM_COUNT: return 0, "{}: not enough datums".format(label)
    z_candidates = _get_candidate_seed_z_list(view, items, crop_transform)
    max_ext = mm_to_ft(max(offset_mm * 2.0, 25.0) * view.Scale)
    default_ext = mm_to_ft(offset_mm * view.Scale)
    min_x, max_x, min_y, max_y = get_datum_chain_bounds(items, axis, crop_min, crop_max, max_ext)

    if axis == "horizontal":
        chain_min_x = items[0]["sort_value"]
        chain_max_x = items[-1]["sort_value"]
        if abs(chain_max_x - chain_min_x) < 1e-6:
            return 0, "{}: zero span".format(label)
        if side == "bottom":
            if crop_min is not None:
                min_y = min(min_y, crop_min.Y - default_ext)
            detail_y = min_y + detail_offset
            total_y = min_y + total_offset
        else:
            if crop_max is not None:
                max_y = max(max_y, crop_max.Y + default_ext)
            detail_y = max_y - detail_offset
            total_y = max_y - total_offset
        detail_start_xy = (chain_min_x, detail_y)
        detail_end_xy = (chain_max_x, detail_y)
        total_start_xy = (chain_min_x, total_y)
        total_end_xy = (chain_max_x, total_y)
    else:
        chain_min_y = items[0]["sort_value"]
        chain_max_y = items[-1]["sort_value"]
        if abs(chain_max_y - chain_min_y) < 1e-6:
            return 0, "{}: zero span".format(label)
        if side == "left":
            if crop_min is not None:
                min_x = min(min_x, crop_min.X - default_ext)
            detail_x = min_x + detail_offset
            total_x = min_x + total_offset
        else:
            if crop_max is not None:
                max_x = max(max_x, crop_max.X + default_ext)
            detail_x = max_x - detail_offset
            total_x = max_x - total_offset
            if crop_min is not None and crop_max is not None:
                # Prevent right-side dimension from crossing over to the left of the CropBox in narrow views
                min_allowed_x = crop_max.X if (crop_max.X - crop_min.X) < detail_offset else (crop_min.X + (crop_max.X - crop_min.X) * 0.5)
                if detail_x < min_allowed_x:
                    step = max((max_x - crop_max.X) / 3.0, mm_to_ft(3.0 * view.Scale))
                    detail_x = crop_max.X + step
                    total_x = crop_max.X + step * 2.0
        detail_start_xy = (detail_x, chain_min_y)
        detail_end_xy = (detail_x, chain_max_y)
        total_start_xy = (total_x, chain_min_y)
        total_end_xy = (total_x, chain_max_y)

    created = 0
    errors = []

    if len(items) == 2:
        dim_tot = _try_create_dim_with_z_candidates(view, total_start_xy, total_end_xy, z_candidates, crop_transform, make_end_reference_array(items))
        if dim_tot:
            created += 1
            if protected_dim_ids is not None:
                protected_dim_ids.add(get_id_value(dim_tot.Id))
        else:
            errors.append("{} total failed".format(label))
        if errors: return created, " | ".join(errors)
        return created, "{}: ok (2, total only)".format(label)

    dim_det = _try_create_dim_with_z_candidates(view, detail_start_xy, detail_end_xy, z_candidates, crop_transform, make_reference_array(items))
    if not dim_det:
        valid_items = _filter_valid_dim_items(view, items, detail_start_xy, detail_end_xy, z_candidates, crop_transform)
        if len(valid_items) >= 2:
            items = valid_items
            if len(items) == 2:
                dim_tot = _try_create_dim_with_z_candidates(view, total_start_xy, total_end_xy, z_candidates, crop_transform, make_end_reference_array(items))
                if dim_tot:
                    created += 1
                    if protected_dim_ids is not None:
                        protected_dim_ids.add(get_id_value(dim_tot.Id))
                else:
                    errors.append("{} total failed".format(label))
                if errors: return created, " | ".join(errors)
                return created, "{}: ok (2, total only)".format(label)
            dim_det = _try_create_dim_with_z_candidates(view, detail_start_xy, detail_end_xy, z_candidates, crop_transform, make_reference_array(items))

    if dim_det:
        created += 1
        if protected_dim_ids is not None:
            protected_dim_ids.add(get_id_value(dim_det.Id))
    else:
        errors.append("{} detail failed".format(label))

    dim_tot = _try_create_dim_with_z_candidates(view, total_start_xy, total_end_xy, z_candidates, crop_transform, make_end_reference_array(items))
    if dim_tot:
        created += 1
        if protected_dim_ids is not None:
            protected_dim_ids.add(get_id_value(dim_tot.Id))
    else:
        errors.append("{} total failed".format(label))

    if errors: return created, " | ".join(errors)
    return created, "{}: ok ({})".format(label, len(items))

def _normalize_row_cfg(row_cfg, view):
    line_snap_mm = 8.0
    try:
        line_snap_mm = get_dimension_line_snap_paper_distance() * 304.8
    except Exception:
        pass
    if line_snap_mm <= 0:
        line_snap_mm = 8.0
    cfg = {}
    for r in (1, 2, 3, 4):
        src = {}
        if row_cfg and r in row_cfg:
            src = row_cfg[r] or {}
        enabled = bool(src.get("enabled", r in (1, 2)))
        try:
            sp = float(src.get("spacing_mm", line_snap_mm))
        except Exception:
            sp = line_snap_mm
        if sp <= 0:
            sp = line_snap_mm
        cfg[r] = {
            "enabled": enabled,
            "spacing_mm": sp,
            "spacing_ft": mm_to_ft(sp * view.Scale),
        }
    return cfg

def _row_offsets(cfg):
    offsets = {}
    total = 0.0
    for r in (1, 2, 3, 4):
        if cfg[r]["enabled"]:
            total += cfg[r]["spacing_ft"]
            offsets[r] = total
    return offsets

def _side_inward_sign(axis, side):
    if axis == "horizontal":
        return 1.0 if side == "bottom" else -1.0
    return 1.0 if side == "left" else -1.0

def _side_line_coord(base, offset, axis, side):
    return base + _side_inward_sign(axis, side) * offset

def _grid_side_base(items, axis, side):
    if axis == "horizontal":
        if side == "bottom":
            return min(min(it["point_a"].Y, it["point_b"].Y) for it in items)
        return max(max(it["point_a"].Y, it["point_b"].Y) for it in items)
    if side == "left":
        return min(min(it["point_a"].X, it["point_b"].X) for it in items)
    return max(max(it["point_a"].X, it["point_b"].X) for it in items)

def _dedupe_dim_items(items, tol_ft=None):
    if tol_ft is None:
        tol_ft = mm_to_ft(0.5)
    ordered = sorted(items, key=lambda it: it["sort_value"])
    unique = []
    for it in ordered:
        if unique and abs(it["sort_value"] - unique[-1]["sort_value"]) <= tol_ft:
            continue
        unique.append(it)
    return unique

def _dim_line_points(items, axis, line_coord):
    lo = items[0]["sort_value"]
    hi = items[-1]["sort_value"]
    if hi - lo <= 1e-6:
        return None
    if axis == "horizontal":
        return (lo, line_coord), (hi, line_coord)
    return (line_coord, lo), (line_coord, hi)

def _create_row_dim(view, items, axis, line_coord, crop_transform, protected_dim_ids, label, total_only=False):
    if not items or len(items) < 2:
        return None, "{}: not enough refs".format(label)
    items = _dedupe_dim_items(items)
    if len(items) < 2:
        return None, "{}: not enough refs".format(label)
    pts = _dim_line_points(items, axis, line_coord)
    if pts is None:
        return None, "{}: zero span".format(label)
    start_xy, end_xy = pts
    seed_items = [it for it in items if it.get("midpoint") is not None]
    if not seed_items:
        seed_items = [{"midpoint": DB.XYZ(0, 0, 0)}]
    z_candidates = _get_candidate_seed_z_list(view, seed_items, crop_transform)
    ref_array = make_end_reference_array(items) if total_only else make_reference_array(items)
    dim = _try_create_dim_with_z_candidates(view, start_xy, end_xy, z_candidates, crop_transform, ref_array)
    if dim is None and not total_only:
        valid = _filter_valid_dim_items(view, items, start_xy, end_xy, z_candidates, crop_transform)
        if len(valid) >= 2:
            items = valid
            pts = _dim_line_points(items, axis, line_coord)
            if pts is not None:
                start_xy, end_xy = pts
                dim = _try_create_dim_with_z_candidates(view, start_xy, end_xy, z_candidates, crop_transform, make_reference_array(items))
    if dim is None:
        return None, "{}: failed".format(label)
    if protected_dim_ids is not None:
        protected_dim_ids.add(get_id_value(dim.Id))
    return dim, "{}: ok".format(label)

def _create_grid_side_rows(view, items, axis, side, base, cfg, offsets, crop_transform, protected_dim_ids, label):
    created = 0
    notes = []
    if len(items) < MIN_DATUM_COUNT:
        return created, notes
    if cfg[1]["enabled"]:
        coord = _side_line_coord(base, offsets[1], axis, side)
        dim, msg = _create_row_dim(view, items, axis, coord, crop_transform, protected_dim_ids, label + " total", total_only=True)
        notes.append(msg)
        if dim is not None:
            created += 1
    if cfg[2]["enabled"]:
        if not (len(items) == 2 and cfg[1]["enabled"]):
            coord = _side_line_coord(base, offsets[2], axis, side)
            dim, msg = _create_row_dim(view, items, axis, coord, crop_transform, protected_dim_ids, label + " chain")
            notes.append(msg)
            if dim is not None:
                created += 1
    return created, notes

def _param_value_ft(element, names, builtin_names):
    for bname in builtin_names:
        bip = getattr(DB.BuiltInParameter, bname, None)
        if bip is None:
            continue
        try:
            p = element.get_Parameter(bip)
            if p is not None:
                v = p.AsDouble()
                if v and v > 0:
                    return v
        except Exception:
            pass
    for name in names:
        try:
            p = element.LookupParameter(name)
            if p is not None:
                v = p.AsDouble()
                if v and v > 0:
                    return v
        except Exception:
            pass
    return None

def _get_wall_center_reference(wall):
    try:
        stable = u"{}:-9999:1".format(wall.UniqueId)
        return DB.Reference.ParseFromStableRepresentation(doc, stable)
    except Exception:
        return None

def _planar_face_coord_in_view(face, axis, crop_transform):
    pt = None
    try:
        pt = face.Origin
    except Exception:
        pt = None
    if pt is None:
        try:
            for loop in face.GetEdgesAsCurveLoops():
                for cv in loop:
                    pt = cv.GetEndPoint(0)
                    break
                if pt is not None:
                    break
        except Exception:
            pt = None
    if pt is None:
        return None
    loc = to_view_cs(pt, crop_transform)
    return loc.X if axis == "horizontal" else loc.Y

def _get_wall_side_face_items(wall, axis, crop_transform, base_item):
    results = []
    try:
        opt = DB.Options()
        opt.ComputeReferences = True
        opt.IncludeNonVisibleObjects = False
        geom = wall.get_Geometry(opt)
        if geom is None:
            return results
        for obj in geom:
            if not isinstance(obj, DB.Solid):
                continue
            try:
                faces = obj.Faces
            except Exception:
                continue
            for face in faces:
                if not isinstance(face, DB.PlanarFace):
                    continue
                try:
                    normal = face.FaceNormal
                except Exception:
                    continue
                if abs(normal.Z) > 0.5:
                    continue
                if axis == "horizontal":
                    if abs(normal.X) < 0.7:
                        continue
                else:
                    if abs(normal.Y) < 0.7:
                        continue
                fref = None
                try:
                    fref = face.Reference
                except Exception:
                    fref = None
                if fref is None:
                    continue
                coord = _planar_face_coord_in_view(face, axis, crop_transform)
                if coord is None:
                    continue
                item = base_item.copy()
                item["reference"] = fref
                item["sort_value"] = coord
                item["kind"] = "wall_face"
                results.append(item)
    except Exception:
        pass
    if len(results) < 2:
        return []
    results.sort(key=lambda it: it["sort_value"])
    tol = mm_to_ft(0.1)
    lowest = results[0]
    highest = None
    for it in reversed(results):
        if abs(it["sort_value"] - lowest["sort_value"]) > tol:
            highest = it
            break
    if highest is None:
        return []
    return [lowest, highest]

def _sample_curve_view_points(curve, crop_transform):
    pts = []
    for u in (0.0, 0.25, 0.5, 0.75, 1.0):
        try:
            p = curve.Evaluate(u, True)
        except Exception:
            try:
                p = curve.Evaluate(u)
            except Exception:
                continue
        try:
            pts.append(to_view_cs(p, crop_transform))
        except Exception:
            pass
    return pts

def _wall_center_sort_at_line(item, axis, line_coord):
    if not item.get("is_curved"):
        return item["sort_value"]
    pts = item.get("view_pts") or []
    if len(pts) < 2:
        return item["sort_value"]
    for i in range(len(pts) - 1):
        a = pts[i]
        b = pts[i + 1]
        if axis == "horizontal":
            ya = a.Y - line_coord
            yb = b.Y - line_coord
            if abs(ya) < 1e-9:
                return a.X
            if abs(yb) < 1e-9:
                return b.X
            if (ya > 0) != (yb > 0):
                t = ya / (ya - yb)
                return a.X + (b.X - a.X) * t
        else:
            xa = a.X - line_coord
            xb = b.X - line_coord
            if abs(xa) < 1e-9:
                return a.Y
            if abs(xb) < 1e-9:
                return b.Y
            if (xa > 0) != (xb > 0):
                t = xa / (xa - xb)
                return a.Y + (b.Y - a.Y) * t
    return item["sort_value"]

def collect_wall_dim_items(view, axis, crop_transform, crop_min, crop_max):
    center_items = []
    face_items = []
    try:
        walls = DB.FilteredElementCollector(doc).OfClass(DB.Wall).WhereElementIsNotElementType()
    except Exception:
        return center_items, face_items
    tol = mm_to_ft(1.5)
    for wall in walls:
        try:
            if wall.IsHidden(view):
                continue
        except Exception:
            pass
        try:
            if wall.WallType.Kind == DB.WallKind.Curtain:
                continue
        except Exception:
            pass
        try:
            loc = wall.Location
            if not isinstance(loc, DB.LocationCurve):
                continue
            curve = loc.Curve
            if curve is None:
                continue
            p0 = to_view_cs(curve.GetEndPoint(0), crop_transform)
            p1 = to_view_cs(curve.GetEndPoint(1), crop_transform)
        except Exception:
            continue
        is_line = isinstance(curve, DB.Line)
        if is_line:
            dx = p1.X - p0.X
            dy = p1.Y - p0.Y
            if abs(dx) + abs(dy) < 1e-9:
                continue
            runs_x = abs(dx) >= abs(dy)
            if axis == "horizontal" and runs_x:
                continue
            if axis == "vertical" and not runs_x:
                continue
        mid = xyz_average(p0, p1)
        if crop_min is not None and crop_max is not None:
            if axis == "horizontal":
                if mid.X < crop_min.X - tol or mid.X > crop_max.X + tol:
                    continue
                if max(p0.Y, p1.Y) < crop_min.Y - tol or min(p0.Y, p1.Y) > crop_max.Y + tol:
                    continue
            else:
                if mid.Y < crop_min.Y - tol or mid.Y > crop_max.Y + tol:
                    continue
                if max(p0.X, p1.X) < crop_min.X - tol or min(p0.X, p1.X) > crop_max.X + tol:
                    continue
        sort_val = mid.X if axis == "horizontal" else mid.Y
        midpoint_world = to_world_cs(mid, crop_transform)
        base_item = {
            "sort_value": sort_val,
            "midpoint": midpoint_world,
            "element": wall,
            "view_midpoint": mid,
            "kind": "wall_center",
            "is_curved": not is_line,
        }
        center_ref = _get_wall_center_reference(wall)
        if center_ref is not None:
            c_item = base_item.copy()
            c_item["reference"] = center_ref
            if not is_line:
                c_item["view_pts"] = _sample_curve_view_points(curve, crop_transform)
            center_items.append(c_item)
        if is_line:
            face_items.extend(_get_wall_side_face_items(wall, axis, crop_transform, base_item))
    return center_items, face_items

def _get_family_instance_reference(fi, ref_type_name):
    try:
        ref_type = getattr(DB.FamilyInstanceReferenceType, ref_type_name, None)
        if ref_type is None:
            return None
        refs = fi.GetReferences(ref_type)
        if refs:
            for r in refs:
                if r is not None:
                    return r
    except Exception:
        pass
    return None

def _get_element_type(element):
    try:
        tid = element.GetTypeId()
        if tid and tid != DB.ElementId.InvalidElementId:
            return doc.GetElement(tid)
    except Exception:
        pass
    return None

def _get_opening_width_ft(fi, view, axis, preferred_param=None):
    if preferred_param:
        for target in (fi, _get_element_type(fi)):
            if target is None:
                continue
            try:
                p = target.LookupParameter(preferred_param)
                if p is not None:
                    v = p.AsDouble()
                    if v and v > 0:
                        return v
            except Exception:
                pass
    val = _param_value_ft(
        fi,
        [u"Rough Width", u"Width", u"Bề rộng", u"Chiều rộng"],
        ["FAMILY_ROUGH_WIDTH_PARAM", "FAMILY_WIDTH_PARAM", "DOOR_WIDTH"],
    )
    if val is not None and val > 0:
        return val
    try:
        bb = fi.get_BoundingBox(view)
        if bb is not None:
            if axis == "horizontal":
                return abs(bb.Max.X - bb.Min.X)
            return abs(bb.Max.Y - bb.Min.Y)
    except Exception:
        pass
    return None

def _get_parallel_wall_extreme(view, axis, side, crop_transform, crop_min, crop_max):
    """Perp coordinate (view CS) of wall song song voi huong dim, gan phia dang dim nhat."""
    extreme = None
    if side is None:
        return extreme
    want_min = (side == "bottom") if axis == "horizontal" else (side == "left")
    tol = mm_to_ft(1.5)
    try:
        walls = DB.FilteredElementCollector(doc).OfClass(DB.Wall).WhereElementIsNotElementType()
    except Exception:
        return extreme
    for wall in walls:
        try:
            if wall.IsHidden(view):
                continue
        except Exception:
            pass
        try:
            loc = wall.Location
            if not isinstance(loc, DB.LocationCurve):
                continue
            curve = loc.Curve
            if curve is None or not isinstance(curve, DB.Line):
                continue
            p0 = to_view_cs(curve.GetEndPoint(0), crop_transform)
            p1 = to_view_cs(curve.GetEndPoint(1), crop_transform)
        except Exception:
            continue
        dx = p1.X - p0.X
        dy = p1.Y - p0.Y
        if abs(dx) + abs(dy) < 1e-9:
            continue
        runs_x = abs(dx) >= abs(dy)
        if axis == "horizontal" and not runs_x:
            continue
        if axis == "vertical" and runs_x:
            continue
        mid = xyz_average(p0, p1)
        coord = mid.Y if axis == "horizontal" else mid.X
        if crop_min is not None and crop_max is not None:
            if axis == "horizontal":
                if coord < crop_min.Y - tol or coord > crop_max.Y + tol:
                    continue
            else:
                if coord < crop_min.X - tol or coord > crop_max.X + tol:
                    continue
        if extreme is None:
            extreme = coord
        elif want_min and coord < extreme:
            extreme = coord
        elif (not want_min) and coord > extreme:
            extreme = coord
    return extreme

def collect_opening_dim_items(view, axis, crop_transform, crop_min, crop_max, side=None, width_param=None):
    center_items = []
    width_items = []
    seen = set()
    elements = []
    for cat in (DB.BuiltInCategory.OST_Doors, DB.BuiltInCategory.OST_Windows):
        try:
            col = DB.FilteredElementCollector(doc).OfCategory(cat).WhereElementIsNotElementType()
            for el in col:
                elements.append(el)
        except Exception:
            pass
    tol = mm_to_ft(1.5)
    wall_extreme = _get_parallel_wall_extreme(view, axis, side, crop_transform, crop_min, crop_max)
    wall_tol = mm_to_ft(25.0)
    for fi in elements:
        if not isinstance(fi, DB.FamilyInstance):
            continue
        key = get_id_value(fi.Id)
        if key in seen:
            continue
        seen.add(key)
        try:
            if fi.IsHidden(view):
                continue
        except Exception:
            pass
        center_world = None
        try:
            loc = fi.Location
            if isinstance(loc, DB.LocationPoint):
                center_world = loc.Point
        except Exception:
            center_world = None
        if center_world is None:
            try:
                bb = fi.get_BoundingBox(view)
                if bb is not None:
                    center_world = xyz_average(bb.Min, bb.Max)
            except Exception:
                center_world = None
        if center_world is None:
            continue
        cv = to_view_cs(center_world, crop_transform)
        if crop_min is not None and crop_max is not None:
            if cv.X < crop_min.X - tol or cv.X > crop_max.X + tol:
                continue
            if cv.Y < crop_min.Y - tol or cv.Y > crop_max.Y + tol:
                continue
        if wall_extreme is not None:
            host = None
            try:
                host = fi.Host
            except Exception:
                host = None
            if host is None:
                continue
            try:
                host_loc = host.Location
                if not isinstance(host_loc, DB.LocationCurve):
                    continue
                hc = host_loc.Curve
                if hc is None or not isinstance(hc, DB.Line):
                    continue
                hp0 = to_view_cs(hc.GetEndPoint(0), crop_transform)
                hp1 = to_view_cs(hc.GetEndPoint(1), crop_transform)
                hdx = hp1.X - hp0.X
                hdy = hp1.Y - hp0.Y
                hruns_x = abs(hdx) >= abs(hdy)
                if axis == "horizontal" and not hruns_x:
                    continue
                if axis == "vertical" and hruns_x:
                    continue
                hmid = xyz_average(hp0, hp1)
                hcoord = hmid.Y if axis == "horizontal" else hmid.X
                if abs(hcoord - wall_extreme) > wall_tol:
                    continue
            except Exception:
                continue
        wdx = 0.0
        wdy = 0.0
        tr = None
        try:
            tr = fi.GetTransform()
        except Exception:
            tr = None
        if tr is not None:
            try:
                origin_v = to_view_cs(tr.Origin, crop_transform)
                bx_v = to_view_cs(tr.Origin + tr.BasisX, crop_transform)
                wdx = bx_v.X - origin_v.X
                wdy = bx_v.Y - origin_v.Y
            except Exception:
                tr = None
        if tr is None:
            try:
                ho = fi.HandOrientation
                zero_v = to_view_cs(DB.XYZ.Zero, crop_transform)
                hv = to_view_cs(ho, crop_transform)
                wdx = hv.X - zero_v.X
                wdy = hv.Y - zero_v.Y
            except Exception:
                continue
        length = (wdx * wdx + wdy * wdy) ** 0.5
        if length < 1e-9:
            continue
        wdx /= length
        wdy /= length
        if axis == "horizontal":
            if abs(wdx) < 0.7:
                continue
            axis_comp = wdx
            center_sort = cv.X
        else:
            if abs(wdy) < 0.7:
                continue
            axis_comp = wdy
            center_sort = cv.Y
        base_item = {
            "sort_value": center_sort,
            "midpoint": center_world,
            "element": fi,
            "view_midpoint": cv,
            "kind": "opening_center",
        }
        center_ref = _get_family_instance_reference(fi, "CenterLeftRight")
        if center_ref is not None:
            c_item = base_item.copy()
            c_item["reference"] = center_ref
            center_items.append(c_item)
        left_ref = _get_family_instance_reference(fi, "Left")
        right_ref = _get_family_instance_reference(fi, "Right")
        if left_ref is not None and right_ref is not None:
            width_ft = _get_opening_width_ft(fi, view, axis, width_param)
            if width_ft and width_ft > 0:
                half = width_ft * 0.5
                left_item = base_item.copy()
                left_item["reference"] = left_ref
                left_item["kind"] = "opening_width"
                left_item["sort_value"] = center_sort - half * axis_comp
                right_item = base_item.copy()
                right_item["reference"] = right_ref
                right_item["kind"] = "opening_width"
                right_item["sort_value"] = center_sort + half * axis_comp
                width_items.append(left_item)
                width_items.append(right_item)
    return center_items, width_items

def _choose_axis_side(axis, center_items, face_items, crop_min, crop_max):
    items = center_items if center_items else face_items
    if axis == "horizontal":
        default_pair = ("bottom", "top")
    else:
        default_pair = ("left", "right")
    if not items or crop_min is None or crop_max is None:
        return default_pair[0]
    coords = []
    for it in items:
        vm = it.get("view_midpoint")
        if vm is None:
            continue
        coords.append(vm.Y if axis == "horizontal" else vm.X)
    if not coords:
        return default_pair[0]
    avg = sum(coords) / float(len(coords))
    if axis == "horizontal":
        d_min = abs(avg - crop_min.Y)
        d_max = abs(crop_max.Y - avg)
    else:
        d_min = abs(avg - crop_min.X)
        d_max = abs(crop_max.X - avg)
    return default_pair[0] if d_min <= d_max else default_pair[1]

def _row_dim_exists(view, axis, line_coord, crop_transform):
    tol = mm_to_ft(0.5 * view.Scale)
    try:
        collector = DB.FilteredElementCollector(doc, view.Id).OfClass(DB.Dimension).WhereElementIsNotElementType()
        for dimension in collector:
            try:
                curve = dimension.Curve
                if curve is None:
                    continue
                loc_dir = crop_transform.Inverse.OfVector(curve.Direction)
                pt = to_view_cs(curve.Origin, crop_transform)
                if axis == "horizontal":
                    if abs(loc_dir.X) >= abs(loc_dir.Y) and abs(pt.Y - line_coord) <= tol:
                        return True
                else:
                    if abs(loc_dir.Y) >= abs(loc_dir.X) and abs(pt.X - line_coord) <= tol:
                        return True
            except Exception:
                continue
    except Exception:
        pass
    return False

def _create_row3_for_side(view, axis, side, base, cfg, offsets, grid_items, wall_center_items, crop_transform, protected_dim_ids, label):
    if not cfg[3]["enabled"] or not wall_center_items:
        return 0, []
    coord = _side_line_coord(base, offsets[3], axis, side)
    if _row_dim_exists(view, axis, coord, crop_transform):
        return 0, ["{} row3: kept existing".format(label)]
    items = []
    if grid_items:
        for g in grid_items:
            items.append(g.copy())
    for it in wall_center_items:
        c = it.copy()
        c["sort_value"] = _wall_center_sort_at_line(c, axis, coord)
        items.append(c)
    dim, msg = _create_row_dim(view, items, axis, coord, crop_transform, protected_dim_ids, label + " row3")
    return (1 if dim is not None else 0), [msg]

def _create_row4_for_side(view, axis, side, base, cfg, offsets, width_items, crop_transform, protected_dim_ids, label):
    if not cfg[4]["enabled"] or not width_items:
        return 0, []
    coord = _side_line_coord(base, offsets[4], axis, side)
    if _row_dim_exists(view, axis, coord, crop_transform):
        return 0, ["{} row4: kept existing".format(label)]
    dim, msg = _create_row_dim(view, width_items, axis, coord, crop_transform, protected_dim_ids, label + " row4")
    return (1 if dim is not None else 0), [msg]

def create_plan_dimensions(view, crop_transform, row_cfg, crop_min=None, crop_max=None, offset_mm=12.0, protected_dim_ids=None, width_param=None):
    created = 0
    notes = []
    cfg = _normalize_row_cfg(row_cfg, view)
    offsets = _row_offsets(cfg)
    grid_items = collect_and_build_datums(view, DB.Grid, crop_transform, crop_min, crop_max, offset_mm)
    vertical_grids = []
    for item in grid_items:
        if abs(item["direction"].Y) >= AXIS_TOLERANCE:
            item_copy = item.copy()
            item_copy["sort_value"] = item["midpoint"].X
            vertical_grids.append(item_copy)
    vertical_grids.sort(key=lambda x: x["sort_value"])
    horizontal_grids = []
    for item in grid_items:
        if abs(item["direction"].X) >= AXIS_TOLERANCE:
            item_copy = item.copy()
            item_copy["sort_value"] = item["midpoint"].Y
            horizontal_grids.append(item_copy)
    horizontal_grids.sort(key=lambda x: x["sort_value"])
    if vertical_grids:
        vertical_grids = deduplicate_sorted_datums(vertical_grids)
    if horizontal_grids:
        horizontal_grids = deduplicate_sorted_datums(horizontal_grids)

    bases = {}
    if len(vertical_grids) >= MIN_DATUM_COUNT:
        bases["bottom"] = _grid_side_base(vertical_grids, "horizontal", "bottom")
        bases["top"] = _grid_side_base(vertical_grids, "horizontal", "top")
    if len(horizontal_grids) >= MIN_DATUM_COUNT:
        bases["left"] = _grid_side_base(horizontal_grids, "vertical", "left")
        bases["right"] = _grid_side_base(horizontal_grids, "vertical", "right")

    if cfg[1]["enabled"] or cfg[2]["enabled"]:
        if len(vertical_grids) >= MIN_DATUM_COUNT:
            for side in ("bottom", "top"):
                base = bases[side]
                count, note = _create_grid_side_rows(view, vertical_grids, "horizontal", side, base, cfg, offsets, crop_transform, protected_dim_ids, "plan vertical grids " + side)
                created += count
                notes.extend(note)
        if len(horizontal_grids) >= MIN_DATUM_COUNT:
            for side in ("right", "left"):
                base = bases[side]
                count, note = _create_grid_side_rows(view, horizontal_grids, "vertical", side, base, cfg, offsets, crop_transform, protected_dim_ids, "plan horizontal grids " + side)
                created += count
                notes.extend(note)

    if cfg[3]["enabled"] or cfg[4]["enabled"]:
        if crop_min is not None and crop_max is not None:
            # Horizontal dim rows (X) <=> vertical grids, walls running vertical (parallel to grids)
            wc_h, wf_h = collect_wall_dim_items(view, "horizontal", crop_transform, crop_min, crop_max)
            grid_refs_h = vertical_grids if len(vertical_grids) >= MIN_DATUM_COUNT else []
            if cfg[3]["enabled"] and wc_h:
                for side in ("bottom", "top"):
                    if side in bases:
                        base_side = bases[side]
                    else:
                        base_side = crop_min.Y if side == "bottom" else crop_max.Y
                    count, note = _create_row3_for_side(view, "horizontal", side, base_side, cfg, offsets, grid_refs_h, wc_h, crop_transform, protected_dim_ids, "plan wall X " + side)
                    created += count
                    notes.extend(note)
            if cfg[4]["enabled"]:
                side_h = _choose_axis_side("horizontal", wc_h, wf_h, crop_min, crop_max)
                oc_h, ow_h = collect_opening_dim_items(view, "horizontal", crop_transform, crop_min, crop_max, side_h, width_param)
                widths_h = wf_h + ow_h
                if widths_h:
                    if side_h in bases:
                        base_h = bases[side_h]
                    elif side_h == "bottom":
                        base_h = crop_min.Y
                    else:
                        base_h = crop_max.Y
                    count, note = _create_row4_for_side(view, "horizontal", side_h, base_h, cfg, offsets, widths_h, crop_transform, protected_dim_ids, "plan width X")
                    created += count
                    notes.extend(note)

            # Vertical dim rows (Y) <=> horizontal grids, walls running horizontal (parallel to grids)
            wc_v, wf_v = collect_wall_dim_items(view, "vertical", crop_transform, crop_min, crop_max)
            grid_refs_v = horizontal_grids if len(horizontal_grids) >= MIN_DATUM_COUNT else []
            if cfg[3]["enabled"] and wc_v:
                for side in ("left", "right"):
                    if side in bases:
                        base_side = bases[side]
                    else:
                        base_side = crop_min.X if side == "left" else crop_max.X
                    count, note = _create_row3_for_side(view, "vertical", side, base_side, cfg, offsets, grid_refs_v, wc_v, crop_transform, protected_dim_ids, "plan wall Y " + side)
                    created += count
                    notes.extend(note)
            if cfg[4]["enabled"]:
                side_v = _choose_axis_side("vertical", wc_v, wf_v, crop_min, crop_max)
                oc_v, ow_v = collect_opening_dim_items(view, "vertical", crop_transform, crop_min, crop_max, side_v, width_param)
                widths_v = wf_v + ow_v
                if widths_v:
                    if side_v in bases:
                        base_v = bases[side_v]
                    elif side_v == "left":
                        base_v = crop_min.X
                    else:
                        base_v = crop_max.X
                    count, note = _create_row4_for_side(view, "vertical", side_v, base_v, cfg, offsets, widths_v, crop_transform, protected_dim_ids, "plan width Y")
                    created += count
                    notes.extend(note)
    return created, notes

def create_vertical_view_dimensions(view, crop_transform, row_cfg, crop_min=None, crop_max=None, offset_mm=12.0, protected_dim_ids=None):
    created = 0
    notes = []
    cfg = _normalize_row_cfg(row_cfg, view)
    offsets = _row_offsets(cfg)
    grid_items = collect_and_build_datums(view, DB.Grid, crop_transform, crop_min, crop_max, offset_mm)
    vertical_grids = []
    for item in grid_items:
        if abs(item["direction"].Y) >= AXIS_TOLERANCE:
            item_copy = item.copy()
            item_copy["sort_value"] = item["midpoint"].X
            vertical_grids.append(item_copy)
    vertical_grids.sort(key=lambda x: x["sort_value"])
    level_items = collect_and_build_datums(view, DB.Level, crop_transform, crop_min, crop_max, offset_mm)
    levels = []
    for item in level_items:
        if abs(item["direction"].X) >= AXIS_TOLERANCE:
            item_copy = item.copy()
            item_copy["sort_value"] = item["midpoint"].Y
            levels.append(item_copy)
    levels.sort(key=lambda x: x["sort_value"])
    if cfg[1]["enabled"] or cfg[2]["enabled"]:
        if len(vertical_grids) >= MIN_DATUM_COUNT:
            vertical_grids = deduplicate_sorted_datums(vertical_grids)
            base = _grid_side_base(vertical_grids, "horizontal", "bottom")
            count, note = _create_grid_side_rows(view, vertical_grids, "horizontal", "bottom", base, cfg, offsets, crop_transform, protected_dim_ids, "vertical-view grids")
            created += count
            notes.extend(note)
        if len(levels) >= MIN_DATUM_COUNT:
            levels = deduplicate_sorted_datums(levels)
            base = _grid_side_base(levels, "vertical", "right")
            count, note = _create_grid_side_rows(view, levels, "vertical", "right", base, cfg, offsets, crop_transform, protected_dim_ids, "levels")
            created += count
            notes.extend(note)
    return created, notes

def run_quick_dim(offset_mm=12.0, row_cfg=None, width_param=None):
    views = dim_get_target_views()
    if not views:
        report_error(u"No valid view found for Quick Dim.")
        return

    created_total = 0
    datum_ids = get_datum_ids(doc)
    protected_dim_ids = set()

    transaction = DB.Transaction(doc, "Quick Dim Datum")
    transaction.Start()
    try:
        for view in views:
            if not view.CropBoxActive:
                view.CropBoxActive = True
                doc.Regenerate()
            crop_transform, crop_min, crop_max = get_view_crop_aligned(view)
            if not crop_transform:
                continue

            delete_existing_datum_dimensions(view, datum_ids, crop_transform, crop_min, crop_max, protected_dim_ids)

            if dim_is_plan_view(view):
                created, _ = create_plan_dimensions(view, crop_transform, row_cfg, crop_min, crop_max, offset_mm, protected_dim_ids, width_param)
            else:
                created, _ = create_vertical_view_dimensions(view, crop_transform, row_cfg, crop_min, crop_max, offset_mm, protected_dim_ids)
            created_total += created

        if created_total:
            transaction.Commit()
        else:
            transaction.RollBack()
    except:
        import traceback
        transaction.RollBack()
        report_error(u"Error Quick Dim:")
        report_error(u"Traceback: " + traceback.format_exc())

# --- SECTION EXTENT SPECIFIC ---
_SECTION_NATIVE_API = None

def _get_section_native_api():
    global _SECTION_NATIVE_API
    if _SECTION_NATIVE_API is not None:
        return _SECTION_NATIVE_API

    import clr
    import System
    from System.Reflection import BindingFlags, MethodAttributes, CallingConventions, MethodImplAttributes, TypeAttributes, AssemblyName
    from System.Reflection.Emit import DynamicMethod, OpCodes, AssemblyBuilderAccess
    from System.Runtime.InteropServices import CallingConvention, CharSet, Marshal

    flags = BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public
    el_type = clr.GetClrType(DB.Element)
    view_type = clr.GetClrType(DB.View)
    intptr_t = clr.GetClrType(System.IntPtr)
    str_t = clr.GetClrType(System.String)
    obj_t = clr.GetClrType(System.Object)

    m_get_el = el_type.GetMethod("getElement", flags)
    dm_el = DynamicMethod("GetNativeElementPtr", intptr_t, System.Array[System.Type]([el_type]), el_type, True)
    il_el = dm_el.GetILGenerator()
    il_el.Emit(OpCodes.Ldarg_0)
    il_el.Emit(OpCodes.Call, m_get_el)
    il_el.Emit(OpCodes.Ret)
    fn_get_el = dm_el.CreateDelegate(clr.GetClrType(System.Func[DB.Element, System.IntPtr]))

    m_get_vw = view_type.GetMethod("getDBView", flags)
    dm_vw = DynamicMethod("GetNativeDBViewPtr", intptr_t, System.Array[System.Type]([view_type]), view_type, True)
    il_vw = dm_vw.GetILGenerator()
    il_vw.Emit(OpCodes.Ldarg_0)
    il_vw.Emit(OpCodes.Call, m_get_vw)
    il_vw.Emit(OpCodes.Ret)
    fn_get_vw = dm_vw.CreateDelegate(clr.GetClrType(System.Func[DB.View, System.IntPtr]))

    nl_type = intptr_t.Assembly.GetType("System.Runtime.InteropServices.NativeLibrary")
    if nl_type is not None:
        m_load = nl_type.GetMethod("Load", System.Array[System.Type]([str_t]))
        m_get = nl_type.GetMethod("GetExport", System.Array[System.Type]([intptr_t, str_t]))
    else:
        an = AssemblyName("K32PinSectionAsm")
        ab = System.AppDomain.CurrentDomain.DefineDynamicAssembly(an, AssemblyBuilderAccess.Run)
        mb = ab.DefineDynamicModule("K32PinSectionMod")
        tb = mb.DefineType("K32PinSection", TypeAttributes.Public)
        pm1 = tb.DefinePInvokeMethod("LoadLibraryW", "kernel32.dll", "LoadLibraryW",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.PinvokeImpl,
            CallingConventions.Standard, intptr_t,
            System.Array[System.Type]([str_t]),
            CallingConvention.Winapi, CharSet.Unicode)
        pm1.SetImplementationFlags(pm1.GetMethodImplementationFlags() | MethodImplAttributes.PreserveSig)
        pm2 = tb.DefinePInvokeMethod("GetProcAddress", "kernel32.dll", "GetProcAddress",
            MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.PinvokeImpl,
            CallingConventions.Standard, intptr_t,
            System.Array[System.Type]([intptr_t, str_t]),
            CallingConvention.Winapi, CharSet.Ansi)
        pm2.SetImplementationFlags(pm2.GetMethodImplementationFlags() | MethodImplAttributes.PreserveSig)
        k32_t = tb.CreateType()
        m_load = k32_t.GetMethod("LoadLibraryW")
        m_get = k32_t.GetMethod("GetProcAddress")

    h_ess = m_load.Invoke(None, System.Array[System.Object](["EssentialsDB.dll"]))
    h_util = m_load.Invoke(None, System.Array[System.Object](["Utility.dll"]))

    def get_export(h_mod, sym):
        return m_get.Invoke(None, System.Array[System.Object]([h_mod, sym]))

    def make_calli(name, fn_ptr, ret_py_type, arg_py_types, del_py_type):
        ret_t = clr.GetClrType(ret_py_type) if ret_py_type is not None else clr.GetClrType(System.Void)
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

    fn_rtc = make_calli("s_GetARunTimeClass",
        get_export(h_ess, "?s_GetARunTimeClass@SectionGraphics@@SAPEBVARuntimeClass@@XZ"),
        System.IntPtr, [], System.Func[System.IntPtr])

    fn_is_kind = make_calli("isKindOf",
        get_export(h_util, "?isKindOf@AObject@@QEBA_NPEBVARuntimeClass@@@Z"),
        System.Byte, [System.IntPtr, System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr, System.Byte])

    fn_is_callout = make_calli("shouldBeDrawnAsCallout",
        get_export(h_ess, "?shouldBeDrawnAsCallout@SectionGraphics@@QEBA_NPEBVDBView@@@Z"),
        System.Byte, [System.IntPtr, System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr, System.Byte])

    fn_pt_count = make_calli("pointCount",
        get_export(h_ess, "?pointCount@SectionGraphics@@QEBAHXZ"),
        System.Int32, [System.IntPtr],
        System.Func[System.IntPtr, System.Int32])

    fn_get_pt_raw = make_calli("getPoint",
        get_export(h_ess, "?getPoint@SectionGraphics@@QEBAPEANPEBVDBView@@HPEAN@Z"),
        System.IntPtr, [System.IntPtr, System.IntPtr, System.Int32, System.IntPtr],
        System.Func[System.IntPtr, System.IntPtr, System.Int32, System.IntPtr, System.IntPtr])

    fn_set_pt_raw = make_calli("setPoint",
        get_export(h_ess, "?setPoint@SectionGraphics@@QEAAXPEBVDBView@@HPEAN@Z"),
        None, [System.IntPtr, System.IntPtr, System.Int32, System.IntPtr],
        System.Action[System.IntPtr, System.IntPtr, System.Int32, System.IntPtr])

    fn_set_vert = make_calli("setVertExtent",
        get_export(h_ess, "?setVertExtent@SectionGraphics@@QEAAXPEBVDBView@@W4SectionVertExtent@@N@Z"),
        None, [System.IntPtr, System.IntPtr, System.Int32, System.Double],
        System.Action[System.IntPtr, System.IntPtr, System.Int32, System.Double])

    pt_buf = Marshal.AllocHGlobal(24)
    dbl_arr = System.Array[System.Double]([0.0, 0.0, 0.0])

    def get_point_xyz(p_elem, p_dbview, idx):
        fn_get_pt_raw(p_elem, p_dbview, idx, pt_buf)
        Marshal.Copy(pt_buf, dbl_arr, 0, 3)
        return DB.XYZ(dbl_arr[0], dbl_arr[1], dbl_arr[2])

    def set_point_xyz(p_elem, p_dbview, idx, xyz):
        dbl_arr[0] = xyz.X
        dbl_arr[1] = xyz.Y
        dbl_arr[2] = xyz.Z
        Marshal.Copy(dbl_arr, 0, pt_buf, 3)
        fn_set_pt_raw(p_elem, p_dbview, idx, pt_buf)

    _SECTION_NATIVE_API = {
        "get_el_ptr": fn_get_el,
        "get_vw_ptr": fn_get_vw,
        "sec_rtc": fn_rtc(),
        "is_kind_of": fn_is_kind,
        "is_callout": fn_is_callout,
        "point_count": fn_pt_count,
        "get_point_xyz": get_point_xyz,
        "set_point_xyz": set_point_xyz,
        "set_vert_extent": fn_set_vert,
    }
    return _SECTION_NATIVE_API

def _solve_section_segment_crop(pA, pB, v_trans, x_min, x_max, y_min, y_max):
    world_vec = pB - pA
    loc_pA = to_view_cs(pA, v_trans)
    loc_pB = to_view_cs(pB, v_trans)
    loc_vec = loc_pB - loc_pA

    dx_raw = abs(loc_vec.X)
    dy_raw = abs(loc_vec.Y)

    if dx_raw < 1e-9 and dy_raw < 1e-9:
        return None, None, dx_raw

    t1, t2 = None, None
    if dx_raw < 1e-9:
        t1 = (y_min - loc_pA.Y) / loc_vec.Y
        t2 = (y_max - loc_pA.Y) / loc_vec.Y
    elif dy_raw < 1e-9:
        t1 = (x_min - loc_pA.X) / loc_vec.X
        t2 = (x_max - loc_pA.X) / loc_vec.X
    else:
        np1, np2 = solve_diagonal_intersection(loc_pA, loc_pB, x_min, x_max, y_min, y_max)
        if np1 and np2:
            t1 = (np1.X - loc_pA.X) / loc_vec.X
            t2 = (np2.X - loc_pA.X) / loc_vec.X

    if t1 is None or t2 is None:
        return None, None, dx_raw

    t_start = min(t1, t2)
    t_end = max(t1, t2)
    return pA + world_vec * t_start, pA + world_vec * t_end, dx_raw

def run_section_extent(sheet_offset_mm, snap_top_zero=False, snap_left_zero=False):
    views = grid_get_views_smart()
    if not views:
        report_error(u"No valid View found for Section Extent.")
        return

    api = _get_section_native_api()

    t = DB.Transaction(doc, "Adjust Sections Extent")
    t.Start()
    try:
        for view in views:
            if not view.CropBoxActive:
                view.CropBoxActive = True
        doc.Regenerate()

        for view in views:
            v_trans, b_min, b_max = get_view_crop_aligned(view)
            if not v_trans:
                continue

            p_dbview = api["get_vw_ptr"](view)
            if p_dbview.ToInt64() == 0:
                continue

            offset_val = mm_to_ft(sheet_offset_mm * view.Scale)

            x_min = b_min.X if snap_left_zero else (b_min.X - offset_val)
            x_max = b_max.X + offset_val
            y_min = b_min.Y - offset_val
            y_max = b_max.Y if snap_top_zero else (b_max.Y + offset_val)

            is_vertical_view = view.ViewType in [DB.ViewType.Section, DB.ViewType.Elevation, DB.ViewType.Detail]

            viewers = DB.FilteredElementCollector(doc, view.Id).OfCategory(DB.BuiltInCategory.OST_Viewers).WhereElementIsNotElementType().ToElements()

            for viewer in viewers:
                try:
                    p_elem = api["get_el_ptr"](viewer)
                    if p_elem.ToInt64() == 0:
                        continue
                    if api["is_kind_of"](p_elem, api["sec_rtc"]) == 0:
                        continue
                    if api["is_callout"](p_elem, p_dbview) != 0:
                        continue

                    n_pts = api["point_count"](p_elem)
                    if n_pts < 2:
                        continue

                    p0 = api["get_point_xyz"](p_elem, p_dbview, 0)
                    p1 = api["get_point_xyz"](p_elem, p_dbview, 1)

                    if n_pts == 2:
                        w_p1, w_p2, dx_raw = _solve_section_segment_crop(p0, p1, v_trans, x_min, x_max, y_min, y_max)
                    else:
                        p_prev = api["get_point_xyz"](p_elem, p_dbview, n_pts - 2)
                        p_last = api["get_point_xyz"](p_elem, p_dbview, n_pts - 1)
                        w_p1, _, dx_raw = _solve_section_segment_crop(p0, p1, v_trans, x_min, x_max, y_min, y_max)
                        _, w_p2, _ = _solve_section_segment_crop(p_prev, p_last, v_trans, x_min, x_max, y_min, y_max)

                    if w_p1 is not None and w_p2 is not None and w_p1.DistanceTo(w_p2) > mm_to_ft(10):
                        api["set_point_xyz"](p_elem, p_dbview, 0, w_p1)
                        api["set_point_xyz"](p_elem, p_dbview, n_pts - 1, w_p2)
                        if is_vertical_view and dx_raw < 1e-4:
                            z_min = min(w_p1.Z, w_p2.Z)
                            z_max = max(w_p1.Z, w_p2.Z)
                            api["set_vert_extent"](p_elem, p_dbview, 0, z_min)
                            api["set_vert_extent"](p_elem, p_dbview, 1, z_max)
                except:
                    pass
            doc.Regenerate()
        t.Commit()
    except:
        import traceback
        t.RollBack()
        report_error(u"Error Section Extent:")
        report_error(u"Traceback: " + traceback.format_exc())

# --- MAIN UI AND EXECUTION ---
import os

def get_door_width_parameter_names():
    names = []
    seen_types = set()
    try:
        for cat in (DB.BuiltInCategory.OST_Doors, DB.BuiltInCategory.OST_Windows):
            try:
                col = DB.FilteredElementCollector(doc).OfCategory(cat).WhereElementIsNotElementType()
            except Exception:
                continue
            for el in col:
                try:
                    targets = [el]
                    tid = el.GetTypeId()
                    if tid and tid != DB.ElementId.InvalidElementId:
                        tkey = get_id_value(tid)
                        if tkey not in seen_types:
                            seen_types.add(tkey)
                            t = doc.GetElement(tid)
                            if t is not None:
                                targets.append(t)
                    for target in targets:
                        for p in target.Parameters:
                            try:
                                if p.StorageType != DB.StorageType.Double:
                                    continue
                                nm = p.Definition.Name
                                low = nm.lower()
                                if ("width" in low) or (u"rộng" in low):
                                    if nm not in names:
                                        names.append(nm)
                            except Exception:
                                pass
                except Exception:
                    pass
    except Exception:
        pass
    names.sort(key=lambda s: s.lower())
    return names

class AutoDatumWindow(forms.WPFWindow):
    def __init__(self, xaml_file):
        forms.WPFWindow.__init__(self, xaml_file)
        self.run_grid = False
        self.run_level = False
        self.run_section = False
        self.run_dim = False
        self.grid_top_zero = False
        self.grid_auto_elbow = False
        self.level_left_zero = False
        self.offset_mm = 12.0
        self.section_offset_mm = 12.0
        self.row_cfg = {}
        self.width_param = None
        self.is_cancelled = True
        self._line_snap_mm = 8.0
        self._last_auto_offset_text = None
        try:
            snap = get_dimension_line_snap_paper_distance() * 304.8
            if snap and snap > 0:
                self._line_snap_mm = snap
        except Exception:
            pass
        snap_text = self._fmt_number(self._line_snap_mm)
        try:
            for idx in (1, 2, 3, 4):
                getattr(self, "txtRow%d" % idx).Text = snap_text
        except Exception:
            pass
        try:
            for idx in (1, 2, 3, 4):
                cb = getattr(self, "chkRow%d" % idx)
                cb.Checked += self._on_row_setting_changed
                cb.Unchecked += self._on_row_setting_changed
                getattr(self, "txtRow%d" % idx).TextChanged += self._on_row_setting_changed
        except Exception:
            pass
        try:
            self.cmbDoorWidthParam.Items.Clear()
            self.cmbDoorWidthParam.Items.Add(u"Tự động")
            for nm in get_door_width_parameter_names():
                self.cmbDoorWidthParam.Items.Add(nm)
            self.cmbDoorWidthParam.SelectedIndex = 0
        except Exception:
            pass
        self._update_default_offset(True)

    def _fmt_number(self, value):
        s = "{:.2f}".format(value)
        s = s.rstrip("0").rstrip(".")
        return s if s else "0"

    def _parse_row_spacing(self, row_index):
        try:
            txt = getattr(self, "txtRow%d" % row_index).Text
            return float(txt.strip().replace(",", "."))
        except Exception:
            return None

    def _compute_ticked_rows_sum(self):
        total = 0.0
        try:
            for idx in (1, 2, 3, 4):
                cb = getattr(self, "chkRow%d" % idx)
                if cb.IsChecked == True:
                    val = self._parse_row_spacing(idx)
                    if val is not None and val > 0:
                        total += val
        except Exception:
            pass
        return total

    def _update_default_offset(self, force=False):
        try:
            total = self._compute_ticked_rows_sum()
            if total <= 0:
                total = 12.0
            new_text = self._fmt_number(total)
            current = self.txtOffset.Text.strip()
            if force or not current or current == self._last_auto_offset_text:
                self.txtOffset.Text = new_text
                self._last_auto_offset_text = new_text
        except Exception:
            pass

    def _on_row_setting_changed(self, sender, e):
        self._update_default_offset(False)

    def btnRun_Click(self, sender, e):
        try:
            offset_mm = float(self.txtOffset.Text.strip().replace(",", "."))
        except:
            forms.alert("Độ thừa Grid so với CropBox không hợp lệ, vui lòng nhập số (mm).", title="Auto Datum")
            return
        if offset_mm < 0:
            forms.alert("Độ thừa Grid so với CropBox phải >= 0.", title="Auto Datum")
            return

        run_section = self.chkSection.IsChecked == True
        section_offset_mm = 12.0
        if run_section:
            try:
                section_offset_mm = float(self.txtSectionOffset.Text.strip().replace(",", "."))
            except:
                forms.alert("Khoảng cách Extension Section không hợp lệ, vui lòng nhập số (mm).", title="Auto Datum")
                return
            if section_offset_mm < 0:
                forms.alert("Khoảng cách Extension Section phải >= 0.", title="Auto Datum")
                return

        row_cfg = {}
        for idx in (1, 2, 3, 4):
            enabled = getattr(self, "chkRow%d" % idx).IsChecked == True
            spacing = self._parse_row_spacing(idx)
            if spacing is None or spacing <= 0:
                if enabled:
                    forms.alert("Khoảng cách hàng Dim {} không hợp lệ, vui lòng nhập số > 0 (mm).".format(idx), title="Auto Datum")
                    return
                spacing = self._line_snap_mm
            row_cfg[idx] = {"enabled": enabled, "spacing_mm": spacing}

        width_param = None
        try:
            wtxt = self.cmbDoorWidthParam.Text
            if wtxt and wtxt.strip() and wtxt.strip() != u"Tự động":
                width_param = wtxt.strip()
        except Exception:
            width_param = None

        self.offset_mm = offset_mm
        self.section_offset_mm = section_offset_mm
        self.row_cfg = row_cfg
        self.width_param = width_param
        self.run_grid = self.chkGrid.IsChecked == True
        self.run_level = self.chkLevel.IsChecked == True
        self.run_section = run_section
        self.run_dim = self.chkDim.IsChecked == True
        self.grid_top_zero = self.chkGridTop.IsChecked == True
        self.grid_auto_elbow = self.chkGridElbow.IsChecked == True
        self.level_left_zero = self.chkLevelLeft.IsChecked == True
        self.is_cancelled = False
        self.Close()

def main():
    try:
        xaml_file = os.path.join(os.path.dirname(__file__), "ui.xaml")
        window = AutoDatumWindow(xaml_file)
        window.ShowDialog()
        
        if window.is_cancelled:
            return
            
        run_grid = window.run_grid
        run_level = window.run_level
        run_section = window.run_section
        run_dim = window.run_dim
        grid_top_zero = window.grid_top_zero
        grid_auto_elbow = window.grid_auto_elbow
        level_left_zero = window.level_left_zero
        offset_mm = window.offset_mm
        section_offset_mm = window.section_offset_mm
        row_cfg = window.row_cfg
        width_param = window.width_param

        # Execute sequentially
        if run_grid:
            run_grid_extent(offset_mm, grid_top_zero, grid_auto_elbow)
        if run_level:
            run_level_extent(offset_mm, level_left_zero)
        if run_section:
            run_section_extent(section_offset_mm, grid_top_zero, level_left_zero)
        if run_dim:
            run_quick_dim(offset_mm, row_cfg, width_param)
            
        uidoc.RefreshActiveView()
    except:
        import traceback
        report_error(u"Lỗi hệ thống hoặc lỗi giao diện:\n" + traceback.format_exc())

if __name__ == '__main__':
    main()
