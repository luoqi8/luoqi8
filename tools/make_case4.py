# -*- coding: utf-8 -*-
"""生成 cases/case4：「4 层综合合成板」——从真实 case2 几何变换而来（可复现）。

    python tools/make_case4.py && python run.py --case case4 --out out/case4

相对 case2 做了什么（全部是"结构变换 + 定点注入"，不假称是真板）：
  1. 2×2 拼合：94.2×94.4 mm → ~193.5×193.8 mm、920 焊盘、256 器件（位号加 @ixiy）；
  2. 4 层：把同一批线段复制到内层 3/4，另在内层加一条 3 mil 细线（trace_width 4L 档 0.09 mm）；
  3. 注入 comp_overlap：R20 整体左移 76 mil 压进 R4（重叠 37.5% → FAIL），
     跟着它的走线端点一起挪（否则等于偷偷剪线）；
  4. 注入 comp_mount_clear：新增 Ø2.2 mm 无铜安装孔 MH1 落在 U3 本体里（→ FAIL）；
  5. drc.json 写成空（合成板没有跑 EDA 原生 DRC，不是"DRC 通过"，expected.json 里注明）。

不改的：case2 原有的 6 条规则结论（线宽/间距/阻焊桥等）按 4 层档重算后写进 expected.json。
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, profiles   # noqa: E402
from dfmkit.cli import load_data   # noqa: E402

SRC = os.path.join(ROOT, 'cases', 'case2', 'geometry')
DST = os.path.join(ROOT, 'cases', 'case4', 'geometry')
K = 2
GAP = 600.0          # 副本间距 600 mil（约 15 mm）：排版上看得清，也远大于任何规则下限


def _bf_value(path):
    with io.open(path, encoding='utf-8') as f:
        return json.load(f)['value']


def _shift_outline(poly, dx, dy):
    """把 board_final 的 outline polygon（L/ARC 记号串）整体平移，展平成 'L' 折线。

    out bbox 取自 outline：圆弧按 4 点采样（与 geom.outline_bbox 同一做法），
    平移后 bbox 与原板等宽等高——各副本的"到板边"距离因此与单板一致。
    """
    import math
    pts = [(float(poly[0]), float(poly[1]))]
    x, y = pts[0]
    i = 2
    while i < len(poly):
        t = poly[i]
        if t == 'L':
            i += 1
            while i + 1 < len(poly) and not isinstance(poly[i], str):
                x, y = float(poly[i]), float(poly[i + 1])
                pts.append((x, y))
                i += 2
        elif t == 'ARC':
            ex, ey = float(poly[i + 2]), float(poly[i + 3])
            for k in range(1, 5):
                pts.append((x + (ex - x) * k / 4.0, y + (ey - y) * k / 4.0))
            x, y = ex, ey
            i += 4
        else:
            i += 1
    out = []
    for j, (px, py) in enumerate(pts):
        out += [round(px + dx, 4), round(py + dy, 4)]
        if j:
            out.append('L')
    # 写成 [x0,y0,'L',x1,y1,'L',...] 或者简单点：首点 + L + 余点
    flat = [round(pts[0][0] + dx, 4), round(pts[0][1] + dy, 4)]
    for px, py in pts[1:]:
        flat += ['L', round(px + dx, 4), round(py + dy, 4)]
    return flat


def main():
    os.makedirs(DST, exist_ok=True)
    base = load_data(SRC)
    bf = _bf_value(os.path.join(SRC, 'board_final.json'))
    mask = json.load(io.open(os.path.join(SRC, 'mask_pads.json'), encoding='utf-8'))
    vias = json.load(io.open(os.path.join(SRC, 'vias_detail.json'), encoding='utf-8'))

    pads = [dict(p) for p in mask]
    byref = {}
    for p in pads:
        byref.setdefault((p.get('d') or ''), []).append(p)

    # ---- 注入 1：R20 左移 76 mil 压进 R4 ----
    dx_move = -76.0
    r20 = [p for p in pads if (p.get('d') or '') == 'R20']
    assert len(r20) == 2, 'case2 的 R20 应有 2 个焊盘'
    bbox = (min(p['x'] for p in r20) - 29.0, min(p['y'] for p in r20) - 29.0,
            max(p['x'] for p in r20) + 29.0, max(p['y'] for p in r20) + 29.0)
    for p in r20:
        p['x'] = round(p['x'] + dx_move, 3)
    # 跟着挪走线端点（端点落在 R20 焊盘包围盒里的）
    for l in bf['lines']:
        for kx, ky in (('x1', 'y1'), ('x2', 'y2')):
            if bbox[0] <= l[kx] <= bbox[2] and bbox[1] <= l[ky] <= bbox[3]:
                l[kx] = round(l[kx] + dx_move, 3)

    # ---- 注入 2：Ø2.2 mm 无铜安装孔 MH1 落在 U3 本体内部 ----
    u3 = [p for p in pads if (p.get('d') or '') == 'U3']
    mx, my = (min(p['x'] for p in u3) + max(p['x'] for p in u3)) / 2.0, \
             (min(p['y'] for p in u3) + max(p['y'] for p in u3)) / 2.0
    pads.append({
        'id': 'deadbeef00000001', 'd': 'MH1', 'num': 'MH1', 'layer': 12,
        'x': round(mx, 2), 'y': round(my, 2), 'rot': 0,
        'pad': ['ELLIPSE', 86.6, 86.6], 'hole': ['ROUND', 86.6],
        'net': '', 'metal': False,
        'exp': {'topSolderMask': 2, 'bottomSolderMask': 2, 'topPasteMask': 0, 'bottomPasteMask': 0},
        'exp_mil': 2.0,
    })

    # ---- 4 层：把走线复制到内层 3/4，并在内层 3 上加一条 3 mil 细线 ----
    src_lines = [dict(l) for l in bf['lines']]
    lines = list(src_lines)
    for lay in (3, 4):
        for l in src_lines:
            q = dict(l)
            q['layer'] = lay
            lines.append(q)
    # 3 mil 细线放在内层 3 的空旷区（板中上部）
    lines.append({'net': 'INNER_THIN', 'layer': 3, 'w': 3,
                  'x1': 1500.0, 'y1': 2050.0, 'x2': 1700.0, 'y2': 2050.0})

    # ---- 2×2 拼合（原点归零 + 位号后缀） ----
    x0, y0, x1, y1 = base['out']
    w, h = x1 - x0, y1 - y0
    W = K * w + (K - 1) * GAP
    H = K * h + (K - 1) * GAP

    out_pads, out_vias, out_lines = [], [], []
    for ix in range(K):
        for iy in range(K):
            dx = ix * (w + GAP) - x0
            dy = iy * (h + GAP) - y0
            tag = '@%d%d' % (ix, iy)
            for p in pads:
                q = dict(p)
                q['x'] = round(q['x'] + dx, 3)
                q['y'] = round(q['y'] + dy, 3)
                if q.get('d'):
                    q['d'] = q['d'] + tag
                out_pads.append(q)
            for v in vias:
                q = dict(v)
                q['x'] = round(q['x'] + dx, 3)
                q['y'] = round(q['y'] + dy, 3)
                out_vias.append(q)
            for l in lines:
                q = dict(l)
                q['x1'] = round(q['x1'] + dx, 3)
                q['y1'] = round(q['y1'] + dy, 3)
                q['x2'] = round(q['x2'] + dx, 3)
                q['y2'] = round(q['y2'] + dy, 3)
                out_lines.append(q)

    # outline：整块阵列的外框矩形（load_data 的 out 只取 outline[0]，所以它必须是整体框）
    # 各副本的圆角框会放在后面供渲染（outline_bbox 不受影响：只读 outline[0]）
    poly0 = bf['outline'][0]['polygon']
    outline = [{'polygon': [0.0, 0.0, 'L', 0.0, round(H, 3), round(W, 3),
                           round(H, 3), round(W, 3), 0.0, 0.0, 0.0]}]
    for ix in range(K):
        for iy in range(K):
            dx = ix * (w + GAP) - x0
            dy = iy * (h + GAP) - y0
            outline.append({'polygon': _shift_outline(poly0, dx, dy)})

    # board_final：pads 给 dz 映射（x,y→d）；lines/vias/outline 给几何
    bf_pads = []
    for p in out_pads:
        bf_pads.append({'d': p.get('d') or '', 'num': p.get('num') or '',
                        'net': p.get('net') or '', 'layer': p.get('layer') or 12,
                        'x': p['x'], 'y': p['y'], 'rot': p.get('rot') or 0,
                        'pad': p['pad'], 'hole': p.get('hole')})
    value = {'pads': bf_pads, 'comps': [], 'lines': out_lines, 'vias': out_vias,
             'outline': outline}
    io.open(os.path.join(DST, 'board_final.json'), 'w', encoding='utf-8', newline='').write(
        json.dumps({'ok': True, 'value': value, 'logs': [], 'durationMs': 0},
                   ensure_ascii=False))
    io.open(os.path.join(DST, 'mask_pads.json'), 'w', encoding='utf-8', newline='').write(
        json.dumps(out_pads, ensure_ascii=False))
    io.open(os.path.join(DST, 'vias_detail.json'), 'w', encoding='utf-8', newline='').write(
        json.dumps(out_vias, ensure_ascii=False))

    # drc.json：合成板未跑 EDA DRC —— 空结果，expected.json 里写明不是"DRC 通过"
    drc_path = os.path.join(ROOT, 'cases', 'case4', 'drc.json')
    io.open(drc_path, 'w', encoding='utf-8', newline='').write(
        json.dumps({'state': 'passed', 'totalCount': 0, 'violations': []}))

    # ---- 跑一遍 4 层档，打印结论（expected.json 手工核对后写） ----
    data = load_data(DST)
    pmeta, caps = profiles.load('jlc-4l-1oz')
    F = dfm.run(data, caps, None)
    print('pads %d vias %d lines %d  out %s' % (len(data['pads']), len(data['vias']),
                                                len(data['lines']), tuple(round(v, 1) for v in data['out'])))
    for f in sorted(F, key=lambda x: (x.severity, x.rule_id)):
        if f.severity in ('fail', 'warn'):
            print('  %-4s %-22s %s' % (f.severity, f.rule_id, (f.detail or '')[:90]))
    print('  -- info scope:', [f.rule_id for f in F if f.rule_id.endswith('_scope')])


if __name__ == '__main__':
    main()
