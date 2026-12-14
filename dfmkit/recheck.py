# -*- coding: utf-8 -*-
"""二次复核：拿"改之前"和"改之后"两份报告做差集。

P2 只做这一半——**复核，不修复**。写回工程、自动改版图留在后面，
因为复核本身先要能站住：改了东西之后，"问题少了"可能来自三种完全不同的原因，

  1. 真的修了（数值变好、或这条不再成立）；
  2. 看得少了（这次没给丝印 / 没有位号 / 不导铺铜）——**这条最危险**；
  3. 判定换了（换工艺档、换数据源、换了板子）。

只对第一类说"已修"。第二类单独列成「无法判定」，第三类直接判「口径不同、不能比」。
这就是为什么这个模块只做**纯差集**、一个字都不重算：要复核的是两次检测的结论，
不是把结论再算一遍自证——那样两边永远一样。

用法:
  python -m dfmkit.recheck before.json after.json [--md diff.md] [--tol 0.002]

两份报告从哪来：`run.py` / `dfmkit.cli` 每次都会写 `report.json`，
或者检测台导出。改完再跑一次，把两次的 JSON 对撞。
"""
import argparse
import json
import os
import sys

from .core import Report

SEV = {'fail': 2, 'warn': 1, 'info': 0}

VERDICT = {
    'uncomparable': '口径不同，不能比',
    'regressed': '出现回归',
    'incomplete': '仍有未闭合项',
    'fixed': '已闭合',
    'noop': '没有变化',
}


# ---------- 读入 ----------

def load(path):
    """读一份报告快照。只读不补：文件里没有的结论就是没有。"""
    with open(path, encoding='utf-8') as f:
        return Report.from_dict(json.load(f))


# ---------- 口径 ----------

def _health(rep):
    """一次检测的"口径 + 数据健康"指纹。

    `source / profile / board` 决定**能不能比**（不同数据源、不同工艺档、不同板子，
    数值本来就该不同）；`pads / vias / lines / banner / scopes` 决定**消失的结论该不该信**
    （输入变了还"少了一条"，多半是没看，而不是修好了）。
    """
    m = rep.meta or {}
    return {
        'source': m.get('source') or '',
        'profile': (m.get('profile') or {}).get('id') or '',
        'board': rep.board,
        'pads': m.get('pads'),
        'vias': m.get('vias'),
        'lines': m.get('lines'),
        'banner': list(m.get('banner') or []),
        'scopes': {f.rule_id: f.detail for f in rep.findings
                   if f.rule_id.endswith('_scope')},
    }


def _cmp(hb, ha):
    """返回 (不可比的原因列表, 数据变化的原因列表)。"""
    hard, soft = [], []
    for k, name in (('source', '数据源'), ('profile', '工艺档'), ('board', '板框')):
        if hb[k] != ha[k]:
            hard.append('%s %s → %s' % (name, hb[k] or '?', ha[k] or '?'))
    for k, name in (('pads', '焊盘'), ('vias', '过孔'), ('lines', '走线')):
        if hb[k] != ha[k]:
            soft.append('%s %s → %s' % (name, hb[k], ha[k]))
    ob, oa = set(hb['banner']), set(ha['banner'])
    for x in sorted(oa - ob):
        soft.append('报告头新增：%s' % x)
    for x in sorted(ob - oa):
        soft.append('报告头少了：%s' % x)
    for rid in sorted(set(hb['scopes']) | set(ha['scopes'])):
        x, y = hb['scopes'].get(rid), ha['scopes'].get(rid)
        if x != y:
            if y is None:
                soft.append('%s 这条范围说明这次没有了' % rid)
            else:
                soft.append('%s 变了：%s' % (rid, y))
    return hard, soft


# ---------- 差集 ----------

def _key(f):
    # (来源, 规则) 才是"同一条结论"：同一 rule_id 在不同来源上是两条记录
    return (f.source, f.rule_id)


def _val(f):
    """一条记录的"可比的数"：有实测印 mm，没有就印处数（丝印命中这类是计数）。"""
    if f.measured is not None:
        return '%.3f' % f.measured
    if f.count and f.count > 1:
        return '%d 处' % f.count
    return '-'


def diff(before, after, tol=0.002):
    """两份报告的差集。纯函数，不重算任何几何。"""
    hb, ha = _health(before), _health(after)
    hard, soft = _cmp(hb, ha)
    same_data = not soft                       # 输入一模一样，只有几何值变了

    b = {_key(f): f for f in before.findings}
    a = {_key(f): f for f in after.findings}

    resolved, resolved_bare, covered = [], [], []
    introduced, still, improved, worsened = [], [], [], []
    lost, coverage_lost = [], []

    for k, bf in b.items():
        af = a.get(k)
        if af is None:
            # 这条这次没有结论。**没有结论不等于修好了**，除非输入一模一样——
            # 输入没变而结论消失了，只能是"这条不成立了"（例：孔不再落在铜里，
            # npth_in_pour 整条就不会产出，它没有 info 兜底）。
            # INFO 消失另归一类：达标留档和范围说明本身就是"证据"，它没了不代表
            # 问题没了，只代表这次少看了一项（pour_edge 这种 info 也走这里——
            # 削掉铺铜数据它整条就不产出了，那不是"铺铜到板边修好了"）。
            if bf.severity == 'info':
                coverage_lost.append((bf, None))
            elif same_data:
                resolved_bare.append((bf, None))
            else:
                lost.append((bf, None))
            continue
        sb, sa = SEV[bf.severity], SEV[af.severity]
        if sb > 0 and sa == 0:
            if af.covered_by:
                covered.append((bf, af))       # 由 DRC 接手降级，不算修好
            else:
                resolved.append((bf, af))
        elif sb == 0 and sa > 0:
            introduced.append((bf, af))
        elif sa > 0:
            still.append((bf, af))
            if bf.measured is not None and af.measured is not None:
                d = af.measured - bf.measured
                if d < -tol:
                    worsened.append((bf, af))
                elif d > tol:
                    improved.append((bf, af))

    for k, af in a.items():
        if k not in b and SEV[af.severity] > 0:
            introduced.append((None, af))

    n_fail = len([1 for f in after.findings if f.severity == 'fail'])
    n_open = len(still) + len(introduced)

    if hard:
        verdict = 'uncomparable'
    elif introduced:
        verdict = 'regressed'
    elif lost or n_fail:
        verdict = 'incomplete'
    elif resolved or resolved_bare:
        verdict = 'fixed'
    else:
        verdict = 'noop'

    return {
        'verdict': verdict, 'reasons': hard + soft,
        'hard': hard, 'soft': soft,
        'resolved': resolved, 'resolved_bare': resolved_bare, 'covered': covered,
        'introduced': introduced, 'still': still,
        'improved': improved, 'worsened': worsened,
        'lost': lost, 'coverage_lost': coverage_lost,
        'counts': {'before': before.counts(), 'after': after.counts()},
        'open': n_open, 'fail_after': n_fail,
    }


# ---------- 出话 ----------

def _delta(bf, af):
    if bf is None or af is None or bf.measured is None or af.measured is None:
        return ''
    d = af.measured - bf.measured
    return '' if abs(d) < 1e-9 else '  %+.3f mm' % d


def _line_md(bf, af, why=''):
    a = af or bf
    return '| `%s` | %s | %s | %s | %s |' % (
        a.rule_id, a.title.replace('|', '/'),
        '-' if bf is None else '%s %s' % (bf.severity, _val(bf)),
        '-' if af is None else '%s %s' % (af.severity, _val(af)),
        why or (a.hint.replace('|', '/')[:80] if a.severity in ('fail', 'warn') else a.detail.replace('|', '/')[:80]))


def render_md(r, title='二次复核'):
    c = r['counts']
    L = ['## %s' % title, '']
    L.append('| | 改之前 | 改之后 |')
    L.append('|---|---|---|')
    L.append('| FAIL | %d | %d |' % (c['before']['fail'], c['after']['fail']))
    L.append('| WARN | %d | %d |' % (c['before']['warn'], c['after']['warn']))
    L.append('')
    L.append('> **结论：%s。** 已修 %d 项、新增 %d 项、仍有 %d 项越界、无法判定 %d 项。'
             % (VERDICT[r['verdict']], len(r['resolved']) + len(r['resolved_bare']),
                len(r['introduced']), len(r['still']), len(r['lost'])))
    if r['reasons']:
        L += ['', '口径 / 数据变化：'] + ['- %s' % x for x in r['reasons']]

    def block(name, rows, why=''):
        if not rows:
            return
        L.append('')
        L.append('### %s（%d 项）' % (name, len(rows)))
        L.append('')
        L.append('| 规则 | 说明 | 改之前 | 改之后 | 备注 |')
        L.append('|---|---|---|---|---|')
        for bf, af in rows:
            L.append(_line_md(bf, af, why))

    block('已修', r['resolved'])
    block('新增（回归）', r['introduced'])
    block('仍有', r['still'])
    block('无法判定：这次没产出结论', r['lost'],
          why='输入变了，消失不等于修好，需人工确认')
    block('留档/范围少了（不代表问题没了）', r['coverage_lost'],
          why='这次没产出这条留档，不代表问题消失')
    block('降级为「DRC 已覆盖」', r['covered'], why='由 DRC 接手，不重复计数，也不算修好')
    return '\n'.join(L) + '\n'


def render_text(r):
    w = 74
    W = ['二次复核（改之前 → 改之后）', '=' * w]
    c = r['counts']
    W.append('FAIL %d → %d   WARN %d → %d'
             % (c['before']['fail'], c['after']['fail'],
                c['before']['warn'], c['after']['warn']))
    if r['reasons']:
        W.append('口径/数据变化：')
        W += ['  · %s' % x for x in r['reasons']]
    W.append('-' * w)

    def block(name, rows, why='', show_hint=False):
        if not rows:
            return
        W.append('%s  %d 项' % (name, len(rows)))
        for bf, af in rows:
            a = af or bf
            left = '  %-20s' % a.rule_id
            bb = '-' if bf is None else '%s %s' % (bf.severity, _val(bf))
            aa = '-' if af is None else '%s %s' % (af.severity, _val(af))
            d = _delta(bf, af)
            tail = d or ('（未变）' if bf is not None and af is not None else '')
            W.append('%s %-24s → %-24s%s' % (left, bb, aa, tail))
            # 改法只在「新增」里印：其余的分项报告里已经有了，复核表再铺一遍
            # 就没人在看了（一份 8 项仍有 + 每项四行改法 = 屏都刷不完）。
            if show_hint and a.severity in ('fail', 'warn') and a.hint:
                W.append('      改法 %s' % a.hint[:110])
        W.append('')

    block('已修', r['resolved'])
    block('已修（无新值：输入未变，这条不再成立）', r['resolved_bare'])
    block('新增（回归）', r['introduced'], show_hint=True)
    block('仍有', r['still'])
    block('无法判定（这次没产出，不能算修好）', r['lost'], why='输入变了，消失不等于修好')
    block('留档/范围少了（不代表问题没了）', r['coverage_lost'])
    block('降级为「DRC 已覆盖」（不算修好）', r['covered'])

    W.append('-' * w)
    W.append('结论：%s —— 已修 %d、新增 %d、仍有 %d、无法判定 %d'
             % (VERDICT[r['verdict']], len(r['resolved']) + len(r['resolved_bare']),
                len(r['introduced']), len(r['still']), len(r['lost'])))
    return '\n'.join(W)


def main(argv=None):
    ap = argparse.ArgumentParser(description='二次复核：两份报告做差集')
    ap.add_argument('before', help='改之前的 report.json')
    ap.add_argument('after', help='改之后的 report.json')
    ap.add_argument('--md', help='把对照表写成 Markdown')
    ap.add_argument('--json', help='把差集写成 JSON')
    ap.add_argument('--tol', type=float, default=0.002,
                    help='实测值算"变了"的门限（mm，默认 0.002）')
    a = ap.parse_args(argv)

    for p in (a.before, a.after):
        if not os.path.exists(p):
            print('找不到 %s' % p)
            return 2
    r = diff(load(a.before), load(a.after), tol=a.tol)
    print(render_text(r))
    if a.md:
        open(a.md, 'w', encoding='utf-8').write(render_md(r))
    if a.json:
        def ids(rows):
            return [[None if b is None else [b.source, b.rule_id],
                     None if f is None else [f.source, f.rule_id, f.severity]]
                    for b, f in rows]
        json.dump({'verdict': r['verdict'], 'reasons': r['reasons'],
                   'counts': r['counts'],
                   'resolved': ids(r['resolved'] + r['resolved_bare']),
                   'introduced': ids(r['introduced']), 'still': ids(r['still']),
                   'lost': ids(r['lost']), 'covered': ids(r['covered'])},
                  open(a.json, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    # 0 已闭合/无变化、1 未闭合（回归/仍有/无法判定）、2 口径不同（换了档/源/板子）
    return 2 if r['verdict'] == 'uncomparable' else (
        0 if r['verdict'] in ('fixed', 'noop') else 1)


if __name__ == '__main__':
    sys.exit(main())
