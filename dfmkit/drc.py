# -*- coding: utf-8 -*-
"""DRC 适配器：把 EDA 原生 DRC 的违规列表归一成 Finding，并按规则聚合。
输入 = pcb_Drc.getDrcResult() 的 JSON（state/totalCount/violations）。
"""
from .core import Finding

TITLE = {
    'viaSize': '过孔尺寸（原生）',
    'copperThickness1oz': '铜厚 1oz 规则（原生）',
    'copperThickness1oz|Track Error': '走线错误（原生）',
    'copperThickness1oz|Safe Spacing': '安全间距（原生）',
    'silkToPad': '丝印压焊盘（原生）',
    'solderMask': '阻焊（原生）',
}

# 依 obj 类型判定类别，供合并去重使用
def _cat(v):
    rule = v.get('ruleName') or ''
    et = v.get('errorType') or ''
    a = (v.get('obj1Type') or '') + (v.get('obj2Type') or '')
    if rule == 'viaSize':
        return 'hole'
    if 'Track Error' in et:
        return 'trace'
    if 'Outline' in a:
        return 'edge'
    if 'Pad' in a and 'Track' not in a:
        return 'pad_pad'
    if 'Pad' in a and 'Track' in a:
        return 'pad_trace'
    return 'pad_pad'


def load(raw):
    """raw: dict（getDrcResult 结果）。返回 (findings, state, total)"""
    if isinstance(raw, dict) and 'value' in raw:
        raw = raw['value']
    vs = (raw or {}).get('violations') or []
    groups = {}
    for v in vs:
        k = (v.get('ruleName') or '?', v.get('errorType') or '?', _cat(v))
        groups.setdefault(k, []).append(v)

    out = []
    for (rule, et, cat), items in groups.items():
        first = items[0]
        pos = first.get('position') or {}
        where = '(%s, %s)' % (pos.get('x'), pos.get('y'))
        if len(items) > 1:
            where += ' 等共 %d 处' % len(items)
        obj = ''
        if first.get('obj1Type') or first.get('obj2Type'):
            obj = '%s ↔ %s' % (first.get('obj1Type') or '-', first.get('obj2Type') or '-')
        detail = '%s%s' % (et or rule, ('（' + obj + '）') if obj else '')
        if first.get('clearance') is not None:
            detail += '，规则要求 %s mm' % first['clearance']
        out.append(Finding(
            rule_id='drc:%s' % rule,
            title=TITLE.get('%s|%s' % (rule, et), TITLE.get(rule, 'DRC · %s' % rule)),
            source='drc',
            severity='fail',
            category=cat,
            detail=detail,
            measured=None, limit=None,
            where=where, count=len(items),
            at=[[pos['x'], pos['y']]] if pos.get('x') is not None and pos.get('y') is not None else [],
            evidence=['%s / %s' % (rule, et)]))
    return out, (raw or {}).get('state'), (raw or {}).get('totalCount')
