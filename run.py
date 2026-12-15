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

只改"单向安全"的那几类，改在工程副本上，改完自己复核：

    python run.py --project "/path/to/板.eprj3" --fix --out out/fix
    # 1) 导出原工程 → 改前报告；2) 拷一份副本、把可改的落上去（原工程一个字节不动）；
    # 3) 重新导出副本；4) 重算；5) 与改前报告做差集 → out/fix/repair.md。
    # 副本在 out/fix/<名字>.eprj3，打开它就是改好的工程；回滚见 dfmkit/repair.py。
"""
import argparse, io, json, os, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from dfmkit import recheck, render, repair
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


def _attribute(patch, adir):
    """把原生 DRC 的违规归因到我们改过的规则。

    违规记录里 obj1/obj2 就是图元 id，和账本里的 prim id 是同一个命名空间
    （实测：obj2 'dedf519850fceb9d' ↔ 账本 'VIA dedf519850fceb9d · GND'）。
    违规对象里没有我们改过的图元时返回空 —— 那说明归因失败，走全量回滚。
    """
    edited = {}
    for e in patch.edits:
        pid = e.prim.split(' ')[1] if len(e.prim.split(' ')) > 1 else e.prim
        edited[pid] = e.rule
    try:
        drc = json.load(open(os.path.join(adir, 'drc.json'), encoding='utf-8'))
    except Exception:
        return set()
    guilty = set()
    for v in drc.get('violations') or []:
        for k in ('obj1', 'obj2'):
            rule = edited.get(v.get(k))
            if rule:
                guilty.add(rule)
    return guilty


def fix_loop(a):
    """受限自动修复闭环。五步，每步的产物都落在 --out 里：

        out/
        ├── before/           改前导出 + report.json（复核的基准）
        ├── <名字>.eprj3/     工程副本（真正的改动在这，原工程一个字节不动）
        ├── after/            改后导出
        ├── report.*          改后报告（html/md/json/txt）
        ├── repair.md/.json   改了什么 + 没改什么 + 复核结论
        └── recheck.md        二次复核（与 repair.md 里是同一份差集）

    改前报告优先复用 --recheck 给的：源工程没被改过时，那份报告就是"改前"，
    不用再导一次。给不出就走一遍完整导出，闭环不依赖外部状态。
    """
    if not a.project:
        sys.exit('--fix 要写回工程，必须给 --project（修复改的是工程，不是 Gerber 包）')
    src = os.path.abspath(a.project)
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    name = a.name or os.path.splitext(os.path.basename(src))[0]
    extra = [x for x in a.export_args.split() if x]
    silk = lambda d: os.path.join(d, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')
    t0 = time.time()

    # --- 1. 改之前 ---
    prev = None
    if a.recheck:
        if not os.path.exists(a.recheck):
            sys.exit('找不到改前的报告 %s' % a.recheck)
        prev = recheck.load(a.recheck)
        print('[1/5] 改前报告沿用 %s' % a.recheck)
    else:
        bdir = os.path.join(out, 'before')
        print('[1/5] 导出原工程，出改前报告 …')
        export_from_eda(src, bdir, extra)
        prev, _ = analyse(os.path.join(bdir, 'geometry'), os.path.join(bdir, 'drc.json'),
                          silk(bdir), name, a.profile)
        with open(os.path.join(bdir, 'report.json'), 'w', encoding='utf-8') as f:
            f.write(json.dumps(prev.to_dict(), ensure_ascii=False, indent=1))

    # --- 2. 副本 + 落改动 ---
    dst = os.path.join(out, name + '.eprj3')
    print('[2/5] 在副本上落改动（%s → %s）…' % (src, dst))
    patch, refused = repair.fix(src, dst, prev, a.fix_pcb)
    print(repair.render_text(patch, None, refused))
    md = os.path.join(out, 'repair.md')
    with open(md, 'w', encoding='utf-8') as f:
        f.write(repair.render_md(patch, None, refused))
    with open(os.path.join(out, 'repair.json'), 'w', encoding='utf-8') as f:
        json.dump(patch.to_dict(), f, ensure_ascii=False, indent=1)
    if not patch.edits:
        print('\n没有可自动改的条目，闭环到此为止（哪些该改、为什么没改 → %s）' % md)
        return 1

    # --- 3. 重新导出副本（改过孔径/槽宽，铺铜必须先重算，否则 DRC 拿旧 anti-pad 说事）---
    adir = os.path.join(out, 'after')
    print('[3/5] 重新导出副本（带重铺铜）…')
    export_from_eda(dst, adir, extra + ['--repour'])

    # --- 4. 重算 ---
    print('[4/5] 重算 …')
    after, data = analyse(os.path.join(adir, 'geometry'), os.path.join(adir, 'drc.json'),
                          silk(adir), name, a.profile)

    # --- 5. 复核；判回归就归因到规则、只撤被否的那条，再验一轮 ---
    print('[5/5] 复核（改前 vs 改后）…')
    res = recheck.diff(prev, after)
    rolled_back_all = False
    if res['verdict'] == 'regressed':
        guilty = _attribute(patch, adir)
        if guilty and len(guilty) < len({e.rule for e in patch.edits}):
            # 重铺铜时 EDA 已把副本落过盘，逐行回滚不可靠 —— 从源工程重放保留的改动
            print('      复核判回归，违规对象归因到 %s —— 从源重放，只保留其余改动'
                  % '、'.join(sorted(guilty)))
            repair.reapply(patch, src,
                           keep_rules={e.rule for e in patch.edits} - guilty)
            adir = os.path.join(out, 'after2')
            print('      撤掉 %s，重新导出再验一轮 …' % '、'.join(sorted(guilty)))
            export_from_eda(dst, adir, extra + ['--repour'])
            after, data = analyse(os.path.join(adir, 'geometry'),
                                  os.path.join(adir, 'drc.json'), silk(adir), name, a.profile)
            res = recheck.diff(prev, after)
        else:
            # 归因不出具体规则（违规对象对不上改动，或每条规则都有嫌疑）：
            # 全量回滚，宁可这轮白跑也不留一个"改坏了的副本"。
            rules = sorted({e.rule for e in patch.edits})
            print('      复核判回归且无法归因到单条规则 —— 全量回滚 %s' % '、'.join(rules))
            repair.reapply(patch, src, keep_rules=[])      # 空集 = 干净副本
            rolled_back_all = True
            after, data = None, None          # 副本回到原样，结论以改前报告为准
            res = recheck.diff(prev, prev)
    with open(os.path.join(out, 'recheck.md'), 'w', encoding='utf-8') as f:
        f.write(recheck.render_md(res, '%s · 修复复核' % name))
    with open(md, 'w', encoding='utf-8') as f:
        f.write(repair.render_md(patch, res, refused))     # 覆盖：带上复核结论的完整版
    with open(os.path.join(out, 'repair.json'), 'w', encoding='utf-8') as f:
        json.dump(patch.to_dict(), f, ensure_ascii=False, indent=1)

    if not rolled_back_all:
        cmd = 'python run.py --project %s --fix --out %s' % (src, out)
        files = {
            'report.html': render.html(after, data, silk_name=os.path.basename(silk(adir)),
                                       command=cmd),
            'report.md': after.markdown(),
            'report.json': json.dumps(after.to_dict(), ensure_ascii=False, indent=1),
            'report.txt': after.text(),
        }
        for fn, content in files.items():
            with open(os.path.join(out, fn), 'w', encoding='utf-8') as f:
                f.write(content)

    print()
    if rolled_back_all:
        print('这轮自动修复被复核整体否决，副本已逐行还原（明细见 %s）。' % md)
        print('改前报告就是最终结论，不再单独出"改后报告"。')
    else:
        print(after.text())
    print('\n' + recheck.render_text(res))
    print('修复对照：%s' % md)
    print('复核对照：%s' % os.path.join(out, 'recheck.md'))
    rc = 2 if res['verdict'] == 'uncomparable' else (0 if res['verdict'] in ('fixed', 'noop') else 1)
    print('产物：%s（副本在 %s，打开它就是改好的工程）' % (out, dst))
    print('耗时 %.1fs' % (time.time() - t0))
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(description='DFM Agent 流水线入口')
    ap.add_argument('--project', help='EDA 工程文件；给了就先导出')
    ap.add_argument('--out', default='out', help='输出目录（默认 out/）')
    ap.add_argument('--case', help='直接跑仓库自带案例（case1/case2/case3/case4）')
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
    ap.add_argument('--fix', action='store_true',
                    help='受限自动修复闭环：改前报告 → 副本落改动 → 重新导出 → 复核（需要 --project）')
    ap.add_argument('--fix-pcb', help='工程里有多个 PCB 时指定（名称/文件名/序号）')
    a = ap.parse_args(argv)

    if a.fix:
        return fix_loop(a)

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
                          'case3': 'DFM-BadCase',
                          'case4': '4L-Array-Injected'}.get(a.case, a.case)
        # 案例自带说明（合成/缺数据的免责声明）→ 进报告头 banner
        notes = []
        _npth = os.path.join(cdir, 'notes.txt')
        if os.path.exists(_npth):
            notes = [ln.strip() for ln in io.open(_npth, encoding='utf-8') if ln.strip()]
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
                        name, a.profile, notes=locals().get('notes'))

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
