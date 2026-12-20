# -*- coding: utf-8 -*-
"""检测台自检：不用起 HTTP，直接跑上传后的那条处理链。

覆盖四种输入形态：
  1. 整套数据（几何 + DRC + GTO）→ 全套检查
  2. 只有 board_final.json        → 降级 + 缺口提示
  3. zip 包                       → 解包后与 1 等价
  4. 只给 Gerber 包                → 走通用入口（不依赖任何 EDA 私有导出）

    python tests/run_ui.py
"""
import json, os, shutil, sys, tempfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app as server

CASE = os.path.join(ROOT, 'cases', 'case3')


def collect(root, skip_zip=True):
    out = []
    for d, _, fs in os.walk(root):
        for f in fs:
            if skip_zip and f.lower().endswith('.zip'):
                continue          # 别把 Gerber 压缩包塞进"整套数据"里
            p = os.path.join(d, f)
            out.append((os.path.relpath(p, root).replace('\\', '/'), open(p, 'rb').read()))
    return out


def check(name, pairs, expect, notes_min=0):
    run_dir = tempfile.mkdtemp(prefix='ui-')
    try:
        r = server.run_check(run_dir, pairs, 'jlc-2l-1oz', name)
        fails = []
        if not r['ok']:
            fails.append('未成功')
        for k, v in expect.items():
            if r.get(k) != v:
                fails.append('%s 期望 %s 实得 %s' % (k, v, r.get(k)))
        if len(r['notes']) < notes_min:
            fails.append('缺口提示 %d 条 < 期望 %d 条' % (len(r['notes']), notes_min))
        if not os.path.exists(os.path.join(run_dir, 'report.html')):
            fails.append('没写出 report.html')
        with open(os.path.join(run_dir, 'report.html'), encoding='utf-8') as f:
            h = f.read()
        if '<path class="board"' not in h:
            fails.append('报告里没有板框图元')
        return r, fails
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def main():
    ok = True
    rows = []

    full = collect(CASE)
    r, f1 = check('case3', full, {'counts': {'fail': 8, 'warn': 4}, 'blind': 9, 'drc_total': 54})
    rows.append(('整套数据', len(full), r['counts']['fail'], r['counts']['warn'], r['blind'],
                 'PASS' if not f1 else 'FAIL'))
    if f1:
        ok = False
        print('[整套数据] 不通过：')
        for m in f1:
            print('   - ' + m)

    only = [('board_final.json', open(os.path.join(CASE, 'geometry', 'board_final.json'), 'rb').read())]
    # 只有 board_final.json：钢网开窗（topPasteMask）这条路是空的 → 钢网两项写明未查；
    # 但位号还在，贴装三项照样能查（fail 6 而不是 5：多了器件到板边这条）
    r2, f2 = check('partial', only, {'counts': {'fail': 6, 'warn': 3}}, notes_min=4)
    rows.append(('仅几何', len(only), r2['counts']['fail'], r2['counts']['warn'], r2['blind'],
                 'PASS' if not f2 else 'FAIL'))
    if f2:
        ok = False
        print('[仅几何] 不通过：')
        for m in f2:
            print('   - ' + m)

    zdir = tempfile.mkdtemp(prefix='zip-')
    f3 = ['未执行']
    try:
        zp = os.path.join(zdir, 'case3.zip')
        with zipfile.ZipFile(zp, 'w', zipfile.ZIP_DEFLATED) as z:
            for rel, data in full:
                z.writestr(rel, data)
        r3, f3 = check('', [('case3.zip', open(zp, 'rb').read())],
                       {'counts': {'fail': 8, 'warn': 4}, 'blind': 9, 'project': 'case3'})
        rows.append(('zip 包', 1, r3['counts']['fail'], r3['counts']['warn'], r3['blind'],
                     'PASS' if not f3 else 'FAIL'))
    finally:
        shutil.rmtree(zdir, ignore_errors=True)
    if f3:
        ok = False
        print('[zip 包] 不通过：')
        for m in f3:
            print('   - ' + m)

    # Gerber 通用入口：只用导出的 Gerber/Excellon，不碰任何 EDA 私有字段。
    # 期望比"整套数据"多 1 条 fail（8 vs 7）：多出来的正是 `pour_trace`——
    # EDA 私有导出不导铺铜，Gerber 里有，于是"铜皮到异网走线 0.003 mm"这一条
    # 只有 Gerber 侧看得见。这不是两条链打架，是 Gerber 侧数据更全。
    # DRC 盲区会多 3 项，因为 Gerber 里没有厂家的 DRC 结果，这 3 条只能由 DFM 自己兜。
    gz = os.path.join(CASE, 'gerber', 'Gerber.zip')
    if not os.path.exists(gz):
        # 不许静默跳过：Gerber 入口是核心能力，夹具没了就等于不测了
        f4 = ['缺少夹具 %s' % os.path.relpath(gz, ROOT)]
        rows.append(('Gerber 包', 0, 0, 0, 0, 'FAIL'))
    else:
        r4, f4 = check('', [('Gerber.zip', open(gz, 'rb').read())],
                       {'counts': {'fail': 8, 'warn': 1}, 'project': 'Gerber'})
        rows.append(('Gerber 包', 1, r4['counts']['fail'], r4['counts']['warn'], r4['blind'],
                     'PASS' if not f4 else 'FAIL'))
    if f4:
        ok = False
        print('[Gerber 包] 不通过：')
        for m in f4:
            print('   - ' + m)

    print('\n%-11s %6s %5s %5s %8s  %s' % ('输入', '文件数', 'FAIL', 'WARN', 'DRC盲区', '结果'))
    print('-' * 52)
    for r in rows:
        print('%-11s %6d %5d %5d %8d  %s' % r)
    print()
    print('全部通过' if ok else '存在失败项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
