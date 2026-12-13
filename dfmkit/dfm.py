# -*- coding: utf-8 -*-
"""DFM 规则集。每条规则声明：类别、工艺下限、DRC 侧是否有对应规则。
阈值来自嘉立创工艺页，可按厂商/工艺覆盖（--caps）。
"""
import math, itertools, os, sys
from . import geom
from .core import Finding

SILK_SAMPLE_MM = 0.12   # 丝印线段采样步长（实现细节，非工艺参数）

# DRC 侧已覆盖的类别（用于合并与覆盖对照）
DRC_COUNTERPART = {
    'hole': 'viaSize',
    'trace': 'Track Error',
    'edge': 'Safe Spacing',
    'pad_pad': 'Safe Spacing',
    'pad_trace': 'Safe Spacing',
}


def _pad_bbox(p):
    """焊盘的轴对齐包围盒（mil）。"""
    if geom.is_round(p):
        w, h = geom.pad_dims(p)
        r = max(w, h) / 2.0
        return (p['x'] - r, p['y'] - r, p['x'] + r, p['y'] + r)
    q = geom.pad_rect(p)
    xs = [t[0] for t in q]
    ys = [t[1] for t in q]
    return (min(xs), min(ys), max(xs), max(ys))


class _PadGrid:
    """均匀网格：只用来回答"这块区域附近有哪些焊盘"。

    纯加速，不改变判定：调用方拿到候选后仍用原来的精确几何算法判距离。
    超出 4 格的大焊盘放 big 列表，任何查询都带回（宁可多算，不可漏算）。
    """

    def __init__(self, pads, cell=100.0):
        self.cell = float(cell)
        self.pads = pads
        self.g = {}
        self.big = []
        for i, p in enumerate(pads):
            x0, y0, x1, y1 = _pad_bbox(p)
            if (x1 - x0) > self.cell * 4 or (y1 - y0) > self.cell * 4:
                self.big.append(i)
                continue
            for ix in range(int(x0 // self.cell), int(x1 // self.cell) + 1):
                for iy in range(int(y0 // self.cell), int(y1 // self.cell) + 1):
                    self.g.setdefault((ix, iy), []).append(i)

    def near(self, x0, y0, x1, y1):
        """返回包围盒 [x0,x1]×[y0,y1] 覆盖到的所有焊盘索引。"""
        seen = set()
        c = self.cell
        for ix in range(int(x0 // c), int(x1 // c) + 1):
            for iy in range(int(y0 // c), int(y1 // c) + 1):
                for i in self.g.get((ix, iy), ()):
                    if i not in seen:
                        seen.add(i)
                        yield self.pads[i]
        for i in self.big:
            if i not in seen:
                seen.add(i)
                yield self.pads[i]


def _mm(v):
    return v * geom.MIL


def run(data, caps, silk_path=None, tol_warn=0.0):
    """返回 Finding 列表。data: {pads, vias, lines, out, pours}"""
    C = caps
    F = []
    pads = data['pads']
    vias = data['vias']
    lines = data['lines']
    out = data['out']
    grid = _PadGrid(pads, cell=100.0)     # 只做邻域预筛，判定仍走精确几何

    # --- 过孔孔径 ---
    if vias:
        wv = min(vias, key=lambda v: v['hole'])
        hmin = wv['hole']
        m = _mm(hmin)
        sev = 'fail' if m < C['via_hole_min'] else ('warn' if m < C['via_hole_rec'] else 'info')
        F.append(Finding('via_hole_min', '过孔内径', 'dfm', sev, 'hole',
                         '%d 个过孔全部 Ø%.3f mm，距极限 %+.3f mm' % (len(vias), m, m - C['via_hole_min']),
                         m, C['via_hole_min'], '共 %d 处' % len(vias),
                         at=[[wv['x'], wv['y']]],
                         evidence=['孔径 %s mil' % wv['hole']]))

        wring = min(vias, key=lambda v: v['d'] - v['hole'])
        ring = (wring['d'] - wring['hole']) / 2.0
        mr = _mm(ring)
        sev = 'fail' if mr < C['via_annular_min'] else ('warn' if mr < C['via_annular_rec'] else 'info')
        F.append(Finding('via_annular_min', '过孔焊环', 'dfm', sev, 'annular',
                         '焊盘 Ø%s / 孔径 Ø%s mil → 环宽 %.3f mm（建议 ≥%.2f）' % (
                             wring['d'], wring['hole'], mr, C['via_annular_rec']),
                         mr, C['via_annular_min'], at=[[wring['x'], wring['y']]]))

        worst = (1e9, None, None)
        for a, b in itertools.combinations(vias, 2):
            dd = math.hypot(a['x'] - b['x'], a['y'] - b['y']) - (a['hole'] + b['hole']) / 2.0
            if dd < worst[0]:
                worst = (dd, a, b)
        mw = _mm(worst[0])
        F.append(Finding('via_hole_gap', '过孔孔壁间距', 'dfm',
                         'fail' if mw < C['via_hole_gap'] else 'info', 'hole_gap',
                         '最近一对间距 %.3f mm' % mw, mw, C['via_hole_gap'],
                         '(%s,%s)-(%s,%s)' % (worst[1]['x'], worst[1]['y'], worst[2]['x'], worst[2]['y']),
                         at=[[worst[1]['x'], worst[1]['y']], [worst[2]['x'], worst[2]['y']]]))

    # --- 插件孔 / 无铜孔 ---
    tht = [p for p in pads if p['hole'] and p.get('metal')]
    if tht:
        rows = sorted([((geom.pad_d(p) - geom.hole_dim(p['hole'])) / 2.0, p) for p in tht], key=lambda t: t[0])
        r, wp = rows[0]
        mr = _mm(r)
        sev = 'fail' if mr < C['tht_annular_min'] else ('warn' if mr < C['tht_annular_rec'] else 'info')
        F.append(Finding('tht_annular_min', '插件孔焊环', 'dfm', sev, 'annular',
                         '%d 个插件孔，最小环宽 %.3f mm' % (len(tht), mr), mr, C['tht_annular_min'],
                         '%s.%s' % (wp.get('d', '?'), wp['num']), at=[[wp['x'], wp['y']]]))

    npth = [p for p in pads if p['hole'] and not p.get('metal')]
    if npth:
        wn = min(npth, key=lambda p: geom.hole_dim(p['hole']))
        mn = _mm(geom.hole_dim(wn['hole']))
        F.append(Finding('npth_hole_min', '无铜孔孔径', 'dfm',
                         'fail' if mn < C['npth_hole_min'] else 'info', 'npth',
                         '%d 个无铜孔，最小 Ø%.2f mm' % (len(npth), mn), mn, C['npth_hole_min'],
                         at=[[wn['x'], wn['y']]]))

        worst = (1e9, None, None)
        for p in npth:
            r = geom.hole_dim(p['hole']) / 2.0
            for (a, b, w, lay, net) in lines:
                dd = geom.seg_pt(p['x'], p['y'], a[0], a[1], b[0], b[1]) - r - w / 2.0
                if dd < worst[0]:
                    worst = (dd, p, '走线 %s L%d %.0f mil' % (net or '-', lay, w))
            for q in pads:
                if q is p:
                    continue
                dd = geom.pad_pt_dist(q, p['x'], p['y']) - r
                if dd < worst[0]:
                    worst = (dd, p, '焊盘 %s.%s' % (q.get('d', '?'), q['num']))
        mv = _mm(worst[0])
        sev = 'fail' if mv < C['npth_void_min'] else ('warn' if mv < C['npth_void_rec'] else 'info')
        F.append(Finding('npth_void_min', '无铜孔周围掏铜', 'dfm', sev, 'npth',
                         '%s (Ø%.2f) 距最近铜 %.3f mm' % (worst[1]['num'], _mm(geom.hole_dim(worst[1]['hole'])), mv),
                         mv, C['npth_void_min'], str(worst[1]['num']), evidence=[worst[2]],
                         at=[[worst[1]['x'], worst[1]['y']]]))

    # --- 槽孔 ---
    slots = [p for p in pads if p['hole'] and p['hole'][0] == 'SLOT']
    if slots:
        rows = []
        for p in slots:
            w = geom.hole_dim(p['hole'])
            cap = C['slot_plated_min'] if p.get('metal') else C['slot_npth_min']
            rows.append((_mm(w) - cap, p, _mm(w), cap))
        rows.sort(key=lambda t: t[0])
        d, wp, mw, cap = rows[0]
        sev = 'fail' if mw < cap else ('warn' if mw < cap + C['slot_warn_margin'] else 'info')
        F.append(Finding('slot_width', '槽孔槽宽', 'dfm', sev, 'slot',
                         '%d 个槽孔，最窄 %.3f mm（%s）%s' % (len(slots), mw, '有铜' if wp.get('metal') else '无铜',
                                                        '，正好卡在极限、无余量' if abs(mw - cap) < C['limit_epsilon'] else ''),
                         mw, cap, '%s.%s' % (wp.get('d', '?'), wp['num']), at=[[wp['x'], wp['y']]]))

    # --- 导线宽度 ---
    if lines:
        wl = min(lines, key=lambda l: l[2])
        wmin = wl[2]
        mw = _mm(wmin)
        sev = 'fail' if mw < C['trace_min'] else ('warn' if mw < C['trace_rec'] else 'info')
        F.append(Finding('trace_width', '导线宽度', 'dfm', sev, 'trace',
                         '最细 %s mil = %.3f mm' % (wmin, mw), mw, C['trace_min'],
                         at=[[(wl[0][0] + wl[1][0]) / 2.0, (wl[0][1] + wl[1][1]) / 2.0]]))

    # --- 铜到板边 ---
    bx0, by0, bx1, by1 = out
    best = (1e9, '', None)
    for (a, b, w, lay, net) in lines:
        dd = min(a[0] - bx0, bx1 - a[0], a[1] - by0, by1 - a[1], b[0] - bx0, bx1 - b[0], b[1] - by0, by1 - b[1]) - w / 2.0
        if dd < best[0]:
            best = (dd, '走线 (%s,%s) %.0f mil' % (round(a[0], 1), round(a[1], 1), w), [a[0], a[1]])
    for p in pads:
        dd = min(p['x'] - bx0, bx1 - p['x'], p['y'] - by0, by1 - p['y']) - geom.pad_dims(p)[0] / 2
        if dd < best[0]:
            best = (dd, '焊盘 %s.%s' % (p.get('d', '?'), p['num']), [p['x'], p['y']])
    me = _mm(best[0])
    sev = 'fail' if me < C['edge_cnc'] else ('warn' if me < C['edge_vcut'] else 'info')
    F.append(Finding('edge_copper', '铜到板边', 'dfm', sev, 'edge',
                     '最小 %.3f mm；CNC 锣边下限 %.2f，V-CUT 需 %.2f' % (me, C['edge_cnc'], C['edge_vcut']),
                     me, C['edge_cnc'], best[1], at=[best[2]] if best[2] else []))

    # --- 焊盘边到线边 ---
    # 原来是 焊盘×走线 全遍历（1616×3664 = 592 万次 pad_seg_dist，实测占 87% 时间）。
    # 改成网格预筛 + 递增半径：只要找到的最小值小于当前搜索半径 r，它必然是全局最小
    #（任何更小的对一定也落在 r 内，第一轮就会命中），所以结果与全遍历完全一致。
    worst = (1e9, None, None)
    r = 200.0
    for _round in range(5):
        for (a, b, w, lay, net) in lines:
            x0, x1 = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
            y0, y1 = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])
            for p in grid.near(x0 - r, y0 - r, x1 + r, y1 + r):
                if net and net == p.get('net'):
                    continue
                if geom.nearest_side(p) not in (12, lay):
                    continue
                dd = geom.pad_seg_dist(p, a, b) - w / 2.0
                if dd < worst[0]:
                    worst = (dd, p, net)
        if worst[0] < r:          # 已保证是全局最小
            break
        r *= 4
    if worst[1]:
        mp = _mm(worst[0])
        F.append(Finding('pad_trace', '焊盘边到线边', 'dfm',
                         'fail' if mp < C['pad_trace_min'] else 'info', 'pad_trace',
                         '最小 %.3f mm @ %s.%s ↔ %s' % (mp, worst[1].get('d', '?'), worst[1]['num'], worst[2]),
                         mp, C['pad_trace_min'], at=[[worst[1]['x'], worst[1]['y']]]))

    # --- 阻焊桥 ---
    if len(pads) > 1:
        # 全组合是对的，但 400 mil 的 hypot 预筛让绝大多数对非常便宜；
        # 试过改用网格查邻域，在密集区反而更慢（候选对翻倍），所以留全组合。
        bst = (1e9, None, None)
        px_cache = [(p, p['x'], p['y'], geom.nearest_side(p)) for p in pads]
        for i in range(len(px_cache)):
            pa, pax, pay, paside = px_cache[i]
            for j in range(i + 1, len(px_cache)):
                pb, pbx, pby, pbside = px_cache[j]
                if paside != pbside:
                    continue
                dx, dy = pax - pbx, pay - pby
                if dx * dx + dy * dy > 160000.0:      # 400² 避免开方
                    continue
                g = geom.pad_pair_dist(pa, pb) - pa['exp_mil'] - pb['exp_mil']
                if g < bst[0]:
                    bst = (g, pa, pb)
        g, pa, pb = bst
        mg = _mm(g)
        sev = 'fail' if mg < C['mask_bridge_hard'] else ('warn' if mg < C['mask_bridge_min'] else 'info')
        F.append(Finding('mask_bridge', '阻焊桥宽度', 'dfm', sev, 'mask',
                         '%s.%s ↔ %s.%s 开窗间隙 %.3f mm%s' % (
                             pa.get('d', '?'), pa['num'], pb.get('d', '?'), pb['num'], mg,
                             '（<3mil 工厂会开通窗，无桥）' if mg < C['mask_bridge_hard'] else ''),
                         mg, C['mask_bridge_min'],
                         '(%s,%s)/(%s,%s)' % (pa['x'], pa['y'], pb['x'], pb['y']),
                         at=[[pa['x'], pa['y']], [pb['x'], pb['y']]]))

    # --- 丝印压焊盘 ---
    if silk_path and os.path.exists(silk_path):
        from .gparse import parse as gparse_parse
        segs, _ = gparse_parse(silk_path)
        ops = []
        for p in pads:
            if geom.nearest_side(p) == 2 or (p['hole'] and not p.get('metal')):
                continue
            w, h = geom.pad_dims(p)
            e = 2 * p['exp_mil']
            ops.append((p, (w + e) * geom.MIL, (h + e) * geom.MIL))
        hits = {}
        for (a, b, wm) in segs:
            r = wm / 2.0
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            n = max(1, int(L / SILK_SAMPLE_MM))
            for (p, ow, oh) in ops:
                cx, cy = p['x'] * geom.MIL, p['y'] * geom.MIL
                if abs(cx - a[0]) > 4 and abs(cx - b[0]) > 4 and abs(cy - a[1]) > 4 and abs(cy - b[1]) > 4:
                    continue
                ang = math.radians(p.get('rot') or 0)
                ca, sa = math.cos(-ang), math.sin(-ang)
                hw, hh = ow / 2.0, oh / 2.0
                for k in range(n + 1):
                    t = k / n
                    px, py = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                    dx, dy = px - cx, py - cy
                    lx, ly = dx * ca - dy * sa, dx * sa + dy * ca
                    qx, qy = max(abs(lx) - hw, 0.0), max(abs(ly) - hh, 0.0)
                    if math.hypot(qx, qy) < r:
                        # Gerber 坐标是 mm，内部统一 mil
                        hits['%s.%s' % (p.get('d', '?'), p['num'])] = (round(a[0] * geom.MM, 2),
                                                                     round(a[1] * geom.MM, 2))
                        break
        F.append(Finding('silk_on_pad', '丝印压焊盘', 'dfm',
                         'fail' if hits else 'info', 'silk',
                         '%d 段丝印中命中 %d 个焊盘开窗%s' % (len(segs), len(hits),
                                                    ('：' + ', '.join(sorted(hits)[:6])) if hits else ''),
                         None, None, '共 %d 处' % len(hits) if hits else '',
                         at=[[xy[0], xy[1]] for xy in hits.values()],
                         evidence=['来源 %s' % os.path.basename(silk_path)],
                         count=len(hits) or 1))
    return F
