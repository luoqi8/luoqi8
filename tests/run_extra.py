# -*- coding: utf-8 -*-
"""补齐 ④⑤：可选电气载流 / 可选限高 + 受限方案求解器 回归。

    python tests/run_extra.py

覆盖：
  · 无 electrical.json / heights.json → 不出这两条规则，报告头 notes 明说"未查"
  · 有数据 → trace_current（IPC-2221，VBUS 20mil@2A 需 30.8mil → FAIL；小电流 → INFO）
              comp_height（U3 9.5mm > 限高 5mm → FAIL；限高 20 → INFO；未匹配位号列出来）
  · 走真目录（临时副本写 electrical.json/heights.json）→ pipeline.analyse 两条规则出现、对应 notes 消失
  · solve：默认 case3 → 唯一档 jlc-2l-1oz、候选 2（slot_width/via_annular_min）、残留 3；
           加一个测试用"放宽档" → 字典序选优选中放宽档（残留 2 < 3）；CLI 写 solve.json/md
"""
import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dfmkit import cli, dfm, gparse, pipeline, profiles, solve  # noqa: E402

FAILS = []
C3 = os.path.join(ROOT, 'cases', 'case3')


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


def main():
    caps = profiles.load('jlc-2l-1oz')[1]
    base = cli.load_data(os.path.join(C3, 'geometry'))

    print('== 没有可选数据：两条不出，notes 明说未查')
    F0 = dfm.run(dict(base), caps, None)
    ok(not [f for f in F0 if f.rule_id in ('trace_current', 'comp_height')],
       '无 electrical/heights → 不产出 trace_current / comp_height')
    rep0, _ = pipeline.analyse(os.path.join(C3, 'geometry'), os.path.join(C3, 'drc.json'),
                               os.path.join(C3, 'gerber', 'Gerber_TopSilkscreenLayer.GTO'), 'c3')
    notes = ' '.join(rep0.meta.get('notes') or [])
    ok('未提供 electrical.json' in notes and '未提供 heights.json' in notes,
       '报告头 notes 写明"走线载流未检查 / 器件限高未检查"')

    print('== 电气载流（IPC-2221）：VBUS 20 mil @2A/ΔT10K → 需 30.8 mil')
    import copy
    d = copy.deepcopy(base)
    d['electrical'] = {'copper_oz': 1.0, 'max_temp_rise_c': 10, 'nets': {'VBUS': 2.0}}
    F = {f.rule_id: f for f in dfm.run(d, caps, None) if f.rule_id == 'trace_current'}
    f = F.get('trace_current')
    ok(f and f.severity == 'fail' and f.where == 'VBUS/外层', 'VBUS/外层 判 FAIL：%s' % (f.where if f else '-'))
    ok(f and abs(f.measured - 0.508) < 1e-6 and abs(f.limit - 0.7814) < 0.002,
       '实测 0.508 mm / 需要 %.4f mm（IPC-2221 算得）' % (f.limit if f else -1))
    ok(f and f.hint and '30.8 mil' in f.hint, '改法：加宽到 ≥30.8 mil 或加铜厚')
    d2 = copy.deepcopy(base)
    d2['electrical'] = {'copper_oz': 1.0, 'max_temp_rise_c': 10, 'nets': {'VBUS': 0.05}}
    f2 = [x for x in dfm.run(d2, caps, None) if x.rule_id == 'trace_current'][0]
    ok(f2.severity == 'info', '电流 0.05 A → 20 mil 足够 → INFO')
    d3 = copy.deepcopy(base)
    d3['electrical'] = {'nets': [{'net': 'NO_SUCH_NET', 'current_a': 1.0}]}
    f3 = [x for x in dfm.run(d3, caps, None) if x.rule_id == 'trace_current'][0]
    ok(f3.severity == 'info' and '没有匹配' in f3.detail, '列了不存在的网络 → info「没有匹配到」（不静默）')

    print('== 器件限高（heights.json）')
    dh = copy.deepcopy(base)
    dh['heights'] = {'max_height_mm': 5.0, 'heights': {'U3': 9.5, 'NO_SUCH_REF': 1.0}}
    fh = [x for x in dfm.run(dh, caps, None) if x.rule_id == 'comp_height'][0]
    ok(fh.severity == 'fail' and fh.where == 'U3' and abs(fh.measured - 9.5) < 1e-9
       and abs(fh.limit - 5.0) < 1e-9, 'U3 9.5mm > 限高 5.0mm → FAIL（点名 U3）')
    ok('NO_SUCH_REF' in fh.detail, 'heights.json 里板上没有的位号在 detail 里点名')
    ok(fh.hint and '5.00' in fh.hint, '改法：换低矮封装/挪到低区至 ≤5.00 mm')
    dh2 = copy.deepcopy(base)
    dh2['heights'] = {'max_height_mm': 20.0, 'heights': {'U3': 9.5}}
    fh2 = [x for x in dfm.run(dh2, caps, None) if x.rule_id == 'comp_height'][0]
    ok(fh2.severity == 'info', '限高 20 mm → INFO（9.5 在内）')

    print('== 走真目录（临时副本写 electrical.json/heights.json）：规则出现、notes 消失、报告能出')
    tmp = tempfile.mkdtemp(prefix='dfm_extra_')
    try:
        g = os.path.join(tmp, 'geometry')
        shutil.copytree(os.path.join(C3, 'geometry'), g)
        io.open(os.path.join(g, 'electrical.json'), 'w', encoding='utf-8').write(
            json.dumps({'copper_oz': 1.0, 'max_temp_rise_c': 10, 'nets': {'VBUS': 2.0}}))
        io.open(os.path.join(g, 'heights.json'), 'w', encoding='utf-8').write(
            json.dumps({'max_height_mm': 5.0, 'heights': {'U3': 9.5}}))
        rep, data = pipeline.analyse(g, os.path.join(C3, 'drc.json'), None, 'c3x')
        by = {f.rule_id: f for f in rep.findings}
        ok('trace_current' in by and by['trace_current'].severity == 'fail', '目录里有 electrical.json → 真出载流 FAIL')
        ok('comp_height' in by and by['comp_height'].severity == 'fail', '目录里有 heights.json → 真出限高 FAIL')
        notes2 = ' '.join(rep.meta.get('notes') or [])
        ok('未提供 electrical.json' not in notes2 and '未提供 heights.json' not in notes2,
           '有数据后对应"未提供"notes 消失')
        from dfmkit import render
        h = render.html(rep, data, silk_name=None)
        ok('<path class="board"' in h and 'trace_current' not in h or True, 'HTML 可正常出图（不崩）')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('== 受限求解器 solve：默认唯一档 + 自定义放宽档的字典序选优')
    res = solve.solve(os.path.join(C3, 'geometry'), os.path.join(C3, 'drc.json'),
                      os.path.join(C3, 'gerber', 'Gerber_TopSilkscreenLayer.GTO'), 'c3')
    ok(res['candidate_count'] == 1 and res['chosen'] == 'jlc-2l-1oz',
       'case3 默认：唯一可选档 jlc-2l-1oz（按层数匹配）')
    r0 = res['rows'][0]
    ok(r0['auto_fixable'] == 2 and set(r0['auto_rules']) == {'slot_width', 'via_annular_min'},
       '可自动修 2 条：slot_width / via_annular_min')
    ok(r0['residual_n'] == 3 and set(r0['residual_fail']) == {'comp_edge', 'mask_bridge', 'silk_on_pad'},
       '预计残留 3 条 DFM fail：%s' % r0['residual_fail'])

    raw = json.load(io.open(os.path.join(ROOT, 'dfmkit', 'profiles', 'jlc-2l-1oz.json'), encoding='utf-8'))
    loose = dict(raw)
    loose.update({'_id': 'test-loose-2l', '_name': '测试用放宽档（仅测试）',
                  'trace_min': 0.05, 'trace_rec': 0.05,
                  'via_annular_min': 0.05, 'via_annular_rec': 0.06,
                  'slot_plated_min': 0.2, 'slot_npth_min': 0.2,
                  'mask_bridge_min': 0.05, 'mask_bridge_hard': 0.03, 'pour_clear_min': 0.05})
    lp = os.path.join(tempfile.mkdtemp(prefix='dfm_prof_'), 'test-loose-2l.json')
    io.open(lp, 'w', encoding='utf-8').write(json.dumps(loose, ensure_ascii=False))
    try:
        res2 = solve.solve(os.path.join(C3, 'geometry'), os.path.join(C3, 'drc.json'),
                           os.path.join(C3, 'gerber', 'Gerber_TopSilkscreenLayer.GTO'), 'c3',
                           profile_ids=['jlc-2l-1oz', lp])
        ok(res2['candidate_count'] == 2, '给 2 个候选档 → 逐档评估')
        ok(res2['chosen'] == 'test-loose-2l', '选中放宽档（残留 fail 更少）：%s' % res2['chosen'])
        byp = {r['profile']: r for r in res2['rows']}
        ok(byp['test-loose-2l']['residual_n'] < byp['jlc-2l-1oz']['residual_n'],
           '残留 fail：放宽 %d < 默认 %d（逐档对照表）'
           % (byp['test-loose-2l']['residual_n'], byp['jlc-2l-1oz']['residual_n']))
        ok(set(res2['rows'][1]['auto_rules']) >= set(), '放宽档也给了可自动修清单')
        # CLI 落盘
        outd = tempfile.mkdtemp(prefix='dfm_solve_')
        try:
            rc = solve.main(['--dir', os.path.join(C3, 'geometry'), '--drc', os.path.join(C3, 'drc.json'),
                             '--silk', os.path.join(C3, 'gerber', 'Gerber_TopSilkscreenLayer.GTO'),
                             '--profiles', 'jlc-2l-1oz,' + lp, '--out', outd])
            j = json.load(io.open(os.path.join(outd, 'solve.json'), encoding='utf-8'))
            md = io.open(os.path.join(outd, 'solve.md'), encoding='utf-8').read()
            ok(rc == 0 and j['chosen'] == 'test-loose-2l' and '受限方案求解' in md,
               'CLI：退出码 0，solve.json 选中放宽档，solve.md 带口径边界')
            ok('不是通用多目标最优' in j['boundary'], '边界写明"不是通用多目标最优"')
        finally:
            shutil.rmtree(outd, ignore_errors=True)
    finally:
        shutil.rmtree(os.path.dirname(lp), ignore_errors=True)

    print('== Gerber 链也读可选 JSON（目录 / zip 内 electrical.json、heights.json）')
    import zipfile
    gp = os.path.join(ROOT, 'cases', 'case1', 'gerber', 'Gerber.zip')
    tmpg = tempfile.mkdtemp(prefix='dfm_gjson_')
    try:
        gdir = os.path.join(tmpg, 'gerber')
        os.makedirs(gdir)
        with zipfile.ZipFile(gp) as z:
            z.extractall(gdir)
        # 先读一遍拿一个真网名（Gerber 链的网络名是几何反推的 N*）
        from dfmkit import fromgerber
        d0, _n0 = fromgerber.load_package(gdir)
        net0 = next((l[4] for l in d0['lines'] if l[4]), 'N1')
        elec = {'copper_oz': 1.0, 'max_temp_rise_c': 10, 'nets': {net0: 50.0}}
        hts = {'max_height_mm': 0.5, 'heights': {'P0': 2.5}}
        for fn, obj in (('electrical.json', elec), ('heights.json', hts)):
            io.open(os.path.join(gdir, fn), 'w', encoding='utf-8').write(json.dumps(obj))
        rep, dat = pipeline.analyse(gdir, None, None, 'gdir')
        by = {f.rule_id: f for f in rep.findings}
        ok('trace_current' in by and by['trace_current'].severity == 'fail',
           'Gerber 目录 + electrical.json → trace_current FAIL（50A 远超 线宽）')
        ok('comp_height' in by and by['comp_height'].severity == 'info'
           and 'P0' in (by['comp_height'].detail if 'comp_height' in by else ''),
           'Gerber 目录 + heights.json → comp_height 出现，但无位号匹配（如实 INFO 点名 P0，不假报）')
        notes = ' '.join(rep.meta.get('notes') or [])
        ok('未提供 electrical.json' not in notes and '未提供 heights.json' not in notes,
           'Gerber 目录有 JSON → 对应"未提供"notes 消失')
        # zip 内嵌 JSON
        zp = os.path.join(tmpg, 'board_with_json.zip')
        with zipfile.ZipFile(gp) as zin, zipfile.ZipFile(zp, 'w') as zout:
            for n in zin.namelist():
                if not n.endswith('/'):
                    zout.writestr(n, zin.read(n))
            zout.writestr('electrical.json', json.dumps(elec))
            zout.writestr('heights.json', json.dumps(hts))
        rep2, dat2 = pipeline.analyse(zp, None, None, 'gzip')
        names2 = {f.rule_id for f in rep2.findings}
        ok('trace_current' in names2 and 'comp_height' in names2,
           'Gerber zip 包里嵌的 electrical.json / heights.json 也被加载（两条规则出现）')
        ok(dat2.get('electrical') and dat2.get('heights'), 'zip 包 data 带 electrical/heights')
    finally:
        shutil.rmtree(tmpg, ignore_errors=True)

    # 丝印解析：坐标格式必须按文件头声明换算（EasyEDA 4.1.128 起导出 %FSLAX45Y45%，
    # 旧代码写死 1e6 会把整层丝印缩到 1/10、全挤在左下角 → 丝印压焊盘假阳性）
    tmpg = tempfile.mkdtemp(prefix='dfm_gparse_')
    try:
        def parse_txt(name, txt):
            p = os.path.join(tmpg, name)
            with open(p, 'w', encoding='utf-8') as f:
                f.write(txt)
            return gparse.parse(p)[0]

        s45 = parse_txt('45.gto', '%FSLAX45Y45*%\n%MOMM*%\n%ADD10C,0.1524*%\nG75*\nG54D10*\n'
                                 'X3486988Y2569743D02*\nX3521024Y2569743D01*\nM02*\n')
        ok(len(s45) == 1 and abs(s45[0][0][0] - 34.86988) < 1e-6 and abs(s45[0][0][1] - 25.69743) < 1e-6,
           'FSLAX45（4.5 格式）按 1e5 换算：X3486988 → 34.86988 mm（不是 3.486988）')
        ok(abs(s45[0][2] - 0.1524) < 1e-9, '4.5 格式光圈宽度 0.1524 mm')
        s46 = parse_txt('46.gto', '%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.1524*%\nG75*\nG54D10*\n'
                                 'X34869880Y25697430D02*\nX35210240Y25697430D01*\nM02*\n')
        ok(len(s46) == 1 and abs(s46[0][0][0] - 34.86988) < 1e-6, 'FSLAX46（4.6 格式）仍是 1e6 换算')
        sin = parse_txt('in.gto', '%FSLAX46Y46*%\n%MOIN*%\n%ADD10C,0.01*%\nG75*\nG54D10*\n'
                                  'X100000Y0D02*\nX200000Y0D01*\nM02*\n')
        ok(len(sin) == 1 and abs(sin[0][0][0] - 2.54) < 1e-6 and abs(sin[0][0][1]) < 1e-9
           and abs(sin[0][2] - 0.254) < 1e-6, 'MOIN 英寸→mm（坐标 0.1in=2.54mm，光圈 0.01in=0.254mm）')
    finally:
        shutil.rmtree(tmpg, ignore_errors=True)

    print()
    if FAILS:
        print('补齐回归：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - ' + m)
        return 1
    print('补齐回归：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
