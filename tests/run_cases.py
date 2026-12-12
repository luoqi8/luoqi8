# -*- coding: utf-8 -*-
"""回归测试：三个案例逐个断言，任何一条不满足即退出码 1。

设计原则：断言"从什么变成什么"，而不是只断言"报错了"。
  - counts        ：FAIL/WARN 总数必须与期望一致
  - rules         ：指定规则必须落在指定级别（防止某条规则静默失效）
  - covered_rules ：应被 DRC 覆盖而降级的规则
  - drc_blind_min ：DFM 盲区数量下限（这是产品主张本身）
用法：python tests/run_cases.py
"""
import json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import geom, dfm, drc, merge, profiles, render
from dfmkit.cli import load_data
from dfmkit.core import Report


def run_case(case_dir, profile='jlc-2l-1oz'):
    gdir = os.path.join(case_dir, 'geometry')
    data = load_data(gdir)
    pmeta, caps = profiles.load(profile)
    rep = Report(os.path.basename(case_dir), 'case')
    rep.meta = {'profile': pmeta}
    for f in dfm.run(data, caps, os.path.join(case_dir, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')):
        rep.add(f)
    raw = json.load(open(os.path.join(case_dir, 'drc.json'), encoding='utf-8'))
    df, state, total = drc.load(raw)
    rep.meta['drc'] = {'state': state, 'total': total}
    rep.findings = merge.merge(df, rep.findings)
    return rep, data


def main():
    ok = True
    rows = []
    for name in ('case1', 'case2', 'case3'):
        cdir = os.path.join(ROOT, 'cases', name)
        exp = json.load(open(os.path.join(cdir, 'expected.json'), encoding='utf-8'))['expect']
        rep, data = run_case(cdir)
        c = rep.counts()
        fails = []

        for k, v in exp['counts'].items():
            if c.get(k) != v:
                fails.append('counts.%s 期望 %s 实得 %s' % (k, v, c.get(k)))

        by_rule = {f.rule_id: f for f in rep.findings}
        for rid, sev in exp.get('rules', {}).items():
            got = by_rule.get(rid)
            if not got:
                fails.append('%s 未产出' % rid)
            elif got.severity != sev:
                fails.append('%s 期望 %s 实得 %s' % (rid, sev, got.severity))

        for rid in exp.get('covered_rules', []):
            if not by_rule.get(rid) or not by_rule[rid].covered_by:
                fails.append('%s 应被 DRC 覆盖但未标记' % rid)

        cov = rep.coverage()
        if 'drc_blind_min' in exp and cov['dfm_only'] < exp['drc_blind_min']:
            fails.append('DRC 盲区 %d < 期望下限 %d' % (cov['dfm_only'], exp['drc_blind_min']))

        if 'silk_hits_min' in exp:
            silk = by_rule.get('silk_on_pad')
            n = silk.count if silk else 0
            if n < exp['silk_hits_min']:
                fails.append('丝印命中 %d < 期望 %d' % (n, exp['silk_hits_min']))

        # 出图回归：HTML 必须真的含有板框路径与全部图元，且每个 fail/warn 都有定位点
        h = render.html(rep, data, silk_name='GTO')
        if '<path class="board"' not in h or 'viewBox' not in h:
            fails.append('HTML 缺少板框图元')
        if h.count('<li class="item') != len(rep.findings):
            fails.append('HTML 条目数 %d ≠ findings %d' % (h.count('<li class="item'), len(rep.findings)))
        no_at = [f.rule_id for f in rep.findings if f.severity in ('fail', 'warn') and not f.at]
        if no_at:
            fails.append('以下条目没有定位坐标：%s' % ', '.join(no_at))

        rows.append((name, c['fail'], c['warn'], cov['both'], cov['dfm_only'], 'PASS' if not fails else 'FAIL'))
        if fails:
            ok = False
            print('\n[%s] 不通过：' % name)
            for m in fails:
                print('   - ' + m)

    print('\n%-8s %5s %5s %8s %9s  %s' % ('案例', 'FAIL', 'WARN', 'DRC覆盖', 'DRC盲区', '结果'))
    print('-' * 52)
    for r in rows:
        print('%-8s %5d %5d %8d %9d  %s' % r)
    print()
    print('全部通过' if ok else '存在失败项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
