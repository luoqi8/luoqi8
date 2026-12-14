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

改完再跑一遍、想看"到底修了没有"：

    python run.py --case case3 --out out/case3 --recheck out/case3/report.json
    # 复核是拿上一轮的 report.json 做差集（读在覆盖之前），另出 out/case3/recheck.md；
    # 有回归 / 无法判定时退出码非 0，可直接挂 CI。
"""
import argparse, json, os, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from dfmkit import recheck, render
from dfmkit.pipeline import analyse, verdict


def export_from_eda(project, out_dir, extra):
    """调 tools/export.py 拉数据。子进程隔离：EDA 崩了不影响分析。"""
    cmd = [sys.executable, os.path.join(ROOT, 'tools', 'export.py'),
           '--project', os.path.abspath(project), '--out', out_dir] + extra
    print('  $ ' + ' '.join(cmd[1:]))
    rc = subprocess.call(cmd)
    if rc != 0:
        sys.exit('导出失败（退出码 %d）。若是会话问题，先确认编辑器开着该工程，'
                 '或用 --export-args "--session <id>" 指定。' % rc)


def main(argv=None):
    ap = argparse.ArgumentParser(description='DFM Agent 流水线入口')
    ap.add_argument('--project', help='EDA 工程文件；给了就先导出')
    ap.add_argument('--out', default='out', help='输出目录（默认 out/）')
    ap.add_argument('--case', help='直接跑仓库自带案例（case1/case2/case3）')
    ap.add_argument('--dir', help='已有几何数据目录')
    ap.add_argument('--gerber', help='Gerber/Excellon 包（zip 或目录），任何 EDA 导出的都行')
    ap.add_argument('--drc', help='已有 DRC JSON')
    ap.add_argument('--silk', help='已有丝印 GTO')
    ap.add_argument('--name', help='报告里的工程名')
    ap.add_argument('--profile', help='工艺档案 id（不填按层数自动选：有内层走多层档）')
    ap.add_argument('--export-args', default='', help='透传给 tools/export.py 的额外参数')
    ap.add_argument('--open', action='store_true', help='完成后打开 HTML 报告')
    ap.add_argument('--recheck', metavar='PREV.json',
                    help='二次复核：与上一轮的 report.json 做差集（先读进内存，不会被本轮覆盖）')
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
    elif a.gerber:
        gdir, drc_path, silk = a.gerber, a.drc, a.silk
        name = a.name or os.path.splitext(os.path.basename(os.path.abspath(a.gerber)))[0] or 'gerber'
        print('[1/3] 读取 Gerber 包 %s' % a.gerber)
    elif a.project:
        print('[1/3] 从 EDA 工程导出 …')
        gdir = os.path.join(out, 'geometry')
        drc_path = os.path.join(out, 'drc.json')
        silk = os.path.join(out, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')
        name = a.name or os.path.splitext(os.path.basename(os.path.abspath(a.project)))[0]
        export_from_eda(a.project, out, [x for x in a.export_args.split() if x])
    else:
        ap.error('需要 --project / --dir / --gerber / --case 四者之一')

    # --- 2. 分析 ---
    print('[2/3] 检查 …')
    if a.gerber:
        # Gerber 包里没有 board_final.json，只校验包本身存在
        if not os.path.exists(a.gerber):
            sys.exit('Gerber 包不存在：%s' % a.gerber)
    else:
        for p in (os.path.join(gdir, 'board_final.json'), drc_path):
            if p and not os.path.exists(p):
                sys.exit('缺文件 %s' % p)
    rep, data = analyse(gdir, drc_path, silk if silk and os.path.exists(silk) else None,
                        name, a.profile)

    # 复核要在写 report.json **之前**读进来：--out 常常就是上一轮的目录，
    # 先写后读会把"改之前"换成"改之后"，两份一模一样、永远通过（这类 bug 最隐蔽）。
    prev = None
    if a.recheck:
        if not os.path.exists(a.recheck):
            sys.exit('复核失败：找不到上一轮的报告 %s' % a.recheck)
        prev = recheck.load(a.recheck)

    # --- 3. 出报告 ---
    print('[3/3] 出报告 …')
    cmd = 'python run.py --case %s' % a.case if a.case else (
        'python run.py --gerber %s' % a.gerber if a.gerber
        else 'python -m dfmkit.cli --dir %s --drc %s' % (gdir, drc_path))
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
    rc = 0
    if prev is not None:
        res = recheck.diff(prev, rep)
        md = os.path.join(out, 'recheck.md')
        with open(md, 'w', encoding='utf-8') as f:
            f.write(recheck.render_md(res, '%s · 二次复核' % name))
        print('\n' + recheck.render_text(res))
        print('复核对照：%s' % md)
        rc = 2 if res['verdict'] == 'uncomparable' else (
            0 if res['verdict'] in ('fixed', 'noop') else 1)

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
    return rc


if __name__ == '__main__':
    sys.exit(main())
