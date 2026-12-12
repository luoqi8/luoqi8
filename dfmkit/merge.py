# -*- coding: utf-8 -*-
"""合并策略：DRC 与 DFM 并联，不互相替代。

规则：
1. 两边都有、类别相同 → 保留 DRC 那条（它带 EDA 自己的规则上下文），
   DFM 那条降级为 info 并标注 covered_by，不重复计 FAIL。
2. 只有 DFM 有 → 保留，计入「DRC 盲区」。
3. 只有 DRC 有 → 保留，标注「DFM 规则集未覆盖」。
"""
from .dfm import DRC_COUNTERPART


def merge(drc_findings, dfm_findings):
    out = []
    used_drc = set()

    for f in dfm_findings:
        counterpart = DRC_COUNTERPART.get(f.category)
        match = None
        if counterpart:
            for d in drc_findings:
                hay = d.rule_id + ' ' + ' '.join(d.evidence)
                if d.category == f.category and counterpart in hay:
                    match = d
                    break
        if match and f.severity in ('fail', 'warn'):
            f.severity = 'info'
            f.covered_by = match.title
            f.detail += '（DRC 已报同类问题，此处仅留档，不重复计）'
            used_drc.add(id(match))
        out.append(f)

    for d in drc_findings:
        if id(d) not in used_drc:
            d.evidence = d.evidence + ['本项无对应 DFM 规则，仅 DRC 检出']
        out.append(d)
    return out
