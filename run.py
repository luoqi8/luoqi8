# -*- coding: utf-8 -*-
"""一条命令跑完整条流水线：导出 → 检查 → 出报告。

    # 从 EDA 工程开始（会调 tools/export.py）
    python run.py --project "/path/to/板.eprj3" --out out/

    # 从已有的几何数据开始（不装 EDA 也能跑）
    python run.py --dir cases/case3/geometry --drc cases/case3/drc.json \
        --silk cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO --name DFM-BadCase --out out/case3

    # 跑仓库自带案例
    python run.py --case case3 --out out/case3

产物：out/report.html（可点开看板子）、report.md、report.json，以及 report.txt 的控制台副本。
"""
import argparse, json, os, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from dfmkit import geom, dfm, drc, merge, profiles, render
from dfmkit.cli import load_data
from dfmkit.core import Report


def export_from_eda(project, out_dir, extra):
    """调 tools/export.py 拉数据。子进程隔离：EDA 崩了不影响分析。"""
    cmd = [sys.executable, os.path.join(ROOT, 'tools', 'export.py'),
           '--project', os.path.abspath(project), '--out', out_dir] + extra
    print('  $ ' + ' '.join(cmd[1:]))
    rc = subprocess.call(cmd)
    if rc != 0:
        sys.exit('导出失败（退出码 %d）。若是会话问题，先确认编辑器开着该工程，'
                 '或用 --export-args "--session <id>" 指定。' % rc)


def analyse(gdir, drc_path, silk, name, profile, caps_override=None):
    data = load_data(gdir)
    pmeta, caps = profiles.load(profile)
    if caps_override:
        caps = dict(caps, **caps_override)
    rep = Report(name, '%.1f × %.1f mm' % ((data['out'][2] - data['out'][0]) * geom.MIL,
                                           (data['out'][3] - data['out'][1]) * geom.MIL))
    rep.meta = {'profile': pmeta, 'banner': profiles.describe(pmeta, caps),
                'pads': len(data['pads']), 'vias': len(data['vias']), 'lines': len(data['lines'])}
    for f in dfm.run(data, caps, silk):
        rep.add(f)
    if drc_path:
        df, state, total = drc.load(json.load(open(drc_path, encoding='utf-8')))
        rep.meta['drc'] = {'state': state, 'total': total}
        rep.findings = merge.merge(df, rep.findings)
    return rep, data


def verdict(rep):
    c = rep.counts()
    cov = rep.coverage()
    if c['fail']:
        return '不可直接下单 — %d 项越界，%d 项踩线' % (c['fail'], c['warn'])
    if c['warn']:
        return '可下单，但有 %d 项踩在工艺边缘' % c['warn']
    return '无越界项'


def main(argv=None):
    ap = argparse.ArgumentParser(description='DFM Agent 流水线入口')
    ap.add_argument('--project', help='EDA 工程文件；给了就先导出')
    ap.add_argument('--out', default='out', help='输出目录（默认 out/）')
    ap.add_argument('--case', help='直接跑仓库自带案例（case1/case2/case3）')
    ap.add_argument('--dir', help='已有几何数据目录')
    ap.add_argument('--drc', help='已有 DRC JSON')
    ap.add_argument('--silk', help='已有丝印 GTO')
    ap.add_argument('--name', help='报告里的工程名')
    ap.add_argument('--profile', default='jlc-2l-1oz')
    ap.add_argument('--export-args', default='', help='透传给 tools/export.py 的额外参数')
    ap.add_argument('--open', action='store_true', help='完成后打开 HTML 报告')
    a = ap.parse_args(argv)

    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    t0 = time.time()

    # --- 1. 定数据来源 ---
    if a.case:
        cdir = os.path.join(ROOT, 'cases', a.case)
        if not os.path.isdir(cdir):
            sys.exit('没有案例 %s' % a.case)
        gdir = os.path.join(cdir, 'geometry')
        drc_path = os.path.join(cdir, 'drc.json')
        silk = os.path.join(cdir, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')
        name = a.name or {'case1': '555-BreathLight', 'case2': '64器件圆弧框板',
                          'case3': 'DFM-BadCase'}.get(a.case, a.case)
        print('[1/3] 使用自带案例 %s' % a.case)
    elif a.dir:
        gdir, drc_path, silk = a.dir, a.drc, a.silk
        name = a.name or os.path.basename(os.path.dirname(os.path.abspath(a.dir))) or 'project'
        print('[1/3] 使用已有几何数据 %s' % a.dir)
    elif a.project:
        print('[1/3] 从 EDA 工程导出 …')
        gdir = os.path.join(out, 'geometry')
        drc_path = os.path.join(out, 'drc.json')
        silk = os.path.join(out, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')
        name = a.name or os.path.splitext(os.path.basename(os.path.abspath(a.project)))[0]
        export_from_eda(a.project, out, [x for x in a.export_args.split() if x])
    else:
        ap.error('需要 --project / --dir / --case 三者之一')

    # --- 2. 分析 ---
    print('[2/3] 检查 …')
    for p in (os.path.join(gdir, 'board_final.json'), drc_path):
        if p and not os.path.exists(p):
            sys.exit('缺文件 %s' % p)
    rep, data = analyse(gdir, drc_path, silk if silk and os.path.exists(silk) else None,
                        name, a.profile)

    # --- 3. 出报告 ---
    print('[3/3] 出报告 …')
    cmd = 'python run.py --case %s' % a.case if a.case else \
        'python -m dfmkit.cli --dir %s --drc %s' % (gdir, drc_path)
    files = {
        'report.html': render.html(rep, data, silk_name=os.path.basename(silk) if silk else None,
                                   command=cmd),
        'report.md': rep.markdown(),
        'report.json': json.dumps(rep.to_dict(), ensure_ascii=False, indent=1),
        'report.txt': rep.text(),
    }
    for fn, content in files.items():
        with open(os.path.join(out, fn), 'w', encoding='utf-8') as f:
            f.write(content)

    print()
    print(rep.text())
    print('\n结论：%s' % verdict(rep))
    print('产物：%s（%s）' % (out, ', '.join(files)))
    print('耗时 %.1fs' % (time.time() - t0))

    if a.open:
        h = os.path.join(out, 'report.html')
        try:
            if os.name == 'nt':
                os.startfile(h)          # noqa: 只在 Windows 有
            else:
                subprocess.call(['open' if sys.platform == 'darwin' else 'xdg-open', h])
        except Exception as e:
            print('（自动打开失败：%s，手动打开 %s）' % (e, h))
    return 0


if __name__ == '__main__':
    sys.exit(main())
