# -*- coding: utf-8 -*-
"""受限方案求解器：枚举候选工艺档 → 评估 → 选优 → 交给人/复核护栏。

    python -m dfmkit.solve --dir cases/case3/geometry --drc cases/case3/drc.json \
        --silk cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO --out out/solve
    python -m dfmkit.solve --gerber 包.zip --profiles 档A.json,档B.json --out out/solve

**它是什么、不是什么（口径写进 solve.md）**：
  · 是什么：对每个候选工艺档，跑完整 DFM 规则（+ 原生 DRC 合并），再用
    `repair.plan()` 算出"白名单可自动改的 fail 数 / 预计改后残留 fail / 告警数 /
    成本粗估"，按 (残留 DFM fail, 告警, 成本) 字典序选最优档；输出逐档对照表 +
    选中理由 + 下一步命令（--fix 仍走副本/快照/复核/回滚护栏）。
  · 不是什么：**不是通用多目标最优求解**。不搜版图布局、不改器件位置、
    不自己算电气（只并 DRC + 可选载流规则）、不产生报价；"可选档"必须由
    真实存在的工艺档案给出（内置按层数匹配 / 用户用 --profiles 给自定义档），
    没有档位就没得选（表里只有一行 = 如实"唯一可选档"）。
"""
import argparse
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dfmkit import dfm, pipeline, profiles, repair   # noqa: E402


def applicable_profiles(data):
    """按层数给内置可选板材档（2 层 → jlc-2l-1oz；有内层 → 4 层档）。"""
    cls = 4 if dfm.inner_layers(data) else 2
    out = []
    for pid in profiles.list_ids('fab'):
        meta, _caps = profiles.load(pid, with_smt=False)
        if meta.get('layer_class', cls) == cls:
            out.append(pid)
    return out or ['jlc-4l-1oz' if cls == 4 else 'jlc-2l-1oz']


def _target_data(target):
    """只为拿"按层数匹配的候选档"而读一次数据（真正的规则评估由 analyse 重读）。"""
    if os.path.exists(os.path.join(target, 'board_final.json')):
        from dfmkit.cli import load_data
        return load_data(target)
    from dfmkit import fromgerber
    d, _ = fromgerber.load_package(target)
    return d


def _eval_one(target, drc, silk, name, pid):
    rep, _data = pipeline.analyse(target, drc, silk, name, pid)
    c = rep.counts()
    cands, refused = repair.plan(rep)
    auto_rules = {x.rule for x in cands}
    dfm_fail = [f for f in rep.findings if f.source == 'dfm' and f.severity == 'fail']
    residual = [f.rule_id for f in dfm_fail if f.rule_id not in auto_rules]
    cost = (rep.meta.get('cost') or {}).get('unit', {})
    prof = rep.meta.get('profile') or {}
    return {
        'profile': prof.get('id') or pid, 'profile_spec': pid,
        'profile_name': prof.get('name') or pid,
        'fail': c['fail'], 'warn': c['warn'], 'drc_source': c['drc'], 'dfm_source': c['dfm'],
        'dfm_fail': len(dfm_fail), 'auto_fixable': len(cands),
        'auto_rules': [x.rule for x in cands],
        'residual_fail': sorted(residual), 'residual_n': len(residual),
        'cost_mid': cost.get('mid'), 'cost_low': cost.get('low'), 'cost_high': cost.get('high'),
        'candidates': [{'rule': x.rule, 'before_mm': round(x.before_mm, 3),
                        'after_mm': round(x.after_mm, 3)} for x in cands],
        'refused_n': len(refused),
        '_score': (len(residual), c['warn'], cost.get('mid') if cost.get('mid') is not None else 1e9),
    }


def solve(target, drc=None, silk=None, name='project', profile_ids=None, out=None):
    """返回结果 dict；out 给了就写 solve.json / solve.md。"""
    if profile_ids:
        ids = list(dict.fromkeys(profile_ids))
    else:
        ids = applicable_profiles(_target_data(target))
    rows = [_eval_one(target, drc, silk, name, pid) for pid in ids]
    best_i = min(range(len(rows)), key=lambda i: (rows[i]['_score'], i))
    chosen = rows[best_i]
    for r in rows:
        r.pop('_score', None)
    res = {
        'task': name, 'target': target, 'candidate_count': len(rows),
        'chosen': chosen['profile'], 'chosen_spec': chosen['profile_spec'],
        'chosen_name': chosen['profile_name'],
        'reason': ('最少残留 DFM fail（%d 项）→ 最少告警（%d）→ 最低成本粗估（¥%s）'
                   % (chosen['residual_n'], chosen['warn'], chosen['cost_mid']))
                  + ('；候选档只有 1 个（本板层数下没有第二个可选档）' if len(rows) == 1 else ''),
        'rows': rows,
        'next': ('python run.py --project <工程.eprj3> --profile %s --fix --out <目录>'
                 % chosen['profile_spec']),
        'boundary': '受限求解：只枚举候选工艺档 + 白名单可自动修的候选；不是通用多目标最优，'
                    '不搜布局、不报价；写回仍走副本/快照/复核/回滚护栏。',
    }
    if out:
        os.makedirs(out, exist_ok=True)
        io.open(os.path.join(out, 'solve.json'), 'w', encoding='utf-8', newline='').write(
            json.dumps(res, ensure_ascii=False, indent=1) + '\n')
        io.open(os.path.join(out, 'solve.md'), 'w', encoding='utf-8', newline='').write(render_md(res))
    return res


def render_md(res):
    L = ['# 受限方案求解（候选工艺档枚举）', '',
         '- 对象：`%s`' % res['target'],
         '- 候选档：%d 个；**选中 `%s`**（%s）' % (res['candidate_count'], res['chosen'], res['chosen_name']),
         '- 理由：%s' % res['reason'], '',
         '| 档位 | 名称 | FAIL | WARN | DFM fail | 可自动修 | 残留 fail | 成本粗估中点 |',
         '|---|---|---|---|---|---|---|---|']
    for r in res['rows']:
        L.append('| %s | %s | %d | %d | %d | %d（%s） | **%d**（%s） | ¥%s |'
                 % (r['profile'], r['profile_name'], r['fail'], r['warn'], r['dfm_fail'],
                    r['auto_fixable'], '、'.join(r['auto_rules']) or '-',
                    r['residual_n'], '、'.join(r['residual_fail']) or '-', r['cost_mid']))
    L += ['', '下一步：`%s`' % res['next'], '', '> 边界：%s' % res['boundary'], '']
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', help='EDA 私有导出目录')
    ap.add_argument('--gerber', help='Gerber 包（zip/目录）')
    ap.add_argument('--drc', help='原生 DRC JSON')
    ap.add_argument('--silk', help='顶层丝印 GTO')
    ap.add_argument('--name', default='project')
    ap.add_argument('--profiles', help='候选档 id 或外部 JSON 路径（逗号分隔）；默认按层数匹配内置档')
    ap.add_argument('--out', help='输出目录：solve.json / solve.md')
    a = ap.parse_args(argv)
    target = a.dir or a.gerber
    if not target:
        ap.error('需要 --dir 或 --gerber')
    ids = [x.strip() for x in a.profiles.split(',')] if a.profiles else None
    res = solve(target, a.drc, a.silk, a.name, ids, a.out)
    for r in res['rows']:
        print('%-22s fail %2d warn %2d  可自动修 %d  残留 %d  cost¥%s%s'
              % (r['profile'], r['fail'], r['warn'], r['auto_fixable'], r['residual_n'],
                 r['cost_mid'], '   <= 选中' if r['profile'] == res['chosen'] else ''))
    print('chosen:', res['chosen'], '|', res['reason'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
