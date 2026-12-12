# -*- coding: utf-8 -*-
"""检测台自检：不用起 HTTP，直接跑上传后的那条处理链。

覆盖三种输入形态：
  1. 整套数据（几何 + DRC + GTO）→ 全套检查
  2. 只有 board_final.json        → 降级 + 缺口提示
  3. zip 包                       → 解包后与 1 等价

    python tests/run_ui.py
"""
import json, os, shutil, sys, tempfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app as server

CASE = os.path.join(ROOT, 'cases', 'case3')


def collect(root):
    out = []
    for d, _, fs in os.walk(root):
        for f in fs:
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
    r, f1 = check('case3', full, {'counts': {'fail': 7, 'warn': 1}, 'blind': 5, 'drc_total': 54})
    rows.append(('整套数据', len(full), r['counts']['fail'], r['counts']['warn'], r['blind'],
                 'PASS' if not f1 else 'FAIL'))
    if f1:
        ok = False
        print('[整套数据] 不通过：')
        for m in f1:
            print('   - ' + m)

    only = [('board_final.json', open(os.path.join(CASE, 'geometry', 'board_final.json'), 'rb').read())]
    r2, f2 = check('partial', only, {'counts': {'fail': 5, 'warn': 1}}, notes_min=4)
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
        r3, f3 = check('zip', [('case3.zip', open(zp, 'rb').read())],
                       {'counts': {'fail': 7, 'warn': 1}, 'blind': 5})
        rows.append(('zip 包', 1, r3['counts']['fail'], r3['counts']['warn'], r3['blind'],
                     'PASS' if not f3 else 'FAIL'))
    finally:
        shutil.rmtree(zdir, ignore_errors=True)
    if f3:
        ok = False
        print('[zip 包] 不通过：')
        for m in f3:
            print('   - ' + m)

    print('\n%-10s %6s %5s %5s %8s  %s' % ('输入', '文件数', 'FAIL', 'WARN', 'DRC盲区', '结果'))
    print('-' * 50)
    for r in rows:
        print('%-10s %6d %5d %5d %8d  %s' % r)
    print()
    print('全部通过' if ok else '存在失败项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
