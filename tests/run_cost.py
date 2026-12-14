# -*- coding: utf-8 -*-
"""P3 回归：成本粗估（拼板 / 模型刻度 / 敏感项）+ 2D 结构检查（本体重叠 / 安装孔让位）。

    python tests/run_cost.py

两类断言都盯"结论能不能站住"，不是"函数跑没跑通"：
  · 成本：同几何下四层 > 双层、小孔 > 标准孔、细线 > 常规线；小板必须被起步价托底；
    拼板数要与手算一致（200×150 面板、工艺边 5、间距 2）。
  · 2D 结构：同面重叠到 1/4 以上必须 fail、轻叠 warn、跨面重叠**不许** fail
    （一面一颗是合法双面布局）；安装孔压住本体 fail、螺柱头空间不足 warn。
"""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import cost, dfm, pipeline, profiles
from dfmkit.core import Report, Finding

FAILS = []


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


# ---------- 合成几何 ----------

def _pad(x, y, d, num, layer=1, w=40, h=40, hole=None, metal=True, net=''):
    return {'x': x, 'y': y, 'd': d, 'num': num, 'layer': layer,
            'pad': ['RECT', w, h, 0], 'hole': hole, 'metal': metal,
            # 阻焊开窗扩展：0 = 按焊盘（阻焊桥那条规则要读，缺了直接 KeyError）
            'exp_mil': 0.0, 'rot': 0, 'net': net}


def _data(pads, lines=(), vias=(), out=(0, 0, 2000, 2000)):
    return {'pads': list(pads), 'lines': list(lines), 'vias': list(vias), 'out': out}


def _caps():
    return profiles.load('jlc-2l-1oz')[1]


def _by(F, rule):
    return [f for f in F if f.rule_id == rule]


def main():
    print('== 成本：拼板利用率与手算一致')
    cfg = cost.load()[1]
    pn = cost.panel(41.9, 34.3, cfg)
    # 200×150 面板扣 5mm 工艺边 → 190×140；41.9×34.3 转 90° 后 34.3×41.9：
    # 列 floor((190+2)/(34.3+2)) = 5，行 floor((140+2)/(41.9+2)) = 3 → 15 片
    ok((pn['n'], pn['cols'], pn['rows'], pn['rot']) == (15, 5, 3, 90),
       '41.9×34.3 板在 200×150 面板排 15 片（5×3，转 90°）')
    ok(abs(pn['util'] - 15 * 41.9 * 34.3 / (190 * 140)) < 1e-9, '利用率 = 净面积占比')
    big = cost.panel(94.2, 94.4, cfg)
    ok(big['n'] == 1, '94.2×94.4 板在 200×150 面板只排得下 1 片')
    ok(cost.panel(300, 400, cfg)['fits'] is False, '超面板尺寸时明说排不下（不返回 0 利用率）')

    print('== 成本：模型刻度（同几何换条件必须单调）')
    d = _data([_pad(0, 0, 'R1', '1'), _pad(200, 0, 'R1', '2')],
              vias=[{'x': 500, 'y': 500, 'd': 24, 'hole': 12}],
              lines=[((0, 500), (1000, 500), 20, 1)])
    c2 = cost.estimate(d)
    ok(c2['layers'] == 2, '没内层 → 2 层')
    ok(c2['unit']['mid'] >= c2['parts']['floor'],
       '单片不低于起步价（托底生效）')
    ok(c2['unit']['mid'] == 8.0 and c2['parts']['raw'] < 8.0,
       '小板被 ¥8 起步价托底，原始几何值 %.2f < 8' % c2['parts']['raw'])

    # 加两个内层（layer 3/4 的走线）→ 层数 4，板费 ×2.1、起步价换 ¥30 档
    d4 = dict(d, lines=[((0, 500), (1000, 500), 20, 1),
                        ((0, 600), (1000, 600), 20, 3),
                        ((0, 700), (1000, 700), 20, 4)])
    c4 = cost.estimate(d4)
    ok(c4['layers'] == 4, '有内层 → 4 层')
    ok(c4['unit']['mid'] > c2['unit']['mid'], '四层比双层贵（¥%.0f > ¥%.0f）'
       % (c4['unit']['mid'], c2['unit']['mid']))

    # 小孔：12 mil → 6 mil（0.152 mm），钻孔档 ×1.8
    d_small = dict(d, vias=[{'x': 500, 'y': 500, 'd': 14, 'hole': 6}])
    c_small = cost.estimate(d_small)
    ok(any('0.3 mm 档' in x or '<0.3' in x for x in c_small['drivers']),
       'Ø0.152 孔进 <0.3 档，敏感项里点名')
    ok(c_small['parts']['drill'] > c2['parts']['drill'], '小孔钻孔费更高')

    # 细线：20 mil → 3 mil（0.076 mm）
    d_thin = dict(d, lines=[((0, 500), (1000, 500), 3, 1)])
    c_thin = cost.estimate(d_thin)
    ok(c_thin['parts']['factor'] > 1.0 and any('最细线' in x for x in c_thin['drivers']),
       '3 mil 细线进加价档，板费倍率 ×%.2f' % c_thin['parts']['factor'])

    print('== 成本：系数档案与代码兜底一致（两处抄同一个数迟早不同步）')
    _, fil = cost.load('jlc-cost')
    for k in ('area_price', 'drill_price', 'panel_w', 'panel_h', 'rail', 'gap'):
        ok(fil[k] == cost.DEFAULT[k], '档案 %s 与 DEFAULT 一致（%s）' % (k, fil[k]))
    ok(fil['min_price'] == cost.DEFAULT['min_price'], '起步价分档两边一致')

    print('== 2D 结构：同面本体叠到 1/4 以上必须 fail')
    caps = _caps()
    # A: x -20…220；B: x 130…370 → 重叠 130…220 = 90×40 = 3600，
    # 小者 bbox 240×40 = 9600 → 37.5%
    d_ov = _data([_pad(0, 0, 'A1', '1'), _pad(200, 0, 'A1', '2'),
                  _pad(150, 0, 'B1', '1'), _pad(350, 0, 'B1', '2')],
                 out=(0, -500, 4000, 500))
    F = dfm.run(d_ov, caps)
    ov = _by(F, 'comp_overlap')
    ok(ov and ov[0].severity == 'fail', 'A1↔B1 同面叠 37.5% → FAIL')
    ok(ov and '本体包围盒相交' in ov[0].detail or '盖掉' in ov[0].detail,
       '说明里点名"盖掉多少"')
    ok(ov and ov[0].hint, 'fail 必须给改法（不许空）')

    # 轻叠：B 挪到 210 → 重叠 190…220 = 30×40 = 1200 → 12.5%
    d_ov2 = _data([_pad(0, 0, 'A1', '1'), _pad(200, 0, 'A1', '2'),
                   _pad(210, 0, 'B1', '1'), _pad(410, 0, 'B1', '2')],
                  out=(0, -500, 4000, 500))
    F2 = dfm.run(d_ov2, caps)
    ov2 = _by(F2, 'comp_overlap')
    ok(ov2 and ov2[0].severity == 'warn', '轻叠 12.5% → WARN（要人看图确认）')

    # 跨面重叠：B 放底层，包围盒完全重叠 → 不许 fail，只留档
    d_cross = _data([_pad(0, 0, 'A1', '1'), _pad(200, 0, 'A1', '2'),
                     _pad(0, 0, 'B1', '1', layer=2), _pad(200, 0, 'B1', '2', layer=2)],
                    out=(0, -500, 4000, 500))
    F3 = dfm.run(d_cross, caps)
    ov3 = _by(F3, 'comp_overlap')
    ok(not [f for f in ov3 if f.severity == 'fail'],
       '跨面堆叠不判 fail（一面一颗是合法双面布局）')
    ok(ov3 and ov3[0].severity == 'info' and '跨面' in ov3[0].detail,
       '跨面重叠只留档：%s' % (ov3[0].detail[:40] if ov3 else '-'))

    print('== 2D 结构：安装孔让位')
    nh = _pad(0, 0, 'MH1', 'MH1', hole=['ROUND', 86.6], metal=False)
    # 器件 bbox 左沿 = 100-20 = 80 mil，孔半径 43.3 → 孔边到本体 36.7 mil = 0.932 mm
    d_mnt = _data([nh, _pad(100, 0, 'R1', '1'), _pad(200, 0, 'R1', '2')],
                  out=(-500, -500, 4000, 500))
    F4 = dfm.run(d_mnt, caps)
    mc = _by(F4, 'comp_mount_clear')
    ok(mc and mc[0].severity == 'warn', '孔边到器件 0.932 mm < 1.2 → WARN（螺柱头顶到）')
    ok(mc and abs(mc[0].measured - 0.932) < 0.01, '实测值就是孔边到本体的距离')
    ok(mc and 'MH1' in mc[0].where and 'MH1.MH1' not in mc[0].where,
       '安装孔位号只写一遍（不出现 MH1.MH1）')

    # 本体直接压在孔上 → fail
    d_hit = _data([nh, _pad(-100, 0, 'R1', '1'), _pad(100, 0, 'R1', '2')],
                  out=(-500, -500, 4000, 500))
    F5 = dfm.run(d_hit, caps)
    mc2 = _by(F5, 'comp_mount_clear')
    ok(mc2 and mc2[0].severity == 'fail', '器件本体压住孔边 → FAIL')

    # 离得远 → 不出 fail/warn
    d_far = _data([nh, _pad(1000, 0, 'R1', '1'), _pad(1200, 0, 'R1', '2')],
                  out=(-500, -500, 4000, 500))
    F6 = dfm.run(d_far, caps)
    ok(not [f for f in _by(F6, 'comp_mount_clear') if f.severity in ('fail', 'warn')],
       '离得远 → 不报')

    print('== 报告里成本节真的出现了（text / md / json / html）')
    rep = Report('t', '41.9 × 34.3 mm')
    rep.meta = {'source': 'eda', 'banner': [], 'cost': c2}
    rep.add(Finding('comp_overlap', '器件本体重叠', 'dfm', 'warn', 'place', 'x', None, None, ''))
    ok('成本粗估（不是报价）' in rep.text(), 'text() 有成本块')
    ok('单片 ¥' in rep.text() and '拼板' in rep.text(), 'text() 有价格与拼板数')
    ok('### 成本粗估（不是报价）' in rep.markdown(), 'markdown() 有成本节')
    ok(rep.to_dict()['meta']['cost']['unit']['mid'] == 8.0, 'JSON 往返带着成本（复核不会丢）')
    from dfmkit import render
    h = render.html(rep, _data([_pad(0, 0, 'R1', '1')], out=(0, 0, 1000, 800)))
    ok('class="cost"' in h and '不是报价' in h, 'HTML 里有成本卡片与"不是报价"标签')

    print('== 真案例跑一遍（回归：三块板都能出成本且拼板数合理）')
    for case in ('case1', 'case2', 'case3'):
        rep2, data2 = pipeline.analyse(
            os.path.join(ROOT, 'cases', case, 'geometry'),
            os.path.join(ROOT, 'cases', case, 'drc.json'),
            os.path.join(ROOT, 'cases', case, 'gerber', 'Gerber_TopSilkscreenLayer.GTO'),
            case)
        c = rep2.meta.get('cost') or {}
        ok(bool(c.get('unit')) and c['unit']['low'] <= c['unit']['mid'] <= c['unit']['high'],
           '%s 出了成本区间 ¥%.0f–%.0f' % (case, c['unit']['low'], c['unit']['high']))
        ok(c['panel']['n'] >= 1, '%s 拼板数 ≥1（%d 片，利用率 %.0f%%）'
           % (case, c['panel']['n'], c['panel']['util'] * 100))

    print()
    if FAILS:
        print('P3：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('P3：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
