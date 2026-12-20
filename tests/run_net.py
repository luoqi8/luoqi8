# -*- coding: utf-8 -*-
"""网络依赖审计：26 条规则（24 核心 + 2 可选）里到底谁在用网络名，以及对两个真问题的回归。

    python tests/run_net.py

审计结论（见 docs/evidence.md §17）：
  · 24 条核心规则里**只有 `pad_trace` 用网络名**（同网跳过）；其余 23 条不靠网络名判定，
    其中三条铺铜间距规则（pour_trace/pour_pad/pour_pour）用"0 距离 = 同网"的判据替代网络名；
    可选规则里 `trace_current` 按网络名取电流约束，`comp_height` 与网络无关。
  · `weak_nets`（"组太大 = 网络不可信，不能跳过同网"）原本不分数据源：EDA 私有
    导出带的是编辑器真网络名，GND 占 30%+ 焊盘很常见（case2 的 GND 已 24.8%），
    却被当"假网络"降级 → 同网过滤失效、同网走线被报成"焊盘到线边"。现只在
    `source == 'gerber'`（网络是几何反推的）时才启用。
  · Gerber 网络反推只按"端点落进焊盘 / 端点重合"并组，**经铺铜连通的铜**端点
    从不相接 → 同一网被拆成多组（case1：101 焊盘 55 组，EDA 真网 26 个）。
    现按**多边形接触**并组（线/焊盘/过孔与同一块铜皮距离 0 → 同组），55 → 44 组。
"""
import os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, fromgerber, geom, profiles

FAILS = []


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


def _pad(x, y, d='', net='', num='1', layer=1, w=20, h=20):
    return {'x': x, 'y': y, 'd': d, 'num': num, 'layer': layer,
            'pad': ['RECT', w, h, 0], 'hole': None, 'metal': True,
            'exp_mil': 0.0, 'rot': 0, 'net': net}


def main():
    caps = profiles.load('jlc-2l-1oz')[1]

    print('== 发现 1：weak_nets 只该对几何反推的网络生效（Gerber），不该降级 EDA 真网')
    # 20 个焊盘里 8 个 GND（40%），cap = max(6, 20*3//10) = 6 → GND > cap
    pads = [_pad(100 * i, 0, 'G%d' % i, 'GND') for i in range(8)]
    pads += [_pad(100 * i, 1000, 'R%d' % i, 'N%d' % i) for i in range(12)]
    # 一条 GND 走线与 0 号 GND 焊盘同网、边到边 4 mil（< 下限 5 mil）且不接触：
    # 焊盘 y∈[-10,10]，走线中心线 y=19、宽 10 → 边到边 19-10-5 = 4 mil = 0.1016 mm
    lines = [((0, 19), (100, 19), 10, 1, 'GND')]
    base = {'pads': pads, 'vias': [], 'lines': lines, 'out': (0, 0, 2000, 1200)}

    eda = dict(base)                       # 没有 source 字段 = EDA 私有导出
    Fed = [f for f in dfm.run(eda, caps) if f.rule_id == 'pad_trace']
    ok(not [f for f in Fed if f.severity in ('fail', 'warn')],
       'EDA 真网：GND 占 40%% 也不降级，同网走线被跳过（不报 fail/warn，这条 pair 不出结论）')

    ger = dict(base, source='gerber')       # Gerber 入口：网络是几何反推的
    Fge = [f for f in dfm.run(ger, caps) if f.rule_id == 'pad_trace']
    ok(Fge and Fge[0].severity == 'fail' and abs(Fge[0].measured - 0.1016) < 0.001,
       'Gerber 反推：组过大（40%>30%）判不可信 → 不跳过同网，量出 0.102 mm → FAIL（保守方向）')

    print('== 发现 2：Gerber 网络反推补上「经铺铜连通」（按多边形接触并组）')
    POUR = [(0, 0), (1000, 0), (1000, 1000), (0, 1000)]
    # 两颗焊盘在铜皮外，各有一条走线刺进铜皮：两条线只在铜皮上相遇
    p = [_pad(200, -80, 'A', 'X', '1'), _pad(700, -80, 'B', 'Y', '2')]
    l = [((200, -80), (200, 500), 10, 1, ''), ((700, -80), (700, 500), 10, 1, '')]
    pf = [{'poly': POUR, 'lay': 1, 'neg': False}]

    n0 = fromgerber._build_nets(p, [], l)
    ok(n0[('p', 0)] != n0[('p', 1)],
       '不带铺铜：两颗焊盘各是一组（端点不相接，跟旧版一致）')
    n1 = fromgerber._build_nets(p, [], l, pf)
    ok(n1[('p', 0)] == n1[('p', 1)] == n1[('l', 0)] == n1[('l', 1)],
       '带铺铜：两条线都压在铜皮上 → 按多边形接触并成同一组（焊盘 A/B 同网）')
    n_neg = fromgerber._build_nets(p, [], l, [{'poly': POUR, 'lay': 1, 'neg': True}])
    ok(n_neg[('p', 0)] != n_neg[('p', 1)], '负片铺铜（%LPC）不参与并组（那是挖空不是铜）')
    l2 = [((200, -80), (200, 500), 10, 2, ''), ((700, -80), (700, 500), 10, 2, '')]
    n_lay = fromgerber._build_nets(p, [], l2, pf)
    ok(n_lay[('p', 0)] != n_lay[('p', 1)], '跨层不算：线在第 2 层、铜皮在第 1 层')
    # 焊盘本身压在铜皮里（不是 anti-pad 情形）也算接触
    p3 = [_pad(300, 300, 'C', 'Z', '3'), _pad(600, 600, 'D', 'W', '4')]
    n3 = fromgerber._build_nets(p3, [], [], pf)
    ok(n3[('p', 0)] == n3[('p', 1)], '焊盘落在铜里（与多边形相触）也算同组')

    print('== 真数据：case1 Gerber 分组数与 pad_trace 不受惊')
    d, _notes = fromgerber.load_package(os.path.join(ROOT, 'cases', 'case1', 'gerber', 'Gerber.zip'))
    cnt = {}
    for q in d['pads']:
        cnt[q['net']] = cnt.get(q['net'], 0) + 1
    ok(len(cnt) == 44, 'case1 Gerber：101 焊盘并组后 44 组（并组前 55 组，EDA 真网 26 个）；实际 %d' % len(cnt))
    ok(max(cnt.values()) == 25, '最大组 25 个焊盘（EDA 的 GND 是 24 个）—— 经铺铜连通的同网并回来了')
    ok(max(cnt.values()) < max(6, 101 * 3 // 10) + 1,
       '最大组 %d ≤ weak 阈值 %d，没触发"组太大"降级' % (max(cnt.values()), max(6, 101 * 3 // 10)))
    F = [f for f in dfm.run(d, caps) if f.rule_id == 'pad_trace']
    ok(F and F[0].severity == 'info' and abs(F[0].measured - 0.1808) < 0.002,
       'pad_trace 仍为 INFO 0.1808 mm（与 EDA 侧 0.1796 一致，结论没被搅动）')

    print()
    if FAILS:
        print('网络审计：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('网络审计：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
