# -*- coding: utf-8 -*-
"""阻焊桥：窗口收缩版 vs 全组合版，必须逐位一致。

为什么要单独测这条：阻焊桥报的是"全部焊盘对里开窗间隙最小的那一对"。
优化用了两个界——外接圆下界、窗口随已知最优收缩。界的推导只要错一点，答案就会
悄悄变成"第二小的那一对"，而级别可能照样是 fail，报告上看不出任何异常。
所以必须有个裁判：全组合版本（`tools/bench.py:_mask_full`）逐对算一遍。

比的不只是数值，还有**是哪一对**（对象身份）：同时把对象名变了，报告里的
「P49 ↔ P96」就和人对不上了。

三块真板的焊盘 + 一批随机焊盘，逐个对：

    python tests/run_mask.py
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

import bench
from dfmkit import dfm, geom
from dfmkit.cli import load_data


def _check(pads, tag):
    g1, a1, b1 = dfm._mask_worst(pads)
    g2, a2, b2 = _mask_full(pads)
    ok = abs(g1 - g2) < 1e-12 and a1 is a2 and b1 is b2
    print('  %-14s 焊盘 %4d  窗口 %.6f  全组合 %.6f  %s'
          % (tag, len(pads), g1, g2, 'PASS' if ok else 'FAIL'))
    if not ok:
        print('     期望 (%.6f, %s ↔ %s)，实得 (%.6f, %s ↔ %s)'
              % (g2, _nm(a2), _nm(b2), g1, _nm(a1), _nm(b1)))
    return ok


def _nm(p):
    return '-' if p is None else p.get('num')


_mask_full = bench._mask_full


def _rand_pads(rng, n, span=1500.0):
    """随机焊盘：形状、旋转、开窗量、层都撒开，故意制造粘连和完全重合。

    要覆盖的边界：
      · 椭圆/圆（走 oval_core 分支）与矩形（走 pad_edges 分支）混合
      · 任意旋转（外接圆下界对旋转矩形是最松的界，最容易在这里出错）
      · 完全重合（距离 0，最容易触发相等比较）
      · 同一位置多个焊盘（贴片+插件叠在一起）
      · span 调小 = 极密布局，逼着"窗口随最优收缩"往极端走
    """
    pads = []
    for i in range(n):
        shape = rng.choice(['RECT', 'ELLIPSE', 'OVAL'])
        w = rng.choice([8, 12, 20, 40, 60, 120])
        h = rng.choice([8, 12, 20, 40, 60, 120])
        if rng.random() < 0.5:
            w, h = h, w
        cx, cy = span, span * 0.8
        pads.append(geom.normalize_pad({
            'num': 'R%d' % i,
            'x': rng.choice([rng.uniform(0, cx), rng.uniform(0, cx), cx / 5.0]),
            'y': rng.choice([rng.uniform(0, cy), rng.uniform(0, cy), cy / 5.0]),
            'pad': [shape, w, h],
            'rot': rng.choice([0, 0, 30, 45, 90, -90, rng.uniform(-180, 180)]),
            'layer': rng.choice([1, 2, 12]),
            'hole': None,
            'exp': {'topSolderMask': rng.choice([0, 2, 3, 4, 6, 10])},
            'net': '',
        }))
    return pads


def _lattice(rows, cols, pitch, w=12, exp=2):
    """规则栅格：间距均匀，用来当"背景板"。"""
    out = []
    for r in range(rows):
        for c in range(cols):
            out.append(geom.normalize_pad({
                'num': 'L%d_%d' % (r, c), 'x': c * pitch, 'y': r * pitch,
                'pad': ['RECT', w, w], 'rot': 0, 'layer': 1, 'hole': None,
                'exp': {'topSolderMask': exp}, 'net': ''}))
    return out


def _plant(pads, gap, w=12, exp=2):
    """在阵列最右端塞一对"开窗间隙恰好 = gap"的焊盘。

    这是最要命的方向：真正的最小值藏在最后面。窗口只要算错一点（把已知最优
    当成上界去裁，而不是当下界去跳），这一对就会被静默漏掉，而报告照样出。
    """
    base = max(p['x'] for p in pads) + 200.0
    d = w + 2 * exp + gap          # 中心距 = 两半个焊盘 + 两侧开窗 + 间隙
    for i, dx in enumerate((0.0, d)):
        pads.append(geom.normalize_pad({
            'num': 'T%d' % i, 'x': base + dx, 'y': 0.0,
            'pad': ['RECT', w, w], 'rot': 0, 'layer': 1, 'hole': None,
            'exp': {'topSolderMask': exp}, 'net': ''}))
    return pads


def main():
    ok = True
    print('\n阻焊桥实现等价性（窗口收缩 vs 全组合）：')
    for case in ('case1', 'case2', 'case3'):
        d = load_data(os.path.join(ROOT, 'cases', case, 'geometry'))
        ok = _check(d['pads'], case) and ok

    # 阵列到 3636 个焊盘：真板子不会这么密，但这条规则要经得起这种密度
    ok = _check(bench.tile(None, 6)['pads'], '6×6 阵列') and ok

    # 最小值藏在背景板最后面：窗口裁错就会漏。
    # 第 4、5 组是大开窗/大焊盘（exp=40、w=120）：真正那对的开窗间隙很小、
    # 但中心距被开窗撑到 90 mil 以上——窗口里少算一项就会把它跳过去，
    # 报出背景栅格的 24 mil。这是"窗口随最优收缩"最容易写错的地方，必须留着。
    for gap, w, exp in ((3.5, 12, 2), (0.5, 12, 2), (12.0, 12, 6),
                        (3.0, 12, 40), (3.0, 120, 40)):
        ok = _check(_plant(_lattice(30, 30, 40), gap, w=w, exp=exp),
                    '栅格+藏 %.1fmil' % gap) and ok

    rng = random.Random(20261214)
    for n in (2, 3, 5, 30, 200, 800):
        ok = _check(_rand_pads(rng, n), '随机 %d 个' % n) and ok
    # 极密：400 mil 以内全是候选，"窗口随最优收缩"这条最容易在这里露馅
    for n, span in ((60, 120.0), (200, 60.0), (400, 40.0)):
        ok = _check(_rand_pads(rng, n, span), '密集 %d 个/%.0fmil' % (n, span)) and ok

    # 两个面各只有一个焊盘：构不成桥，两边都该给出 None，不许崩
    lone = [geom.normalize_pad({'num': 'A', 'x': 0.0, 'y': 0.0,
                                'pad': ['RECT', 20, 20], 'rot': 0, 'layer': 1,
                                'hole': None, 'exp': {'topSolderMask': 2}, 'net': ''}),
            geom.normalize_pad({'num': 'B', 'x': 100.0, 'y': 0.0,
                                'pad': ['RECT', 20, 20], 'rot': 0, 'layer': 2,
                                'hole': None, 'exp': {'topSolderMask': 2}, 'net': ''})]
    ok = _check(lone, '每面一个') and ok

    print()
    print('全部通过' if ok else '存在失败项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
