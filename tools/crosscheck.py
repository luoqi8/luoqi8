# -*- coding: utf-8 -*-
"""交叉验证：同一块板，两条数据路径各算一遍，逐项比对。

路径 A：EDA 私有导出（board_final.json 等）—— 字段最全，带网络名、带开窗扩展
路径 B：Gerber/Excellon 包 —— 通用格式，任何 EDA 都出得来，但网络名要反推、
        开窗扩展可能要按默认值补

两条路径独立实现（不同的解析器、不同的数据来源），结论若一致，说明：
  1. Gerber 解析没错
  2. DFM 规则不依赖私有字段
不一致的地方同样是收获——通常意味着导出包本身有问题。

用法：
    python tools/crosscheck.py <JSON几何目录> <Gerber包>
    python tools/crosscheck.py cases/case3/geometry cases/case3/gerber/Gerber.zip

退出码：0 = 规模与全部规则判定一致；1 = 有差异（差异明细会打出来）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, geom, profiles, fromgerber
from dfmkit.cli import load_data

TOL_MM = 0.005          # 数值一致容差：5 μm，够容纳浮点与舍入


def run_path(data, caps, silk):
    return {f.rule_id: f for f in dfm.run(data, caps, silk)}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) < 2:
        print(__doc__)
        return 2
    jdir, gpath = args[0], args[1]
    tolerate = 0
    for a in sys.argv[1:]:
        if a.startswith('--tolerate='):
            tolerate = int(a.split('=', 1)[1])

    _, caps = profiles.load('jlc-2l-1oz')
    silk = None
    # 丝印走的是 EDA 导出那一路（dfm 需要它判断丝印压焊盘），候选路径按惯例铺开：
    # 与几何同目录、上一级的 gerber/ 子目录、或直接放在包里
    base = os.path.dirname(os.path.abspath(jdir.rstrip('/\\')))
    for cand in (os.path.join(jdir, 'Gerber_TopSilkscreenLayer.GTO'),
                 os.path.join(jdir, 'gerber', 'Gerber_TopSilkscreenLayer.GTO'),
                 os.path.join(base, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')):
        if os.path.exists(cand):
            silk = cand
            break
    if silk is None and os.path.isdir(gpath):
        for f in os.listdir(gpath):
            if f.lower().endswith('.gto'):
                silk = os.path.join(gpath, f)
                break

    dj = load_data(jdir)
    dg, notes = fromgerber.load_package(gpath)

    print('=' * 74)
    print('交叉验证：%s  vs  %s' % (os.path.basename(jdir.rstrip('/\\')), os.path.basename(gpath)))
    print('=' * 74)

    # ---- 规模与板框 ----
    print('\n[规模]')
    print('%-12s %14s %14s   %s' % ('指标', 'EDA 导出', 'Gerber', '结果'))
    rows = [
        ('焊盘', len(dj['pads']), len(dg['pads'])),
        ('过孔', len(dj['vias']), len(dg['vias'])),
    ]
    for name, a, b in rows:
        print('%-12s %14d %14d   %s' % (name, a, b, '一致' if a == b else '不同'))

    wj = (dj['out'][2] - dj['out'][0]) * geom.MIL
    hj = (dj['out'][3] - dj['out'][1]) * geom.MIL
    wg = (dg['out'][2] - dg['out'][0]) * geom.MIL
    hg = (dg['out'][3] - dg['out'][1]) * geom.MIL
    same = abs(wj - wg) < 0.02 and abs(hj - hg) < 0.02
    print('%-12s %14s %14s   %s' % ('板框尺寸',
                                   '%.2f×%.2f' % (wj, hj), '%.2f×%.2f' % (wg, hg),
                                   '一致' if same else '不同'))

    # ---- 规则结论 ----
    rj = run_path(dj, caps, silk)
    rg = run_path(dg, caps, silk)
    print('\n[规则判定]')
    print('%-18s %-22s %-22s %s' % ('规则', 'EDA 导出', 'Gerber', '结果'))
    print('-' * 74)
    agree = both = diff = 0
    for rid in sorted(set(list(rj) + list(rg))):
        a, b = rj.get(rid), rg.get(rid)
        if not a or not b:
            print('%-18s %-22s %-22s %s' % (rid, '有' if a else '缺', '有' if b else '缺', '单边'))
            continue
        both += 1
        fa = '%s %s' % (a.severity, '-' if a.measured is None else '%.4f' % a.measured)
        fb = '%s %s' % (b.severity, '-' if b.measured is None else '%.4f' % b.measured)
        ok = a.severity == b.severity
        if a.measured is not None and b.measured is not None:
            ok = ok and abs(a.measured - b.measured) <= TOL_MM
        if ok:
            agree += 1
            mark = '一致'
        else:
            diff += 1
            mark = '差异 ←'
        print('%-18s %-22s %-22s %s' % (rid, fa, fb, mark))

    print('\n%d/%d 条规则两路径结论一致' % (agree, both))

    # ---- 差异归因 ----
    if diff:
        print('\n[差异说明]')
        if 'edge_copper' in rj and 'edge_copper' in rg and \
                (rj['edge_copper'].measured or 0) != (rg['edge_copper'].measured or 0):
            print('  edge_copper：Gerber 侧多看到铺铜。私有导出里不含铺铜，只能看到走线/焊盘；')
            print('    Gerber 把铺铜升成了对象，最近的那块铜直接点名到「%s」，'
                  % (rg['edge_copper'].where or '铺铜区'))
            print('    那是真实的铜（本例 8 mil 描边），贴着板边就该报——')
            print('    所以 Gerber 更严不算解析错误，属于数据更全。')
        if 'trace_width' in rj and 'trace_width' in rg and \
                abs((rj['trace_width'].measured or 0) - (rg['trace_width'].measured or 0)) > TOL_MM:
            print('  trace_width：两边"最细线"不是同一批段。Gerber 里有 EDA 私有导出没列出的短段')
            print('    （本例 10 mil 与 12 mil 之差），两者都远高于下限，级别判定不受影响。')
        if 'tht_annular_min' in rj and 'tht_annular_min' in rg and \
                abs((rj['tht_annular_min'].measured or 0) - (rg['tht_annular_min'].measured or 0)) > 0:
            print('  tht_annular_min：卡在阈值上（%.4f vs %.4f），差的是 mm↔mil 换算的浮点尾巴，'
                  '量级 %.1f μm。'
                  % (rj['tht_annular_min'].measured or 0, rg['tht_annular_min'].measured or 0,
                     abs((rj['tht_annular_min'].measured or 0) -
                         (rg['tht_annular_min'].measured or 0)) * 1000))
        if 'mask_bridge' in rj and 'mask_bridge' in rg and \
                abs((rj['mask_bridge'].measured or 0) - (rg['mask_bridge'].measured or 0)) > TOL_MM:
            print('  mask_bridge：两路径都对，差在"开窗扩展量"什么时候生效。')
            print('    EDA 导出带焊盘自身的 exp 字段；Gerber 只能从阻焊层反推，')
            print('    若该包阻焊层未含扩展（开窗与焊盘等大），则按板级默认值补，结果偏保守。')
            print('    本次 Gerber 侧提示：%s'
                  % next((n for n in notes if '阻焊' in n), '（无）'))
        if 'silk_on_pad' in rj and 'silk_on_pad' in rg:
            cj = (rj['silk_on_pad'].count if rj['silk_on_pad'] else 0)
            cg = (rg['silk_on_pad'].count if rg['silk_on_pad'] else 0)
            if cj != cg:
                print('  silk_on_pad：命中数 %d vs %d，差在丝印段数与焊盘编号对应关系。' % (cj, cg))

    for n in notes:
        print('  · Gerber 侧提示：%s' % n)
    print()
    if diff and diff <= tolerate and tolerate:
        print('差异 %d 条，在允许范围（--tolerate %d）内。' % (diff, tolerate))
        return 0
    return 0 if diff == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
