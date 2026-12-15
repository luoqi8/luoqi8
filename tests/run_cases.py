# -*- coding: utf-8 -*-
"""回归测试：四个案例逐个断言，任何一条不满足即退出码 1。

案例清单：case1（555 呼吸灯板，2 层）/ case2（94×94 mm 圆弧框板，2 层）/
case3（注入 7 类缺陷的反例板，2 层）/ case4（2×2 拼合 4 层合成板：924 焊盘、
256 器件、内层细线 + comp_overlap + comp_mount_clear 注入；由 tools/make_case4.py
从 case2 几何确定性变换生成）。

设计原则：断言"从什么变成什么"，而不是只断言"报错了"。
  - counts        ：FAIL/WARN 总数必须与期望一致
  - rules         ：指定规则必须落在指定级别（防止某条规则静默失效）
  - covered_rules ：应被 DRC 覆盖而降级的规则
  - drc_blind_min ：DFM 盲区数量下限（这是产品主张本身）
  - silk_hits_min ：丝印压盘命中数下限（几何判定不能退化成"没找到"）
  - expect_clean  ：这些规则必须保持干净——只允许 info 或不存在。
                    一旦变成 fail/warn 就是**假阳性**：板子上本来没这毛病，
                    工具却报了，比漏报更能毁掉信任。之前调空间索引时
                    最容易踩的就是这个坑（预筛半径算错 → 凭空多出一堆违规）。
  - expect_values ：关键判定的实测值必须落在 ±value_tol 内。
                    这是"几何内核没被改坏"的指纹锁：优化可以改快慢，
                    不能改答案。任何数值漂移都必须先解释清楚再更新期望。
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
    for name in ('case1', 'case2', 'case3', 'case4'):
        cdir = os.path.join(ROOT, 'cases', name)
        doc = json.load(open(os.path.join(cdir, 'expected.json'), encoding='utf-8'))
        exp = doc['expect']
        # case4 是 4 层档：expected.json 顶层给 profile，其余默认双层档
        rep, data = run_case(cdir, profile=doc.get('profile', 'jlc-2l-1oz'))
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

        # 假阳性闸门：本该干净的规则一旦报成 fail/warn，就是误报
        for rid in exp.get('expect_clean', []):
            got = by_rule.get(rid)
            if got and got.severity in ('fail', 'warn'):
                fails.append('假阳性：%s 应为干净，实得 %s（%s）'
                             % (rid, got.severity.upper(), got.detail[:40]))

        # 数值指纹锁：优化不得改变判定结果
        tol = exp.get('value_tol', 0.002)
        for rid, want in exp.get('expect_values', {}).items():
            got = by_rule.get(rid)
            if not got:
                fails.append('数值断言：%s 未产出' % rid)
            elif got.measured is None:
                fails.append('数值断言：%s 没有实测值' % rid)
            elif abs(got.measured - want) > tol:
                fails.append('数值漂移：%s 期望 %.3f 实得 %.3f（差 %+.3f，容差 %.3f）—— 几何内核被改动了？'
                             % (rid, want, got.measured, got.measured - want, tol))

        # 可操作性：DFM 侧每个 fail/warn 都必须给出改法，且差值为正
        #   —— 这条闸门来自一个真 bug：按硬限算 warn 的差值，算出 -0.046 mm，
        #      输出"再让开 -1.8 mil"，照着做反而错。
        no_hint = [f.rule_id for f in rep.findings
                   if f.source == 'dfm' and f.severity in ('fail', 'warn') and not f.hint]
        if no_hint:
            fails.append('以下条目没有改法（用户不知道怎么办）：%s' % ', '.join(no_hint))
        bad_need = [('%s=%+.3f' % (f.rule_id, f.need)) for f in rep.findings
                    if f.severity in ('fail', 'warn') and f.need is not None and f.need <= 0]
        if bad_need:
            fails.append('改法差值为非正数（方向算反了）：%s' % ', '.join(bad_need))

        # 出图回归：HTML 必须真的含有板框路径与全部图元，且每个 fail/warn 都有定位点
        h = render.html(rep, data, silk_name='GTO')
        if '<path class="board"' not in h or 'viewBox' not in h:
            fails.append('HTML 缺少板框图元')
        if h.count('<li class="item') != len(rep.findings):
            fails.append('HTML 条目数 %d ≠ findings %d' % (h.count('<li class="item'), len(rep.findings)))
        no_at = [f.rule_id for f in rep.findings if f.severity in ('fail', 'warn') and not f.at]
        if no_at:
            fails.append('以下条目没有定位坐标：%s' % ', '.join(no_at))

        rows.append((name, c['fail'], c['warn'], cov['both'], cov['dfm_only'],
                     len(exp.get('expect_clean', [])), len(exp.get('expect_values', {})),
                     'PASS' if not fails else 'FAIL'))
        if fails:
            ok = False
            print('\n[%s] 不通过：' % name)
            for m in fails:
                print('   - ' + m)

    print('\n%-8s %5s %5s %8s %9s %6s %6s  %s'
          % ('案例', 'FAIL', 'WARN', 'DRC覆盖', 'DRC盲区', '干净项', '数值项', '结果'))
    print('-' * 62)
    for r in rows:
        print('%-8s %5d %5d %8d %9d %6d %6d  %s' % r)
    print()
    print('全部通过' if ok else '存在失败项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
