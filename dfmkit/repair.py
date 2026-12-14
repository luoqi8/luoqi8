# -*- coding: utf-8 -*-
"""受限自动修复：只改"单向安全"的那几类，改在工程副本上，改完必须复核。

为什么是"受限"而不是"一键全修"：
  一条 DFM 发现要变成一次板级改动，代价差得很远。

    · 过孔内径 0.305 → 0.35 mm 是**一个数变大**：铜只会更多、孔只会更好钻，
      唯一要防的是别把焊环顶薄、别把孔距顶破 —— 而那正好是复核看得见的东西；
    · "器件离板边 0.72 mm" 只能挪器件或者加工艺边：动的是装配结构，
      自动改等于替用户做了一整套装配决定。

  所以这里只收「单一图元 + 单一标量 + 单调方向（只加大）」的改动。
  其余一律进"没自动改"清单，逐条写明为什么不改 —— 不改也要给结论，不能静默跳过。

三条硬护栏（缺一条都不写回）：
  1. **只写副本**：目标目录必须和源工程不同（源工程一个字节都不动），
     改的是 `out/fix/<名字>.eprj3`，用户拿这个副本去编辑器里看，原件留着兜底；
  2. **改前存底**：`.epcb2.dfmbak` 原文快照 + 逐行的 `text_before`，
     `revert()` 能逐字节还原（先对 sha256，防止期间被人手改过）；
  3. **改完必复核**：`run.py --fix` 会把副本重新导出、重算，再拿改前报告做差集
     （`recheck.diff`）。只要出现"新增"，说明这一改捅了别的地方，此时回滚才是正解。

**副作用在同图元上补平**（第一轮真机闭环抓出来的教训）：
  只把孔加大、不动同一图元上的铜，焊环立刻被顶薄 —— 真机上过孔焊环
  0.152 → 0.130、J1.4 插件焊环 0.250 → 0.225，复核当场判"回归"。
  所以加孔的每一步都带一笔"补铜"：孔加 δ，同一图元的铜也加 δ，
  环宽/焊环保持改前值不变。补的铜方向仍然是只加大，仍在白名单词汇里
  （viaDiameter / defaultPad）；补完还要复核，补过头照样会被打回。

单位：`.epcb2` 里图元尺寸全是 **mil**（实测：过孔 holeDiameter 12 ↔ 报告 Ø0.305 mm），
DFM 报告里是 mm，两边在本模块里只经 `MIL` 一个常数互转。

    # 只改（不重新导出，纯源码级写回）
    python -m dfmkit.repair --report out/real/report.json --project 板.eprj3 \
        --out out/fix --md out/fix/repair.md
    # 改 + 重新导出 + 复核（完整闭环）
    python run.py --project 板.eprj3 --fix --out out/fix
"""
import argparse, hashlib, io, json, math, os, shutil, sys
from dataclasses import dataclass, field, asdict

from .geom import MIL
from . import recheck

SEV = {'fail': 2, 'warn': 1, 'info': 0}

# 匹配图元时对数值的容差（mil）。导出侧会四舍五入到 0.001 mil，
# 0.02 mil = 0.5 µm，比任何一个工艺公差都小，够用且不会误抓邻居。
TOL = 0.02

# --- 白名单 ---------------------------------------------------------------
# rule_id → (图元种类, 目标倍率, 一句"为什么这条是单向安全的")
#   倍率只在"量的是半径差"时才不是 1：过孔焊环宽 = (焊盘-孔径)/2，
#   要把环宽加 nd，焊盘得加 2*nd。
WHITELIST = {
    'via_hole_min':    ('via_hole',  1, '内径变大：孔更好钻、镀层更深；同图元补铜保焊环，孔壁间距由复核盯'),
    'via_annular_min': ('via_pad',   2, '过孔焊盘加大＝加铜；孔壁间距的副作用由复核盯'),
    'npth_hole_min':   ('pad_round', 1, '无铜孔不连任何网络，加大只影响钻孔'),
    'slot_width':      ('pad_slot',  1, '槽加宽只影响铣刀路径；同图元补铜保插件焊环'),
    'trace_width':     ('line',      1, '线加宽＝加铜；与邻网间距的副作用由复核盯'),
}

KIND_NAME = {
    'via_hole': '过孔', 'via_pad': '过孔', 'pad_round': '焊盘', 'pad_slot': '槽孔', 'line': '走线',
}

# --- 不自动改的理由 -------------------------------------------------------
# 写进 repair.md：让"没改"也是一条有理由的结论，而不是被悄悄丢掉。
NOFIX = {
    'comp_edge':     '要挪器件或加工艺边 —— 动的是装配结构，不是图元参数',
    'comp_gap':      '要挪器件 —— 同上',
    'tht_smd_gap':   '要挪器件或改焊接工序（选择性焊/手工焊）',
    'edge_copper':   '要把铜往板内收 —— 可能拉断连线，得先看网络拓扑',
    'npth_void_min': '要把周围的铜让开 —— 改铜形或走线路径，不是改一个数',
    'npth_in_pour':  '要在铜皮上挖隔离环 —— 要重算铺铜，属拓扑变更',
    'mask_bridge':   '要缩阻焊开窗 —— 缩过头会盖住焊盘，两个方向都有风险',
    'silk_on_pad':   '要移走/删掉丝印 —— 改的是文本对象，位号怎么排得由人定',
    'pour_edge':     '铺铜内缩要重算填充',
}
NOFIX_DEFAULT = '不在"单向安全"白名单里'


# ---------- 计划 ----------

@dataclass
class Candidate:
    """一条"应当这么改"的意图：还没落到任何文件上。"""
    rule: str
    title: str
    kind: str
    before_mil: float
    after_mil: float
    why: str
    factor: int = 1

    @property
    def before_mm(self):
        return self.before_mil * MIL

    @property
    def after_mm(self):
        return self.after_mil * MIL

    def to_dict(self):
        d = asdict(self)
        d['before_mm'] = round(self.before_mm, 4)
        d['after_mm'] = round(self.after_mm, 4)
        return d


def _ceil_mil(v):
    """向上取到 0.1 mil。宁可多给 0.1 mil 也不踩线：报告里"距极限 +0.005"就是这么来的。"""
    return math.ceil(round(v * 10.0, 6)) / 10.0


def plan(rep):
    """从一份报告出候选改动。**纯函数，不碰任何文件**。

    目标值不另算阈值：直接用报告自己的算术 —— `measured + need` 就是这条规则要的数，
    于是"检查说还差多少"和"修复加多少"天生一致，不会出现两套阈值各说各话。
    """
    cands, refused = [], []
    for f in getattr(rep, 'findings', []):
        if SEV.get(f.severity, 0) == 0:
            continue
        spec = WHITELIST.get(f.rule_id)
        if spec is None:
            reason = NOFIX.get(f.rule_id, NOFIX_DEFAULT)
            refused.append((f, reason))
            continue
        kind, factor, why = spec
        if f.measured is None or f.need is None or f.need <= 1e-9:
            refused.append((f, '报告没给出"还差多少"，无从下手'))
            continue
        before_mil = f.measured / MIL
        after_mil = _ceil_mil((f.measured + f.need * factor) / MIL)
        if after_mil <= before_mil + 1e-9:
            after_mil = round(before_mil + 0.1, 3)     # 极窄的边界也至少加 0.1 mil
        cands.append(Candidate(f.rule_id, f.title, kind, before_mil, after_mil, why, factor))
    cands.sort(key=lambda c: (c.rule, c.kind))
    return cands, refused


# ---------- .epcb2 快照 ----------

class Pcb:
    """一个 `.epcb2` 的行式快照。

    真实格式：一行一个图元，`{"type":...,"id":...}||{"字段":...}|`。
    空 body（`...|||`）的行是**封装内部图元**（实测 1002 条 LINE 里 782 条是空的），
    它们的尺寸由 PART 定义、这一行只是引用，所以改不到 —— 这也是一条边界。
    """

    def __init__(self, path):
        self.path = path
        self.rows = []
        self.trailing = True
        self.sha = ''
        self._load()

    def _load(self):
        with io.open(self.path, 'r', encoding='utf-8', newline='') as f:
            text = f.read()
        self.sha = hashlib.sha256(text.encode('utf-8')).hexdigest()
        self.trailing = text.endswith('\n')
        lines = text.split('\n')
        if self.trailing:
            lines.pop()
        for no, ln in enumerate(lines):
            head, body, hid, typ, sep = ln, None, '', '', (',', ':')
            if '||' in ln:
                head, rest = ln.split('||', 1)
                b = rest[:-1] if rest.endswith('|') else rest
                # 同一份文件里两种风格混着：PAD 行是紧凑的 `{"a":0,"b":""}`，
                # 过孔/铺铜行是带空格的。照原样回写，否则"只改一个数"会变成整行重排，
                # diff 里全是空格噪声，读的人找不到那个数。
                sep = (', ', ': ') if ('": ' in b or '", "' in b) else (',', ':')
                if b.strip():
                    try:
                        body = json.loads(b)
                    except ValueError:
                        body = None
            if head.startswith('{'):
                try:
                    hj = json.loads(head)
                    hid, typ = str(hj.get('id', '')), str(hj.get('type', ''))
                except ValueError:
                    pass
            self.rows.append({'no': no, 'raw': ln, 'head': head, 'body': body,
                              'id': hid, 'type': typ, 'sep': sep})

    def text(self):
        return '\n'.join(r['raw'] for r in self.rows) + ('\n' if self.trailing else '')

    def save(self, path=None):
        with io.open(path or self.path, 'w', encoding='utf-8', newline='') as f:
            f.write(self.text())


def _cur(row, kind):
    """这一行在当前 kind 下"那个数"是多少（mil）；不是这个图元就 None。"""
    b, t = row['body'], row['type']
    if not b:
        return None
    if kind == 'via_hole' and t == 'VIA':
        return b.get('holeDiameter')
    if kind == 'via_pad' and t == 'VIA':
        return b.get('viaDiameter')
    if kind == 'line' and t == 'LINE':
        return b.get('width')
    if kind in ('pad_round', 'pad_slot') and t == 'PAD':
        h = b.get('hole')
        if not isinstance(h, dict):
            return None
        ht = str(h.get('holeType') or '').upper()
        if (kind == 'pad_round' and ht != 'ROUND') or (kind == 'pad_slot' and ht != 'SLOT'):
            return None
        w, hh = h.get('width') or 0, h.get('height') or 0
        if not w or not hh:
            # 孔由封装库定义，这一行只是引用（实测 13 个插件孔焊盘就是这样）。
            return 0.0
        return min(w, hh)
    return None


def _set(row, kind, mil):
    """把这一行的尺寸改成 mil。返回 (字段名, 各孔轴的改动 [(轴, 旧值, 新值)])。

    孔轴的改动会喂给 `_compensate`：加孔必须同时加铜，环宽/焊环才不会被顶薄。
    """
    b, v = row['body'], round(float(mil), 3)
    if kind == 'via_hole':
        old = b.get('holeDiameter')
        b['holeDiameter'] = v
        return 'holeDiameter', [('holeDiameter', old, v)]
    if kind == 'via_pad':
        b['viaDiameter'] = v
        return 'viaDiameter', []
    if kind == 'line':
        b['width'] = v
        return 'width', []
    if kind == 'pad_round':
        h = b['hole']
        old = h.get('width')
        h['width'] = h['height'] = v
        cr = h.get('cornerRadius')
        if cr and cr > v / 2.0:          # 圆角孔：圆角不能超过半径
            h['cornerRadius'] = round(v / 2.0, 3)
        return 'hole.width/height', [('hole.width', old, v), ('hole.height', old, v)]
    if kind == 'pad_slot':
        h = b['hole']
        k = 'height' if (h.get('height') or 0) <= (h.get('width') or 0) else 'width'
        old = h[k]
        h[k] = v
        return 'hole.' + k, [('hole.' + k, old, v)]
    raise ValueError('未知图元种类 %s' % kind)


def _pair_pad_axis(hole_axis, pad):
    """槽孔的孔轴对到铜皮的轴。

    封装里铜皮常带 `relativeAngle: 90`，孔和铜皮两套宽高是**转着对**的
    （实测 J1.4：槽 55.12×19.686，铜皮 39.37×78.74 —— 铜皮宽对着槽高）。
    判法：两种配对都算一遍"铜皮-孔"差值，两边都不为负、且整体更紧的那组
    才是物理上真实决定焊环的那组；都配不上就放弃补铜（复核会兜底）。
    """
    pw, ph = pad.get('width') or 0, pad.get('height') or 0
    hw, hh = pad['hole'].get('width') or 0, pad['hole'].get('height') or 0
    if hole_axis == 'hole.width':
        return None
    # 只有槽的"窄轴"（这里是 height）决定焊环：宽轴加长不薄化焊环，不用补
    direct = (pw - hw) + (ph - hh)          # 配对 A：pad.width↔hole.width
    cross = (pw - hh) + (ph - hw)           # 配对 B：pad.width↔hole.height
    if min(pw - hw, ph - hh) < 0 and min(pw - hh, ph - hw) >= 0:
        return 'width'                      # 只有交叉配对成立
    if min(pw - hh, ph - hw) < 0 and min(pw - hw, ph - hh) >= 0:
        return 'height'                     # 只有直配对成立
    return 'width' if cross <= direct else 'height'


def _compensate(row, kind, deltas):
    """把加孔顶薄的铜补回来。返回 [(字段, 旧值, 新值)]；补不了就空（复核兜底）。

    原则：孔加 δ，同一图元的铜也加 δ —— 环宽/焊环**精确保持改前值**，
    既不回归也不会"顺手多加"改变别的东西。方向仍是只加大。
    """
    b = row['body']
    out = []
    for (axis, old, new) in deltas:
        d = round(new - (old or 0), 3)
        if kind == 'via_hole':
            vd = b.get('viaDiameter') or 0
            if vd and d > 0:
                b['viaDiameter'] = round(vd + d, 3)
                out.append(('viaDiameter', vd, b['viaDiameter']))
            continue
        if kind in ('pad_round', 'pad_slot'):
            pad = b.get('defaultPad')
            if not isinstance(pad, dict) or not d > 0:
                continue
            if kind == 'pad_round':
                # 圆孔：铜皮两个轴一起加 δ（圆焊环两边同时保住，且方向仍是只加大）
                for k in ('width', 'height'):
                    if (pad.get(k) or 0) > 0:
                        before = pad[k]
                        pad[k] = round(before + d, 3)
                        out.append(('defaultPad.' + k, before, pad[k]))
                continue
            k = _pair_pad_axis(axis, {'width': pad.get('width'),
                                      'height': pad.get('height'),
                                      'hole': b.get('hole') or {}})
            if k and (pad.get(k) or 0) > 0:
                before = pad[k]
                pad[k] = round(before + d, 3)
                out.append(('defaultPad.' + k, before, pad[k]))
    return out


def _locate(pcb, c):
    """找出所有数值等于候选现值的图元。返回 (命中行, 尺寸为 0 的行数)。

    按**数值**匹配、不按坐标：`.epcb2` 里 PAD 的 centerX/centerY 是**相对器件**的
    （J1.4 在工程里是 170.075/-80.71，导出到板上是 407.9/1005），拿板上坐标去对
    一个都对不上；而"报告量的那个数"在两侧是同一个数，这才是可靠的钥匙。
    """
    hits, blanks = [], 0
    for row in pcb.rows:
        v = _cur(row, c.kind)
        if v is None:
            continue
        if not v:
            blanks += 1
            continue
        if abs(v - c.before_mil) <= TOL:
            hits.append(row)
    return hits, blanks


# ---------- 改动记录 ----------

@dataclass
class Edit:
    rule: str
    kind: str
    type: str
    prim: str
    line: int
    field: str
    before: float
    after: float
    text_before: str
    text_after: str
    extras: list = field(default_factory=list)   # [(字段, 旧值, 新值)] 同一图元上补的铜

    @property
    def before_mm(self):
        return self.before * MIL

    @property
    def after_mm(self):
        return self.after * MIL


@dataclass
class Patch:
    """一次修复的完整账本：改在哪个副本、动了哪几行、原文长什么样。"""
    source: str = ''
    project: str = ''
    pcb_file: str = ''
    sha_before: str = ''
    sha_after: str = ''
    edits: list = field(default_factory=list)
    skipped: list = field(default_factory=list)     # [(rule, 原因)]
    rejected: list = field(default_factory=list)    # 复核否掉、按条回滚的规则

    def to_dict(self):
        return {
            'source': self.source, 'project': self.project, 'pcb_file': self.pcb_file,
            'sha_before': self.sha_before, 'sha_after': self.sha_after,
            'edits': [asdict(e) for e in self.edits],
            'skipped': [{'rule': r, 'reason': why} for r, why in self.skipped],
            'rejected': list(self.rejected),
        }


# ---------- 工程副本 ----------

def copy_project(src, dst):
    """拷贝工程目录当副本。**拒绝写回原工程**——这条护栏没有开关。"""
    src, dst = os.path.abspath(src), os.path.abspath(dst)
    if dst == src or dst.startswith(src + os.sep):
        raise ValueError('拒绝写回：目标 %s 就是源工程（或在其内部）；修复只写副本。' % dst)
    if os.path.exists(dst):
        try:
            shutil.rmtree(dst)
        except OSError as e:
            raise ValueError('副本目录 %s 已存在且清不掉（可能被占用或被安全策略拦下）；'
                             '换一个 --out 目录，或手动删掉它再跑。原因：%s' % (dst, e))
    shutil.copytree(src, dst)
    return dst


def find_pcb(project_dir, want=None):
    """定位工程里的 .epcb2。want 可以是文件名、主干名或 1 起的序号。"""
    hits = []
    for root, _dirs, files in os.walk(project_dir):
        for fn in sorted(files):
            if fn.lower().endswith('.epcb2'):
                hits.append(os.path.join(root, fn))
    if not hits:
        raise ValueError('工程里没有 .epcb2：%s' % project_dir)
    hits.sort(key=lambda p: -(os.path.getsize(p)))       # 大的在前：有数据的那个
    if not want:
        return hits[0]
    w = str(want).lower()
    for p in hits:
        if w in (os.path.basename(p).lower(), os.path.splitext(os.path.basename(p))[0].lower()):
            return p
    for p in hits:
        if w in p.lower().replace('\\', '/'):
            return p
    if w.isdigit() and 1 <= int(w) <= len(hits):
        return hits[int(w) - 1]
    raise ValueError('找不到 PCB %s（工程里有 %s）'
                     % (want, '、'.join(os.path.basename(p) for p in hits)))


# ---------- 应用 ----------

def apply(pcb, cands):
    """在快照上逐条落改。返回 (edits, skipped)，不写文件。"""
    edits, skipped = [], []
    taken = set()
    for c in cands:
        hits, blanks = _locate(pcb, c)
        if not hits:
            if blanks:
                why = ('工程里 %d 个%s的孔径写成 0 —— 孔定义在封装库里，这一行只是引用，'
                       '改这里不会影响钻孔' % (blanks, KIND_NAME.get(c.kind, '图元')))
            else:
                why = ('工程里找不到数值为 %.3f mm 的%s' % (c.before_mm, KIND_NAME.get(c.kind, '图元')))
            skipped.append((c.rule, why))
            continue
        for row in hits:
            if row['no'] in taken:
                continue
            before = _cur(row, c.kind)
            if c.after_mil <= before + 1e-9:
                skipped.append((c.rule, '目标 %.3f mil 不大于现值 %.3f mil' % (c.after_mil, before)))
                continue
            text_before = row['raw']
            fld, deltas = _set(row, c.kind, c.after_mil)
            extras = _compensate(row, c.kind, deltas)
            row['raw'] = (row['head'] + '||'
                          + json.dumps(row['body'], ensure_ascii=False,
                                       separators=row.get('sep', (', ', ': '))) + '|')
            taken.add(row['no'])
            net = row['body'].get('netName') or ''
            edits.append(Edit(c.rule, c.kind, row['type'],
                              '%s %s%s' % (row['type'], row['id'], (' · ' + net) if net else ''),
                              row['no'], fld, before, round(float(c.after_mil), 3),
                              text_before, row['raw'], extras))
    return edits, skipped


def _get_path(b, path):
    cur = b
    for part in path.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def verify(pcb, patch):
    """重新把文件读回来，逐条核对"那个数真的变了"。写回不算完，读得回来才算。

    补铜的字段（extras）一并核对——补铜不是可选项，是这次改动的一部分，
    漏了它复核就会被焊环打脸。
    """
    back = Pcb(pcb.path)
    by_no = {r['no']: r for r in back.rows}
    for e in patch.edits:
        row = by_no.get(e.line)
        if row is None:
            raise AssertionError('第 %d 行不见了' % e.line)
        v = _cur(row, e.kind)
        if v is None or abs(v - e.after) > 1e-6:
            raise AssertionError('第 %d 行没改成 %.3f mil（读回来是 %s）' % (e.line, e.after, v))
        for (fld, _old, new) in e.extras:
            got = _get_path(row['body'] or {}, fld)
            if got is None or abs(got - new) > 1e-6:
                raise AssertionError('第 %d 行补铜字段 %s 没落上（期望 %.3f，读回 %s）'
                                     % (e.line, fld, new, got))
    patch.sha_after = back.sha
    return patch


def fix(src_project, out_project, rep, pcb_want=None):
    """把报告里可自动改的条目落到副本上。返回 (Patch, 没自动改的[(finding, 原因)])。"""
    cands, refused = plan(rep)
    dst = copy_project(src_project, out_project)
    path = find_pcb(dst, pcb_want)
    board = Pcb(path)
    edits, skipped = apply(board, cands)
    patch = Patch(source=os.path.abspath(src_project), project=dst,
                  pcb_file=os.path.relpath(path, dst).replace('\\', '/'),
                  sha_before=board.sha, edits=edits, skipped=skipped)
    if edits:
        bak = path + '.dfmbak'
        if not os.path.exists(bak):
            shutil.copyfile(path, bak)     # 原文快照：进程退了也能回滚
        board.save()
        verify(board, patch)
    return patch, refused


def revert(patch):
    """逐字节还原。先对 sha256：期间被人手改过就停手，别把人的改动一起抹掉。"""
    path = os.path.join(patch.project, patch.pcb_file)
    cur = Pcb(path)
    if patch.sha_after and cur.sha != patch.sha_after:
        raise RuntimeError('副本在修复后又被改过（sha256 不符），不敢回滚；'
                           '要放弃这次修复请直接用 %s.dfmbak' % path)
    by_no = {e.line: e for e in patch.edits}
    for no, e in by_no.items():
        cur.rows[no]['raw'] = e.text_before
    cur.save()
    back = Pcb(path)
    if patch.sha_before and back.sha != patch.sha_before:
        raise RuntimeError('回滚后 sha256 与修复前不一致（%s ≠ %s）'
                           % (back.sha[:12], patch.sha_before[:12]))
    return True


def rollback_edits(patch, rules):
    """只回滚指定规则的改动，其余保留（补铜和主改在同一行，跟着行一起还原）。

    **只适用于 EDA 还没碰过副本的场景**。重铺铜会让 EDA 自己把文件落盘，
    sha 和行号都变了，那时不能用这里 —— 走 `reapply` 从源工程重放。
    返回 (撤了几行, patch 自身的账目更新)。
    """
    rules = set(rules)
    path = os.path.join(patch.project, patch.pcb_file)
    cur = Pcb(path)
    if patch.sha_after and cur.sha != patch.sha_after:
        raise RuntimeError('副本在修复后又被改过（sha256 不符），不敢回滚；'
                           '要放弃这次修复请直接用 %s.dfmbak' % path)
    back = [e for e in patch.edits if e.rule not in rules]
    dead = [e for e in patch.edits if e.rule in rules]
    for e in dead:
        cur.rows[e.line]['raw'] = e.text_before
    cur.save()
    after = Pcb(path)
    for e in dead:                       # 撤销后逐行核对真的还原了
        if after.rows[e.line]['raw'] != e.text_before:
            raise AssertionError('第 %d 行没有还原' % e.line)
    patch.sha_after = after.sha
    patch.edits = back
    patch.rejected = sorted({e.rule for e in dead})
    return len(dead), patch


def reapply(patch, src_project, keep_rules):
    """从原文快照重放"保留的改动"。

    为什么不用逐行回滚：复核判回归时，EDA 已经为了重铺铜把副本落过盘，
    sha 和行号都对不上了。也不用整目录重拷——沙箱/占用常把 rmtree 拦下来；
    直接用 `.dfmbak`（修复前的逐字节快照）覆盖 PCB 文件，行号天然有效，
    sha_before 校验天然通过。被否的规则不碰，keep_rules 里的照常落上。
    """
    keep = set(keep_rules)
    path = os.path.join(patch.project, patch.pcb_file)
    bak = path + '.dfmbak'
    if os.path.exists(bak):
        shutil.copyfile(bak, path)            # 原文快照：EDA 落盘的改动也一并覆盖掉
    else:
        copy_project(src_project, patch.project)   # 没快照（异常路径）才整目录重拷
    board = Pcb(path)
    if patch.sha_before and board.sha != patch.sha_before:
        raise RuntimeError('副本还原后与当初修复前的不一致（sha256 不符），重放中止')
    import dataclasses
    kept, dropped = [], []
    for e in patch.edits:
        row = board.rows[e.line]
        if row['raw'] != e.text_before:
            raise AssertionError('第 %d 行不是改前原样，重放中止' % e.line)
        if e.rule not in keep:
            dropped.append(e.rule)
            continue
        fld, deltas = _set(row, e.kind, e.after)
        extras = _compensate(row, e.kind, deltas)
        row['raw'] = (row['head'] + '||'
                      + json.dumps(row['body'], ensure_ascii=False,
                                   separators=row.get('sep', (', ', ': '))) + '|')
        kept.append(dataclasses.replace(e, field=fld, extras=extras, text_after=row['raw']))
    board.save()
    patch.edits = kept
    patch.rejected = sorted(set(dropped))
    verify(board, patch)
    return patch


# ---------- 出话 ----------

def render_md(patch, res=None, refused=(), title='受限自动修复'):
    L = ['## %s' % title, '']
    if not patch.edits:
        L.append('> 没有可自动改的条目：报告里的越界项都要动结构（挪器件、改铜形、改文本），'
                 '这些不在"单向安全"白名单里。')
    else:
        L.append('原工程没动。改动落在副本 `%s` 的 `%s` 上，'
                 '打开这个副本就能在编辑器里看到。' % (patch.project, patch.pcb_file))
        L.append('')
        L.append('| # | 规则 | 图元 | 字段 | 改前 | 改后 |')
        L.append('|---|---|---|---|---|---|')
        for i, e in enumerate(patch.edits, 1):
            fld = e.field + (' +' + '+'.join(sorted({x[0] for x in e.extras}))
                             if e.extras else '')
            L.append('| %d | `%s` | %s | `%s` | %.3f mm (%.1f mil) | **%.3f mm (%.1f mil)** |'
                     % (i, e.rule, e.prim, fld, e.before_mm, e.before,
                        e.after_mm, e.after))
        L.append('')
        L.append('改前 sha256 `%s…` → 改后 `%s…`；回滚用 `--revert`，可逐字节还原。'
                 % (patch.sha_before[:12], (patch.sha_after or '')[:12]))
        if any(e.extras for e in patch.edits):
            L.append('')
            L.append('加孔都带了一笔同图元的补铜（孔加 δ、铜也加 δ，焊环/环宽保持改前值）——'
                     '不加这笔，第一轮真机闭环里过孔焊环 0.152→0.130、插件焊环 0.250→0.225，'
                     '复核当场判回归。')
    if patch.skipped:
        L.append('')
        L.append('### 白名单里但这次没落地的')
        L.append('')
        L.append('| 规则 | 原因 |')
        L.append('|---|---|')
        for rule, why in patch.skipped:
            L.append('| `%s` | %s |' % (rule, why))
    if patch.rejected:
        L.append('')
        L.append('### 复核否掉、已按条回滚的')
        L.append('')
        L.append('违规对象带图元 id（原生 DRC 的 obj1/obj2 就是图元 id，'
                 '和我们改过的对得上），所以只撤被否的规则，其余改动保留：')
        for rule in patch.rejected:
            L.append('- `%s` —— 整条撤回，原文已还原' % rule)
    if res is not None:
        c = res['counts']
        L.append('')
        L.append('### 复核（同一副本、重新导出后重算）')
        L.append('')
        L.append('| | 改之前 | 改之后 |')
        L.append('|---|---|---|')
        L.append('| FAIL | %d | %d |' % (c['before']['fail'], c['after']['fail']))
        L.append('| WARN | %d | %d |' % (c['before']['warn'], c['after']['warn']))
        L.append('')
        L.append('> **结论：%s。** 已修 %d 项、新增 %d 项、仍有 %d 项越界、无法判定 %d 项。'
                 % (recheck.VERDICT.get(res['verdict'], res['verdict']),
                    len(res['resolved']) + len(res['resolved_bare']),
                    len(res['introduced']), len(res['still']), len(res['lost'])))
        if res['resolved'] or res['resolved_bare']:
            for bf, af in res['resolved'] + res['resolved_bare']:
                L.append('- 已修：`%s` %s → %s'
                         % (bf.rule_id, '%.3f' % bf.measured if bf.measured is not None else '-',
                            '%.3f' % af.measured if af is not None and af.measured is not None else '不再触发'))
        if res['introduced']:
            for bf, af in res['introduced']:
                L.append('- **新增**：`%s` %s —— 这条是改出来的，应当回滚'
                         % (af.rule_id if af else bf.rule_id,
                            af.detail if af else bf.detail))
    if refused:
        L.append('')
        L.append('### 没自动改的（要人决定）')
        L.append('')
        L.append('| 规则 | 现状 | 为什么不改 |')
        L.append('|---|---|---|')
        for f, why in refused:
            val = ('%.3f mm' % f.measured) if f.measured is not None else (
                '%d 处' % f.count if f.count > 1 else '定性')
            L.append('| `%s` %s | %s | %s |' % (f.rule_id, f.severity, val, why))
    return '\n'.join(L) + '\n'


def render_text(patch, res=None, refused=()):
    L = []
    if not patch.edits:
        L.append('没有可自动改的条目。')
    else:
        L.append('改在副本：%s' % patch.project)
        for i, e in enumerate(patch.edits, 1):
            fld = e.field + (' +' + '+'.join(sorted({x[0] for x in e.extras}))
                             if e.extras else '')
            L.append('  %2d. %-22s %s  %s %.3f → %.3f mm'
                     % (i, e.rule, e.prim, fld, e.before_mm, e.after_mm))
    for rule, why in patch.skipped:
        L.append('  !  %s 没落地：%s' % (rule, why))
    if res is not None:
        L.append('复核：%s（已修 %d、新增 %d、仍越界 %d）'
                 % (recheck.VERDICT.get(res['verdict'], res['verdict']),
                    len(res['resolved']) + len(res['resolved_bare']),
                    len(res['introduced']), len(res['still'])))
    if refused:
        L.append('没自动改 %d 条：%s' % (len(refused), '、'.join(sorted({f.rule_id for f, _ in refused}))))
    return '\n'.join(L)


# ---------- CLI（只做"改"这一半） ----------

def main(argv=None):
    ap = argparse.ArgumentParser(description='受限自动修复：把报告里"单向安全"的改动写进工程副本')
    ap.add_argument('--report', help='改之前的 report.json')
    ap.add_argument('--project', help='源工程（.eprj3 目录）；不会被改')
    ap.add_argument('--out', help='副本放这里（目录），例如 out/fix/板.eprj3')
    ap.add_argument('--pcb', help='工程里有多个 PCB 时指定（文件名/主干名/序号）')
    ap.add_argument('--md', help='另写一份 repair.md')
    ap.add_argument('--json', help='另写一份 repair.json（含逐行原文，可用于回滚）')
    ap.add_argument('--revert', help='给之前写出的 repair.json，把副本逐字节还原')
    a = ap.parse_args(argv)

    if a.revert:
        rec = json.load(open(a.revert, encoding='utf-8'))
        p = Patch(source=rec.get('source', ''), project=rec.get('project', ''),
                  pcb_file=rec.get('pcb_file', ''), sha_before=rec.get('sha_before', ''),
                  sha_after=rec.get('sha_after', ''),
                  edits=[Edit(**e) for e in rec.get('edits', [])])
        revert(p)
        print('已回滚：%s（sha256 与修复前一致）' % os.path.join(p.project, p.pcb_file))
        return 0

    if not a.revert and not (a.report and a.project and a.out):
        ap.error('要么给 --revert（回滚），要么给 --report/--project/--out（修复）')
    if not a.revert and not os.path.exists(a.report):
        sys.exit('找不到报告 %s' % a.report)
    rep = recheck.load(a.report)
    patch, refused = fix(a.project, a.out, rep, a.pcb)
    print(render_text(patch, None, refused))
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)) or '.', exist_ok=True)
        with open(a.md, 'w', encoding='utf-8') as f:
            f.write(render_md(patch, None, refused))
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump(patch.to_dict(), f, ensure_ascii=False, indent=1)
    return 0 if patch.edits else 1


if __name__ == '__main__':
    sys.exit(main())
