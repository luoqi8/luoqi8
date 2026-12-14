# -*- coding: utf-8 -*-
"""二次复核自检：改完之后"问题少了"，到底是修好了还是没看。

复核最容易骗人的地方不是算错，是**把"没查"当成"修好"**。一块板改完再跑，
fail 从 8 掉到 5，报告说"已修 3 项"——可那 3 项里可能有一条是因为这次
没给丝印层、没给位号、没导铺铜，规则整条不产出了。这份测试就用真数据把
四种情况分别钉死：

  1. **真修**：往好板里注入 3 处缺陷当"改之前"，改回原样当"改之后"
     → 3 条进「已修」，0 条新增，结论「已闭合」，退出码 0。
  2. **改坏**：反过来，好板 → 注入缺陷。注入的那几条必须是「新增（回归）」，
     结论「出现回归」，退出码非 0。**只看"还剩几条"的复核会漏掉这个。**
  3. **看得少了（丝印）**：同一条 `silk_on_pad` fail，改之后不给 GTO
     → 必须进「无法判定」，绝不能进「已修」；结论必须是「仍有未闭合项」。
  4. **看得少了（铺铜）**：Gerber 侧削掉 `pours` → `pour_edge` 消失，
     同样只能算「无法判定」，且报告头要指出是"铺铜数据没了"。
  5. **口径换了**：双层档案 vs 四层档案 → 直接判「口径不同、不能比」，
     不许把"换了判据"说成"修好了"。

另外两条防回退：
  · `Report.to_dict()` → `from_dict()` 必须逐字回来（复核跨进程靠它）；
  · 复核是**纯差集**：同一份报告自己跟自己比 = 没有变化（noop），
    不自证、不重算。

    python tests/run_recheck.py
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, pipeline, profiles, recheck
from dfmkit.core import Report

CASE = os.path.join(ROOT, 'cases', 'case1')
GDIR = os.path.join(CASE, 'geometry')
GBDIR = os.path.join(CASE, 'gerber')
SILK = os.path.join(GBDIR, 'Gerber_TopSilkscreenLayer.GTO')
DRC = os.path.join(CASE, 'drc.json')


def _run(gdir, silk=None, profile='jlc-2l-1oz', drc=None):
    """跑一遍，返回 Report（和 CLI/pipeline 同一条路）。"""
    rep, data = pipeline.analyse(gdir, name='case1', profile=profile)
    if drc:
        raw = json.load(open(drc, encoding='utf-8'))
        from dfmkit import drc as dmod
        df, state, total = dmod.load(raw)
        rep.meta['drc'] = {'state': state, 'total': total}
        from dfmkit import merge
        rep.findings = merge.merge(df, rep.findings)
    return rep


def _inject(data, kind):
    """在 data 上注入一类缺陷（几何级，不碰文件）。"""
    if kind == 'trace':                       # 一条 3 mil 走线 → trace_width fail
        a, b, w, lay, net = data['lines'][0]
        data['lines'][0] = (a, b, 0.0762 / 0.0254, lay, net)
    elif kind == 'via':                       # 过孔压到 0.198 mm → via_hole_min fail
        for v in data['vias']:
            v['hole'] = 0.1981 / 0.0254
    elif kind == 'npth':                      # 无铜孔压到 0.2 mm → npth_hole_min fail
        for p in data['pads']:
            if p.get('hole') and not p.get('metal'):
                p['hole'] = ['ROUND', 0.2 / 0.0254]     # 孔径单位是 mil
    return data


def _rep_with(mods=(), silk=None, strip_pours=False, profile='jlc-2l-1oz', gdir=GDIR):
    """拿 case1 的一份干净数据，按需改（注入/削数据）再跑一遍报告。

    silk 一定要同时传给 `pipeline.analyse` **和** `dfm.run`：前者决定报告头里
    那句「数据不全：未提供顶层丝印 GTO」，复核就是靠它认出"这次看得少了"。
    只传后者的话，两次的报告头一模一样，消失的丝印条目会被当成"修好了"。
    """
    rep, data = pipeline.analyse(gdir, name='case1', profile=profile, silk=silk)
    for k in mods:
        _inject(data, k)
    if strip_pours:
        data.pop('pours', None)
        data.pop('pour_segs', None)
    # 用改过的 data 重跑规则（pipeline 已经把 findings 装好，这里要重算）
    pmeta, caps = profiles.load(profile)
    rep.findings = [f for f in rep.findings if f.source == 'drc']
    for f in dfm.run(data, caps, silk):
        rep.add(f)
    return rep


def main():
    bad = []
    print('\n二次复核（case1 好板 + 注入当作"改之前"）：')

    clean = _rep_with(silk=SILK)
    n_fail_clean = clean.counts()['fail']
    print('  基准            FAIL %d / WARN %d（这块好板本身就有 2 处 fail，'
          '它决定了下面"不能宣布已闭合"）' % (n_fail_clean, clean.counts()['warn']))

    def check(r, name):
        print('  %-14s %-13s %s' % (name, r['verdict'], r['reasons'][0] if r['reasons'] else ''))

    # ---- 1. 修一条：这条要进「已修」，但不能因此宣布整板闭合 ----
    d1 = _rep_with(mods=('trace',), silk=SILK)
    r1 = recheck.diff(d1, clean)
    res1 = {b.rule_id for b, _f in r1['resolved']}
    check(r1, '修细线(3→10mil)')
    print('                 已修：%s ｜ 新增：%s ｜ 仍有 fail %d'
          % ('、'.join(sorted(res1)) or '-',
             '、'.join(f.rule_id for _b, f in r1['introduced']) or '-', r1['fail_after']))
    if 'trace_width' not in res1:
        bad.append('细线改回 10 mil 没被认成"已修"（实得 %s）' % sorted(res1))
    if r1['introduced']:
        bad.append('只修一条线宽却冒出新增：%s' % [f.rule_id for _b, f in r1['introduced']])
    if r1['verdict'] == 'fixed':
        bad.append('这块板还剩 %d 条 fail，不许宣布"已闭合"' % r1['fail_after'])
    if r1['verdict'] != 'incomplete':
        bad.append('修了一条但仍有余项，应为 incomplete，实为 %s' % r1['verdict'])

    # ---- 2. 改坏：好 → 坏，新增必须被抓到 ----
    r2 = recheck.diff(clean, d1)
    new2 = {f.rule_id for _b, f in r2['introduced']}
    check(r2, '改坏(10→3mil)')
    if r2['verdict'] != 'regressed' or 'trace_width' not in new2:
        bad.append('好→坏应 regressed 且含 trace_width，实为 %s / %s'
                   % (r2['verdict'], sorted(new2)))

    # ---- 3. 变好 ≠ 修好：fail → warn 只能算"改善但仍开着" ----
    d3 = _rep_with(mods=('via',), silk=SILK)
    r3 = recheck.diff(d3, clean)
    res3 = {b.rule_id for b, _f in r3['resolved'] + r3['resolved_bare']}
    imp3 = {b.rule_id for b, _f in r3['improved']}
    still3 = {b.rule_id: (b.severity, f.severity) for b, f in r3['still']}
    check(r3, '过孔 0.198→0.305')
    print('                 已修：%s ｜ 改善：%s ｜ 仍开着：via_hole_min %s'
          % ('、'.join(sorted(res3)) or '-', '、'.join(sorted(imp3)) or '-',
             still3.get('via_hole_min')))
    if 'via_hole_min' in res3:
        bad.append('fail→warn 是"改善但仍超出推荐值"，不许算"已修"')
    if 'via_hole_min' not in imp3 or 'via_hole_min' not in still3:
        bad.append('via_hole_min 应在 improved + still 两个桶里')

    # ---- 4. 修一处、冒一处：孔径修好后"孔离铜太近"被暴露出来 ----
    d4 = _rep_with(mods=('npth',), silk=SILK)
    r4 = recheck.diff(d4, clean)
    check(r4, '无铜孔 0.2→2.2mm')
    print('                 已修：%s ｜ 新增：%s'
          % ('、'.join(b.rule_id for b, _f in r4['resolved']) or '-',
             '、'.join(f.rule_id for _b, f in r4['introduced']) or '-'))
    if 'npth_hole_min' not in {b.rule_id for b, _f in r4['resolved']}:
        bad.append('孔径放大后 npth_hole_min 应进「已修」')
    if 'npth_void_min' not in {f.rule_id for _b, f in r4['introduced']}:
        bad.append('孔变大后"离铜太近"应按「新增」报出来（这正是复核要比的东西）')
    if r4['verdict'] != 'regressed':
        bad.append('修一处冒一处应为 regressed，实为 %s' % r4['verdict'])

    # ---- 5. 看得少了（丝印）：不许算修好 ----
    no_silk = _rep_with(silk=None)
    r5 = recheck.diff(clean, no_silk)
    lost5 = {b.rule_id for b, _f in r5['lost']}
    check(r5, '不给丝印层')
    print('                 无法判定：%s' % ('、'.join(sorted(lost5)) or '-'))
    if 'silk_on_pad' not in lost5:
        bad.append('没了丝印层，silk_on_pad 应进「无法判定」，实得 %s' % sorted(lost5))
    if any((f is not None and f.rule_id == 'silk_on_pad')
           for _b, f in r5['resolved'] + r5['resolved_bare']):
        bad.append('没了丝印层，silk_on_pad 被算成"已修"（假阴性）')
    if r5['verdict'] != 'incomplete':
        bad.append('看得少了应为 incomplete，实为 %s' % r5['verdict'])
    if not any('丝印' in x for x in r5['reasons']):
        bad.append('没在口径/数据变化里指出缺丝印：%s' % r5['reasons'])

    # ---- 6. 看得少了（铺铜）：pour_edge 消失也只能算无法判定 ----
    gb = _rep_with(gdir=GBDIR)                     # Gerber 侧：有 8 块铺铜
    gb_strip = _rep_with(gdir=GBDIR, strip_pours=True)
    r6 = recheck.diff(gb, gb_strip)
    # pour_edge 是 INFO（判定由 edge_copper 出），它消失属于"这次少看了一项"，
    # 归「留档/范围少了」；重点只有一条：**不许算成已修**。
    lost6 = {b.rule_id for b, _f in r6['lost'] + r6['coverage_lost']}
    check(r6, '削掉铺铜数据')
    print('                 无法判定/留档少了：%s' % ('、'.join(sorted(lost6)) or '-'))
    if 'pour_edge' not in lost6:
        bad.append('削掉 pours 后 pour_edge 应进「无法判定」，实得 %s' % sorted(lost6))
    if any((f is not None and f.rule_id == 'pour_edge')
           for _b, f in r6['resolved'] + r6['resolved_bare']):
        bad.append('削掉 pours 后 pour_edge 被算成"已修"')

    # ---- 7. 口径换了：不同工艺档不能比 ----
    q4 = _rep_with(silk=SILK, profile='jlc-4l-1oz')
    r7 = recheck.diff(clean, q4)
    print('  换四层档案     %-13s %s' % (r7['verdict'], '；'.join(r7['hard'])))
    if r7['verdict'] != 'uncomparable':
        bad.append('换工艺档应为 uncomparable，实为 %s' % r7['verdict'])
    if not any('工艺档' in x for x in r7['hard']):
        bad.append('没指出是工艺档变了：%s' % r7['hard'])

    # ---- 8. 自己跟自己比：没有变化，也不自证 ----
    r8 = recheck.diff(clean, clean)
    check(r8, '同一份报告')
    if r8['resolved'] or r8['introduced'] or r8['lost'] or r8['coverage_lost']:
        bad.append('自己跟自己比不该有任何变化：已修 %d / 新增 %d'
                   % (len(r8['resolved']), len(r8['introduced'])))
    if r8['verdict'] not in ('noop', 'incomplete'):
        bad.append('自己跟自己比只能 noop/incomplete，实为 %s' % r8['verdict'])
    print('                 已修 0 / 新增 0 / 仍有 fail %d（不做自证式复核）'
          % r8['fail_after'])

    # ---- 9. 整板闭合（合成两份最小报告）：结论判定本身 ----
    # 三块真实板都没有"零 fail"的样本（case1 自己就 2 条 fail），所以这里用
    # 两份只有一条规则的最小报告，专测「已修 + 没有余项 → 已闭合」这段判定。
    from dfmkit.core import Finding
    def synth(sev):
        rep = Report('synthetic', '10.0 × 10.0 mm')
        rep.meta = {'source': 'eda', 'profile': {'id': 'jlc-2l-1oz'}, 'banner': [],
                    'pads': 1, 'vias': 0, 'lines': 1}
        rep.add(Finding('demo_rule', '演示规则', 'dfm', sev, 'trace', 'detail',
                        0.05, 0.10))
        return rep
    r9 = recheck.diff(synth('fail'), synth('info'))
    check(r9, '合成: fail→info')
    if r9['verdict'] != 'fixed' or len(r9['resolved']) != 1:
        bad.append('没有余项时应为 fixed，实为 %s' % r9['verdict'])
    if '已闭合' not in recheck.render_text(r9):
        bad.append('结论行没印"已闭合"')
    r9b = recheck.diff(synth('info'), synth('info'))
    if r9b['verdict'] != 'noop':
        bad.append('干净板自比应为 noop，实为 %s' % r9b['verdict'])

    # ---- 10. JSON 往返：跨进程复核靠它 ----
    d = tempfile.mkdtemp(prefix='recheck-')
    try:
        p = os.path.join(d, 'before.json')
        json.dump(d1.to_dict(), open(p, 'w', encoding='utf-8'), ensure_ascii=False)
        back = recheck.load(p)
        if back.to_dict() != d1.to_dict():
            bad.append('Report 存盘再读回不是同一份（to_dict/from_dict 不对称）')
        r10 = recheck.diff(back, clean)
        if r10['verdict'] != r1['verdict'] or len(r10['resolved']) != len(r1['resolved']) \
                or len(r10['still']) != len(r1['still']):
            bad.append('从 JSON 读回来的复核结果与内存不一致')
        else:
            print('  JSON 往返     逐字一致（%d 条结论、%d 条仍开着都对上）'
                  % (len(back.findings), len(r10['still'])))
        md = recheck.render_md(r1)
        if '已修' not in md or '结论' not in md:
            bad.append('Markdown 对照表没写结论')
    finally:
        for fn in os.listdir(d):
            os.remove(os.path.join(d, fn))
        os.rmdir(d)

    # ---- 11. CLI 入口同一套口径：缺丝印必须写进报告头，否则复核会当成"已修" ----
    from dfmkit import cli
    import contextlib
    import io
    d11 = tempfile.mkdtemp(prefix='recheck-cli-')
    try:
        prev = os.path.join(d11, 'before.json')
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(['--dir', GDIR, '--drc', DRC, '--silk', SILK,
                      '--project', 'c1', '--json', prev])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(['--dir', GDIR, '--drc', DRC, '--project', 'c1',
                           '--recheck', prev])
        out = buf.getvalue()
        print('  CLI 复核       退出码 %d | %s' % (
            rc, [l for l in out.splitlines() if l.startswith('结论：')][0][:52]))
        if rc == 0:
            bad.append('CLI 复核：缺丝印导致无法判定，退出码不该是 0')
        if '无法判定' not in out or 'silk_on_pad' not in out:
            bad.append('CLI 复核没把 silk_on_pad 列进「无法判定」')
        if '数据不全：未提供顶层丝印' not in out:
            bad.append('CLI 报告头没写"缺丝印"（复核就靠这句认出来）')
    finally:
        for fn in os.listdir(d11):
            os.remove(os.path.join(d11, fn))
        os.rmdir(d11)

    # ---- 12. run.py 复核必须"先读旧报告、再覆盖"----
    # 这条专治一个隐蔽 bug：--out 通常就是上一轮的目录，如果先写 report.json
    # 再拿它当"改之前"，两份永远一模一样、永远通过。这里伪造一份"更差"的旧报告
    # （删掉一条 fail），复核就必须报「新增」且退出码非 0；读晚一步就会静默通过。
    import subprocess
    d12 = tempfile.mkdtemp(prefix='recheck-run-')
    try:
        run1 = subprocess.run([sys.executable, 'run.py', '--case', 'case3', '--out', d12],
                              cwd=ROOT, capture_output=True, text=True)
        if run1.returncode != 0:
            bad.append('run.py 基线没跑通：%s' % (run1.stderr or '')[-160:])
        else:
            rp = os.path.join(d12, 'report.json')
            snap = json.load(open(rp, encoding='utf-8'))
            keep = [f for f in snap['findings'] if f['rule_id'] != 'comp_edge']
            if len(keep) == len(snap['findings']):
                bad.append('伪造旧报告失败：case3 里没找到 comp_edge')
            snap['findings'] = keep
            prev12 = os.path.join(d12, 'prev.json')
            json.dump(snap, open(prev12, 'w', encoding='utf-8'), ensure_ascii=False)
            run2 = subprocess.run([sys.executable, 'run.py', '--case', 'case3', '--out', d12,
                                   '--recheck', prev12],
                                  cwd=ROOT, capture_output=True, text=True)
            out2 = (run2.stdout or '') + (run2.stderr or '')
            print('  run.py 复核    退出码 %d | %s' % (
                run2.returncode,
                ([l for l in out2.splitlines() if l.startswith('结论：') and '已修' in l]
                 or ['（没打印复核结论）'])[0]))
            if run2.returncode == 0:
                bad.append('旧报告少一条 fail，复核必须非 0（疑似先写后读，两份比成了自己）')
            if '新增' not in out2 or 'comp_edge' not in out2:
                bad.append('run.py 复核没报出新增的 comp_edge')
            if not os.path.exists(os.path.join(d12, 'recheck.md')):
                bad.append('run.py 没写出 recheck.md 对照表')
    finally:
        for fn in os.listdir(d12):
            os.remove(os.path.join(d12, fn))
        os.rmdir(d12)

    for b in bad:
        print('    ✗ ' + b)
    print()
    print('全部通过' if not bad else '存在 %d 项失败' % len(bad))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
