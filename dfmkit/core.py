# -*- coding: utf-8 -*-
"""统一条目模型：DRC 与 DFM 的检查结果都归一到 Finding，才能合并、去重、对照覆盖。"""
from dataclasses import dataclass, field, asdict


# 工艺类别 —— 合并去重与"谁覆盖谁"的对照都靠它
CAT = {
    'hole': '孔尺寸',
    'annular': '焊环',
    'hole_gap': '孔间距',
    'slot': '槽孔',
    'npth': '无铜孔',
    'trace': '导线',
    'pad_trace': '焊盘-导线间距',
    'pad_pad': '焊盘-焊盘间距',
    'edge': '板边',
    'mask': '阻焊',
    'silk': '丝印',
    # 钢网与贴装：DRC 完全没有对应规则（它只看铜和孔），这两类是本项目独有的
    'stencil': '钢网',
    'place': '贴装',
    'elec': '电气载流',
}


def _rec_note(f):
    """当实测已高于下限（只是没到推荐值）时加个说明。

    否则"实测 0.246 / 下限 0.200"和"还差 0.004 mm"并排放着，读起来像算错了。
    """
    if f.measured is None or f.limit is None:
        return ''
    if f.measured >= f.limit and f.severity == 'warn':
        return '  ← 已过硬限 %.3f，这里针对的是推荐值' % f.limit
    return ''


@dataclass
class Finding:
    rule_id: str            # 稳定标识，例如 via_hole_min
    title: str
    source: str             # 'drc' | 'dfm'
    severity: str           # 'fail' | 'warn' | 'info'
    category: str           # CAT 的键
    detail: str
    measured: float = None  # 实测值（mm）
    limit: float = None     # 工艺下限（mm）
    where: str = ''         # 位置描述（给人看的字符串）
    at: list = field(default_factory=list)   # 结构化坐标 [[x, y], ...]（mil），供出图用
    count: int = 1          # 同类合并后的条数
    covered_by: str = ''    # 若另一来源也已检出，指向对方 rule_id
    evidence: list = field(default_factory=list)
    need: float = None      # 还差多少 mm（正数=需要增加的量；None 表示已达标或不适用）
    hint: str = ''          # 一句可执行的改法（给 fail/warn 用）
    bar: float = None       # 当前级别对应的判定线：warn 时是推荐值（可高于硬限），fail 时同 limit

    def key(self):
        return (self.category, self.rule_id)


class Report:
    def __init__(self, project='', board=''):
        self.project = project
        self.board = board
        self.findings = []
        self.meta = {}

    def add(self, f):
        self.findings.append(f)
        return f

    def by(self, source=None, severity=None):
        out = self.findings
        if source:
            out = [f for f in out if f.source == source]
        if severity:
            out = [f for f in out if f.severity == severity]
        return out

    def counts(self):
        return {
            'fail': len(self.by(severity='fail')),
            'warn': len(self.by(severity='warn')),
            'drc': len(self.by(source='drc')),
            'dfm': len(self.by(source='dfm')),
        }

    def to_dict(self):
        return {
            'project': self.project,
            'board': self.board,
            'meta': self.meta,
            'counts': self.counts(),
            'findings': [asdict(f) for f in self.findings],
        }

    @classmethod
    def from_dict(cls, d):
        """to_dict() 的逆操作：把一份存下来的报告读回来。

        复核（`dfmkit/recheck.py`）靠它——两次检测之间只隔一份 JSON，不隔进程。
        未知字段直接丢掉（`Finding` 加字段后老快照仍能读），缺字段用默认值，
        **不在这里补任何结论**：读回来的就是当时写下的，不许"顺手重算"。
        """
        rep = cls(d.get('project') or '', d.get('board') or '')
        rep.meta = d.get('meta') or {}
        fields = Finding.__dataclass_fields__
        rep.findings = [Finding(**{k: v for k, v in f.items() if k in fields})
                        for f in (d.get('findings') or [])]
        return rep

    def text(self):
        order = {'fail': 0, 'warn': 1, 'info': 2}
        rows = sorted(self.findings, key=lambda f: (order[f.severity], f.source, f.rule_id))
        w = 88
        out = []
        out.append('%s  %s' % (self.project, self.board))
        for line in self.meta.get('banner', []):
            out.append(line)
        out.append('=' * w)
        for f in rows:
            tag = {'fail': 'FAIL', 'warn': 'WARN', 'info': 'INFO'}[f.severity]
            src = 'DRC' if f.source == 'drc' else 'DFM'
            cov = ('  [已由 %s 覆盖]' % f.covered_by) if f.covered_by else ''
            out.append('%-5s %-4s %-34s %s' % (tag, src, f.title, cov))
            if f.measured is not None and f.limit is not None:
                out.append('      实测 %.3f / 下限 %.3f mm  (余量 %+.3f)' % (f.measured, f.limit, f.measured - f.limit))
            out.append('      %s' % f.detail)
            if f.where:
                out.append('      位置 %s' % f.where)
            if f.hint and (f.severity in ('fail', 'warn') or f.covered_by):
                # 被 DRC 覆盖而降级为 INFO 的项也显示改法：DRC 只报"违反了 viaSize"，
                # 但"焊盘直径要加到多少"只有我们这条算得出来，藏起来反而让用户没抓手。
                out.append('      改法 %s%s' % (f.hint, _rec_note(f)))
            for e in f.evidence[:2]:
                out.append('      · %s' % e)
            out.append('')
        out.append('-' * w)
        c = self.counts()
        out.append('合计：FAIL %d / WARN %d   （DRC 来源 %d 条，DFM 来源 %d 条）' % (c['fail'], c['warn'], c['drc'], c['dfm']))
        cov = self.coverage()
        if (self.meta.get('drc') or {}).get('total', 0) == 0:
            out.append('覆盖对照：原生 DRC 无违规；DFM 独立给出 %d 项工艺发现，全部是 DRC 不会报的'
                       % cov['dfm_total'])
        else:
            out.append('覆盖对照：DFM 检出 %d 项，其中 %d 项 DRC 亦能检出、%d 项为 DRC 盲区'
                       % (cov['dfm_total'], cov['both'], cov['dfm_only']))
            blind = [f.title for f in self.by(source='dfm')
                     if f.covered_by == '' and (f.severity in ('fail', 'warn'))]
            if blind:
                out.append('DRC 盲区明细：' + '、'.join(blind))
        cost_txt = _cost_text(self.meta.get('cost'))
        if cost_txt:
            out.append('')
            out.append(cost_txt)
        return '\n'.join(out)

    def coverage(self):
        """只统计"真问题"(fail/warn，含被 DRC 覆盖后降级的)，
        INFO 是达标项的留档，不应算进盲区。"""
        dfm = self.by(source='dfm')
        act = [f for f in dfm if f.severity in ('fail', 'warn') or f.covered_by]
        both = [f for f in act if f.covered_by]
        cats = {f.category for f in act}
        return {'dfm_total': len(act), 'both': len(both), 'dfm_only': len(act) - len(both),
                'drc_only': len([f for f in self.by(source='drc') if f.category not in cats])}

    def markdown(self):
        c = self.counts()
        cov = self.coverage()
        L = []
        L.append('## %s · %s' % (self.project, self.board))
        L.append('')
        for line in self.meta.get('banner', []):
            L.append('`%s`' % line)
        L.append('')
        L.append('| 来源 | FAIL | WARN |')
        L.append('|---|---|---|')
        for s in ('drc', 'dfm'):
            L.append('| %s | %d | %d |' % (s.upper(),
                                           len(self.by(source=s, severity='fail')),
                                           len(self.by(source=s, severity='warn'))))
        L.append('')
        L.append('| 级别 | 来源 | 规则 | 实测 | 下限 | 说明 |')
        L.append('|---|---|---|---|---|---|')
        order = {'fail': 0, 'warn': 1, 'info': 2}
        for f in sorted(self.findings, key=lambda f: (order[f.severity], f.source, f.rule_id)):
            L.append('| %s | %s | %s | %s | %s | %s |' % (
                f.severity.upper(), f.source.upper(), f.title.replace('|', '/'),
                '-' if f.measured is None else '%.3f' % f.measured,
                '-' if f.limit is None else '%.3f' % f.limit,
                f.detail.replace('|', '/')))
        L.append('')
        todo = [f for f in sorted(self.findings, key=lambda f: (order[f.severity], f.rule_id))
                if f.severity in ('fail', 'warn') or f.covered_by]
        todo = [f for f in todo if f.hint]
        if todo:
            L.append('### 怎么改')
            L.append('')
            L.append('| 规则 | 实测 → 目标 | 改法 |')
            L.append('|---|---|---|')
            for f in todo:
                # 目标值优先用"实测 + 差值"还原：warn 档的目标是推荐值而非下限，
                # 直接印 limit 会出现 "0.246 → 0.200" 这种看起来倒退的写法。
                if f.measured is not None and f.need is not None:
                    cur, tgt = '%.3f' % f.measured, '%.3f' % (f.measured + f.need)
                else:
                    cur = '%d 处' % f.count if f.count else '-'
                    tgt = '-' if f.limit is None else '%.3f' % f.limit
                L.append('| %s | %s → %s | %s |' % (f.title, cur, tgt, f.hint.replace('|', '/')))
            L.append('')
        if (self.meta.get('drc') or {}).get('total', 0) == 0:
            L.append('> 原生 DRC 无违规；DFM 独立给出 %d 项工艺发现。' % cov['dfm_total'])
        else:
            L.append('> DFM 独立检出 %d 项：其中 %d 项 DRC 亦能检出，%d 项为 DRC 盲区。'
                     % (cov['dfm_total'], cov['both'], cov['dfm_only']))
        L.extend(_cost_md(self.meta.get('cost')))
        return '\n'.join(L)


# ---- 成本粗估的两行渲染（text / markdown） ----
# 放在 core 里而不是 core 去 import cost：cost 依赖 dfm（层数/孔），
# core 被所有人依赖，反着引会成环。所以这里只认 meta['cost'] 这个 dict，
# 长什么样由 cost.estimate() 决定 —— core 只负责排版。

def _cost_text(c):
    if not c:
        return ''
    u, p, pn = c.get('unit') or {}, c.get('parts') or {}, c.get('panel') or {}
    if not u:
        return ''
    L = ['成本粗估（不是报价）']
    L.append('  单片 ¥%.0f – ¥%.0f（中点 ¥%.0f）· %.1f cm² · %d 层 · %d 孔'
             % (u.get('low', 0), u.get('high', 0), u.get('mid', 0),
                c.get('area_cm2', 0), c.get('layers', 0), c.get('holes', 0)))
    L.append('  分解 面积 ¥%.2f · 钻孔 ¥%.2f · 工艺倍率 ×%.2f · 起步价 ¥%.0f 托底'
             % (p.get('area', 0), p.get('drill', 0), p.get('factor', 1), p.get('floor', 0)))
    if pn.get('fits'):
        L.append('  拼板 %.0f×%.0f 面板可排 %d 片（%d×%d，%d°），利用率 %.0f%%'
                 % (pn['panel'][0], pn['panel'][1], pn['n'], pn['cols'], pn['rows'],
                    pn['rot'], pn['util'] * 100))
    for d in c.get('drivers') or []:
        L.append('  · %s' % d)
    L.append('  口径 %s' % c.get('caveat', ''))
    return '\n'.join(L)


def _cost_md(c):
    if not c:
        return []
    u, p, pn = c.get('unit') or {}, c.get('parts') or {}, c.get('panel') or {}
    if not u:
        return []
    L = ['', '### 成本粗估（不是报价）', '', '| 项 | 值 |', '|---|---|']
    L.append('| 单片 | ¥%.0f – ¥%.0f（中点 ¥%.0f） |'
             % (u['low'], u['high'], u['mid']))
    L.append('| 板 | %s · %.1f cm² · %d 层 · %d 孔 |'
             % (c.get('size', ''), c.get('area_cm2', 0), c.get('layers', 0), c.get('holes', 0)))
    L.append('| 分解 | 面积 ¥%.2f · 钻孔 ¥%.2f · 工艺倍率 ×%.2f · 起步价 ¥%.0f |'
             % (p['area'], p['drill'], p['factor'], p['floor']))
    if pn.get('fits'):
        L.append('| 拼板 | %.0f×%.0f 面板可排 %d 片（%d×%d，%d°），利用率 %.0f%% |'
                 % (pn['panel'][0], pn['panel'][1], pn['n'], pn['cols'], pn['rows'],
                    pn['rot'], pn['util'] * 100))
    L.append('')
    for d in c.get('drivers') or []:
        L.append('- %s' % d)
    if c.get('drivers'):
        L.append('')
    L.append('> %s（系数档案 `%s`）'
             % (c.get('caveat', ''), (c.get('model') or {}).get('id', '')))
    return L
