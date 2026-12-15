# -*- coding: utf-8 -*-
"""规模与误报压测（CI 版）：平铺到 4×4 后，规则集与实测值必须与单板逐位一致。

    python tests/run_scale.py

为什么要这个不变量：规模一大，最怕的不是慢，而是**相邻副本之间的铜互相"看见"**——
器件间距串门、焊盘到线边跨副本、边界规则把内层副本也当板边。这些都是"规模上去了
才冒出来的假阳性"。平铺的 16 份完全相同、间隔 200 mil、位号带副本后缀：
每一对副本之间的最近距离都远大于任何规则下限，所以**任何**一条规则的实测最小值
都必须与单板一模一样——小了就是跨副本误判，多了/少了规则就是漏检或误报。

（计时与对照全遍历见 `tools/bench.py`；这里只断言判定不变量，CI 里不压时间。）
"""
import copy, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dfmkit import dfm, profiles
from dfmkit.cli import load_data

FAILS = []


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


def tile(base, k, layers=2, unique_refs=True):
    """把一块板平铺 k×k（间距 200 mil）。位号加 @ixiy 后缀：副本是不同器件。"""
    x0, y0 = base['out'][0], base['out'][1]
    w = base['out'][2] - x0
    h = base['out'][3] - y0
    gap = 200.0
    pads, vias, lines = [], [], []
    for ix in range(k):
        for iy in range(k):
            # 归零：board_final 的外框原点不一定是 0（case2 是 -7.07/0.106），
            # 不平移的话副本会比整体围框偏出去，comp_edge/edge_copper 会被切边。
            dx, dy = ix * (w + gap) - x0, iy * (h + gap) - y0
            for p in base['pads']:
                o = copy.deepcopy(p)
                o['x'] += dx
                o['y'] += dy
                if unique_refs:
                    if o.get('d'):
                        o['d'] = '%s@%d%d' % (o['d'], ix, iy)
                else:
                    o['d'] = ''      # 与 bench._shift 同款：抹位号，只考几何/孔口径
                pads.append(o)
            for v in base['vias']:
                o = copy.deepcopy(v)
                o['x'] += dx
                o['y'] += dy
                vias.append(o)
            for l in base['lines']:
                a, b = l[0], l[1]
                lines.append(((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)) + tuple(l[2:]))
    if layers > 2:
        extra = []
        for lay in range(3, layers + 1):
            for (a, b, ww, _l, net) in lines:
                extra.append((a, b, ww, lay, net))
        lines = lines + extra
    d = dict(base)
    d['pads'], d['vias'], d['lines'] = pads, vias, lines
    d['out'] = (0.0, 0.0, k * w + (k - 1) * gap, k * h + (k - 1) * gap)
    d['outline'] = [{'polygon': [0, 0, 'L', 0, d['out'][3], d['out'][2], d['out'][3],
                                 d['out'][2], 0, 0, 0]}]
    return d


def _hot(F):
    """fail/warn 规则 → 实测值（没有实测的记 None）。"""
    return {f.rule_id: (None if f.measured is None else round(f.measured, 6))
            for f in F if f.severity in ('fail', 'warn')}


def main():
    caps = profiles.load('jlc-2l-1oz')[1]
    base = load_data(os.path.join(ROOT, 'cases', 'case1', 'geometry'))
    s1 = _hot(dfm.run(base, caps))
    ok(len(s1) == 9, 'case1 单板（不传丝印）：%d 条 fail/warn 规则' % len(s1))

    print('== 平铺 4×4（1616 焊盘）：规则集与实测值必须与单板逐位一致')
    big = tile(base, 4)
    ok(len(big['pads']) == 1616, '4×4 → 1616 焊盘（101×16）')
    s4 = _hot(dfm.run(big, caps))
    ok(set(s4) == set(s1),
       '规则集不变（没有新规则在规模上冒出来）：多 %s / 少 %s'
       % (sorted(set(s4) - set(s1)), sorted(set(s1) - set(s4))))
    diff = {r: (s1[r], s4[r]) for r in s1 if r in s4 and s1[r] != s4[r]}
    ok(not diff, '九条规则的实测最小值与单板完全相同（逐位）；不一致：%s' % diff)

    print('== case2（94×94 mm 大板，外框原点不为 0）平铺 4×4（3680 焊盘）：同样逐位一致')
    b2 = load_data(os.path.join(ROOT, 'cases', 'case2', 'geometry'))
    s1b = _hot(dfm.run(b2, caps))
    big2 = tile(b2, 4)
    ok(len(big2['pads']) == 3680, 'case2 4×4 → 3680 焊盘（230×16）')
    s4b = _hot(dfm.run(big2, caps))
    ok(set(s4b) == set(s1b), 'case2 规则集不变（多 %s / 少 %s）'
       % (sorted(set(s4b) - set(s1b)), sorted(set(s1b) - set(s4b))))
    ok(all(s1b[r] == s4b.get(r) for r in s1b),
       'case2 六条规则的实测最小值与单板逐位相同：%s'
       % {r: (s1b[r], s4b.get(r)) for r in s1b if s1b[r] != s4b.get(r)})

    print('== case4（4 层合成板）清位号后 4×4（14784 焊盘）：规则集与实测逐位一致')
    # 与 bench 同夹具（_shift 抹位号）：只考几何/孔/铺铜口径；请求从 4×4 的 1.05 s 锁回
    # 线性附近（1×1 0.06 s × 16 ≈ 0.96 s），逐位一致断言防止"加速把结论改坏"。
    base4 = load_data(os.path.join(ROOT, 'cases', 'case4', 'geometry'))
    caps4 = profiles.load('jlc-4l-1oz')[1]          # case4 是 4 层板：按 4 层档判
    s1c = _hot(dfm.run(tile(base4, 1, unique_refs=False), caps4))
    ok(len(s1c) == 2, 'case4 清位号单板：%d 条 fail/warn 规则（trace_width / mask_bridge）' % len(s1c))
    big4 = tile(base4, 4, unique_refs=False)      # case4 自带内层，无须再 layers=4
    ok(len(big4['pads']) == 924 * 16 and len(big4['lines']) == 5224 * 16,
       'case4 4×4 → %d 焊盘 / %d 线段' % (len(big4['pads']), len(big4['lines'])))
    s4c = _hot(dfm.run(big4, caps4))
    ok(set(s4c) == set(s1c), 'case4 4×4 规则集不变（多 %s / 少 %s）'
       % (sorted(set(s4c) - set(s1c)), sorted(set(s1c) - set(s4c))))
    ok(all(s1c[r] == s4c.get(r) for r in s1c),
       'case4 4×4 两条规则实测最小值与单板逐位相同（孔/走线/铜口径没漂）：%s'
       % {r: (s1c[r], s4c.get(r)) for r in s1c if s1c[r] != s4c.get(r)})

    print('== case4 带位号 4×4（4096 器件）：器件对扫描后规则集与实测仍逐位=单板')
    # 锁住 comp_gap / comp_overlap / tht_smd_gap 的 x 开窗扫描：并列取对、where 方向、
    # 三处剪枝边界都不能把最差那对换掉。此前同类带位号 4×4 要 12.9 s（O(C²)），现 ~1.3 s。
    s1r = _hot(dfm.run(tile(base4, 1, unique_refs=True), caps4))
    ok(len(s1r) == 7, 'case4 带位号单板：%d 条 fail/warn 规则' % len(s1r))
    bigr = tile(base4, 4, unique_refs=True)
    ok(len(dfm._comps(bigr['pads'])) == 4096, '4×4 带位号 → 4096 个器件（256×16）')
    s4r = _hot(dfm.run(bigr, caps4))
    ok(set(s4r) == set(s1r), '带位号 4×4 规则集不变（多 %s / 少 %s）'
       % (sorted(set(s4r) - set(s1r)), sorted(set(s1r) - set(s4r))))
    ok(all(s1r[r] == s4r.get(r) for r in s1r),
       '带位号 4×4 七条规则实测值与单板逐位相同：%s'
       % {r: (s1r[r], s4r.get(r)) for r in s1r if s1r[r] != s4r.get(r)})

    print('== 多层：2×2 + 内层复制（4 层）不报错，内层口径正常')
    b3 = load_data(os.path.join(ROOT, 'cases', 'case3', 'geometry'))
    d4 = tile(b3, 2, layers=4)
    F4 = dfm.run(d4, caps)
    sc = [f for f in F4 if f.rule_id == 'inner_scope']
    ok(sc and '2 个内层' in sc[0].detail, 'inner_scope 报出 2 个内层：%s'
       % (sc[0].detail[:40] if sc else '-'))
    ok(len(dfm.inner_layers(d4)) == 2, 'inner_layers 识别 layers 3/4')
    # 内层只是复制，线宽结论不变（最细仍 3 mil）
    tw = [f for f in F4 if f.rule_id == 'trace_width']
    ok(tw and abs(tw[0].measured - 0.0762) < 1e-6, '内层复制后最细线宽仍 0.076 mm（不漂）')

    print()
    if FAILS:
        print('规模/误报：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('规模/误报：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
