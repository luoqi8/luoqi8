# -*- coding: utf-8 -*-
"""钢网 + 贴装自检：这两项 DRC 一条都不会报，本项目查没查、查得对不对必须自己钉住。

为什么单独一个测试（和内层那份 same 理由）：钢网厚度、面积比、器件间距这些
阈值和几何都不在 DRC 的知识范围里，"支持钢网检查"极容易退化成报告里多两行
INFO 就算完成——数字对不对、缺数据时有没有明说，只有断言能保证。这里钉四件事：

  1. 真数据上判得对：case1（31 个器件、50 个 1:1 开窗）面积比 1.42 / 宽厚比 3.53
     应当全绿；器件间距、器件到板边、插件-贴片三条件各出一条，档位与实测一致。
  2. 两条数据链同一个结论：Gerber 包（GTP）与 EDA 导出（topPasteMask）算出的
     最差开口必须是同一个尺寸——不然就是有一条链在自说自话。
  3. 注入缺陷真能红：把 U4.1 的开孔缩到 0.06 mm，面积比/宽厚比必须 FAIL 并给出改法。
  4. 缺数据明说不查：包里去掉了 GTP，钢网两条要消失、scope 要写"未查"；
     Gerber 包没有位号，贴装三条件要写"未查 … 没有位号"；机械孔不能被当器件
     （case2 的 '1' 是 4 个安装孔，当器件会算出 0.000 mm 的假间距）。

    python tests/run_paste.py
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, pipeline, profiles

CASE = os.path.join(ROOT, 'cases', 'case1')
GEO = os.path.join(CASE, 'geometry')
GBR = os.path.join(CASE, 'gerber')
ZIP = os.path.join(GBR, 'Gerber.zip')

# 注入的小开孔（mm）：0.06 mm 方形偏细，面积比 0.29 / 宽厚比 0.6，两项都该红
THIN_MM = 0.06


def _find(rep, rid):
    for f in rep.findings:
        if f.rule_id == rid:
            return f
    return None


def _cone_scan(rep):
    """把钢网/贴装相关的条目摊成一张表，报告里两边对齐比较好读。"""
    return [(f.rule_id, f.severity, f.detail) for f in rep.findings
            if f.category in ('stencil', 'place')]


def _inject_thin_aperture(src, dst):
    """复制一份 EDA 四件套，把 U4.1 的钢网开窗缩到 0.06 mm。"""
    os.makedirs(dst, exist_ok=True)
    for n in os.listdir(src):
        shutil.copy2(os.path.join(src, n), os.path.join(dst, n))
    p = os.path.join(dst, 'mask_pads.json')
    raw = json.load(open(p, encoding='utf-8'))
    pads = raw if isinstance(raw, list) else raw.get('value')
    hit = 0
    for q in pads:
        if (q.get('d') or '') != 'U4' or str(q.get('num')) != '1':
            continue
        w, h = q['pad'][1], q['pad'][2]          # mil
        q['exp'] = dict(q.get('exp') or {})
        # 同一个扩展量作用在两个方向：w+2e 要等于 THIN_MM
        q['exp']['topPasteMask'] = (THIN_MM / 0.0254 - min(w, h)) / 2.0
        q['exp']['bottomPasteMask'] = q['exp']['topPasteMask']
        hit += 1
    if not hit:
        raise SystemExit('注入失败：mask_pads.json 里找不到 U4.1')
    json.dump(raw, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
    return dst


def _strip_paste(src_zip, dst):
    """把 Gerber 包解开但去掉钢网层（GTP），模拟"导出时没勾 Paste Mask"。"""
    os.makedirs(dst, exist_ok=True)
    z = zipfile.ZipFile(src_zip)
    for n in z.namelist():
        if n.endswith('/') or n.lower().endswith(('.gtp', '.gbp')):
            continue
        with open(os.path.join(dst, os.path.basename(n)), 'wb') as f:
            f.write(z.read(n))
    return dst


def main():
    for p in (GEO, GBR, ZIP):
        if not os.path.exists(p):
            print('缺少夹具 %s' % p)
            return 1

    bad = []

    # ---- 0. 装配档要能单独存在、也要自动叠加到板材档上 ----
    print('\n档案：')
    ids, smt_ids = profiles.list_ids(), profiles.list_ids('smt')
    print('  板材档 %s / 装配档 %s' % (ids, smt_ids))
    if 'jlc-smt' in ids:
        bad.append('jlc-smt 混进了板材档下拉框（选中后会缺 via_hole_min 直接 KeyError）')
    if smt_ids != ['jlc-smt']:
        bad.append('装配档只应有 jlc-smt，实为 %s' % smt_ids)
    _, caps = profiles.load('jlc-2l-1oz')
    if not caps.get('smt'):
        bad.append('板材档没有自动叠加装配档（caps["smt"] 为空）')
    else:
        print('  叠加后 钢网厚 %.2f mm / 面积比 ≥%.2f / 宽厚比 ≥%.2f · 器件间距 %.2f/%.2f/%.2f'
              % (caps['smt']['stencil_thk'], caps['smt']['stencil_area_ratio_min'],
                 caps['smt']['stencil_aspect_ratio_min'], caps['smt']['comp_gap_hard'],
                 caps['smt']['comp_gap_min'], caps['smt']['comp_gap_ic']))

    # ---- 1. EDA 数据：五项全出，数值与档位对齐 ----
    rep, data = pipeline.analyse(GEO, os.path.join(CASE, 'drc.json'), name='eda')
    print('\nEDA 导出（%d 个焊盘 / %d 个器件）：' % (len(data['pads']), len(dfm._comps(data['pads']))))
    for rid, sev, det in _cone_scan(rep):
        print('  %-22s %-5s %s' % (rid, sev, det[:96]))

    for rid in ('stencil_area_ratio', 'stencil_aspect_ratio', 'comp_gap', 'comp_edge', 'tht_smd_gap'):
        if _find(rep, rid) is None:
            bad.append('case1 缺 %s：钢网/贴装规则没跑到' % rid)

    ar, asp = _find(rep, 'stencil_area_ratio'), _find(rep, 'stencil_aspect_ratio')
    if ar is not None:
        # 期望 1.420（0.353×1.453 mm 的开口按 0.10 mm 钢网折算）
        if ar.severity != 'info':
            bad.append('case1 面积比应为 info（1.42 高于 0.66），实为 %s：%s' % (ar.severity, ar.detail))
        if '1.42' not in ar.detail or 'U4.1' not in ar.detail:
            bad.append('面积比没报出最差开口/位号：%s' % ar.detail)
    if asp is not None:
        if asp.severity != 'info':
            bad.append('case1 宽厚比应为 info（3.53 高于 1.5），实为 %s' % asp.severity)
        if '3.53' not in asp.detail:
            bad.append('宽厚比没报出最差开口：%s' % asp.detail)

    cg, ce, tg = _find(rep, 'comp_gap'), _find(rep, 'comp_edge'), _find(rep, 'tht_smd_gap')
    if cg is not None:
        if cg.severity != 'warn':
            bad.append('器件间距应为 warn（最差一对低于 3 mm IC 口径），实为 %s：%s'
                       % (cg.severity, cg.detail))
        if cg.measured is None or cg.measured < 0.3:
            bad.append('器件间距实测异常（%.3f mm）：可能把机械孔当器件了' % (cg.measured or 0))
    if ce is not None:
        # J1 距板边 0.720 mm：贴片机夹边约 3 mm，这一条命中就说明"到板边"量的是器件而不是铜
        if ce.severity != 'fail' or abs((ce.measured or 0) - 0.720) > 0.02:
            bad.append('器件到板边应为 fail / 0.720 mm，实为 %s / %s'
                       % (ce.severity, ce.measured))
    if tg is not None:
        # 混装板很多，这条只 warn：判 fail 等于把每块混装板标红
        if tg.severity == 'fail':
            bad.append('插件-贴片间距不该判 fail（走手工/选择性焊合法）：%s' % tg.detail)

    sc = _find(rep, 'smt_scope')
    if sc is None:
        bad.append('没有 smt_scope（钢网与贴装范围）说明行')
    else:
        blob = sc.detail or ''
        for need in ('已查', '未查', '器件高度'):
            if need not in blob:
                bad.append('smt_scope 没写「%s」：%s' % (need, blob))

    # ---- 2. 两条数据链结论一致 ----
    grep, gdata = pipeline.analyse(GBR, name='gbr')
    print('\nGerber 包（%d 个钢网开口 / %d 个焊盘）：' % (len((gdata.get('paste') or {}).get('top') or []),
                                                    len(gdata['pads'])))
    for rid, sev, det in _cone_scan(grep):
        print('  %-22s %-5s %s' % (rid, sev, det[:96]))
    gar, gasp = _find(grep, 'stencil_area_ratio'), _find(grep, 'stencil_aspect_ratio')
    if gar is None or gasp is None:
        bad.append('Gerber 包里的 GTP 没被用来判钢网（面积比/宽厚比缺失）')
    else:
        # 同一条边：0.353×1.453 mm。两条链算出来的最差值必须对得上，否则就是有一边读错了。
        # 比值不写进 measured（那字段的单位是 mm，写成比值会印出"实测 1.420 mm"），
        # 所以只能从 detail 里取。
        import re as _re

        def _num(f, pat=r'最小 ([\d.]+)'):
            m = _re.search(pat, f.detail or '')
            return float(m.group(1)) if m else None

        want = 1.420
        for nm, f, w in (('EDA', ar, want), ('Gerber', gar, want), ('Gerber 宽厚比', gasp, 3.53)):
            v = _num(f)
            if v is None:
                bad.append('%s 侧取不到数值：%s' % (nm, f.detail))
            elif abs(v - w) > 0.02:
                bad.append('%s 侧 %.3f 与期望 %.3f 不符' % (nm, v, w))
        if _find(grep, 'comp_gap') is not None:
            bad.append('Gerber 包没有位号，器件间距不该出结果')

    # ---- 3. 注入：小开孔必须红 ----
    d = tempfile.mkdtemp(prefix='paste-')
    d2 = tempfile.mkdtemp(prefix='nopaste-')
    try:
        _inject_thin_aperture(GEO, os.path.join(d, 'geometry'))
        irep = pipeline.analyse(os.path.join(d, 'geometry'), name='thin')[0]
        iar, iasp = _find(irep, 'stencil_area_ratio'), _find(irep, 'stencil_aspect_ratio')
        print('\n注入 0.06 mm 小开孔：')
        for f in (iar, iasp):
            if f is None:
                bad.append('注入后缺 %s' % ('面积比' if f is iar else '宽厚比'))
                continue
            print('  %-22s %-5s %s' % (f.rule_id, f.severity, f.detail[:96]))
            print('     改法：%s' % (f.hint or '(没给改法)'))
        if iar is not None:
            if iar.severity != 'fail':
                bad.append('0.06 mm 开孔的面积比应为 fail，实为 %s' % iar.severity)
            if not iar.hint:
                bad.append('面积比 fail 没给改法（要能算出"钢网薄到多少"或"开口放大到多少"）')
        if iasp is not None and iasp.severity != 'fail':
            bad.append('0.06 mm 开孔的宽厚比应为 fail，实为 %s' % iasp.severity)

        # ---- 4. 去掉 GTP：两条规则消失，报告明说未查 ----
        _strip_paste(ZIP, d2)
        nrep = pipeline.analyse(d2, name='nopaste')[0]
        print('\n包里去掉 GTP：')
        for rid, sev, det in _cone_scan(nrep):
            print('  %-22s %-5s %s' % (rid, sev, det[:96]))
        if _find(nrep, 'stencil_area_ratio') is not None or _find(nrep, 'stencil_aspect_ratio') is not None:
            bad.append('没有钢网层时不该还报面积比/宽厚比（那是拿默认值凑出来的）')
        nsc = _find(nrep, 'smt_scope')
        if nsc is None or '未查 面积比/宽厚比' not in (nsc.detail or ''):
            bad.append('没有钢网层时 smt_scope 没写"未查 面积比/宽厚比"：%s'
                       % (nsc.detail if nsc else '(缺)'))
        if not any('包里没有钢网层' in n for n in (nrep.meta.get('notes') or [])):
            bad.append('notes 里没说明"包里没有钢网层"')
    finally:
        shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(d2, ignore_errors=True)

    # ---- 5. 机械孔不算器件 ----
    c2 = os.path.join(ROOT, 'cases', 'case2', 'geometry')
    if os.path.exists(c2):
        d2data = pipeline.analyse(c2, name='case2')[1]
        comps = dfm._comps(d2data['pads'])
        names = [c['d'] for c in comps]
        print('\ncase2 器件聚合：%d 个器件，位号含 "1" 的 %d 个'
              % (len(comps), sum(1 for n in names if n.strip() == '1')))
        if '1' in names:
            bad.append('机械安装孔组 "1" 被当成了器件（会算出 0.000 mm 的假间距）')
        if len(comps) != 64:
            bad.append('case2 器件数应为 64（65 个位号减去安装孔组），实为 %d' % len(comps))

    print()
    for b in bad:
        print('    ✗ ' + b)
    print()
    print('全部通过' if not bad else '存在 %d 项失败' % len(bad))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
