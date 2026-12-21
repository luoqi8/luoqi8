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

批量检测（一次跑多块板，逐包独立、失败不拖累全局）：

    python run.py --many boards/                    # 目录里的 zip 递归逐包查
    python run.py --many "boards/*.zip" --out out/batch
    python run.py --many a.zip b.zip --profile jlc-2l-1oz --timeout 120

    # 每个包装到 <out>/batch/<包名>/（默认；给了 --out 就直接放在 <out>/<包名>/），
    # 汇总表写 batch.csv（Excel 可直接开）和 batch.md。
    # 单包失败或超时只记在那一行，其余包照常检查；--many 只接受 --out/--profile/--timeout。
    # 退出码：0 = 所有包都检测完成（板子本身判 FAIL 也算完成）；
    #         1 = 至少一个包检测失败或超时；2 = 用法/输入有误（路径不存在、glob 没匹配到、
    #         目录里既没有 zip 也没有板数据、--many 与其他入口参数混用）。
"""
import argparse, csv, io, json, os, re, shutil, subprocess, sys, tempfile, time, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from dfmkit import recheck, render, repair
from dfmkit.core import Report
from dfmkit.pipeline import analyse, locate, verdict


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
    out = os.path.abspath(a.out or 'out')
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


# ---------- 批量检测 ----------

def _slug(text):
    """包名 → 安全目录名（Windows 非法字符、空白、保留设备名都处理掉）。"""
    s = (text or '').strip()
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', s)
    s = re.sub(r'\s+', '_', s).strip('._ ')
    if not s:
        s = 'board'
    stem = s.split('.')[0].upper()
    reserved = ({'CON', 'PRN', 'AUX', 'NUL'}
                | {'COM%d' % i for i in range(1, 10)}
                | {'LPT%d' % i for i in range(1, 10)})
    if stem in reserved:
        s = '_' + s
    return s[:80]


def _zip_walk(root):
    out = []
    for d, dirs, fs in os.walk(root):
        dirs[:] = sorted(x for x in dirs if not x.startswith('.') and x != '__pycache__')
        for f in sorted(fs):
            if f.lower().endswith('.zip'):
                out.append(os.path.join(d, f))
    out.sort(key=lambda p: os.path.relpath(p, root).replace('\\', '/').lower())
    return out


def _is_board_dir(d):
    """不往深处找：目录自身或常规的 geometry/、gerber/ 子目录里有板数据。"""
    def gerberish(files):
        return any(f.lower().endswith(('.gtl', '.gbl', '.gko', '.gto', '.drl')) for f in files)
    if os.path.exists(os.path.join(d, 'board_final.json')):
        return True
    try:
        top = os.listdir(d)
    except OSError:
        return False
    if gerberish(top):
        return True
    if os.path.exists(os.path.join(d, 'geometry', 'board_final.json')):
        return True
    ger = os.path.join(d, 'gerber')
    if os.path.isdir(ger):
        try:
            if gerberish(os.listdir(ger)):
                return True
        except OSError:
            pass
    return False


def _collect_nozip(d, out, depth=0):
    """没 zip 的目录树：自己/子目录是一块板就收下，否则往下找（最多 4 层）。"""
    if _is_board_dir(d):
        out.append(d)
        return True
    if depth >= 4:
        return False
    try:
        subs = [os.path.join(d, x) for x in sorted(os.listdir(d))
                if not x.startswith('.') and x != '__pycache__'
                and os.path.isdir(os.path.join(d, x))]
    except OSError:
        return False
    found = False
    for s in subs:
        if _collect_nozip(s, out, depth + 1):
            found = True
    return found


def _accept_dir(src, out, errors):
    zs = _zip_walk(src)
    if zs:
        out.extend(zs)          # 目录里有 zip 就按 zip 逐包（不把目录本身再当一块板）
        return
    got = []
    _collect_nozip(src, got)
    if got:
        out.extend(got)
    else:
        errors.append('%s：目录里没有 .zip，也没找到板数据（board_final.json 或 Gerber 层）' % src)


def _collect_packages(items):
    """展开 --many 的输入（目录 / glob / zip 文件）→ (包路径列表, 输入错误列表)。"""
    import glob
    pkgs, errors = [], []
    for item in items:
        if os.path.isdir(item):
            _accept_dir(item, pkgs, errors)
        elif os.path.isfile(item):
            if item.lower().endswith('.zip'):
                pkgs.append(item)
            else:
                errors.append('%s：只有 .zip 文件能当一个包（目录请直接给目录）' % item)
        elif any(ch in item for ch in '*?['):
            hits = sorted(h for h in glob.glob(item, recursive=True)
                          if os.path.isdir(h) or (os.path.isfile(h) and h.lower().endswith('.zip')))
            if not hits:
                errors.append('%s：没有匹配到 zip 文件或目录' % item)
            for h in hits:
                if os.path.isdir(h):
                    _accept_dir(h, pkgs, errors)
                else:
                    pkgs.append(h)
        else:
            errors.append('%s：路径不存在' % item)
    seen, uniq = set(), []
    for p in pkgs:
        ap = os.path.abspath(p)
        k = os.path.normcase(ap)
        if k not in seen:
            seen.add(k)
            uniq.append(ap)
    return uniq, errors


def _assign_slugs(pkgs):
    """包名做目录名；重名（不分大小写，Windows 下是同一个目录）依次加 -2、-3。"""
    used, out = set(), []
    for p in pkgs:
        base = os.path.basename(p.rstrip('\\/'))
        if p.lower().endswith('.zip'):
            base = base[:-4]
        stem = _slug(base)
        slug, n = stem, 1
        while slug.lower() in used:
            n += 1
            slug = '%s-%d' % (stem, n)
        used.add(slug.lower())
        out.append(slug)
    return out


def _zip_rel(name):
    """zip 内路径 → 安全的相对路径（挡 ../、绝对路径、盘符）。"""
    segs = [s for s in (name or '').replace('\\', '/').split('/')
            if s and s not in ('.', '..') and ':' not in s]
    return os.path.join(*segs) if segs else ''


def _extract_zip(zp, dest):
    """解包到临时目录，供与检测台同一套 locate 判定数据源。调用方负责清理 dest。"""
    with zipfile.ZipFile(zp) as z:
        for n in z.namelist():
            rel = _zip_rel(n)
            if not rel or n.endswith('/'):
                continue
            dst = os.path.join(dest, rel)
            if not os.path.abspath(dst).startswith(os.path.abspath(dest) + os.sep):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(n) as s, open(dst, 'wb') as f:
                shutil.copyfileobj(s, f)


def _package_cmd(src, slug, profile, outdir):
    """单包检查命令：子进程跑、参数与直接跑 run.py 单板入口一致。src 是目录。"""
    cmd = [sys.executable, os.path.abspath(__file__), '--out', outdir]
    tail = ['--name', slug] + (['--profile', profile] if profile else [])
    # 与检测台同一套 locate：有 board_final.json 走私有导出（--dir），否则走 Gerber 通用入口
    try:
        gdir, drc_p, silk_p, _ = locate(src)
    except Exception:
        gdir, drc_p, silk_p = src, None, None
    if os.path.exists(os.path.join(gdir, 'board_final.json')):
        args = ['--dir', gdir]
        if drc_p:
            args += ['--drc', drc_p]
        if silk_p:
            args += ['--silk', silk_p]
    else:
        args = ['--gerber', src]
        if drc_p:
            args += ['--drc', drc_p]
        if silk_p:
            args += ['--silk', silk_p]
    return cmd + args + tail


def _tail(text, n=2, width=300):
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    s = ' | '.join(lines[-n:]) if lines else ''
    return s if len(s) <= width else s[:width - 1] + '…'


def render_batch_md(rows, n, profile, root, total_s):
    ok_rows = [r for r in rows if r['ok']]
    tot = {k: sum(r[k] for r in ok_rows) for k in ('fail', 'warn', 'blind')}
    esc = lambda x: str(x).replace('|', '\\|').replace('\n', ' ')
    L = ['# 批量检测汇总', '',
         '- 输入：%d 块板（成功 %d，失败 %d）' % (n, len(ok_rows), n - len(ok_rows)),
         '- 工艺档案：%s' % (profile or '自动（按层数挑：有内层用多层档）'),
         '- 输出目录：`%s`' % root,
         '- 合计（仅成功包）：FAIL %d · WARN %d · DRC 盲区 %d'
         % (tot['fail'], tot['warn'], tot['blind']),
         '- 总耗时：%.1fs' % total_s, '',
         '| 包名 | 结论 | FAIL | WARN | 盲区 | 耗时 | 错误 |',
         '|---|---|---:|---:|---:|---:|---|']
    for r in rows:
        name = '[%s](%s/report.html)' % (r['slug'], r['slug']) if r['ok'] else r['slug']
        if r['ok']:
            cells = [name, esc(r['verdict']), str(r['fail']), str(r['warn']), str(r['blind']),
                     '%.1fs' % r['elapsed'], '']
        else:
            cells = [name, esc(r['verdict']), '—', '—', '—', '%.1fs' % r['elapsed'],
                     esc(r['error'])]
        L.append('| ' + ' | '.join(cells) + ' |')
    L += ['', '> 失败/超时的包不计入合计；逐包明细在各自子目录的 report.html（成功包）。', '']
    return '\n'.join(L)


def many(a):
    """--many：目录 / glob / zip 列表逐包检查，汇总 batch.csv 与 batch.md。"""
    t0 = time.time()
    root = os.path.abspath(a.out) if a.out else os.path.abspath(os.path.join('out', 'batch'))
    pkgs, problems = _collect_packages(a.many)
    if problems:
        for e in problems:
            print('输入有误：%s' % e, file=sys.stderr)
        print('--many 用法：python run.py --many <目录|glob|zip ...> [--out 汇总目录] '
              '[--profile 档案] [--timeout 秒]', file=sys.stderr)
        return 2
    if not pkgs:
        print('没有找到可检测的 zip 或目录', file=sys.stderr)
        return 2
    timeout = a.timeout if (a.timeout and a.timeout > 0) else 120.0
    os.makedirs(root, exist_ok=True)
    slugs = _assign_slugs(pkgs)
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    n = len(pkgs)
    print('批量检测：%d 块板 → %s（单包超时 %gs）' % (n, root, timeout))
    rows = []
    for i, (src, slug) in enumerate(zip(pkgs, slugs), 1):
        outdir = os.path.join(root, slug)
        shutil.rmtree(outdir, ignore_errors=True)   # 清掉同名旧产物，免把上一轮 report 当本轮
        os.makedirs(outdir, exist_ok=True)
        t1 = time.time()
        timed_out = False
        stdout = stderr = ''
        extract_err = ''
        tmp = None
        try:
            board = src
            if src.lower().endswith('.zip'):
                tmp = tempfile.mkdtemp(prefix='dfm-many-')
                try:
                    _extract_zip(src, tmp)   # 与检测台一致：解开后按同一套 locate 判数据源
                except Exception as e:
                    extract_err = '不是有效的 zip：%s' % e
                else:
                    board = tmp
            if not extract_err:
                cmd = _package_cmd(board, slug, a.profile, outdir)
                try:
                    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       cwd=ROOT, timeout=timeout, env=env,
                                       encoding='utf-8', errors='replace')
                    rc, stdout, stderr = p.returncode, p.stdout or '', p.stderr or ''
                except subprocess.TimeoutExpired as e:
                    timed_out = True
                    rc = None
                    txt = lambda b: '' if b is None else (
                        b.decode('utf-8', 'replace') if isinstance(b, bytes) else b)
                    stdout, stderr = txt(e.stdout), txt(e.stderr)
                except OSError as e:
                    rc, stderr = -1, str(e)
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
        elapsed = time.time() - t1

        ok = False
        fail = warn = blind = ''
        err = ''
        if extract_err:
            verdict_s = '检测失败'
            err = extract_err
        elif timed_out:
            verdict_s = '超时'
            err = '单包超时（>%gs）' % timeout
        elif rc != 0:
            verdict_s = '检测失败'
            err = _tail(stderr) or _tail(stdout, 3) or ('退出码 %s' % rc)
        else:
            try:
                with open(os.path.join(outdir, 'report.json'), encoding='utf-8') as f:
                    rep = Report.from_dict(json.load(f))
                c = rep.counts()
                fail, warn = c['fail'], c['warn']
                blind = len([x for x in rep.by(source='dfm')
                             if not x.covered_by and x.severity in ('fail', 'warn')])
                verdict_s = verdict(rep)
                ok = True
            except Exception as e:
                verdict_s = '检测失败'
                err = '没有读到 report.json：%s' % e
        rows.append({'slug': slug, 'src': src, 'verdict': verdict_s, 'fail': fail, 'warn': warn,
                     'blind': blind, 'elapsed': elapsed, 'error': err, 'ok': ok})
        if ok:
            print('[%d/%d] %s … FAIL %d / WARN %d / 盲区 %d（%.1fs）'
                  % (i, n, slug, fail, warn, blind, elapsed))
        else:
            print('[%d/%d] %s … %s：%s' % (i, n, slug, verdict_s, err))

    csv_path = os.path.join(root, 'batch.csv')
    with open(csv_path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['包名', '源', '结论', 'FAIL', 'WARN', '盲区', '耗时s', '错误', '产物目录'])
        for r in rows:
            w.writerow([r['slug'], r['src'], r['verdict'], r['fail'], r['warn'], r['blind'],
                        '%.1f' % r['elapsed'], r['error'], r['slug']])
    total_s = time.time() - t0
    md_path = os.path.join(root, 'batch.md')
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(render_batch_md(rows, n, a.profile, root, total_s))

    ok_rows = [r for r in rows if r['ok']]
    bad = n - len(ok_rows)
    tot = {k: sum(r[k] for r in ok_rows) for k in ('fail', 'warn', 'blind')}
    print('\n共 %d 块：成功 %d，失败/超时 %d；成功包合计 FAIL %d · WARN %d · DRC 盲区 %d'
          % (n, len(ok_rows), bad, tot['fail'], tot['warn'], tot['blind']))
    print('汇总表：%s' % md_path)
    print('明细表：%s' % csv_path)
    print('逐包报告：%s/<包名>/report.html' % root)
    print('总耗时 %.1fs' % total_s)
    if bad:
        print('有 %d 个包未完成检测，详见上表与 batch.csv 的「错误」列' % bad)
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='DFM Agent 流水线入口')
    ap.add_argument('--project', help='EDA 工程文件；给了就先导出')
    ap.add_argument('--out', default=None,
                    help='输出目录（默认：单板 out/，批量 out/batch/）')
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
    ap.add_argument('--many', nargs='+', metavar='路径',
                    help='批量检测：目录 / glob / zip 列表，逐包独立检查并汇总 batch.csv、batch.md')
    ap.add_argument('--timeout', type=float, default=120.0,
                    help='批量模式单包超时秒数（默认 120）')
    a = ap.parse_args(argv)

    if a.many:
        bad = [flag for flag, v in (
            ('--project', a.project), ('--case', a.case), ('--dir', a.dir),
            ('--gerber', a.gerber), ('--drc', a.drc), ('--silk', a.silk),
            ('--name', a.name), ('--export-args', a.export_args), ('--open', a.open),
            ('--recheck', a.recheck), ('--fix', a.fix), ('--fix-pcb', a.fix_pcb)) if v]
        if bad:
            ap.error('--many 只接受 --out / --profile / --timeout，不能和 %s 同用'
                     % ' / '.join(bad))
        return many(a)

    if a.fix:
        return fix_loop(a)

    out = os.path.abspath(a.out or 'out')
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
