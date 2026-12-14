# -*- coding: utf-8 -*-
"""几何内核（内部统一用 mil，输出时再换 mm）。所有跨工程的数据怪癖都在这里吸收。"""
import math, json, os, sys

MIL = 0.0254
MM = 1 / MIL


def load(path):
    d = json.load(open(path, encoding='utf-8'))
    return d.get('value', d) if isinstance(d, dict) else d


def normalize_pad(p):
    """兼容三种历史数据形态：pad 为 list、为 JSON 字符串；ELLIPSE 把同一尺寸存成 mm/mil。"""
    if isinstance(p.get('pad'), str):
        try:
            p['pad'] = json.loads(p['pad'])
        except Exception:
            p['pad'] = ['RECT', 400, 400, 0]
    if isinstance(p.get('hole'), str):
        try:
            p['hole'] = json.loads(p['hole'])
        except Exception:
            p['hole'] = None
    if isinstance(p.get('exp'), (int, float)):
        p['exp'] = {'topSolderMask': p['exp'], 'bottomSolderMask': p['exp']}
    p.setdefault('exp', {})
    p['exp_mil'] = (p['exp'] or {}).get('topSolderMask')
    if p['exp_mil'] is None:
        p['exp_mil'] = 2.0
    return p


def pad_dims(p):
    """返回 (w, h) mil。pad 值 <10 且换算后不小于孔径时判为 mm。"""
    w, h = float(p['pad'][1]), float(p['pad'][2])
    hole = p.get('hole')
    if hole:
        hmin = min(float(hole[1]), float(hole[2]) if len(hole) > 2 else float(hole[1]))
        if w < 10 and w * 39.3701 >= hmin * 0.9:
            w *= 39.3701
        if h < 10 and h * 39.3701 >= hmin * 0.9:
            h *= 39.3701
    return w, h


def is_round(p):
    return p['pad'][0] in ('OVAL', 'ELLIPSE')


def pad_d(p):
    w, h = pad_dims(p)
    return max(w, h) if p['pad'][0] == 'ELLIPSE' else min(w, h)


def pad_rect(p):
    w, h = pad_dims(p)
    a = math.radians(p.get('rot') or 0)
    ca, sa = math.cos(a), math.sin(a)
    return [(p['x'] + sx * w / 2 * ca - sy * h / 2 * sa,
             p['y'] + sx * w / 2 * sa + sy * h / 2 * ca) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def pad_edges(p):
    q = pad_rect(p)
    return [(q[i], q[(i + 1) % 4]) for i in range(4)]


def oval_core(p):
    """OVAL = 胶囊体；ELLIPSE 近似为圆。返回 (ax, ay, bx, by, r)。"""
    w, h = pad_dims(p)
    a = math.radians(p.get('rot') or 0)
    ca, sa = math.cos(a), math.sin(a)
    if p['pad'][0] == 'ELLIPSE':
        return (p['x'], p['y'], p['x'], p['y'], max(w, h) / 2.0)
    r = min(w, h) / 2.0
    half = abs(w - h) / 2.0
    ox, oy = (half, 0.0) if w >= h else (0.0, half)
    return (p['x'] - ox * ca + oy * sa, p['y'] - ox * sa - oy * ca,
            p['x'] + ox * ca - oy * sa, p['y'] + ox * sa + oy * ca, r)


def seg_pt(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _cross(a, b, c, e):
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2 = o(a, b, c), o(a, b, e)
    o3, o4 = o(c, e, a), o(c, e, b)
    return (o1 * o2 < 0) and (o3 * o4 < 0)


def seg_seg(a, b, c, e):
    if _cross(a, b, c, e):
        return 0.0
    return min(seg_pt(*a, *c, *e), seg_pt(*b, *c, *e), seg_pt(*c, *a, *b), seg_pt(*e, *a, *b))


def pad_pt_dist(p, px, py):
    if is_round(p):
        ax, ay, bx, by, r = oval_core(p)
        return max(0.0, seg_pt(px, py, ax, ay, bx, by) - r)
    return min(seg_pt(px, py, *a, *b) for a, b in pad_edges(p))


def pad_seg_dist(p, a, b):
    if is_round(p):
        ax, ay, bx, by, r = oval_core(p)
        return max(0.0, seg_seg(a, b, (ax, ay), (bx, by)) - r)
    return min(seg_seg(a, b, c, e) for c, e in pad_edges(p))


def pad_pair_dist(p, q):
    A = oval_core(p) if is_round(p) else None
    B = oval_core(q) if is_round(q) else None
    if A and B:
        return max(0.0, seg_seg((A[0], A[1]), (A[2], A[3]), (B[0], B[1]), (B[2], B[3])) - A[4] - B[4])
    if A and not B:
        return max(0.0, min(seg_seg((A[0], A[1]), (A[2], A[3]), c, e) for c, e in pad_edges(q)) - A[4])
    if B and not A:
        return max(0.0, min(seg_seg((B[0], B[1]), (B[2], B[3]), c, e) for c, e in pad_edges(p)) - B[4])
    return min(seg_seg(c, e, f, g) for c, e in pad_edges(p) for f, g in pad_edges(q))


def poly_contains(poly, px, py):
    """点是否在多边形内（射线法）。顶点顺序不限，首尾闭合与否都不影响。

    铺铜对象化之后要靠它回答一个包围盒永远答不了的问题：
    这个无铜孔是**落在铜里**，还是只落在包围盒里、其实落在挖空处。
    """
    n = len(poly)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > py) != (yj > py):
            if px < xi + (py - yi) * (xj - xi) / (yj - yi):
                inside = not inside
        j = i
    return inside


def poly_pt_dist(poly, px, py):
    """点到多边形**边界**的距离（到里面也要给正数，方向由调用方用 poly_contains 判）。"""
    n = len(poly)
    if n < 2:
        return 1e9
    d = 1e9
    j = n - 1
    for i in range(n):
        dd = seg_pt(px, py, poly[j][0], poly[j][1], poly[i][0], poly[i][1])
        if dd < d:
            d = dd
        j = i
    return d


def outline_bbox(poly):
    """支持 ARC 的板框 bbox。"""
    if isinstance(poly, dict):
        poly = poly.get('polygon')
    xs, ys = [], []
    x, y = float(poly[0]), float(poly[1])
    xs.append(x); ys.append(y)
    i = 2
    while i < len(poly):
        t = poly[i]
        if t == 'L':
            i += 1
            while i + 1 < len(poly) and not isinstance(poly[i], str):
                x, y = float(poly[i]), float(poly[i + 1])
                xs.append(x); ys.append(y); i += 2
        elif t == 'ARC':
            sweep, ex, ey = float(poly[i + 1]), float(poly[i + 2]), float(poly[i + 3])
            i += 4
            for k in range(1, 9):
                xs.append(x + (ex - x) * k / 8.0)
                ys.append(y + (ey - y) * k / 8.0)
            x, y = ex, ey
            xs.append(x); ys.append(y)
        else:
            i += 1
    return min(xs), min(ys), max(xs), max(ys)


def hole_dim(h):
    if not h:
        return None
    return float(h[1]) if h[0] == 'ROUND' else min(float(h[1]), float(h[2]))


def nearest_side(p):
    return 1 if p['layer'] == 12 else p['layer']


# ---------- 多边形 × 线段 / 焊盘 / 多边形 ----------
# 铺铜是**面**：现有间距规则都是"线段×线段"或"焊盘×线段"，量不到它。
# 这里只回答"离边界多远"，方向（在里 / 在外）由调用方用 poly_contains 判：
# 一条整个落在铜里的走线，到每条边的距离都不小，但它根本不是"离得近"，是短路。


def poly_edges(poly):
    n = len(poly)
    return [(poly[i], poly[(i + 1) % n]) for i in range(n)]


def poly_seg_dist(poly, a, b, edges=None):
    """线段到多边形边界的距离；线段与边界相交时 0（是不是"在铜里"由调用方再判）。"""
    n = len(poly)
    if n < 3:
        return 1e9
    d = 1e9
    for c, e in (edges if edges is not None else poly_edges(poly)):
        dd = seg_seg(a, b, c, e)
        if dd < d:
            d = dd
            if d <= 1e-9:
                return 0.0
    return d


def poly_pad_dist(poly, p, edges=None):
    """焊盘铜到多边形边界的距离。

    焊盘还是那套近似：圆形/椭圆 = 胶囊体（核心线 + 半径），矩形按四边。
    胶囊体整条核心线落在铜里时距离按 0 算（焊盘被铜包住 = 短路），
    不按"核心线到边界 - 半径"算负值。
    """
    if is_round(p):
        ax, ay, bx, by, r = oval_core(p)
        d = poly_seg_dist(poly, (ax, ay), (bx, by), edges)
        if d >= r:
            return d - r
        # 核心线本身在铜里或距边界不足半径：焊盘一定压着铜
        if poly_contains(poly, p['x'], p['y']):
            return 0.0
        return 0.0 if d < r else d - r
    cs = pad_rect(p)
    for x, y in cs:
        if poly_contains(poly, x, y):
            return 0.0
    d = 1e9
    for c, e in (edges if edges is not None else poly_edges(poly)):
        for f, g in ((cs[0], cs[1]), (cs[1], cs[2]), (cs[2], cs[3]), (cs[3], cs[0])):
            dd = seg_seg(c, e, f, g)
            if dd < d:
                d = dd
                if d <= 1e-9:
                    return 0.0
    return d


def poly_poly_dist(p1, p2):
    """两块多边形（同一层两块铺铜）边界间的最小距离；相交或包含时 0。"""
    for x, y in p1:
        if poly_contains(p2, x, y):
            return 0.0
    for x, y in p2:
        if poly_contains(p1, x, y):
            return 0.0
    e2 = poly_edges(p2)
    d = 1e9
    for c, e in poly_edges(p1):
        for f, g in e2:
            dd = seg_seg(c, e, f, g)
            if dd < d:
                d = dd
                if d <= 1e-9:
                    return 0.0
    return d
