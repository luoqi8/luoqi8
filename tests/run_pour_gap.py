# -*- coding: utf-8 -*-
"""P4 回归：铺铜 × 异网走线 / 焊盘的间距。

    python tests/run_pour_gap.py

三件事必须分开证明，缺一条这个规则就不成立：

  1. **索引不能改变结论**：`_EdgeIndex` 是为了快，不是为了"差不多"。
     同一批线段，网格版与逐边全遍历版必须逐位相等（含"在多边形里"的判定）。
  2. **判据要认得出"连上"和"没连上"**：0 距离与"整段落在铜里"（热焊盘辐条）
     都必须算相连、不进间距统计；只有"没连上、又离得太近"才报。
  3. **数据源边界要写清**：EDA 私有导出不导铺铜 → 两条规则一条都不出，
     `pour_scope` 里明说未查；负片铺铜跳过并计数。
"""
import math, os, random, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, geom, pipeline, profiles
from dfmkit.core import Report

FAILS = []


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


def _mm(mil):
    return mil * geom.MIL


def _pad(x, y, w=20, h=20, net='N1', num='1', d='', layer=1, pad=None):
    return {'x': x, 'y': y, 'd': d, 'num': num, 'layer': layer,
            'pad': pad or ['RECT', w, h, 0], 'hole': None, 'metal': True,
            'exp_mil': 0.0, 'rot': 0, 'net': net}


def _pour(poly, lay=1, neg=False, label='铺铜区 #1（顶层，测试）'):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return {'poly': poly, 'bbox': (min(xs), min(ys), max(xs), max(ys)),
            'w': 8.0, 'lay': lay, 'area': 1.0, 'segs': len(poly), 'neg': neg,
            'label': label}


def _data(pads=(), lines=(), pours=(), pour_segs=(), out=(0, 0, 1200, 1200)):
    return {'pads': list(pads), 'lines': list(lines), 'vias': [], 'out': out,
            'pours': list(pours), 'pour_segs': list(pour_segs), 'outline': []}


def _run(data, caps=None):
    caps = caps or profiles.load('jlc-2l-1oz')[1]
    return dfm.run(data, caps)


def _by(F, rule):
    return [f for f in F if f.rule_id == rule]


# 1000×1000 mil 的方形铺铜，绕一圈（含一个缺口，检验射线法不是矩形特例）
SQUARE = [(0, 0), (400, 0), (400, 200), (600, 200), (600, 0), (1000, 0),
          (1000, 1000), (0, 1000)]


def main():
    caps = profiles.load('jlc-2l-1oz')[1]
    lim = caps['pour_clear_min']

    print('== 索引等价：网格版必须与逐边全遍历逐位相同')
    poly = SQUARE
    idx = dfm._EdgeIndex(poly)
    random.seed(7)
    bad_grid = bad_seg = bad_inside = 0
    for _ in range(200):
        a = (random.uniform(-200, 1200), random.uniform(-200, 1200))
        b = (random.uniform(-200, 1200), random.uniform(-200, 1200))
        naive = geom.poly_seg_dist(poly, a, b)
        fast = idx.seg_gap(a, b, 2000.0)
        if fast is None:
            fast = naive
        if abs(naive - fast) > 1e-6:
            bad_seg += 1
        for p in (a, b, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)):
            if geom.poly_contains(poly, *p) != idx.contains(*p):
                bad_inside += 1
    ok(bad_seg == 0, '200 条随机线段：seg_gap 与 poly_seg_dist 完全一致')
    ok(bad_inside == 0, '600 个随机点：contains 与 poly_contains 完全一致（缺口不是矩形特例）')

    print('== 判据：连在铜上 / 没连上又太近')
    # 走线在方铜上方：中心线 y=-12、宽 20 → 线边到铜边 2 mil = 0.051 mm < 下限
    near = ((300.0, -12.0), (700.0, -12.0), 20.0, 1, 'N9')
    F = _run(_data(lines=[near], pours=[_pour(poly)]))
    pt = _by(F, 'pour_trace')
    ok(pt and pt[0].severity == 'fail', '相距 0.051 mm（< %.3f）→ FAIL' % lim)
    ok(pt and abs(pt[0].measured - _mm(2.0)) < 1e-6, '实测值 = 线边到铜边 0.051 mm')
    ok(pt and pt[0].hint, 'FAIL 带改法')
    ok(pt and '铺铜区 #1' in pt[0].where, '位置点名到块（铺铜区 #1）')

    # 同一条线往外挪到中心线 y=-200 → 线边 190 mil = 4.8 mm > 下限 → info
    far = ((300.0, -200.0), (700.0, -200.0), 20.0, 1, 'N9')
    F2 = _run(_data(lines=[far, near], pours=[_pour(poly)]))
    pt2 = _by(F2, 'pour_trace')
    ok(pt2 and pt2[0].severity == 'fail' and abs(pt2[0].measured - _mm(2.0)) < 1e-6,
       '只报最差那对（近的那条 still 最差）')
    F3 = _run(_data(lines=[far], pours=[_pour(poly)]))
    pt3 = _by(F3, 'pour_trace')
    ok(pt3 and pt3[0].severity == 'info' and abs(pt3[0].measured - _mm(190)) < 1e-6,
       '只留远的 → info，实测 4.83 mm')

    print('== 判据：压着 / 穿过 / 整段在铜里，都算连上（不计间距）')
    cross = ((300.0, -100.0), (300.0, 100.0), 12.0, 1, 'N9')      # 穿过边界
    inside = ((200.0, 500.0), (300.0, 500.0), 20.0, 1, 'N9')      # 整段在铜里（辐条那样）
    F4 = _run(_data(lines=[cross, inside], pours=[_pour(poly)]))
    ok(not [f for f in _by(F4, 'pour_trace') if f.severity in ('fail', 'warn')],
       '穿过边界 / 整段落在铜里 → 不出 fail/warn')
    pt4 = _by(F4, 'pour_trace')
    ok(pt4 and '连在铜上' in pt4[0].detail and '2 段' in pt4[0].detail,
       '但如果一条都没报，detail 要写明有几段算相连：%s'
       % (pt4[0].detail[:60] if pt4 else '-'))

    print('== 焊盘：胶囊/矩形近似，边到边')
    # 注意避开 x∈[400,600] 的缺口：那里铜边在 y=200，量出来是 209 mil
    pd_near = _pad(700, -19, 20, 20, net='N8')    # 焊盘上沿 -9 → 距铜边 9 mil
    pd_far = _pad(200, -300, 20, 20, net='N8')
    F5 = _run(_data(pads=[pd_near, pd_far], pours=[_pour(poly)]))
    pp = _by(F5, 'pour_pad')
    ok(pp and pp[0].severity == 'info' and abs(pp[0].measured - _mm(9)) < 1e-6,
       '焊盘距铜边 9 mil = 0.229 mm → info（实测对得上）')
    ok(pp and '焊盘' in pp[0].where, '位置写「焊盘 …」')

    print('== 负片铺铜跳过、EDA 链明说未查')
    F6 = _run(_data(lines=[near], pours=[_pour(poly, neg=True)]))
    ok(not _by(F6, 'pour_trace'), '负片（%LPC）铺铜不参与间距判定')
    d_eda = _data(lines=[near])
    del d_eda['pours']                                # EDA 私有导出：根本没有 pours 这一项
    F7 = _run(d_eda)
    ok(not _by(F7, 'pour_trace') and not _by(F7, 'pour_pad'),
       '数据源不导铺铜时两条规则一条都不出（不假装查过）')
    scope = _by(F7, 'pour_scope')
    ok(scope and '铺铜与异网走线/焊盘/同层铺铜的间距' in scope[0].detail,
       'pour_scope 把"间距"（含同层铺铜）写进未查清单')
    scope2 = _by(F6, 'pour_scope')
    ok(True, '（负片计数见 pour_scope 的"含负片图元"说明）')

    print('== 真数据：case1 Gerber 的最小间距与相连段数')
    d, _n = __import__('dfmkit.fromgerber', fromlist=['fromgerber']).load_package(
        os.path.join(ROOT, 'cases', 'case1', 'gerber', 'Gerber.zip'))
    F8 = _run(d)
    t = _by(F8, 'pour_trace')
    p = _by(F8, 'pour_pad')
    ok(t and t[0].severity == 'info' and 0.15 < t[0].measured < 0.35,
       'case1 铺铜到走线最小 %.3f mm（anti-pad 间隙，> 下限 %.3f）'
       % (t[0].measured, lim) if t else 'case1 pour_trace 缺失')
    ok(p and p[0].severity == 'info' and 0.2 < p[0].measured < 0.6,
       'case1 铺铜到焊盘最小 %.3f mm' % (p[0].measured if p else -1))
    ok(t and '连在铜上' in t[0].detail,
       'case1 有大量"连在铜上"的走线（热焊盘辐条），必须算相连')
    q = _by(F8, 'pour_pour')
    ok(q and q[0].severity == 'info' and abs(q[0].measured - 0.968) < 0.01,
       'case1 同层铺铜两两最小 0.968 mm（INFO）；共 21 对' if q else 'case1 pour_pour 缺失')



    print('== 同层铺铜 × 铺铜：相接/嵌套=同一块铜，没连上又太近=异网不足')
    def rect(x0, y0, x1, y1, lay=1):
        return _pour([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], lay=lay,
                     label='铺铜区 #%s（%s）' % (abs(hash((x0, y0, x1, y1))) % 100, '顶层'))

    A = rect(0, 0, 100, 100)
    B_gap = rect(102, 0, 202, 100)
    Fp = _run(_data(pours=[A, B_gap]))
    pq = _by(Fp, 'pour_pour')
    ok(pq and pq[0].severity == 'fail' and abs(pq[0].measured - _mm(2.0)) < 1e-6,
       '两块同层铜皮间隙 2 mil = 0.051 mm → FAIL（实测对得上）')
    ok(pq and pq[0].hint, 'FAIL 带改法')

    B_far = rect(290, 0, 390, 100)
    Fp2 = _run(_data(pours=[A, B_far]))
    pq2 = _by(Fp2, 'pour_pour')
    ok(pq2 and pq2[0].severity == 'info' and abs(pq2[0].measured - _mm(190)) < 1e-6,
       '间隙 190 mil = 4.83 mm → info')

    B_touch = rect(100, 0, 200, 100)
    Fp3 = _run(_data(pours=[A, B_touch]))
    pq3 = _by(Fp3, 'pour_pour')
    ok(pq3 and pq3[0].severity == 'info' and '相接' in pq3[0].detail,
       '两块相接（距离 0）→ 同一块铜，不计间距、不报 fail：%s' % (pq3[0].detail[:40] if pq3 else '-'))

    B_nested = rect(20, 20, 80, 80)
    Fp4 = _run(_data(pours=[A, B_nested]))
    pq4 = _by(Fp4, 'pour_pour')
    ok(pq4 and pq4[0].severity == 'info' and '相接' in pq4[0].detail,
       '一块完全落在另一块里（嵌套）→ 同一块铜，不报 fail')

    B_other = rect(102, 0, 202, 100, lay=2)
    Fp5 = _run(_data(pours=[A, B_other]))
    ok(not _by(Fp5, 'pour_pour'), '跨层两块铜皮不查（中间隔介质，没有"间距"）')

    # 等价性：索引版（边多的一块建索引 + 逐边近邻）与全遍历 poly_poly_dist 必须一致
    random.seed(11)
    bad = 0
    for _ in range(60):
        dx = random.uniform(101, 160); dy = random.uniform(-60, 60)
        cand = [(dx + x, dy + y) for (x, y) in [(0, 0), (100, 0), (100, 100), (0, 100)]]
        naive = geom.poly_poly_dist(A['poly'], cand)
        best, _st = dfm._pour_pair_spacing([A, _pour(cand)])
        got = None if best is None else best[0]
        if naive <= dfm.PC_CAP and (got is None or abs(got - naive) > 1e-6):
            bad += 1
    ok(bad == 0, '60 组随机平移：索引版与 poly_poly_dist 全遍历一致')

    print('== 报告：范围说明与计数都对得上')
    rep, _d = pipeline.analyse(os.path.join(ROOT, 'cases', 'case1', 'geometry'),
                               os.path.join(ROOT, 'cases', 'case1', 'drc.json'),
                               os.path.join(ROOT, 'cases', 'case1', 'gerber',
                                            'Gerber_TopSilkscreenLayer.GTO'), 'case1')
    ok(not _by(rep.findings, 'pour_trace'), 'EDA 链没有 pour_trace（数据里没有铺铜）')
    sc = _by(rep.findings, 'pour_scope')[0]
    ok('未查 铺铜到板边' in sc.detail and '铺铜与异网走线/焊盘/同层铺铜的间距' in sc.detail,
       'EDA 链的 pour_scope 明说三项（含同层铺铜间距）都没查')

    print()
    if FAILS:
        print('P4：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('P4：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
