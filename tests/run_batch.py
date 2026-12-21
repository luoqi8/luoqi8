# -*- coding: utf-8 -*-
"""批量检测（run.py --many）自检。

覆盖：
  1. 混合输入：zip + 坏 zip + 重名包 + 目录里的多个 zip + 解包后的 Gerber 目录
     + 整套数据目录（走私有导出）；坏包只记自己那一行，其余包照常出报告；
     退出码 1；batch.csv / batch.md 的列与合计核对
  2. glob 匹配多个 zip 全部成功 → 退出码 0；默认输出落在 <cwd>/out/batch/<包名>/
  3. 输入/用法错误 → 退出码 2，不动输出目录
  4. 单包超时 → 那一行记“超时”，退出码 1，旧的同名 report.json 被清掉

    python tests/run_batch.py
"""
import csv, json, os, shutil, subprocess, sys, tempfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN = os.path.join(ROOT, 'run.py')
CASE = os.path.join(ROOT, 'cases', 'case3')
GZ = os.path.join(CASE, 'gerber', 'Gerber.zip')
ENV = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')


def run_batch(args, cwd=None, timeout=600):
    p = subprocess.run([sys.executable, RUN, '--many'] + args, cwd=cwd or ROOT,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       encoding='utf-8', errors='replace', env=ENV, timeout=timeout)
    return p.returncode, p.stdout or '', p.stderr or ''


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def copy_full_case(dst):
    """把 case3 的四件套 + drc + GTO 拷成目录（丢掉里面的 Gerber.zip）。"""
    for d, _, fs in os.walk(CASE):
        for f in fs:
            if f.lower().endswith('.zip'):
                continue
            s = os.path.join(d, f)
            rel = os.path.relpath(s, CASE)
            to = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copyfile(s, to)


def check_mixed():
    base = tempfile.mkdtemp(prefix='batch-mix-')
    bad = []
    try:
        src = os.path.join(base, 'src')
        for sub in ('a', 'b', 'dirs', 'raw_board', 'full_case'):
            os.makedirs(os.path.join(src, sub), exist_ok=True)
        shutil.copyfile(GZ, os.path.join(src, 'good.zip'))
        shutil.copyfile(GZ, os.path.join(src, 'a', 'dup.zip'))
        shutil.copyfile(GZ, os.path.join(src, 'b', 'dup.zip'))
        with open(os.path.join(src, 'broken.zip'), 'wb') as f:
            f.write(b'this is not a zip file')
        shutil.copyfile(GZ, os.path.join(src, 'dirs', 'pack1.zip'))
        os.makedirs(os.path.join(src, 'dirs', 'sub'), exist_ok=True)
        shutil.copyfile(GZ, os.path.join(src, 'dirs', 'sub', 'pack2.zip'))
        with zipfile.ZipFile(GZ) as z:
            z.extractall(os.path.join(src, 'raw_board'))
        copy_full_case(os.path.join(src, 'full_case'))
        # 整套数据再打成一个 zip：解开后应与目录输入同口径（与检测台 zip 包一致）
        with zipfile.ZipFile(os.path.join(src, 'full_zip.zip'), 'w', zipfile.ZIP_DEFLATED) as z:
            for d, _, fs in os.walk(os.path.join(src, 'full_case')):
                for f in fs:
                    p = os.path.join(d, f)
                    z.write(p, os.path.relpath(p, os.path.join(src, 'full_case')))

        out = os.path.join(base, 'out')
        rc, so, se = run_batch([
            os.path.join(src, 'good.zip'), os.path.join(src, 'broken.zip'),
            os.path.join(src, 'a', 'dup.zip'), os.path.join(src, 'b', 'dup.zip'),
            os.path.join(src, 'dirs'), os.path.join(src, 'raw_board'),
            os.path.join(src, 'full_case'), os.path.join(src, 'full_zip.zip'),
            '--out', out, '--timeout', '120'])

        if rc != 1:
            bad.append('退出码期望 1（有坏包），实得 %s；stderr=%s' % (rc, se[-300:]))
        cp, mp = os.path.join(out, 'batch.csv'), os.path.join(out, 'batch.md')
        for p in (cp, mp):
            if not os.path.exists(p):
                bad.append('缺 %s' % os.path.basename(p))
        if not os.path.exists(cp):
            return bad
        rows = read_csv(cp)
        slugs = [r['包名'] for r in rows]
        want = ['good', 'broken', 'dup', 'dup-2', 'pack1', 'pack2', 'raw_board',
                'full_case', 'full_zip']
        if slugs != want:
            bad.append('包名/顺序不对：%s ≠ %s' % (slugs, want))
        if list(rows[0].keys()) != ['包名', '源', '结论', 'FAIL', 'WARN', '盲区',
                                    '耗时s', '错误', '产物目录']:
            bad.append('batch.csv 列不对：%s' % list(rows[0].keys()))
        by = {r['包名']: r for r in rows}

        br = by.get('broken', {})
        if br.get('结论') != '检测失败' or not br.get('错误') or br.get('产物目录') != 'broken':
            bad.append('坏包行不对：%s' % br)
        if br.get('FAIL') != '' or br.get('WARN') != '' or br.get('盲区') != '':
            bad.append('坏包计数列应为空：%s' % br)
        if os.path.exists(os.path.join(out, 'broken', 'report.json')):
            bad.append('坏包不该留下 report.json')

        for s in ('good', 'dup', 'dup-2', 'pack1', 'pack2', 'raw_board'):
            r = by.get(s, {})
            if (r.get('FAIL'), r.get('WARN'), r.get('盲区')) != ('8', '1', '9'):
                bad.append('%s 期望 FAIL/WARN/盲区=8/1/9，实得 %s/%s/%s'
                           % (s, r.get('FAIL'), r.get('WARN'), r.get('盲区')))
            if r.get('结论', '').startswith('检测失败') or r.get('错误'):
                bad.append('%s 应成功：%s' % (s, r))
        for s in ('full_case', 'full_zip'):
            fr = by.get(s, {})
            if (fr.get('FAIL'), fr.get('WARN'), fr.get('盲区')) != ('8', '4', '9'):
                bad.append('%s 期望 8/4/9，实得 %s/%s/%s'
                           % (s, fr.get('FAIL'), fr.get('WARN'), fr.get('盲区')))

        for s in ('good', 'broken', 'dup', 'dup-2', 'pack1', 'pack2', 'raw_board',
                  'full_case', 'full_zip'):
            if not os.path.isdir(os.path.join(out, s)):
                bad.append('缺逐包目录 %s/' % s)
        for s in ('good', 'dup', 'dup-2', 'pack1', 'pack2', 'raw_board',
                  'full_case', 'full_zip'):
            hp = os.path.join(out, s, 'report.html')
            if not os.path.exists(hp):
                bad.append('%s 没出 report.html' % s)
                continue
            with open(hp, encoding='utf-8') as f:
                if '<path class="board"' not in f.read():
                    bad.append('%s 报告里没有板框图元' % s)

        # 目录入口要按内容自动选路：整套数据走私有导出，解包 Gerber 走通用入口
        for s, want_src in (('full_case', 'eda'), ('full_zip', 'eda'),
                            ('raw_board', 'gerber')):
            rj = os.path.join(out, s, 'report.json')
            if os.path.exists(rj):
                with open(rj, encoding='utf-8') as f:
                    d = json.load(f)
                if (d.get('meta') or {}).get('source') != want_src:
                    bad.append('%s source 期望 %s，实得 %s'
                               % (s, want_src, (d.get('meta') or {}).get('source')))
                if d.get('project') != s:
                    bad.append('%s 报告工程名期望 %s，实得 %s' % (s, s, d.get('project')))

        if os.path.exists(mp):
            with open(mp, encoding='utf-8') as f:
                md = f.read()
            for needle in ('# 批量检测汇总', '- 输入：9 块板（成功 8，失败 1）',
                           '| 包名 | 结论 | FAIL | WARN | 盲区 | 耗时 | 错误 |',
                           '[good](good/report.html)', '[dup-2](dup-2/report.html)',
                           '[full_zip](full_zip/report.html)', '检测失败',
                           '- 合计（仅成功包）：FAIL 64 · WARN 14 · DRC 盲区 72'):
                if needle not in md:
                    bad.append('batch.md 缺内容：%s' % needle)
            if '[broken](' in md:
                bad.append('失败包不该有报告链接')
        return bad
    finally:
        shutil.rmtree(base, ignore_errors=True)


def check_glob_and_default_out():
    base = tempfile.mkdtemp(prefix='batch-glob-')
    bad = []
    try:
        gdir = os.path.join(base, 'g')
        os.makedirs(gdir)
        shutil.copyfile(GZ, os.path.join(gdir, 'g1.zip'))
        shutil.copyfile(GZ, os.path.join(gdir, 'g2.zip'))
        out = os.path.join(base, 'out')
        rc, so, se = run_batch([os.path.join(gdir, '*.zip'), '--out', out])
        if rc != 0:
            bad.append('全成功应返回 0，实得 %s；%s' % (rc, se[-300:]))
        rows = read_csv(os.path.join(out, 'batch.csv')) if os.path.exists(
            os.path.join(out, 'batch.csv')) else []
        if [r['包名'] for r in rows] != ['g1', 'g2']:
            bad.append('glob 结果不对：%s' % [r['包名'] for r in rows])
        for s in ('g1', 'g2'):
            if not os.path.exists(os.path.join(out, s, 'report.html')):
                bad.append('--out 给定时 %s 应直接在 <out>/%s/ 下' % (s, s))
        if os.path.isdir(os.path.join(out, 'batch')):
            bad.append('--out 给定时不该再套一层 batch/')

        # 默认 --out：从工作目录起 out/batch/<包名>/
        cwd = os.path.join(base, 'work')
        os.makedirs(cwd)
        shutil.copyfile(GZ, os.path.join(cwd, 'board.zip'))
        rc2, so2, se2 = run_batch(['board.zip'], cwd=cwd)
        if rc2 != 0:
            bad.append('默认输出跑失败，退出码 %s；%s' % (rc2, se2[-300:]))
        for rel in ('out/batch/batch.csv', 'out/batch/batch.md',
                    os.path.join('out', 'batch', 'board', 'report.html')):
            if not os.path.exists(os.path.join(cwd, rel)):
                bad.append('默认输出缺 %s' % rel.replace('\\', '/'))
        return bad
    finally:
        shutil.rmtree(base, ignore_errors=True)


def check_usage_errors():
    base = tempfile.mkdtemp(prefix='batch-err-')
    bad = []
    try:
        out = os.path.join(base, 'out')
        cases = [
            ('路径不存在', [os.path.join(base, 'nope.zip'), '--out', out], '路径不存在'),
            ('glob 无匹配', [os.path.join(base, 'none', '*.zip'), '--out', out], '没有匹配'),
            ('与 --case 混用', [GZ, '--case', 'case3'], '--many'),
            ('非 zip 文件', [RUN, '--out', out], '只有 .zip'),
        ]
        empty = os.path.join(base, 'empty')
        os.makedirs(empty)
        cases.append(('空目录', [empty, '--out', out], '没有 .zip'))
        for name, args, needle in cases:
            rc, so, se = run_batch(args)
            if rc != 2:
                bad.append('%s：退出码期望 2，实得 %s' % (name, rc))
            if needle not in se:
                bad.append('%s：stderr 没提到「%s」：%s' % (name, needle, se[-200:]))
        if os.path.exists(os.path.join(out, 'batch.csv')):
            bad.append('输入有误时不该生成 batch.csv')
        return bad
    finally:
        shutil.rmtree(base, ignore_errors=True)


def check_timeout():
    base = tempfile.mkdtemp(prefix='batch-to-')
    bad = []
    try:
        out = os.path.join(base, 'out')
        stale = os.path.join(out, 'Gerber')
        os.makedirs(stale)
        with open(os.path.join(stale, 'report.json'), 'w', encoding='utf-8') as f:
            f.write('{}')       # 上一轮遗留：本轮超时后不能把它当成功结果读
        rc, so, se = run_batch([GZ, '--out', out, '--timeout', '0.001'])
        if rc != 1:
            bad.append('超时应返回 1，实得 %s' % rc)
        cp = os.path.join(out, 'batch.csv')
        rows = read_csv(cp) if os.path.exists(cp) else []
        if len(rows) != 1 or rows[0]['包名'] != 'Gerber':
            bad.append('超时行不对：%s' % rows)
        else:
            r = rows[0]
            if r['结论'] != '超时' or '超时' not in r['错误']:
                bad.append('超时行内容不对：%s' % r)
            if r['FAIL'] != '' or r['WARN'] != '' or r['盲区'] != '':
                bad.append('超时行计数应为空：%s' % r)
        if os.path.exists(os.path.join(out, 'Gerber', 'report.json')):
            bad.append('超时后不该保留旧 report.json')
        mp = os.path.join(out, 'batch.md')
        if os.path.exists(mp):
            with open(mp, encoding='utf-8') as f:
                if '超时' not in f.read():
                    bad.append('batch.md 应写明超时')
        return bad
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main():
    tests = [('混合输入：坏包隔离/重名/目录/汇总', check_mixed),
             ('glob 与默认输出目录', check_glob_and_default_out),
             ('输入与用法错误（退出码 2）', check_usage_errors),
             ('单包超时（退出码 1）', check_timeout)]
    total = 0
    for name, fn in tests:
        fs = fn()
        print('[%s] %s' % ('PASS' if not fs else 'FAIL', name))
        for m in fs:
            print('   - ' + m)
        total += len(fs)
    print()
    print('全部通过' if not total else '存在失败项（%d）' % total)
    return 0 if not total else 1


if __name__ == '__main__':
    sys.exit(main())
