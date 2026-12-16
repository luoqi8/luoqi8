# -*- coding: utf-8 -*-
"""真实开源板验证：对 validation/boards 下每块板跑完整 DFM 流水线（Gerber 入口）。

    python tools/validate_real_boards.py              # 跑全部，写 validation/results.json
    python tools/validate_real_boards.py --md docs/real-boards.md
    python tools/validate_real_boards.py --one <slug>  # 只跑一块（子进程用）

板子来源见 validation/manifest.json（GitHub 公开仓库 HEAD 抓取于 2026-12-16；
`validation/repos/` 是原始克隆可删，`validation/boards/` 是抽出的板级 Gerber 目录）。

每块板在独立子进程里跑，超时 120 s、异常全捕获——真实板的第一课就是"什么奇怪文件都有"：
错误按类型归类（没找到铜层 / Gerber 解析错 / 超时），不把崩溃算成"0 违规"。
"""
import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
BOARDS = os.path.join(ROOT, 'validation', 'boards')
MANIFEST = os.path.join(ROOT, 'validation', 'manifest.json')
RESULTS = os.path.join(ROOT, 'validation', 'results.json')
TIMEOUT = 120


def run_one(slug):
    """单块板：返回结果 dict（由 --one 子进程调用后打印 JSON）。"""
    from dfmkit import pipeline
    board_dir = os.path.join(BOARDS, slug)
    t0 = time.time()
    out = {'slug': slug, 'status': 'ok', 'error': ''}
    try:
        rep, data = pipeline.analyse(board_dir, None, None, slug)
        dt = time.time() - t0
        c = rep.counts()
        fails, warns = [], []
        for f in rep.findings:
            if f.severity == 'fail':
                fails.append(f.rule_id)
            elif f.severity == 'warn':
                warns.append(f.rule_id)
        out.update({
            'sec': round(dt, 2), 'fail': c['fail'], 'warn': c['warn'], 'dfm': c['dfm'],
            'verdict': pipeline.verdict(rep),
            'fail_rules': fails, 'warn_rules': warns,
            'profile': (rep.meta.get('profile') or {}).get('id'),
            'notes': list(rep.meta.get('notes') or [])[:4],
            'n_pads': len(data.get('pads') or []), 'n_lines': len(data.get('lines') or []),
            'n_pours': len(data.get('pours') or []),
        })
    except Exception as e:  # noqa: BLE001
        out.update({'status': 'error', 'error': '%s: %s' % (type(e).__name__, str(e)[:200]),
                    'sec': round(time.time() - t0, 2)})
    return out


def _kind(err):
    if not err:
        return ''
    if '没有找到' in err or '铜层' in err or 'Gerber' in err:
        return 'Gerber 角色识别/解析'
    if 'Timeout' in err:
        return '超时'
    return err.split(':')[0]


def run_all():
    man = json.load(open(MANIFEST, encoding='utf-8'))
    res = []
    for m in man:
        slug = m['slug']
        t0 = time.time()
        try:
            p = subprocess.run([sys.executable, os.path.abspath(__file__), '--one', slug],
                               capture_output=True, text=True, encoding='utf-8', timeout=TIMEOUT)
            line = [x for x in p.stdout.splitlines() if x.startswith('{')]
            r = json.loads(line[-1]) if line else {'slug': slug, 'status': 'error',
                                                  'error': 'no output: ' + p.stderr[-120:]}
        except subprocess.TimeoutExpired:
            r = {'slug': slug, 'status': 'error', 'error': 'Timeout: >%ds' % TIMEOUT,
                 'sec': TIMEOUT}
        r['repo'] = m['repo']
        r['source_path'] = m['source_path']
        res.append(r)
        flag = 'OK ' if r['status'] == 'ok' else 'ERR'
        print('%-3s %-40s %5.1fs fail=%s warn=%s %s'
              % (flag, slug[:40], r.get('sec', 0), r.get('fail', '-'), r.get('warn', '-'),
                 r.get('error', '')[:60]))
    json.dump(res, open(RESULTS, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return res


def render_md(res):
    ok = [r for r in res if r['status'] == 'ok']
    err = [r for r in res if r['status'] != 'ok']
    L = ['# 真实开源板验证（%d 块）' % len(res), '',
         '- 抓取：GitHub 公开仓库 HEAD（2026-12-16），每块板取仓库内已提交的 Gerber/钻孔文件，'
         '`validation/manifest.json` 记仓库+原路径；`tools/validate_real_boards.py` 可复跑',
         '- 入口：`pipeline.analyse(board_dir, None, None, slug)` → Gerber/Excellon 通用链 + 自动按内层选档',
         '- **%d/%d 跑通**（子进程隔离、超时 %ds）；跑不通的按错误类型单列，不算 0 违规' %
         (len(ok), len(res), TIMEOUT), '',
         '## 汇总', '']
    if ok:
        fails = sum(r['fail'] for r in ok)
        warns = sum(r['warn'] for r in ok)
        import collections
        fr = collections.Counter(x for r in ok for x in r.get('fail_rules', []))
        wr = collections.Counter(x for r in ok for x in r.get('warn_rules', []))
        L.append('- 跑通板：FAIL 合计 %d、WARN 合计 %d；平均耗时 %.2f s，最大 %.1f s' %
                 (fails, warns, sum(r['sec'] for r in ok) / len(ok), max(r['sec'] for r in ok)))
        L.append('- fail 命中规则 Top：' + '、'.join('%s×%d' % kv for kv in fr.most_common(8)))
        L.append('- warn 命中规则 Top：' + '、'.join('%s×%d' % kv for kv in wr.most_common(8)))
    if err:
        import collections
        ek = collections.Counter(_kind(r['error']) for r in err)
        L.append('- 失败 %d 块：%s' % (len(err), '；'.join('%s×%d' % kv for kv in ek.most_common())))
    L += ['', '## 逐板结果', '',
          '| 板（repo / 原路径） | 结果 | FAIL | WARN | DFM 条 | 焊盘/走线/铺铜 | 耗时 s | 主要 fail 规则 |',
          '|---|---|---|---|---|---|---|---|']
    for r in sorted(res, key=lambda x: (x['status'] != 'ok', -x.get('fail', 0), x['slug'])):
        name = '%s<br>`%s`' % (r.get('repo', ''), (r.get('source_path') or '')[-44:])
        if r['status'] != 'ok':
            L.append('| %s | ❌ %s | - | - | - | - | %s | %s |'
                     % (name, _kind(r['error']), r.get('sec', '-'), r['error'][:70].replace('|', '/')))
        else:
            fr = ', '.join(sorted(set(r.get('fail_rules') or []))[:4]) or '-'
            L.append('| %s | ✅ | %d | %d | %d | %s/%s/%s | %.2f | %s |'
                     % (name, r['fail'], r['warn'], r['dfm'], r.get('n_pads', '?'),
                        r.get('n_lines', '?'), r.get('n_pours', '?'), r['sec'], fr))
    L.append('')
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--one')
    ap.add_argument('--md', help='把汇总写成 markdown')
    a = ap.parse_args(argv)
    if a.one:
        print(json.dumps(run_one(a.one), ensure_ascii=False))
        return 0
    res = run_all()
    if a.md:
        open(a.md, 'w', encoding='utf-8', newline='').write(render_md(res))
        print('written', a.md)
    return 0


if __name__ == '__main__':
    sys.exit(main())
