# -*- coding: utf-8 -*-
"""规模性能基准：把 case3 的几何铺成 k×k 份，测几何检查耗时。

为什么需要它：DFM 里有一批 O(焊盘×走线) / O(焊盘²) 的间距判定，板子一大就爆。
这个脚本给出可复现的曲线，同时用 --naive 跑优化前的全遍历版本做对照——
同一份代码、两条路径，避免"换机器所以快了"这种自欺。

用法：
    python tools/bench.py                 # 只测当前实现
    python tools/bench.py --naive         # 加测全遍历对照组（慢，仅供留档）
    python tools/bench.py --sizes 1,2,3,4
"""
import sys
import os
import time
import copy
import argparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, profiles
from dfmkit.cli import load_data
from dfmkit import geom


_CASE = os.path.join(ROOT, 'cases', 'case3', 'geometry')


def _shift(obj, dx, dy):
    """把一条几何记录（焊盘/过孔/线段）整体平移。

    线段是 5 元组 (a, b, w, layer, net)，焊盘/过孔是 dict。
    """
    if isinstance(obj, tuple):
        a, b = obj[0], obj[1]
        return ((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)) + tuple(obj[2:])
    o = copy.deepcopy(obj)
    o['x'] = o.get('x', 0) + dx
    o['y'] = o.get('y', 0) + dy
    # 阵列里的副本不是"同一个器件"：位号不去掉的话，36 份 R4 会被聚成一个
    # 横跨整块阵列的包围盒，器件间距算成 0、到板边算成大负数。这里直接抹掉位号，
    # 让这份夹具只考几何（间距/线宽/板边/阻焊），贴装那几条按"没有位号"跳过。
    # 只动焊盘：过孔的 'd' 是孔径，抹了会把规则算崩（TypeError: str - float）。
    if 'pad' in o:
        o['d'] = ''
    return o


def tile(base, k, layers=2):
    """把 data 复制成 k×k 阵列，间距留 200 mil 避免相邻副本贴在板边。

    layers > 2 时把同一批线段复制到内层（3..layers）：模拟多层板内层铜的规则负载
    （内层线同样过线宽/铜到板边，内层口径走 inner_layers，不改任何判定路径）。
    """
    if base is None:
        base = load_data(_CASE)
    x0, y0 = base['out'][0], base['out'][1]
    w = base['out'][2] - x0
    h = base['out'][3] - y0
    gap = 200.0
    pads, vias, lines = [], [], []
    for ix in range(k):
        for iy in range(k):
            dx = ix * (w + gap) - x0
            dy = iy * (h + gap) - y0
            pads += [_shift(p, dx, dy) for p in base['pads']]
            vias += [_shift(p, dx, dy) for p in base['vias']]
            lines += [_shift(p, dx, dy) for p in base['lines']]
    if layers and layers > 2:
        extra = []
        for lay in range(3, layers + 1):
            for (a, b, w, _l, net) in lines:      # 平铺后的全部线段（含各副本）
                extra.append((a, b, w, lay, net))
        lines = lines + extra
    d = dict(base)
    d['pads'], d['vias'], d['lines'] = pads, vias, lines
    # 外框覆盖整个阵列，让 edge_copper 的语义仍然成立
    d['out'] = (0.0, 0.0, k * w + (k - 1) * gap, k * h + (k - 1) * gap)
    d['outline'] = [{'polygon': [0, 0, 'L', 0, d['out'][3], d['out'][2], d['out'][3],
                                d['out'][2], 0, 0, 0]}]
    return d


class _FullScan(object):
    """优化前的行为：任何查询都返回全部焊盘（等价于全遍历）。"""

    def __init__(self, pads, cell=0.0):
        self.pads = pads

    def near(self, *a):
        return iter(self.pads)


def _mask_full(pads):
    """优化前的阻焊桥写法：焊盘两两全组合，只做 400 mil 的 hypot 预筛。

    现在 dfm._mask_worst 换成了"分面 + 按 x 排序 + 窗口随最优收缩"。
    保留这份全组合版本，好让 --naive 能拿同一块板、同一份代码做 A/B，
    而不是靠"以前测过 1.1 秒"这种口头记录。
    """
    bst = (1e9, None, None)
    px = [(p, p['x'], p['y'], geom.nearest_side(p)) for p in pads]
    for i in range(len(px)):
        pa, pax, pay, paside = px[i]
        for j in range(i + 1, len(px)):
            pb, pbx, pby, pbside = px[j]
            if paside != pbside:
                continue
            dx, dy = pax - pbx, pay - pby
            if dx * dx + dy * dy > 160000.0:
                continue
            g = geom.pad_pair_dist(pa, pb) - pa['exp_mil'] - pb['exp_mil']
            if g < bst[0]:
                bst = (g, pa, pb)
    return bst[0], bst[1], bst[2]


def _sig(findings):
    """判定签名：把结果压成可比的一串，用来验证优化没改判定。"""
    return [(f.rule_id, f.severity,
             None if f.measured is None else round(f.measured, 9),
             f.where, f.detail) for f in findings]


def measure(data, caps):
    t0 = time.time()
    fs = dfm.run(data, caps, silk_path=None)   # 不传丝印：各副本共享一份丝印，坐标对不上
    return time.time() - t0, _sig(fs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sizes', default='1,2,3,4,6')
    ap.add_argument('--naive', action='store_true', help='加测全遍历对照组')
    ap.add_argument('--naive-max', type=int, default=4, help='对照组最大边长')
    ap.add_argument('--mask', action='store_true',
                    help='单独测阻焊桥（窗口收缩 vs 全组合），两条路的结果必须逐位相同')
    ap.add_argument('--gerber', action='store_true',
                    help='用 Gerber 通用入口的数据做基准（线段是原始短段，数量约 18 倍）')
    ap.add_argument('--layers', type=int, default=2,
                    help='把线段复制到内层模拟多层板（3=4 层，4=6 层…；默认 2 层）')
    ap.add_argument('--case', default='case3',
                    help='压测底板：case1（好板）/case2（94×94 大板）/case3（反例板，默认）/case4（4 层合成板）')
    ap.add_argument('--profile', default=None,
                    help='工艺档案（默认：底板有内层用 jlc-4l-1oz，否则 jlc-2l-1oz）')
    a = ap.parse_args()
    sizes = [int(s) for s in a.sizes.split(',') if s.strip()]

    base_case = os.path.join(ROOT, 'cases', a.case, 'geometry')
    base = None
    src = 'EDA 导出'
    if a.gerber:
        from dfmkit import fromgerber
        gp = os.path.join(ROOT, 'cases', 'case3', 'gerber', 'Gerber.zip')
        base, _ = fromgerber.load_package(gp)
        src = 'Gerber 通用入口'
    base = base or load_data(base_case)
    # 底板自带内层（case4 是 4 层）就自动用 4 层档；否则按参数用 2 层档
    prof_id = a.profile or ('jlc-4l-1oz' if dfm.inner_layers(base) else 'jlc-2l-1oz')
    pmeta, caps = profiles.load(prof_id)
    lay_note = '；%d 层（内层复制）' % a.layers if a.layers > 2 else ''
    print('配置：%s   数据来源：%s（%s%s）   机器：%s'
          % (pmeta.get('name', 'jlc-2l-1oz'), src, a.case, lay_note, sys.platform))
    print()
    print('%-6s %7s %7s %9s %9s %8s %6s' % ('阵列', '焊盘', '线段', '全程(s)', '全遍历(s)', '加速比', '判定'))
    print('-' * 62)
    rows = []
    real_grid = dfm._PadGrid
    bad = 0
    for k in sizes:
        d = tile(base, k, a.layers)
        t_fast, sig_fast = measure(d, caps)
        t_slow = None
        verdict = '-'
        if a.naive and k <= a.naive_max:
            # 退回优化前：网格查询换成"返回全部焊盘"（等价全遍历）
            dfm._PadGrid = _FullScan
            try:
                t_slow, sig_slow = measure(d, caps)
            finally:
                dfm._PadGrid = real_grid
            verdict = '一致' if sig_fast == sig_slow else '不一致'
            if sig_fast != sig_slow:
                bad += 1
                for x, y in zip(sig_fast, sig_slow):
                    if x != y:
                        print('    %s: 快 %s / 慢 %s' % (x[0], x[2], y[2]))
        rows.append((k, len(d['pads']), len(d['lines']), t_fast, t_slow))
        print('%-6s %7d %7d %9.2f %9s %8s %6s' % (
            '%d×%d' % (k, k), len(d['pads']), len(d['lines']), t_fast,
            '-' if t_slow is None else '%.2f' % t_slow,
            '-' if t_slow is None else '%.1f×' % (t_slow / t_fast), verdict))
    print()

    # 单副本耗时作为基准，看增长阶数
    if rows:
        k0, n0, _, t0, _ = rows[0]
        print('规模增长（以 %d×%d 为 1×）：' % (k0, k0))
        for r in rows:
            print('  %-5s 焊盘 %4.1f×  耗时 %6.1f×' % (
                '%d×%d' % (r[0], r[0]), r[1] / float(n0), r[3] / t0))
        print()

    # 阻焊桥单独计时：全程耗时里它只占一块，混在"全程"里看不出这条规则的账。
    # 同一份焊盘数据跑两遍——窗口收缩 vs 全组合——顺便验证结果逐位相同。
    if a.mask:
        print('阻焊桥单规则（同一份焊盘，只换这一条的实现）：')
        hdr2 = '%-6s %7s %11s %11s %8s %6s' % ('阵列', '焊盘', '窗口收缩(s)', '全组合(s)', '加速比', '判定')
        print(hdr2)
        print('-' * len(hdr2.encode('gbk', 'replace')))
        for k in sizes:
            pads = tile(base, k)['pads']
            t0 = time.time()
            g1, a1, b1 = dfm._mask_worst(pads)
            t1 = time.time() - t0
            t0 = time.time()
            g2, a2, b2 = _mask_full(pads)
            t2 = time.time() - t0
            same = (abs(g1 - g2) < 1e-12 and a1 is a2 and b1 is b2)
            if not same:
                bad += 1
            print('%-6s %7d %11.3f %11.3f %8s %6s' % (
                '%d×%d' % (k, k), len(pads), t1, t2,
                '%.1f×' % (t2 / t1) if t1 > 1e-9 else '-', '一致' if same else '不一致'))
        print()

    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
