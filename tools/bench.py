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
    return o


def tile(base, k):
    """把 data 复制成 k×k 阵列，间距留 200 mil 避免相邻副本贴在板边。"""
    if base is None:
        base = load_data(_CASE)
    w = base['out'][2] - base['out'][0]
    h = base['out'][3] - base['out'][1]
    gap = 200.0
    pads, vias, lines = [], [], []
    for ix in range(k):
        for iy in range(k):
            dx = ix * (w + gap)
            dy = iy * (h + gap)
            pads += [_shift(p, dx, dy) for p in base['pads']]
            vias += [_shift(p, dx, dy) for p in base['vias']]
            lines += [_shift(p, dx, dy) for p in base['lines']]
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


def measure(data, caps):
    t0 = time.time()
    dfm.run(data, caps, silk_path=None)   # 不传丝印：各副本共享一份丝印，坐标对不上
    return time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sizes', default='1,2,3,4,6')
    ap.add_argument('--naive', action='store_true', help='加测全遍历对照组')
    ap.add_argument('--naive-max', type=int, default=4, help='对照组最大边长')
    ap.add_argument('--gerber', action='store_true',
                    help='用 Gerber 通用入口的数据做基准（线段是原始短段，数量约 18 倍）')
    a = ap.parse_args()
    sizes = [int(s) for s in a.sizes.split(',') if s.strip()]

    pmeta, caps = profiles.load('jlc-2l-1oz')
    base = None
    src = 'EDA 导出'
    if a.gerber:
        from dfmkit import fromgerber
        gp = os.path.join(ROOT, 'cases', 'case3', 'gerber', 'Gerber.zip')
        base, _ = fromgerber.load_package(gp)
        src = 'Gerber 通用入口'
    print('配置：%s   数据来源：%s   机器：%s' % (pmeta.get('name', 'jlc-2l-1oz'), src, sys.platform))
    print()
    hdr = '%-6s %7s %7s %9s %9s %8s' % ('阵列', '焊盘', '线段', '全程(s)', '全遍历(s)', '加速比')
    print(hdr)
    print('-' * len(hdr.encode('gbk', 'replace')))
    rows = []
    real_grid = dfm._PadGrid
    for k in sizes:
        d = tile(base, k)
        t_fast = measure(d, caps)
        t_slow = None
        if a.naive and k <= a.naive_max:
            dfm._PadGrid = _FullScan
            try:
                t_slow = measure(d, caps)
            finally:
                dfm._PadGrid = real_grid
        rows.append((k, len(d['pads']), len(d['lines']), t_fast, t_slow))
        print('%-6s %7d %7d %9.2f %9s %8s' % (
            '%d×%d' % (k, k), len(d['pads']), len(d['lines']), t_fast,
            '-' if t_slow is None else '%.2f' % t_slow,
            '-' if t_slow is None else '%.1f×' % (t_slow / t_fast)))
    print()

    # 单副本耗时作为基准，看增长阶数
    if rows:
        k0, n0, _, t0, _ = rows[0]
        print('规模增长（以 %d×%d 为 1×）：' % (k0, k0))
        for r in rows:
            print('  %-5s 焊盘 %4.1f×  耗时 %6.1f×' % (
                '%d×%d' % (r[0], r[0]), r[1] / float(n0), r[3] / t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
