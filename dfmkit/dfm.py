# -*- coding: utf-8 -*-
"""DFM 规则集。每条规则声明：类别、工艺下限、DRC 侧是否有对应规则。
阈值来自嘉立创工艺页，可按厂商/工艺覆盖（--caps）。
"""
import math, os, sys
from . import geom
from .core import Finding

SILK_SAMPLE_MM = 0.12   # 丝印线段采样步长（实现细节，非工艺参数）

# DRC 侧已覆盖的类别（用于合并与覆盖对照）
DRC_COUNTERPART = {
    'hole': 'viaSize',
    'trace': 'Track Error',
    'edge': 'Safe Spacing',
    'pad_pad': 'Safe Spacing',
    'pad_trace': 'Safe Spacing',
    'pour': 'Safe Spacing',
}


def _pad_bbox(p):
    """焊盘的轴对齐包围盒（mil）。"""
    if geom.is_round(p):
        w, h = geom.pad_dims(p)
        r = max(w, h) / 2.0
        return (p['x'] - r, p['y'] - r, p['x'] + r, p['y'] + r)
    q = geom.pad_rect(p)
    xs = [t[0] for t in q]
    ys = [t[1] for t in q]
    return (min(xs), min(ys), max(xs), max(ys))


class _PadGrid:
    """均匀网格：只用来回答"这块区域附近有哪些焊盘"。

    纯加速，不改变判定：调用方拿到候选后仍用原来的精确几何算法判距离。
    超出 4 格的大焊盘放 big 列表，任何查询都带回（宁可多算，不可漏算）。
    """

    def __init__(self, pads, cell=100.0):
        self.cell = float(cell)
        self.pads = pads
        self.g = {}
        self.big = []
        for i, p in enumerate(pads):
            x0, y0, x1, y1 = _pad_bbox(p)
            if (x1 - x0) > self.cell * 4 or (y1 - y0) > self.cell * 4:
                self.big.append(i)
                continue
            for ix in range(int(x0 // self.cell), int(x1 // self.cell) + 1):
                for iy in range(int(y0 // self.cell), int(y1 // self.cell) + 1):
                    self.g.setdefault((ix, iy), []).append(i)

    def near(self, x0, y0, x1, y1):
        """返回包围盒 [x0,x1]×[y0,y1] 覆盖到的所有焊盘索引。"""
        seen = set()
        c = self.cell
        for ix in range(int(x0 // c), int(x1 // c) + 1):
            for iy in range(int(y0 // c), int(y1 // c) + 1):
                for i in self.g.get((ix, iy), ()):
                    if i not in seen:
                        seen.add(i)
                        yield self.pads[i]
        for i in self.big:
            if i not in seen:
                seen.add(i)
                yield self.pads[i]


def _mm(v):
    return v * geom.MIL


def _ref(p):
    """焊盘引用：有元件位号就写 J1.4，只有编号就写 P54（Gerber 里没有位号）。

    位号和编号相同（安装孔 MH1 的 d 和 num 都是 'MH1'）时只写一遍：
    'MH1.MH1' 读起来像两级编号，实际是同一个孔。
    """
    d = (p.get('d') or '').strip()
    n = str(p.get('num') or '')
    if d and d == n:
        return d
    return ('%s.%s' % (d, n)) if d else n


def _mil(v_mm):
    """mm → mil 的短格式：接近整数就不带小数（'12' 比 '12.0' 好读）。"""
    v = v_mm / geom.MIL
    r = round(v)
    return ('%d' % r) if abs(v - r) < 0.05 else ('%.1f' % v)


def _lay(n):
    """层号 → 人话。1 顶层 / 2 底层 / 3+ 内层 k。"""
    return '顶层' if n == 1 else ('底层' if n == 2 else '内层%d' % (n - 2))


def inner_layers(data):
    """板上有哪几个内层，各多少段走线。返回 [{'label','lay','segs'}]。

    两个入口给的信息不一样：
      · Gerber 入口在 data['inner'] 里登记了层清单（带文件名、铺铜段数）
      · EDA 私有导出没有层清单，只能从 lines 的 layer 号反推（3 起算内层）
    归一成同一个形状，报告才不会只认一家——否则 EDA 导出的四层板会被
    静默当成双层板判，而 Gerber 导出的同一块板会多出一条内层说明。
    """
    meta = data.get('inner')
    if meta:
        return [{'label': x.get('label') or _lay(x.get('lay') or 3),
                 'lay': x.get('lay') or 3,
                 'segs': int(x.get('segs') or 0)} for x in meta]
    cnt = {}
    for l in data.get('lines') or []:
        lay = l[3]
        if lay > 2:
            cnt[lay] = cnt.get(lay, 0) + 1
    return [{'label': _lay(k), 'lay': k, 'segs': v} for k, v in sorted(cnt.items())]


def _hint(need_mm, how):
    """改法文本：先量化差距（mm + mil 双单位），再给动作。

    为什么同时给 mil：EDA 里改线宽/开窗通常按 mil 输入，只说 mm 用户还得自己换算；
    为什么给"还差多少"而不是"目标值"：目标值在 limit 字段里已经有了，用户真正要知道的是
    "再挪多少就过"。
    """
    return '还差 %.3f mm（%s mil）。%s' % (need_mm, _mil(need_mm), how)


def _target(sev, c_min, c_rec=None, c_next=None):
    """按级别选"合格线"：fail 要过硬限，warn 要过推荐线（或带余量的下一档）。

    曾经一律用硬限算差值，结果 warn 级的项（实测已高于下限、只是没到推荐值）
    算出负数差距，输出"还差 -0.046 mm"。所以目标值必须跟着级别走。
    """
    if sev == 'fail':
        return c_min
    if sev == 'warn':
        return c_rec if c_rec is not None else c_next
    return c_min      # info：不产出改法，返回值只为让派生计算不炸


def _mask_worst(pads):
    """阻焊桥：找开窗间隙最小的一对焊盘。返回 (gap, 左焊盘, 右焊盘)，gap 单位 mil。

    全组合 n²/2 是对的，但 1616 个焊盘就是 130 万对，四层板焊盘更多、只会更慢。
    这里换成"分面 + 按 x 排序 + 窗口随已知最优收缩"，**结果与全组合逐位相同**：

      · 任何可能刷新最优的对 (A,B) 都满足 d - expA - expB < 当前最优 gap；
      · 而 d ≥ 圆心距 - 外接半径和（外接圆包住任何形状，含旋转矩形），所以
        圆心距 ≥ 最优 + 2·最大外接半径 + 2·最大开窗 的对一律不可能更小，直接跳；
      · 按 x 排序后，这个跳过还兼作循环终止——dx 越界了，后面的只会更远。

    两处都只用到上界/下界，没有近似，所以不改变判定。相等时按原序号取小，
    和"全组合遍历里先遇到的赢"一致，同一块板两次跑出来的对象名不会变。
    """
    bst = (1e9, None, None, -1, -1)          # gap, 左焊盘, 右焊盘, 左序号, 右序号
    groups = {}
    for i, p in enumerate(pads):
        w, h = geom.pad_dims(p)
        groups.setdefault(geom.nearest_side(p), []).append(
            (p['x'], p['y'], math.hypot(w, h) / 2.0, p['exp_mil'], i, p))
    for grp in groups.values():
        n = len(grp)
        if n < 2:
            continue                             # 这一面只有一个焊盘，构不成桥
        grp.sort(key=lambda t: t[0])             # 按 x 排，窗口才能只往右走
        maxr = max(t[2] for t in grp)
        maxe = max(t[3] for t in grp)
        for ii in range(n):
            ax, ay, ar, ae, ai, pa = grp[ii]
            limit = min(400.0, bst[0] + 2 * maxr + 2 * maxe)
            for jj in range(ii + 1, n):
                bx, by, br, be, bi, pb = grp[jj]
                dx = bx - ax
                if dx > limit:                   # 后面更远，不必再看
                    break
                dy = by - ay
                if dx * dx + dy * dy > 160000.0:  # 400 mil 以内才可能成桥
                    continue
                # 外接圆下界：真正算 pad_pair_dist 之前先排掉大部分对
                if math.hypot(dx, dy) - ar - br - ae - be >= bst[0]:
                    continue
                g = geom.pad_pair_dist(pa, pb) - ae - be
                lo, hi = (ai, bi) if ai < bi else (bi, ai)
                if g < bst[0] or (g == bst[0] and (lo, hi) < (bst[3], bst[4])):
                    bst = (g, pa if ai < bi else pb, pb if ai < bi else pa, lo, hi)
    return bst[0], bst[1], bst[2]


def _stencil_opens(data):
    """钢网开口清单 [(x, y, w, h)]（mil），加一句来源说明。

    两个来源，判据完全不同：
      · Gerber 包：.GTP 上的 flash + region（region 取包围盒，开孔是方的就够了）
      · EDA 私有导出：焊盘自带的 exp.topPasteMask（0 = 与焊盘 1:1，最常见；
        -3937 这类是"该焊盘没有钢网定义"的占位值，不能当 0 用）
    有孔焊盘一律跳过：锡膏印在插件孔/过孔上没有意义，也没人这么做。
    不跳的话 case2 的 169 个插件椭圆焊盘会被当成 0.03 mm 宽的开口，
    面积比全线爆红——错在自己的数据筛选，不在板子。
    """
    paste = data.get('paste') or {}
    tops = paste.get('top') or []
    if tops:
        src = (paste.get('src') or {}).get('top') or 'GTP'
        return [(o['x'], o['y'], o['w'], o['h']) for o in tops], '钢网层 %s 的 %d 个开口' % (src, len(tops))

    pads = data.get('pads') or []
    outs, seen, bad = [], 0, 0
    for p in pads:
        e = (p.get('exp') or {}).get('topPasteMask')
        if e is None:
            continue
        seen += 1
        if p.get('hole') or geom.nearest_side(p) == 2:
            continue                      # 插件孔 / 底层焊盘：顶层钢网不管
        if not isinstance(e, (int, float)) or abs(e) > 50:
            bad += 1
            continue                      # 占位值，不是开窗尺寸
        w, h = geom.pad_dims(p)
        outs.append((p['x'], p['y'], w + 2 * e, h + 2 * e))
    if outs:
        return outs, '导出里焊盘的钢网开窗（topPasteMask，%d 个有效%s）' % (
            len(outs), '，%d 个是占位值已跳过' % bad if bad else '')
    if seen and bad:
        return [], '焊盘的 topPasteMask 全是占位值（如 -3937），没有可用开窗尺寸'
    return [], '既没有钢网层（.GTP），焊盘也没有 topPasteMask 字段'


def _ref_near(pads, x, y, tol=1.5):
    """找一个落在 (x,y) 上的焊盘，用来把钢网开口写成位号。找不到就返回坐标。"""
    for p in pads:
        if abs(p['x'] - x) <= tol and abs(p['y'] - y) <= tol:
            return _ref(p)
    return '(%.0f,%.0f)' % (x, y)


def _comps(pads):
    """按位号把焊盘聚成器件：返 [{'d','x0','y0','x1','y1','tht','n'}]（mil）。

    为什么按位号而不是按位置聚类：位号是设计里真实存在的器件边界，
    聚类要猜"几个焊盘算一个器件"，IC 和大电感上必错。

    两种组不算器件：
      · 全无铜（metal=False）—— 无铜孔的孔壁不算焊盘
      · 全是孔且都没有网络 —— 机械定位孔/安装孔在导出里也带位号（如 '1'），
        当器件会跟真器件算出 0.000 mm 的假间距（case2 就踩了这个）
    没有位号（Gerber 包）时返回空表：宁可明说"未查"，不按距离瞎猜器件。
    """
    g = {}
    for p in pads:
        d = (p.get('d') or '').strip()
        if d:
            g.setdefault(d, []).append(p)
    out = []
    for d, ps in g.items():
        # metal 缺字段按"有铜"算：board_final.json 的焊盘根本没有这个字段，
        # 只有 Gerber 侧会显式写 metal=False（无铜孔的孔壁）。当假的跳过会把整块板判成"没有器件"。
        if not any(p.get('metal', True) for p in ps):
            continue
        if all(p.get('hole') for p in ps) and not any((p.get('net') or '').strip() for p in ps):
            continue
        xs, ys = [], []
        for p in ps:
            x0, y0, x1, y1 = _pad_bbox(p)
            xs += [x0, x1]
            ys += [y0, y1]
        out.append({'d': d, 'x0': min(xs), 'y0': min(ys), 'x1': max(xs), 'y1': max(ys),
                    'n': len(ps), 'tht': any(p.get('hole') for p in ps),
                    # 器件在哪一面：焊盘层号 1/2 是单面，12/13 是通孔（两面都有）。
                    # 2D 重叠只在**同面**才成立：一面一颗叠着放是合法的双面布局，
                    # 没有高度数据就判不了，跨面重叠只留档不报。
                    'lay': ('both' if ({p.get('layer') for p in ps} & {12, 13})
                            else min(p.get('layer') for p in ps if p.get('layer'))),
                    'holes': [p for p in ps if p.get('hole')]})
    out.sort(key=lambda c: c['d'])
    return out


def _box_gap(a, b):
    """两个轴对齐包围盒之间的最小距离（相交为 0）。"""
    dx = max(a['x0'] - b['x1'], b['x0'] - a['x1'], 0.0)
    dy = max(a['y0'] - b['y1'], b['y0'] - a['y1'], 0.0)
    return math.hypot(dx, dy)


def _pours(data):
    """铺铜区清单（mil）。EDA 私有导出**不导铺铜**（只给走线/焊盘/过孔），所以那边是空的。

    空表不等于"没有铺铜"：等于"这个数据源看不到铺铜"。报告里用 pour_scope 写明。
    """
    return data.get('pours') or []


def _pour_keys(data):
    """铺铜描边的那批线段（按 (a,b,w,lay) 认）。它们是铜、但不是走线：

    拿它们当走线会得出"这块板最细 8 mil"（其实是导出笔宽），
    报"铜到板边 0.2565 fail"时又该算它们（它们就是铜皮的边界）。
    所以不是"排除"，而是"归到铺铜对象名下"。
    """
    return set(tuple(l[:4]) for l in (data.get('pour_segs') or ()))


def _pour_src(data):
    """铺铜数据的来源：'none' 这个数据源不导铺铜 / 'empty' 支持但板上没有 / 'ok' 有。

    为什么不是只看 `_pours(data)` 空不空：**空表有两种完全不同的含义**。
    EDA 私有导出（board_final.json）里根本没有铺铜这一项，它是"看不到"；
    Gerber 包里能解析出来但没有多边形，那是"这块板真没有铺铜"。
    混成一句"无铺铜"就是把"没查"说成"查过没事"——报告里必须分开写。
    """
    if 'pours' not in data:
        return 'none'
    return 'ok' if data['pours'] else 'empty'


class _SegGrid:
    """线段网格：只回答"这块区域附近有哪些设计走线"（npth_void_min 的邻域预筛）。

    为什么要有：无铜孔周围掏铜是 O(无铜孔 × 铜)。case4 4×4（64 个无铜孔 ×
    8.4 万段线）要算 535 万次点到线段距离，是整板耗时的一半以上，也是规模
    放大后唯一的超线性项；而每个孔真正"够得着"的线只有身旁那几根。
    铺铜描边（pk）本来就不进这条规则，建格时跳过；跨 4 格以上的长线放 big，
    任何查询都带回（宁可多算，不可漏算）。判定仍走原来的精确几何。
    """

    def __init__(self, lines, pk, cell=100.0):
        self.cell = float(cell)
        self.lines = []
        self.g = {}
        self.big = []
        for l in lines:
            a, b, w, lay, net = l
            if pk and tuple((a, b, w, lay)) in pk:
                continue
            i = len(self.lines)
            self.lines.append(l)
            x0, x1 = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
            y0, y1 = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])
            nx = int(x1 // self.cell) - int(x0 // self.cell) + 1
            ny = int(y1 // self.cell) - int(y0 // self.cell) + 1
            if nx * ny > 64:                  # 覆盖 64 格以上（大斜线/超长线）才进 big
                self.big.append((i, x0, y0, x1, y1))
                continue
            for ix in range(int(x0 // self.cell), int(x1 // self.cell) + 1):
                for iy in range(int(y0 // self.cell), int(y1 // self.cell) + 1):
                    self.g.setdefault((ix, iy), []).append(i)

    def near(self, x0, y0, x1, y1):
        """返回与包围盒相交的网格里出现过的线（原序索引, 线元组）。"""
        seen = set()
        c = self.cell
        for ix in range(int(x0 // c), int(x1 // c) + 1):
            for iy in range(int(y0 // c), int(y1 // c) + 1):
                for i in self.g.get((ix, iy), ()):
                    if i not in seen:
                        seen.add(i)
                        yield i, self.lines[i]
        for i, bx0, by0, bx1, by1 in self.big:
            # big 必须按包围盒过滤：C2×2 的 case4 里有 9000 多条 >400 mil 的长线，
            # 不过滤的话每次查询都全带回（实测候选 1.18M，等于没加速）。
            if bx1 < x0 or bx0 > x1 or by1 < y0 or by0 > y1:
                continue
            if i not in seen:
                seen.add(i)
                yield i, self.lines[i]


def _pour_near(pour, x, y, r):
    """粗筛：只为跳过大包围盒，**不参与判定**（必须与逐块精算结果一致）。

    用包围盒到点的距离当**下界**：多边形落在包围盒内，所以
    盒到点的距离 ≤ 多边形到点的距离。下界减掉笔宽（=铜边界）后仍大于 r，
    就证明这块铜不可能给出比 r 更小的值，可以放心跳过。
    点落在盒内时（大 GND 皮包住半块板是常态）一律放行、走精确算法——
    宁可多算，不能少算。
    """
    x0, y0, x1, y1 = pour['bbox']
    dx = max(x0 - x, x - x1, 0.0)
    dy = max(y0 - y, y - y1, 0.0)
    return math.hypot(dx, dy) - pour['w'] / 2.0 <= r


# ---------- 铺铜 × 异网铜：面 × 线段 / 面 × 焊盘 ----------
# 现有间距规则全是"线段/焊盘成对"，铺铜是**面**，一条都覆盖不到；
# 而在 Gerber 链上根本没有 DRC 兜底，这个缺口等于"铜皮压线不报"。
#
# 网络怎么办：**不反推**。实测这块板的 Gerber 反推不出来——铺铜与任何焊盘都不相触
# （焊盘都落在 anti-pad 挖空里），与走线相触的那 1796 段里绝大多数是它自己的描边
# （4139 段线里 3849 段是铺铜轮廓）。换一个不需要网络的判据：
#
#     距离 = 0         → 连在一起（同网汇流：热焊盘辐条就是这么接的）→ 不计间距
#     0 < 距离 < 下限  → **没连上就说明是异网铜**，间距必须够 → 报
#
# 这个判据不依赖网络名，也就不依赖数据源是否带网络，Gerber 包上一样成立。
# 代价写在 evidence 里：真正"同网但被挖开"的走线会被当成异网——概率极低，
# 而且真出现时那条间距本身没换来任何东西，报出来不算冤。

PC_BAND = 100.0     # 水平带高（mil）：点是否在铜里时只取这一带的边
PC_CAP = 300.0      # 搜索上限（mil ≈ 7.6 mm）：比这更远就不叫"间距"了


class _EdgeIndex:
    """铺铜多边形的边索引：网格（近邻查询）+ 水平带（内外判定）。

    为什么要有：一块 1003 mm² 的铺铜有 877~1691 条边，168 段走线逐条全比是
    三十万次 seg_seg；而"贴得近"的边从来只有几条。点在不在铜里同理——
    整块 1691 条边逐点射线求交，按 100 mil 一带切就只剩百来条。
    """

    def __init__(self, poly, cell=100.0):
        self.poly = poly
        self.edges = geom.poly_edges(poly)
        self.cell = cell
        self.g = {}
        self.bands = {}
        for i, (a, b) in enumerate(self.edges):
            x0, x1 = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
            y0, y1 = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])
            for gi in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
                for gj in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                    self.g.setdefault((gi, gj), []).append(i)
            for bi in range(int(math.floor(y0 / PC_BAND)), int(math.floor(y1 / PC_BAND)) + 1):
                self.bands.setdefault(bi, []).append(i)

    def near_rect(self, x0, y0, x1, y1):
        """与矩形相交的网格里出现过的边（去重，不判距离）。"""
        c = self.cell
        seen, out = set(), []
        for gi in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for gj in range(int(math.floor(y0 / c)), int(math.floor(y1 / c)) + 1):
                for k in self.g.get((gi, gj), ()):
                    if k not in seen:
                        seen.add(k)
                        out.append(self.edges[k])
        return out

    def near(self, a, b, r):
        return self.near_rect(min(a[0], b[0]) - r, min(a[1], b[1]) - r,
                              max(a[0], b[0]) + r, max(a[1], b[1]) + r)

    def contains(self, px, py):
        """点在铜里（射线法，只取同一水平带的边）。"""
        n = 0
        for i in self.bands.get(int(math.floor(py / PC_BAND)), ()):
            a, b = self.edges[i]
            if (a[1] > py) != (b[1] > py):
                if px < a[0] + (py - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                    n += 1
        return n % 2 == 1

    def seg_gap(self, a, b, cap):
        """线段到铜边缘的最小距离；超过 cap 返回 None（半径 5 mil 起、四倍扩张）。

        为什么扩张而不是直接给大框：框一放大候选边就多，"最小"反而要算得更多；
        而一旦某轮的最小值 ≤ 该轮半径，它必然是全局最小（更小的对一定也在这轮框里）。
        """
        r = 5.0
        while True:
            r = min(r, cap)
            cands = self.near(a, b, r)
            if cands:
                d = min(geom.seg_seg(a, b, c, e) for c, e in cands)
                if d <= r:
                    return d
            if r >= cap:
                return None
            r *= 4.0

    def pad_gap(self, p, cap):
        """焊盘铜到铜边缘的距离；超过 cap 返回 None。焊盘沿用 geom 的胶囊/矩形近似。"""
        if geom.is_round(p):
            ax, ay, bx, by, rr = geom.oval_core(p)
            if self.contains(p['x'], p['y']):
                return 0.0
            d = self.seg_gap((ax, ay), (bx, by), cap + rr)
            return None if d is None else max(0.0, d - rr)
        cs = geom.pad_rect(p)
        xs = [t[0] for t in cs]
        ys = [t[1] for t in cs]
        for x, y in cs:
            if self.contains(x, y):
                return 0.0
        cands = self.near_rect(min(xs) - cap, min(ys) - cap, max(xs) + cap, max(ys) + cap)
        if not cands:
            return None
        d = 1e9
        for c, e in cands:
            for i in range(4):
                dd = geom.seg_seg(c, e, cs[i], cs[(i + 1) % 4])
                if dd < d:
                    d = dd
                    if d <= 1e-9:
                        return 0.0
        return None if d > cap else d


def _pour_pair_spacing(pours, cap=PC_CAP):
    """同层铺铜 × 铺铜：返回 (最差一对, 统计)。

    判据和走线那条是同一个道理，只是对象换成两块面：
      · **相接/相交/嵌套 → 同一块铜**（同网），不计间距 —— 这就是"按多边形接触反推"：
        两块皮若同网，EDA 里本就会并成一块；还是两块，说明中间一定被挖开过。
      · 0 < 间隙 < 下限 → 没连上就是异网铜皮，间距不足 → 报。
    跨层不查：不同层中间隔着介质，没有"间距"这个概念。
    """
    live = [p for p in pours if not p.get('neg')]
    idxs = {}
    stat = {'pairs': 0, 'linked': 0, 'far': 0}
    best = None
    for i in range(len(live)):
        for j in range(i + 1, len(live)):
            a, b = live[i], live[j]
            if a['lay'] != b['lay']:
                continue
            stat['pairs'] += 1
            dx = max(a['bbox'][0] - b['bbox'][2], b['bbox'][0] - a['bbox'][2], 0.0)
            dy = max(a['bbox'][1] - b['bbox'][3], b['bbox'][1] - a['bbox'][3], 0.0)
            if math.hypot(dx, dy) > cap:
                stat['far'] += 1
                continue
            # 边多的那块建索引，另一块逐条边近邻查询（与走线/焊盘同一套扩张搜索）
            big, small = (a, b) if len(a['poly']) >= len(b['poly']) else (b, a)
            idx = idxs.get(id(big))
            if idx is None:
                idx = idxs[id(big)] = _EdgeIndex(big['poly'])
            d, at = cap + 1.0, None
            for (p0, q0) in geom.poly_edges(small['poly']):
                g = idx.seg_gap(p0, q0, min(cap, d))
                if g is not None and g < d:
                    d = g
                    at = [(p0[0] + q0[0]) / 2.0, (p0[1] + q0[1]) / 2.0]
                    if d <= 1e-9:
                        break
            if d > 1e-9:
                # 一块整个落在另一块里（嵌套/重叠）→ 同一块铜；相接也在这里判
                for (px, py) in small['poly']:
                    if idx.contains(px, py):
                        d, at = 0.0, [px, py]
                        break
            if d <= 1e-9:
                stat['linked'] += 1
                continue
            if d > cap:
                stat['far'] += 1
                continue
            if best is None or d < best[0]:
                best = (d, a, b, at[0], at[1])
    return best, stat


def _pour_spacing(pours, pads, lines, pk, cap=PC_CAP):
    """铺铜 × 异网走线 / 焊盘：返回 (走线最差, 焊盘最差, 统计)。

    命中 = (边缘距离 mil, 对象描述, 铺铜对象, at 坐标)。和其它规则一样只留
    全局最小那对 + 计数；统计里另记"连在一起"（同网汇流）与"没网络名"的条数。
    """
    live = [p for p in pours if not p.get('neg')]
    stat = {'pours': len(live), 'neg': len(pours) - len(live),
            'linked_t': 0, 'linked_p': 0, 'unknown_t': 0, 'unknown_p': 0}
    best_t = best_p = None
    for p in live:
        idx = _EdgeIndex(p['poly'])
        lay = p['lay']
        for (a, b, w, l, net) in lines:
            if l != lay:
                continue
            if pk and tuple((a, b, w, l)) in pk:
                continue      # 这块皮自己的描边：它就是铜的边界，不是设计走线
            if not net:
                stat['unknown_t'] += 1
            d = idx.seg_gap(a, b, cap + w / 2.0)
            if d is None:
                continue
            d -= w / 2.0       # 中心线 → 线边（其它间距规则都按边到边）
            if d <= 1e-9:
                stat['linked_t'] += 1     # 压着/穿过边界：连在一起（或短路，那是 DRC 的活）
                continue
            # 整段落在铜里也算连上：热焊盘辐条就是画在铺铜臂里的，
            # 臂比线宽出 1~2 mil，边到边会剩个正数（实测 0.048 mm）——
            # 只看"距离 > 0"会把每一块用热焊盘的板都报成异网压铜。
            mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            if (idx.contains(a[0], a[1]) or idx.contains(mid[0], mid[1])
                    or idx.contains(b[0], b[1])):
                stat['linked_t'] += 1
                continue
            if best_t is None or d < best_t[0]:
                best_t = (d, '走线 (%s,%s) %.0f mil' % (round(a[0], 1), round(a[1], 1), w),
                          p, [a[0], a[1]])
        for q in pads:
            if geom.nearest_side(q) not in (12, lay):
                continue
            if not (q.get('net') or '').strip():
                stat['unknown_p'] += 1
            d = idx.pad_gap(q, cap)
            if d is None:
                continue
            if d <= 1e-9:
                stat['linked_p'] += 1
                continue
            if best_p is None or d < best_p[0]:
                best_p = (d, '焊盘 %s' % _ref(q), p, [q['x'], q['y']])
    return best_t, best_p, stat


def _pour_edge(pour, bx0, by0, bx1, by1):
    """铺铜到板边：返回 (距离 mil, 命中的那个顶点)。

    只看多边形顶点就够、也是精确的：点到直线的距离是多边形的线性函数，
    线性函数在多边形上的最小值一定落在顶点上。铜边界 = 中心线外扩 w/2。
    """
    w2 = pour['w'] / 2.0
    best = (1e9, None)
    for (x, y) in pour['poly']:
        dd = min(x - bx0, bx1 - x, y - by0, by1 - y) - w2
        if dd < best[0]:
            best = (dd, (x, y))
    return best


def run(data, caps, silk_path=None, tol_warn=0.0):
    """返回 Finding 列表。data: {pads, vias, lines, out, pours}"""
    C = caps
    F = []
    # "贴着推荐线"的浮点/取整噪声容差（mm）：0.250 与 0.24999 是同一个 10 mil 环宽，
    # 不该报 WARN、更不能输出"还差 0.000 mm（0 mil）"。只挡 μm 以下的噪声；
    # 差到 0.004 mm（npth 0.246 vs 0.25）仍按推荐值报 WARN，只是卡片上改标"推荐 0.250"。
    eps = 0.001
    pads = data['pads']
    vias = data['vias']
    lines = data['lines']
    out = data['out']
    pk = _pour_keys(data)          # 铺铜描边的线段（按 (a,b,w,lay) 认），全程共享
    pours = _pours(data)           # 铺铜区对象清单；空表 = 这个数据源看不到铺铜
    pour_row = None                # (距离 mil, 对象, mm)：最近一块铺铜，供 scope 行复用
    grid = _PadGrid(pads, cell=100.0)     # 只做邻域预筛，判定仍走精确几何

    # 网络组的可信度。**只有 Gerber 入口的网络是几何反推的**：密集区会把两个网络
    # 误并成一组，某组占焊盘数过多（超过 30%）就认为反推不可靠——这时**不能**拿它
    # 当"同网"跳过检查，否则整条规则会被静默跳过（实测出现过 pad_trace 一个结果都不产出）。
    #
    # EDA 私有导出带的是编辑器里的真网络名，**再大也不能降级**：GND 占 30%+ 焊盘
    # 在真实板上很常见（case2 的 GND 已经占 24.8%），把它当"假网络"的后果是同网过滤
    # 失效、同网走线被报成"焊盘到线边"。可信不可信是数据源属性，不是网络大小属性。
    import collections as _col
    _cnt = _col.Counter(p.get('net') for p in pads if p.get('net'))
    _cap = max(6, len(pads) * 3 // 10)
    _inferred = data.get('source') == 'gerber'
    weak_nets = {k for k, v in _cnt.items() if v > _cap} if _inferred else set()

    # --- 过孔孔径 ---
    if vias:
        wv = min(vias, key=lambda v: v['hole'])
        hmin = wv['hole']
        m = _mm(hmin)
        sev = 'fail' if m < C['via_hole_min'] else ('warn' if m < C['via_hole_rec'] - eps else 'info')
        bad = sev in ('fail', 'warn')
        target = _target(sev, C['via_hole_min'], C['via_hole_rec'])
        nd = target - m if bad else None
        hole_mm = _mm(hmin)
        F.append(Finding('via_hole_min', '过孔内径', 'dfm', sev, 'hole',
                         '%d 个过孔全部 Ø%.3f mm，距极限 %+.3f mm' % (len(vias), m, m - C['via_hole_min']),
                         m, C['via_hole_min'], '共 %d 处' % len(vias),
                         at=[[wv['x'], wv['y']]],
                         evidence=['孔径 %s mil' % wv['hole']],
                         need=nd, bar=target,
                         hint=_hint(nd, '把这批过孔内径从 Ø%.3f 加到 Ø%.2f mm（%s mil）；'
                                        '若必须保留 Ø%.2f，得换激光钻孔工艺（报价更高），'
                                        '能否做要下单前跟厂里确认'
                                    % (hole_mm, target, _mil(target), hole_mm)) if bad else ''))

        wring = min(vias, key=lambda v: v['d'] - v['hole'])
        ring = (wring['d'] - wring['hole']) / 2.0
        mr = _mm(ring)
        sev = 'fail' if mr < C['via_annular_min'] else ('warn' if mr < C['via_annular_rec'] - eps else 'info')
        bad = sev in ('fail', 'warn')
        target = _target(sev, C['via_annular_min'], C['via_annular_rec'])
        nd = target - mr if bad else None
        d_mm, hole_mm = _mm(wring['d']), _mm(wring['hole'])
        d_need = d_mm + 2 * (nd or 0.0)          # 环宽靠加焊盘直径补，两侧各补 nd
        hole_ok = d_mm - 2 * target
        # 第二种改法（缩孔径）只有当缩完仍满足最小孔径要求时才成立，
        # 否则会和 via_hole_min 的"孔径要加大"直接打架，照着改只会更糟。
        if hole_ok >= C['via_hole_min']:
            how = ('两种改法选一个：①焊盘直径从 Ø%.3f 加到 Ø%.3f mm（+%s mil）；'
                   '②孔径缩到 Ø%.3f mm 以下，焊盘不动'
                   % (d_mm, d_need, _mil(2 * (nd or 0.0)), hole_ok))
        else:
            how = ('把焊盘直径从 Ø%.3f 加到 Ø%.3f mm（+%s mil）——只能加大焊盘：'
                   '孔径已经贴着 Ø%.2f 的下限，再缩就违反过孔内径规则了'
                   % (d_mm, d_need, _mil(2 * (nd or 0.0)), C['via_hole_min']))
        F.append(Finding('via_annular_min', '过孔焊环', 'dfm', sev, 'annular',
                         '焊盘 Ø%.1f / 孔径 Ø%.1f mil → 环宽 %.3f mm（建议 ≥%.2f）' % (
                             wring['d'], wring['hole'], mr, C['via_annular_rec']),
                         mr, C['via_annular_min'], at=[[wring['x'], wring['y']]],
                         need=nd, bar=target,
                         hint=_hint(nd, how) if bad else ''))

        worst = (1e9, None, None)
        # 原实现是两两全组合 O(V²)：4×4 的 case4 有 1472 个过孔 = 108 万对。
        # 改按 x 排序扫：后一对的 dx 只会更大，dx - 两孔半径（取全局 rmax 作保守
        # 下界）已经超过当前最优就剪掉；同距离时仍取"原列表序里更靠前的那对"
        # （原实现组合按 (i,j) 字典序、严格 <，相等不替换）。
        order = sorted(range(len(vias)), key=lambda i: (vias[i]['x'], i))
        rmax = max(v['hole'] for v in vias) / 2.0
        best_key = None
        for ii in range(len(order)):
            i = order[ii]
            a = vias[i]
            ra = a['hole'] / 2.0
            for jj in range(ii + 1, len(order)):
                j = order[jj]
                b = vias[j]
                dx = b['x'] - a['x']          # ≥0（按 x 升序）
                if dx - ra - rmax > worst[0]:
                    break
                dd = math.hypot(dx, a['y'] - b['y']) - (a['hole'] + b['hole']) / 2.0
                key = (i, j) if i < j else (j, i)
                if dd < worst[0] or (dd == worst[0] and (best_key is None or key < best_key)):
                    # 输出仍按原列表序 (小索引 → 大索引)：where 里 "(a)-(b)" 的先后不变
                    worst = (dd, a, b) if i < j else (dd, b, a)
                    best_key = key
        mw = _mm(worst[0])
        sev = 'fail' if mw < C['via_hole_gap'] else 'info'
        bad = sev in ('fail', 'warn')
        nd = C['via_hole_gap'] - mw if bad else None
        F.append(Finding('via_hole_gap', '过孔孔壁间距', 'dfm', sev, 'hole_gap',
                         '最近一对间距 %.3f mm' % mw, mw, C['via_hole_gap'],
                         '(%s,%s)-(%s,%s)' % (worst[1]['x'], worst[1]['y'], worst[2]['x'], worst[2]['y']),
                         at=[[worst[1]['x'], worst[1]['y']], [worst[2]['x'], worst[2]['y']]],
                         need=nd,
                         hint=_hint(nd, '把这对过孔拉开 %s mil（或各挪一半），孔壁间距才够 %.2f mm；'
                                        '挤不开就缩小其中一个孔径'
                                    % (_mil(nd), C['via_hole_gap'])) if bad else ''))

    # --- 插件孔 / 无铜孔 ---
    tht = [p for p in pads if p['hole'] and p.get('metal')]
    if tht:
        rows = sorted([((geom.pad_d(p) - geom.hole_dim(p['hole'])) / 2.0, p) for p in tht], key=lambda t: t[0])
        r, wp = rows[0]
        mr = _mm(r)
        sev = 'fail' if mr < C['tht_annular_min'] else ('warn' if mr < C['tht_annular_rec'] - eps else 'info')
        bad = sev in ('fail', 'warn')
        target = _target(sev, C['tht_annular_min'], C['tht_annular_rec'])
        nd = target - mr if bad else None
        d_mm, hole_mm = _mm(geom.pad_d(wp)), _mm(geom.hole_dim(wp['hole']))
        hole_ok = d_mm - 2 * target
        F.append(Finding('tht_annular_min', '插件孔焊环', 'dfm', sev, 'annular',
                         '%d 个插件孔，最小环宽 %.3f mm（%s）' % (len(tht), mr, _ref(wp)),
                         mr, C['tht_annular_min'],
                         _ref(wp), at=[[wp['x'], wp['y']]],
                         need=nd, bar=target,
                         hint=_hint(nd, '%s 焊盘 Ø%.3f → Ø%.3f mm（+%s mil），或把插件孔从 Ø%.3f 缩到 Ø%.3f mm；'
                                        '注意插件孔要能插进元件引脚'
                                    % (_ref(wp), d_mm, d_mm + 2 * (nd or 0.0), _mil(2 * (nd or 0.0)),
                                       hole_mm, hole_ok)) if bad else ''))

    npth = [p for p in pads if p['hole'] and not p.get('metal')]
    if npth:
        wn = min(npth, key=lambda p: geom.hole_dim(p['hole']))
        mn = _mm(geom.hole_dim(wn['hole']))
        sev = 'fail' if mn < C['npth_hole_min'] else 'info'
        bad = sev in ('fail', 'warn')
        nd = C['npth_hole_min'] - mn if bad else None
        F.append(Finding('npth_hole_min', '无铜孔孔径', 'dfm', sev, 'npth',
                         '%d 个无铜孔，最小 Ø%.2f mm' % (len(npth), mn), mn, C['npth_hole_min'],
                         at=[[wn['x'], wn['y']]],
                         need=nd,
                         hint=_hint(nd, '%s 的无铜孔从 Ø%.3f 加到 Ø%.2f mm（%s mil）；'
                                        '孔太小钻头易断、也容易被阻焊堵住'
                                    % (wn['num'], mn, C['npth_hole_min'], _mil(C['npth_hole_min']))) if bad else ''))

        worst = (1e9, None, None)
        # 孔整个落在铜里的（单独一条规则，改法完全不同）。
        # 按**孔**聚合、不是按孔×铜皮：无铜孔是通孔，同一位置在顶层、底层往往
        # 各有一块铜皮盖着（两层多边形在 2D 上重叠是常态），那是同一个毛病要一起改，
        # 不是两个毛病——分开数会把 "1 个孔" 报成 "2 处违规"。
        inside = {}
        # ---- 邻域预筛：孔只量"身旁"的铜 ----
        # 原实现每个无铜孔扫全部线 + 全部焊盘 = O(孔 × 铜)，是规模放大后唯一的
        # 超线性项（case4 4×4：64 孔 × 8.4 万线 = 535 万次 seg_pt，占掉一半时间）。
        # 改成两层网格（线段 _SegGrid + 焊盘 _PadGrid）+ 半径 ×4 扩张：当候选里
        # 最近铜的 dd + r ≤ 本轮半径时，更近的铜必在框内，可以停。
        # **判定完全等价**：同距离时按原实现的遍历顺序取（线 → 铺铜 → 焊盘、
        # 同类取原序靠前；原来是这个顺序逐条严格 <，相等不替换）。
        segg = _SegGrid(lines, pk) if npth else None
        pad_idx = {id(q): j for j, q in enumerate(pads)}
        wmax = 0.0
        for (a, b, w, lay, net) in lines:
            if pk and tuple((a, b, w, lay)) in pk:
                continue
            if w > wmax:
                wmax = w
        prmax = 0.0
        for q in pads:
            bx0q, by0q, bx1q, by1q = _pad_bbox(q)
            prmax = max(prmax, (bx1q - bx0q) / 2.0, (by1q - by0q) / 2.0)
        margin = max(wmax / 2.0, prmax)      # 查询框外扩：包住线宽/焊盘自身的尺码
        for p in npth:
            r = geom.hole_dim(p['hole']) / 2.0
            hit = None                        # (dd, 类别 0线/1铜/2盘, 原序, 描述)
            # 铺铜：保持原逻辑（含 inside 归集），每孔只算一遍
            for j, pour in enumerate(pours):
                # 孔在铜里不是"间距"问题：铜四面围住，量"距离"没有意义，
                # 交给 npth_in_pour。这里只量"在铜外、但贴得近"。
                if geom.poly_contains(pour['poly'], p['x'], p['y']):
                    if not pour['neg']:      # 负片时按正片近似，会把挖空处当成铜，不判
                        e = inside.get(id(p))
                        if e is None:
                            inside[id(p)] = [-(geom.poly_pt_dist(pour['poly'], p['x'], p['y']) - r),
                                             p, [pour]]
                        else:
                            e[2].append(pour)
                    continue
                if not _pour_near(pour, p['x'], p['y'], worst[0] + r):
                    continue
                dd = geom.poly_pt_dist(pour['poly'], p['x'], p['y']) - pour['w'] / 2.0 - r
                if hit is None or dd < hit[0] or (dd == hit[0] and (1, j) < (hit[1], hit[2])):
                    hit = (dd, 1, j, pour['label'])
            R = 100.0
            while True:
                qq = R + margin
                for i, (a, b, w, lay, net) in segg.near(p['x'] - qq, p['y'] - qq,
                                                        p['x'] + qq, p['y'] + qq):
                    dd = geom.seg_pt(p['x'], p['y'], a[0], a[1], b[0], b[1]) - r - w / 2.0
                    if hit is None or dd < hit[0] or (dd == hit[0] and (0, i) < (hit[1], hit[2])):
                        hit = (dd, 0, i, '走线 %s %s %.0f mil' % (net or '-', _lay(lay), w))
                for q in grid.near(p['x'] - qq, p['y'] - qq, p['x'] + qq, p['y'] + qq):
                    if q is p:
                        continue
                    dd = geom.pad_pt_dist(q, p['x'], p['y']) - r
                    j = pad_idx[id(q)]
                    if hit is None or dd < hit[0] or (dd == hit[0] and (2, j) < (hit[1], hit[2])):
                        hit = (dd, 2, j, '焊盘 %s' % _ref(q))
                if hit is not None and hit[0] + r <= R:
                    break                   # 全局最近已落进本轮框内
                if hit is None and R > 1e7:
                    break
                R *= 4.0
            if hit is not None and hit[0] < worst[0]:
                worst = (hit[0], p, hit[3])
        mv = _mm(worst[0])
        sev = 'fail' if mv < C['npth_void_min'] else ('warn' if mv < C['npth_void_rec'] - eps else 'info')
        bad = sev in ('fail', 'warn')
        target = _target(sev, C['npth_void_min'], C['npth_void_rec'])
        nd = target - mv if bad else None
        F.append(Finding('npth_void_min', '无铜孔周围掏铜', 'dfm', sev, 'npth',
                         '%s (Ø%.2f) 距最近铜 %.3f mm' % (worst[1]['num'], _mm(geom.hole_dim(worst[1]['hole'])), mv),
                         mv, C['npth_void_min'], str(worst[1]['num']), evidence=[worst[2]],
                         at=[[worst[1]['x'], worst[1]['y']]],
                         need=nd, bar=target,
                         hint=_hint(nd, '把 %s 周围的铜（%s）再让开 %s mil：'
                                        '掏铜区半径应 ≥ 孔径/2 + %.2f mm，否则干膜封不住孔、过孔会渗锡'
                                    % (worst[1]['num'], worst[2], _mil(nd), target)) if bad else ''))

        # 无铜孔落在铺铜里：和上面那条**不是同一个毛病**。
        # 上面量的是"孔离铜有多远"，孔在铜里时这个数没有意义（四面都是铜，
        # 距离是 0，但"0"读起来像"贴得很近"，实际是"根本没有隔离"）。
        # 改法也完全不同：不是把孔挪远，而是在铜皮上围绕孔挖一个隔离环。
        if inside:
            inside_hits = sorted(inside.values(), key=lambda t: t[0])
            _ov, ip, ipours = inside_hits[0]
            lays = '、'.join(sorted(set(_lay(x['lay']) for x in ipours)))
            names = '、'.join('%s Ø%.2f' % (q['num'], _mm(geom.hole_dim(q['hole'])))
                              for (_o, q, _x) in inside_hits[:4])
            more = ' 等 %d 个' % len(inside_hits) if len(inside_hits) > 4 else ''
            ap = _mm(geom.hole_dim(ip['hole'])) + 2 * C['npth_void_min']
            F.append(Finding('npth_in_pour', '无铜孔落在铺铜里', 'dfm', 'fail', 'npth',
                             '%d/%d 个无铜孔整孔落在铜里（%s）：%s%s'
                             % (len(inside_hits), len(npth), lays, names, more),
                             0.0, C['npth_void_min'], ip['num'],
                             at=[[ip['x'], ip['y']]],
                             evidence=['、'.join(x['label'] for x in ipours)],
                             need=C['npth_void_min'],
                             hint='在这块铜皮上围绕 %s 挖出半径 ≥ 孔径/2 + %.2f mm 的隔离环'
                                  '（anti-pad Ø%.2f mm），或者把它整孔挪出铺铜：'
                                  '无铜孔没有隔离环时孔壁直接挂铜，喷锡/化金会顺孔渗进板内，'
                                  '孔口也容易起毛刺'
                                  % (ip['num'], C['npth_void_min'], ap)))

    # --- 槽孔 ---
    slots = [p for p in pads if p['hole'] and p['hole'][0] == 'SLOT']
    if slots:
        rows = []
        for p in slots:
            w = geom.hole_dim(p['hole'])
            cap = C['slot_plated_min'] if p.get('metal') else C['slot_npth_min']
            rows.append((_mm(w) - cap, p, _mm(w), cap))
        rows.sort(key=lambda t: t[0])
        d, wp, mw, cap = rows[0]
        sev = 'fail' if mw < cap else ('warn' if mw < cap + C['slot_warn_margin'] else 'info')
        bad = sev in ('fail', 'warn')
        target = _target(sev, cap, c_next=cap + C['slot_warn_margin'])
        nd = target - mw if bad else None
        F.append(Finding('slot_width', '槽孔槽宽', 'dfm', sev, 'slot',
                         '%d 个槽孔，最窄 %.3f mm（%s）%s' % (len(slots), mw, '有铜' if wp.get('metal') else '无铜',
                                                        '，正好卡在极限、无余量' if abs(mw - cap) < C['limit_epsilon'] else ''),
                         mw, cap, _ref(wp), at=[[wp['x'], wp['y']]],
                         need=nd, bar=target,
                         hint=_hint(nd, '%s 的%s槽从 %.3f 加宽到 %.2f mm（%s mil）；'
                                        '槽宽不够时铣刀走不进去，厂里会按最小刀径硬铣、槽会变形'
                                    % (_ref(wp), '有铜' if wp.get('metal') else '无铜',
                                       mw, target, _mil(target))) if bad else ''))

    # --- 导线宽度 ---
    if lines:
        # 铺铜轮廓描边是铜、但不是走线：那条细线是导出用的笔宽，不是设计线宽。
        # 不排除就会把"这块板最细 8 mil"报到报告上（真实是 12 mil）。
        # 用和"铜到板边"同一套键（_pour_keys）排除——两处各写一份的话，
        # 迟早有一处漏掉（之前就是这里自己 set(...) 了一份）。
        cand = [l for l in lines if tuple(l[:4]) not in pk] if pk else lines
        wl = min(cand or lines, key=lambda l: l[2])
        wmin = wl[2]
        mw = _mm(wmin)
        sev = 'fail' if mw < C['trace_min'] else ('warn' if mw < C['trace_rec'] - eps else 'info')
        bad = sev in ('fail', 'warn')
        target = _target(sev, C['trace_min'], C['trace_rec'])
        nd = target - mw if bad else None
        F.append(Finding('trace_width', '导线宽度', 'dfm', sev, 'trace',
                         '最细 %.1f mil = %.3f mm' % (wmin, mw), mw, C['trace_min'],
                         at=[[(wl[0][0] + wl[1][0]) / 2.0, (wl[0][1] + wl[1][1]) / 2.0]],
                         need=nd, bar=target,
                         hint=_hint(nd, '这段（网表 %s，%s）线宽从 %.1f mil 加到 %s mil；'
                                        '线太细蚀刻时容易断，阻抗也会偏'
                                    % (wl[4] or '-', _lay(wl[3]), wmin, _mil(target))) if bad else ''))

    # --- 铜到板边 ---
    # 铺铜的描边不再冒充"走线"：它按铺铜对象参与，报告里才能写出
    # "铺铜区 #7（顶层，785.3 mm²）离板边 0.256 mm"，而不是"走线 (12.0,405.0) 8 mil"。
    # 数值不变（同一条中心线、同一个笔宽），变的只是这条铜有没有名字。
    bx0, by0, bx1, by1 = out
    # 铺铜逐块算一次"到板边"，并按 (距离, label) 排好序。
    # 两块铜皮的距离可能正好相等（这块板就是 0.2565 / 0.2565），这时谁是"最小"
    # 必须有一个定死的规则：否则 edge_copper 说"#7 顶层"、pour_edge 说"#1 底层"，
    # 同一份报告里两行报两块不同的铜、数值还一模一样，读的人会以为算错了。
    pron = [(_pour_edge(p, bx0, by0, bx1, by1), p) for p in pours]
    pron.sort(key=lambda t: (t[0][0], t[1]['label']))
    best = (1e9, '', None)
    for (a, b, w, lay, net) in lines:
        if pk and tuple((a, b, w, lay)) in pk:
            continue
        dd = min(a[0] - bx0, bx1 - a[0], a[1] - by0, by1 - a[1], b[0] - bx0, bx1 - b[0], b[1] - by0, by1 - b[1]) - w / 2.0
        if dd < best[0]:
            best = (dd, '走线 (%s,%s) %s %.0f mil' % (round(a[0], 1), round(a[1], 1), _lay(lay), w),
                    [a[0], a[1]])
    for (dd, at), pour in pron:
        if dd < best[0]:
            best = (dd, pour['label'], list(at) if at else None)
    for p in pads:
        dd = min(p['x'] - bx0, bx1 - p['x'], p['y'] - by0, by1 - p['y']) - geom.pad_dims(p)[0] / 2
        if dd < best[0]:
            best = (dd, '焊盘 %s' % _ref(p), [p['x'], p['y']])
    me = _mm(best[0])
    sev = 'fail' if me < C['edge_cnc'] else ('warn' if me < C['edge_vcut'] else 'info')
    bad = sev in ('fail', 'warn')
    target = _target(sev, C['edge_cnc'], C['edge_vcut'])
    nd = target - me if bad else None
    F.append(Finding('edge_copper', '铜到板边', 'dfm', sev, 'edge',
                     '最小 %.3f mm；CNC 锣边下限 %.2f，V-CUT 需 %.2f' % (me, C['edge_cnc'], C['edge_vcut']),
                     me, C['edge_cnc'], best[1], at=[best[2]] if best[2] else [],
                     need=nd, bar=target,
                     hint=_hint(nd, '%s 往板内收 %s mil%s'
                                % (best[1], _mil(nd),
                                   '；这块板若还要拼板 V-CUT，得收到距边 %.2f mm（再内缩 %s mil）'
                                   % (C['edge_vcut'], _mil(C['edge_vcut'] - me))
                                   if me < C['edge_vcut'] else '')) if bad else ''))

    # --- 铺铜按块点名（到板边 / 分面） ---
    # edge_copper 报的是"全板最靠边的铜是哪一块"，它可能是一段走线；铺铜一旦比它
    # 靠边，那条线就被跳过了。铺铜是**面**，靠边意味着整块皮要内缩，改法和挪走线
    # 不同，所以单独一行把它逐块算清（顶几块、底几块、最小是哪块）。
    # 判定不在这里重复出：fail 仍由 edge_copper 出，否则同一处毛病数两遍、计数虚高。
    if pron:
        ((d0, _at0), p0) = pron[0]
        m0 = _mm(d0)
        pour_row = (d0, p0, m0)
        by_layer = _col.Counter(_lay(p['lay']) for p in pours)
        split = '、'.join('%s %d 块' % (k, v) for k, v in
                          sorted(by_layer.items(), key=lambda kv: -kv[1]))
        tight = (' —— 低于 CNC 下限 %.2f mm，见「铜到板边」' % C['edge_cnc']
                 if m0 < C['edge_cnc'] else '')
        F.append(Finding('pour_edge', '铺铜到板边（按块）', 'dfm', 'info', 'edge',
                         '%d 块铺铜：%s；最近一块离板边 %.3f mm @ %s%s'
                         % (len(pours), split, m0, p0['label'], tight),
                         m0, C['edge_cnc'], p0['label'],
                         need=None,
                         hint='把 %s 的外形往板内缩 %s mil（整块皮按外形内缩，'
                              '不是挪走线；内缩后记得补回该块的网络连接）'
                              % (p0['label'], _mil(C['edge_cnc'] - m0)) if m0 < C['edge_cnc'] else '',
                         evidence=['距离按多边形顶点算：点到板框距离是多边形上的线性函数，'
                                   '最小值必落在顶点；铜边界 = 描边中心线外扩半个笔宽 %.1f mil'
                                   % p0['w']],
                         count=len(pours)))

    # --- 铺铜 × 异网走线 / 焊盘：间距 ---
    # 判据不需要网络名（理由写在 _pour_spacing 上面）：0 = 连在一起（同网汇流）
    # 不计间距；0 < d < 下限 = 没连上就是异网铜，间距不够 → fail。
    # 为什么这不是"重复 DRC 的间距检查"：DRC 只认"线段/焊盘成对"，铺铜是面；
    # 而且 Gerber 链上根本没有 DRC 在场，这条是那边唯一的护栏。
    if pours and [p for p in pours if not p.get('neg')]:
        bt, bp, pstat = _pour_spacing(pours, pads, lines, pk)
        pp_best, pstat2 = _pour_pair_spacing(pours)
        lim = C['pour_clear_min']
        for rid, title, hit, n_linked, n_unknown, unit, act in (
                ('pour_trace', '铺铜到异网走线', bt, pstat['linked_t'], pstat['unknown_t'],
                 '走线', '把这段线挪开，或给这块皮把 anti-pad 挖大'),
                ('pour_pad', '铺铜到异网焊盘', bp, pstat['linked_p'], pstat['unknown_p'],
                 '焊盘', '缩焊盘、给这块皮把 anti-pad 挖大，或把焊盘挪开')):
            extra = ('；另有 %d 段%s连在铜上（同网汇流，不计间距）' % (n_linked, unit)
                     if n_linked else '')
            unk = ('；%d 个%s没有网络名，仍按距离判' % (n_unknown, unit) if n_unknown else '')
            if hit is None:
                F.append(Finding(rid, title, 'dfm', 'info', 'pour',
                                 '%d 块铺铜：%.1f mm 内没有未相连的%s%s%s'
                                 % (pstat['pours'], PC_CAP * geom.MIL, unit, extra, unk),
                                 None, lim, '',
                                 evidence=['距离按边到边：铺铜 = 多边形边界，走线减半个线宽，'
                                           '焊盘用胶囊/矩形近似；搜索上限 %.0f mil' % PC_CAP],
                                 count=pstat['pours']))
                continue
            d, obj, pour, at = hit
            m = _mm(d)
            sev = 'fail' if m < lim else 'info'
            bad = sev == 'fail'
            nd = lim - m if bad else None
            F.append(Finding(rid, title, 'dfm', sev, 'pour',
                             '最小 %.3f mm @ %s ↔ %s（下限 %.3f mm）%s%s'
                             % (m, obj, pour['label'], lim, extra, unk),
                             m, lim, '%s ↔ %s' % (obj, pour['label']),
                             at=[at], need=nd,
                             hint=_hint(nd, '%s 与 %s 之间让开 %s mil：%s'
                                        % (obj, pour['label'], _mil(nd), act)) if bad else '',
                             evidence=['距离按边到边：铺铜 = 多边形边界，走线减半个线宽，'
                                       '焊盘用胶囊/矩形近似',
                                       '网络不反推：0 距离视为同网汇流（热焊盘辐条就是这样），'
                                       '0 < 距离 < 下限按异网判'],
                             count=pstat['pours']))

        # 同层铺铜 × 铺铜（跨层不适用）：相接/嵌套=同一块铜，没连上又太近=异网不足
        if pstat2['pairs']:
            if pp_best is None:
                F.append(Finding('pour_pour', '铺铜到铺铜（同层）', 'dfm', 'info', 'pour',
                                 '%d 对同层铺铜：%.1f mm 内没有间隙不足的%s'
                                 % (pstat2['pairs'], PC_CAP * geom.MIL,
                                    '（%d 对相接/嵌套，按同一块铜不计）' % pstat2['linked']
                                    if pstat2['linked'] else ''),
                                 None, lim, '',
                                 evidence=['同层两块铺铜相接或嵌套 → 同一块铜（同网），不计间距；'
                                           '分开且间隙不足 → 异网铜皮间距不足；跨层不适用'],
                                 count=pstat2['pairs']))
            else:
                d, pa, pb, px, py = pp_best
                m = _mm(d)
                sev = 'fail' if m < lim else 'info'
                bad = sev == 'fail'
                nd = lim - m if bad else None
                F.append(Finding('pour_pour', '铺铜到铺铜（同层）', 'dfm', sev, 'pour',
                                 '最小 %.3f mm @ %s ↔ %s（下限 %.3f mm）%s'
                                 % (m, pa['label'], pb['label'], lim,
                                    '；另有 %d 对相接/嵌套（同一块铜，不计间距）' % pstat2['linked']
                                    if pstat2['linked'] else ''),
                                 m, lim, '%s ↔ %s' % (pa['label'], pb['label']),
                                 at=[[px, py]], need=nd,
                                 hint=_hint(nd, '%s 与 %s 之间让开 %s mil：'
                                                '把其中一块皮往回收，或把中间那块异网铜挪开'
                                            % (pa['label'], pb['label'], _mil(nd))) if bad else '',
                                 evidence=['同层两块铺铜相接或嵌套 → 同一块铜（同网），不计间距；'
                                           '分开且间隙不足 → 异网铜皮间距不足；跨层不适用'],
                                 count=len(pours)))

    # --- 焊盘边到线边 ---
    # 原来是 焊盘×走线 全遍历（1616×3664 = 592 万次 pad_seg_dist，实测占 87% 时间）。
    # 改成网格预筛 + 递增半径：只要找到的最小值小于当前搜索半径 r，它必然是全局最小
    #（任何更小的对一定也落在 r 内，第一轮就会命中），所以结果与全遍历完全一致。
    worst = (1e9, None, None)
    r = 200.0
    for _round in range(5):
        prev = worst[0]
        for (a, b, w, lay, net) in lines:
            if lay > 2:
                continue      # 内层只查线宽/铜到板边；焊盘间距要内层焊盘几何，交给 EDA 的 DRC
            x0, x1 = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
            y0, y1 = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])
            for p in grid.near(x0 - r, y0 - r, x1 + r, y1 + r):
                if net and net == p.get('net') and net not in weak_nets:
                    continue
                if (not net or net in weak_nets) and geom.pad_seg_dist(p, a, b) - w / 2.0 <= 0.5:
                    # 网络信息不可用时，退一步：这条线的铜碰到/穿过焊盘的铜，就当它是出线。
                    # （"线压到别的网络的焊盘"属于短路，是 DRC 的活，不该由间距规则报。）
                    # 只看端点不够：Gerber 里走线常从焊盘中心画出去，端点未必在焊盘内。
                    continue
                if geom.nearest_side(p) not in (12, lay):
                    continue
                dd = geom.pad_seg_dist(p, a, b) - w / 2.0
                if dd < worst[0]:
                    worst = (dd, p, net)
        if worst[0] < r:          # 已保证是全局最小
            break
        if worst[0] >= prev:
            # 这一轮一个候选都没进来（或没更小）。放大搜索框只会让候选更多、
            # 但同网过滤与距离无关，结果不会变——继续放大就是纯粹的浪费：
            # 第 4 轮的框要覆盖 257×257 个格子，实测能把 0.5 秒拖成 3 分钟。
            break
        r *= 4
    if worst[1]:
        mp = _mm(worst[0])
        sev = 'fail' if mp < C['pad_trace_min'] else 'info'
        bad = sev in ('fail', 'warn')
        nd = C['pad_trace_min'] - mp if bad else None
        caveat = '（网络为几何推断，可能把同网走线算进来，需人工确认）' if weak_nets else ''
        F.append(Finding('pad_trace', '焊盘边到线边', 'dfm', sev, 'pad_trace',
                         '最小 %.3f mm @ %s ↔ %s%s' % (mp, _ref(worst[1]), worst[2], caveat),
                         mp, C['pad_trace_min'], at=[[worst[1]['x'], worst[1]['y']]],
                         need=nd,
                         hint=_hint(nd, '%s 与其附近的走线（%s）之间再让开 %s mil：'
                                        '挪走线、缩焊盘、或把走线改到内层都行'
                                    % (_ref(worst[1]), worst[2], _mil(nd))) if bad else ''))

    # --- 阻焊桥 ---
    g, pa, pb = _mask_worst(pads)
    if pa is not None:           # 每个面都只有一个焊盘时构不成桥：不报，也别崩
        mg = _mm(g)
        sev = 'fail' if mg < C['mask_bridge_hard'] else ('warn' if mg < C['mask_bridge_min'] - eps else 'info')
        bad = sev in ('fail', 'warn')
        nd = C['mask_bridge_min'] - mg if bad else None
        pair = '%s ↔ %s' % (_ref(pa), _ref(pb))
        F.append(Finding('mask_bridge', '阻焊桥宽度', 'dfm', sev, 'mask',
                         '%s 开窗间隙 %.3f mm%s' % (pair, mg,
                             '（<3mil 工厂会开通窗，无桥）' if mg < C['mask_bridge_hard'] else ''),
                         mg, C['mask_bridge_min'],
                         '(%s,%s)/(%s,%s)' % (pa['x'], pa['y'], pb['x'], pb['y']),
                         at=[[pa['x'], pa['y']], [pb['x'], pb['y']]],
                         need=nd,
                         hint=_hint(nd, '%s 两边的阻焊开窗各缩 %s mil（各缩一半即可，总间隙 +%s mil）；'
                                        '不想动开窗就把两个焊盘中心距拉开 %s mil'
                                    % (pair, _mil(nd / 2.0), _mil(nd), _mil(nd))) if bad else ''))

    # --- 丝印压焊盘 ---
    if silk_path and os.path.exists(silk_path):
        from .gparse import parse as gparse_parse
        segs, _ = gparse_parse(silk_path)
        ops = []
        for p in pads:
            if geom.nearest_side(p) == 2 or (p['hole'] and not p.get('metal')):
                continue
            w, h = geom.pad_dims(p)
            e = 2 * p['exp_mil']
            ops.append((p, (w + e) * geom.MIL, (h + e) * geom.MIL))
        hits = {}
        for (a, b, wm) in segs:
            r = wm / 2.0
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            n = max(1, int(L / SILK_SAMPLE_MM))
            for (p, ow, oh) in ops:
                cx, cy = p['x'] * geom.MIL, p['y'] * geom.MIL
                if abs(cx - a[0]) > 4 and abs(cx - b[0]) > 4 and abs(cy - a[1]) > 4 and abs(cy - b[1]) > 4:
                    continue
                ang = math.radians(p.get('rot') or 0)
                ca, sa = math.cos(-ang), math.sin(-ang)
                hw, hh = ow / 2.0, oh / 2.0
                for k in range(n + 1):
                    t = k / n
                    px, py = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                    dx, dy = px - cx, py - cy
                    lx, ly = dx * ca - dy * sa, dx * sa + dy * ca
                    qx, qy = max(abs(lx) - hw, 0.0), max(abs(ly) - hh, 0.0)
                    if math.hypot(qx, qy) < r:
                        # Gerber 坐标是 mm，内部统一 mil
                        hits[_ref(p)] = (round(a[0] * geom.MM, 2),
                                                                     round(a[1] * geom.MM, 2))
                        break
        names = sorted(hits)
        F.append(Finding('silk_on_pad', '丝印压焊盘', 'dfm',
                         'fail' if hits else 'info', 'silk',
                         '%d 段丝印中命中 %d 个焊盘开窗%s' % (len(segs), len(hits),
                                                    ('：' + ', '.join(names[:6])) if hits else ''),
                         None, None, '共 %d 处' % len(hits) if hits else '',
                         at=[[xy[0], xy[1]] for xy in hits.values()],
                         evidence=['来源 %s' % os.path.basename(silk_path)],
                         count=len(hits) or 1,
                         hint=('把压在这几个焊盘开窗上的丝印（位号/图形）挪开：位号整体移动、缩小字号，'
                               '或直接删掉重叠的那几段（涉及焊盘：%s）。不改的后果是这几位位号会被厂里'
                               '裁掉或印成断字'
                               % ('、'.join(names[:8]) + ('等 %d 处' % len(names) if len(names) > 8 else ''))
                              ) if hits else ''))
    # --- 钢网开孔：面积比 / 宽厚比 ---
    # 这两项 DRC 完全不管（它只看铜和孔），而它们是"钢网能不能下锡"的直接判据：
    # 面积比不足 → 锡膏脱模不全 → 少锡/虚焊，从板图上看不出来，只在量产时出现。
    # 面积比 = 开口面积 / 孔壁面积 = W·H /（2·(W+H)·T）；宽厚比 = 开口短边 / T。
    smt = C.get('smt') or {}
    opens, osrc = _stencil_opens(data)
    thk = smt.get('stencil_thk')
    if smt and opens:
        war = wasp = None                      # 最差的那一个开口（面积比 / 宽厚比）
        for (ox, oy, ow, oh) in opens:
            wm, hm = ow * geom.MIL, oh * geom.MIL
            if wm <= 0 or hm <= 0:
                continue
            ar = (wm * hm) / (2.0 * (wm + hm) * thk)
            asp = min(wm, hm) / thk
            if war is None or ar < war[0]:
                war = (ar, ox, oy, wm, hm)
            if wasp is None or asp < wasp[0]:
                wasp = (asp, ox, oy, wm, hm)
        if war:
            ar, ox, oy, wm, hm = war
            lim = smt['stencil_area_ratio_min']
            sev = 'fail' if ar < lim else 'info'
            bad = sev == 'fail'
            # 这个开口要多薄的钢网才过：T ≤ W·H /（2·(W+H)·面积比下限）
            tmax = (wm * hm) / (2.0 * (wm + hm) * lim)
            F.append(Finding('stencil_area_ratio', '钢网面积比', 'dfm', sev, 'stencil',
                             '最小 %.2f @ %s（开口 %.3f×%.3f mm，按钢网厚 %.2f mm 折算），'
                             '工艺下限 %.2f%s'
                             % (ar, _ref_near(pads, ox, oy), wm, hm, thk, lim,
                                '' if not bad else ' —— 锡膏脱模不全，会少锡/虚焊'),
                             None, None, _ref_near(pads, ox, oy),
                             at=[[ox, oy]],
                             hint=('把 %s 的钢网开孔放大到长宽各 ≈%.3f×%.3f mm，'
                                   '或者把钢网厚度降到 ≤%.3f mm（下单时按最小 PITCH 指定厚度档）'
                                   % (_ref_near(pads, ox, oy),
                                      wm * math.sqrt(lim / ar), hm * math.sqrt(lim / ar), tmax))
                             if bad else '',
                             evidence=['面积比 = 开口面积 /（开口周长 × 钢网厚），是无量纲比值；'
                                       '来源 %s' % osrc]))
        if wasp:
            asp, ox, oy, wm, hm = wasp
            lim = smt['stencil_aspect_ratio_min']
            sev = 'fail' if asp < lim else 'info'
            bad = sev == 'fail'
            F.append(Finding('stencil_aspect_ratio', '钢网宽厚比', 'dfm', sev, 'stencil',
                             '最小 %.2f @ %s（开口短边 %.3f mm / 钢网厚 %.2f mm），'
                             '工艺下限 %.2f%s'
                             % (asp, _ref_near(pads, ox, oy), min(wm, hm), thk, lim,
                                '' if not bad else ' —— 锡膏挂不住孔壁'),
                             None, None, _ref_near(pads, ox, oy),
                             at=[[ox, oy]],
                             hint=('把 %s 的开孔短边加宽到 ≥%.3f mm，或改用更薄的钢网（≤%.3f mm）'
                                   % (_ref_near(pads, ox, oy), lim * thk, min(wm, hm) / lim))
                             if bad else '',
                             evidence=['宽厚比 = 开口短边 / 钢网厚，是无量纲比值；来源 %s' % osrc]))

    # --- 贴装：器件间距 / 器件到板边 / 插件-贴片间距 ---
    # 全部按"位号聚合出的焊盘包围盒"当器件本体：导出里没有器件高度和本体外形，
    # 包围盒是能拿到的最接近的东西，误差方向是"略大于本体"（焊盘一般不超出本体），
    # 也就是间距会被算得略大——保守方向反了，但这一点会写进 evidence。
    comps = _comps(pads)
    if smt and comps:
        gi = smt.get('comp_ic_pads')
        # 最差的一对按"离自己那道界限还差多少"挑，不是按绝对间距挑：
        # 2 个 IC 隔 2.9 mm（IC 口径 3 mm）比 2 颗阻容隔 0.9 mm（口径 1 mm）更该报，
        # 只看绝对值会挑错对象，把 IC 那对藏在 info 里。
        worst = (-1e9, None, None, 0.0, 0.0)   # −赤字, 器件a, 器件b, 该对界限, 间距
        cnt = {'res': 0, 'ic': 0}
        # O(C²) → 按 x0 排序开窗：后面器件的 x0 只会更大，x 间距 dx 单调增。
        # 判 worst 的键是 (赤字, -间距)，赤字 = 界限 − 间距 ≤ 最大界限 − dx；
        # dx 超过 最大界限 + max(0, −当前最优赤字) 时，既不可能 d<界限（计数），
        # 也不可能让 (赤字, -间距) 更大 —— 后面的更远，可以 break。
        # 并列时原实现按 comps 序 (i,j) 字典序严格 >（相等不换），这里把 (i,j) 带进 key。
        gmax = max(smt['comp_gap_ic'], smt['comp_gap_min'])
        gord = sorted(range(len(comps)), key=lambda i: (comps[i]['x0'], i))
        gp = None
        for ii in range(len(gord)):
            i = gord[ii]
            a = comps[i]
            ax1 = a['x1']
            for jj in range(ii + 1, len(gord)):
                j = gord[jj]
                b = comps[j]
                dx = (b['x0'] - ax1) * geom.MIL
                if dx > gmax + max(0.0, -worst[0]):
                    break
                is_ic = (a['n'] if a['n'] >= b['n'] else b['n']) >= gi
                lim = smt['comp_gap_ic'] if is_ic else smt['comp_gap_min']
                d = _mm(_box_gap(a, b))
                if d < lim:
                    cnt['ic' if is_ic else 'res'] += 1
                deficit = lim - d
                pair = (i, j) if i < j else (j, i)
                if ((deficit, -d) > (worst[0], -worst[4])
                        or ((deficit, -d) == (worst[0], -worst[4])
                            and gp is not None and pair < gp)):
                    # where 的 "a ↔ b" 按原 comps 序（索引小者在前），不按 x 扫描序
                    worst = (deficit, a, b, lim, d) if i < j else (deficit, b, a, lim, d)
                    gp = pair
        if worst[1] is not None:
            deficit, a, b, lim, d = worst
            is_ic = lim == smt['comp_gap_ic']
            sev = 'fail' if d < smt['comp_gap_hard'] else ('warn' if d < lim else 'info')
            bad = sev in ('fail', 'warn')
            nd = lim - d if bad else None
            pair = '%s ↔ %s' % (a['d'], b['d'])
            if d < smt['comp_gap_hard']:
                why = ' <%.2f mm 吸嘴无法安全下降' % smt['comp_gap_hard']
            elif is_ic:
                why = (' IC 之间建议 ≥%.2f mm（QFP/BGA 要留返修空间；'
                       '导出里没有封装类型，按焊盘数 ≥%d 视为 IC）'
                       % (smt['comp_gap_ic'], gi))
            elif bad:
                why = ' 阻容/二极管之间建议 ≥%.2f mm' % smt['comp_gap_min']
            else:
                why = ''
            nres, nic = cnt['res'], cnt['ic']
            tail = ''
            if nres + nic > 1:
                parts = []
                if nres:
                    parts.append('%d 对低于阻容口径 %.2f mm' % (nres, smt['comp_gap_min']))
                if nic:
                    parts.append('%d 对低于 IC 口径 %.2f mm' % (nic, smt['comp_gap_ic']))
                tail = '；全板共 %d 对不足：%s' % (nres + nic, '、'.join(parts))
            F.append(Finding('comp_gap', '器件间距', 'dfm', sev, 'place',
                             '最小 %.3f mm @ %s（按%s %.2f mm 判）%s%s'
                             % (d, pair,
                                'IC' if is_ic else '阻容/二极管', lim, why, tail),
                             d, lim, pair,
                             at=[[(a['x0'] + a['x1']) / 2.0, (a['y0'] + a['y1']) / 2.0],
                                 [(b['x0'] + b['x1']) / 2.0, (b['y0'] + b['y1']) / 2.0]],
                             need=nd,
                             hint=_hint(nd, '%s 与 %s 之间再让开 %s mil：挪器件、换小封装，'
                                            '或把其中一颗转到另一面' % (a['d'], b['d'], _mil(nd)))
                             if bad else '',
                             evidence=['按位号把焊盘聚成器件、取包围盒当本体近似：'
                                       '不含器件高度，也不含本体比焊盘外扩的部分；'
                                       '"IC"按焊盘数 ≥%d 反推（导出里没有封装类型）' % gi]))

        # 器件到板边：官方口径是"建议 ≥5mm，不足就加工艺边（≥5mm）"，
        # 贴片机夹边本身要夹约 3mm，器件距夹边不到 2mm 会被夹坏。
        bb = None
        for c in comps:
            dd = min(c['x0'] - bx0, bx1 - c['x1'], c['y0'] - by0, by1 - c['y1'])
            if bb is None or dd < bb[0]:
                bb = (dd, c)
        if bb:
            d, c = _mm(bb[0]), bb[1]
            sev = ('fail' if d < smt['comp_edge_hard']
                   else ('warn' if d < smt['comp_edge_min'] else 'info'))
            bad = sev in ('fail', 'warn')
            nd = smt['comp_edge_min'] - d if bad else None
            F.append(Finding('comp_edge', '器件到板边', 'dfm', sev, 'place',
                             '最小 %.3f mm @ %s%s'
                             % (d, c['d'],
                                ' —— 贴片机夹边会夹掉约 3mm，这颗会被轨道撞到'
                                if d < smt['comp_edge_hard']
                                else (' —— 不足 %.2f mm，要走 SMT 就得加工艺边'
                                      % smt['comp_edge_min'] if d < smt['comp_edge_min'] else '')),
                             d, smt['comp_edge_min'], c['d'],
                             at=[[(c['x0'] + c['x1']) / 2.0, (c['y0'] + c['y1']) / 2.0]],
                             need=nd,
                             hint=_hint(nd, '%s 往板内挪 %s mil，或者拼板时在板外加 ≥%.0f mm 工艺边'
                                            '（工艺边不算板框，不影响外形）'
                                        % (c['d'], _mil(nd), smt['comp_edge_min'])) if bad else '',
                             evidence=['器件包围盒到板框的最小距离；'
                                       '工艺边可替代这条，但拼板后仍需留出夹持区']))

        # 插件脚与贴片器件：官方口径是"插件脚附近 5mm 内有贴片器件则无法波峰焊"。
        # 这条**只报 warn 不报 fail**：混装板走手工焊/选择性焊是常规做法，
        # 判 fail 等于把每一块混装板都标红，反而没人看。
        wg = None
        wkey = None
        # 原来 O(插件器件 × 贴片器件 × 插件脚)：case2 系 64 器件里 51 个插件，
        # 4×4 的 case4 是 3264×832×3.3 ≈ 900 万对，且每个组合重复 pad_dims(hp)。
        # 改：① 每个插件脚的包围盒只算一次；② 贴片器件按 x0 排序，按当前最优
        # 距离剪枝（右扫用 b.x0 − hb.x1 作下界，左扫用前缀最大 x1 作下界）。
        # 并列时原实现按 (a 序, b 序, 脚序) 严格 <（相等不换），这里显式带进 key。
        smd = [(i, c) for i, c in enumerate(comps) if not c['tht']]
        if smd:
            smd.sort(key=lambda t: (t[1]['x0'], t[0]))
            sx = [c['x0'] for _, c in smd]
            spmax = []
            _mx = -1e18
            for _, c in smd:
                _mx = c['x1'] if c['x1'] > _mx else _mx
                spmax.append(_mx)
            import bisect
            for ai, a in enumerate(comps):
                if not a['tht'] or not a['holes']:
                    continue
                holes = []
                for hi, hp in enumerate(a['holes']):
                    hw, hh = geom.pad_dims(hp)
                    hb = {'x0': hp['x'] - hw / 2.0, 'y0': hp['y'] - hh / 2.0,
                          'x1': hp['x'] + hw / 2.0, 'y1': hp['y'] + hh / 2.0}
                    holes.append((hi, hp, hb))
                for hi, hp, hb in holes:
                    k0 = bisect.bisect_left(sx, hb['x0'])
                    # 右扫：x0 升序 → (b.x0 − hb.x1) 单调增，超过当前最优就可 break
                    for k in range(k0, len(smd)):
                        bi, b = smd[k]
                        if wg is not None and (b['x0'] - hb['x1']) * geom.MIL > wg[0]:
                            break
                        d = _mm(_box_gap(hb, b))
                        key = (ai, bi, hi)
                        if wg is None or d < wg[0] or (d == wg[0] and key < wkey):
                            wg = (d, _ref(hp), b['d'], hp['x'], hp['y'],
                                  (b['x0'] + b['x1']) / 2.0, (b['y0'] + b['y1']) / 2.0)
                            wkey = key
                    # 左扫：往前 x0 递减，前缀最大 x1 不减 → (hb.x0 − pmax) 单调增，可 break
                    for k in range(k0 - 1, -1, -1):
                        if wg is not None and (hb['x0'] - spmax[k]) * geom.MIL > wg[0]:
                            break
                        bi, b = smd[k]
                        d = _mm(_box_gap(hb, b))
                        key = (ai, bi, hi)
                        if wg is None or d < wg[0] or (d == wg[0] and key < wkey):
                            wg = (d, _ref(hp), b['d'], hp['x'], hp['y'],
                                  (b['x0'] + b['x1']) / 2.0, (b['y0'] + b['y1']) / 2.0)
                            wkey = key
        if wg:
            d, pref, bd = wg[0], wg[1], wg[2]
            sev = 'warn' if d < smt['tht_smd_gap_min'] else 'info'
            bad = sev == 'warn'
            nd = smt['tht_smd_gap_min'] - d if bad else None
            F.append(Finding('tht_smd_gap', '插件脚到贴片器件', 'dfm', sev, 'place',
                             '最小 %.3f mm @ %s（插件脚）↔ %s（贴片）%s'
                             % (d, pref, bd,
                                '，波峰焊时锡会被吸走、贴片件易立碑；走手工/选择性焊则不受这条限制'
                                if bad else ''),
                             d, smt['tht_smd_gap_min'], '%s ↔ %s' % (pref, bd),
                             at=[[wg[3], wg[4]], [wg[5], wg[6]]],
                             need=nd,
                             hint=_hint(nd, '%s 与 %s 之间再让开 %s mil，或者把插件工序放到贴片之后、'
                                            '用选择性焊/手工焊' % (pref, bd, _mil(nd))) if bad else '',
                             evidence=['只按插件脚与贴片器件包围盒量；判定依据是"能否整板波峰焊"，'
                                       '不是能不能做']))

    # --- 2D 结构：器件本体重叠 / 器件压安装孔 ---
    # 上面 comp_gap 量的是"两者之间还留多少"，这两条量的是"有没有真撞上"。
    # 为什么都只按 2D 判：导出里没有器件高度，3D 干涉做不了；但"同面本体叠在一起"
    # 和"螺丝头压到器件"这两件事不需要高度就能定，报告里把口径写清楚即可。
    if smt and comps:
        # 重叠只按**同面**成立：一面一颗背靠背是合法双面布局，跨面只计数留档。
        # 精度边界：本体用焊盘包围盒近似（导出没有本体外形），包围盒相交 ≠ 一定干涉
        # （斜放/异形本体四角会虚占），所以只有叠进去一大块才判 fail，其余 warn 要人看图。
        ov, cross = [], 0
        # O(C²) → 按 x0 排序开窗：b.x0 ≥ a.x1 时 x 已不相交，后面的更远，直接 break。
        # 跨面命中（cross）只在包围盒相交时才计，与扫描范围一致。
        oord = sorted(range(len(comps)), key=lambda i: (comps[i]['x0'], i))
        for ii in range(len(oord)):
            i = oord[ii]
            a = comps[i]
            for jj in range(ii + 1, len(oord)):
                j = oord[jj]
                b = comps[j]
                w = min(a['x1'], b['x1']) - max(a['x0'], b['x0'])
                if w <= 0:
                    break
                h = min(a['y1'], b['y1']) - max(a['y0'], b['y0'])
                if h <= 0:
                    continue
                if a['lay'] != 'both' and b['lay'] != 'both' and a['lay'] != b['lay']:
                    cross += 1
                    continue
                sa = (a['x1'] - a['x0']) * (a['y1'] - a['y0'])
                sb = (b['x1'] - b['x0']) * (b['y1'] - b['y0'])
                # a/b 与 (i,j) 都按原 comps 序：where 的 "↔" 方向与并列键都同旧版
                oa, ob, pi, pj = (a, b, i, j) if i < j else (b, a, j, i)
                ov.append((w * h, w * h / max(min(sa, sb), 1.0), oa, ob, pi, pj))
        if ov:
            # 排序主键不变（-占比, -面积）；并列时原实现是遍历序（(i,j) 字典序）稳定保留靠前，
            # 扫描序变了，所以把 (i,j) 显式接在后面作并列键。
            ov.sort(key=lambda t: (-t[1], -t[0], t[4], t[5]))
            area, ratio, a, b = ov[0][:4]
            am = area * (geom.MIL ** 2)
            sev = 'fail' if ratio >= 0.25 else 'warn'
            why = (' —— 小的一颗本体被盖掉 %.0f%%' % (ratio * 100) if ratio >= 0.25
                   else ' —— 包围盒相交（本体可能斜放，需看图确认）')
            F.append(Finding('comp_overlap', '器件本体重叠', 'dfm', sev, 'place',
                             '%d 对同面器件的本体包围盒相交，最重 %s ↔ %s 重叠 %.2f mm²（%.0f%%）%s%s'
                             % (len(ov), a['d'], b['d'], am, ratio * 100, why,
                                ('；另有 %d 对跨面堆叠（无高度数据，不判）' % cross)
                                if cross else ''),
                             None, None, '%s ↔ %s' % (a['d'], b['d']),
                             at=[[(max(a['x0'], b['x0']) + min(a['x1'], b['x1'])) / 2.0,
                                  (max(a['y0'], b['y0']) + min(a['y1'], b['y1'])) / 2.0]],
                             count=len(ov),
                             hint='把 %s 与 %s 分开：本体占位是硬约束——转 90°、换小封装，'
                                  '或把其中一颗挪到另一面' % (a['d'], b['d']),
                             evidence=['本体按焊盘包围盒近似（导出不含本体外形与高度）；'
                                       '跨面重叠不算问题，只留档']))
        elif cross:
            F.append(Finding('comp_overlap', '器件本体重叠', 'dfm', 'info', 'place',
                             '同面没有本体相交；%d 对跨面器件包围盒有重叠（无高度数据，不判）'
                             % cross,
                             None, None, '',
                             evidence=['双面布局允许"背靠背"，能不能叠取决于器件高度']))

        # 安装孔让位：M2 铜柱头 Ø4.5 mm，扣掉孔半径后孔边外 1.2 mm 内不该压器件本体。
        # 没有高度数据，但"螺丝头会撞到器件"是 2D 就能定的（孔边 → 器件包围盒）。
        mount = [p for p in pads if p.get('hole') and not p.get('metal', True)]
        keep = float(smt.get('mount_keepout', 1.2))
        mh = None
        for p in mount:
            r = geom.hole_dim(p['hole']) / 2.0
            for c in comps:
                dx = max(c['x0'] - p['x'], 0.0, p['x'] - c['x1'])
                dy = max(c['y0'] - p['y'], 0.0, p['y'] - c['y1'])
                d = _mm(math.hypot(dx, dy) - r)      # 孔边 → 器件本体
                if mh is None or d < mh[0]:
                    mh = (d, p, c)
        if mh:
            d, hp, c = mh
            sev = 'fail' if d < 0 else ('warn' if d < keep else 'info')
            bad = sev in ('fail', 'warn')
            nd = keep - d if bad else None
            F.append(Finding('comp_mount_clear', '安装孔让位', 'dfm', sev, 'place',
                             '%s（Ø%.2f）孔边到最近器件 %s %.3f mm%s'
                             % (_ref(hp), _mm(geom.hole_dim(hp['hole'])), c['d'], d,
                                ' —— 器件本体压住孔边，螺丝/铜柱装不进去' if d < 0
                                else (' —— 螺柱头 Ø4.5 会顶到器件' if bad else '')),
                             d, keep, '%s ↔ %s' % (_ref(hp), c['d']),
                             at=[[hp['x'], hp['y']],
                                 [(c['x0'] + c['x1']) / 2.0, (c['y0'] + c['y1']) / 2.0]],
                             need=nd,
                             hint=_hint(nd, '%s 周围让出 %s mil（从孔边起算 %.1f mm），'
                                            '或换小一号螺柱'
                                        % (_ref(hp), _mil(nd), keep)) if bad else '',
                             evidence=['安装孔按"无铜孔"认；让位值是 M2 铜柱头 Ø4.5 mm '
                                       '扣掉孔半径后的经验值（装配档案 mount_keepout）']))

    # --- 电气载流（可选设计约束 electrical.json）：IPC-2221 线宽 vs 电流/温升 ---
    # 原生 DRC 只查电气间距/连通，不回答"这根线过得了多大电流"。有电流约束时
    # 按 IPC-2221 算所需线宽：I = k·ΔT^0.44·A^0.725，A = 线宽 × 铜厚（外层 k=0.048，
    # 内层 k=0.024）。没有 electrical.json 就不出这条（报告头 notes 写"未查"）。
    elec = data.get('electrical') or {}
    ns = elec.get('nets') or {}
    if ns:
        oz = float(elec.get('copper_oz') or 1.0)
        dt = float(elec.get('max_temp_rise_c') or 10.0)
        t_mil = oz * 1.378                    # 1 oz 铜厚 = 1.378 mil
        items = (list(ns.items()) if isinstance(ns, dict)
                 else [(x.get('net'), x.get('current_a') or x.get('current')) for x in ns])
        checked = 0
        nbad = 0
        we = None                              # (deficit_mm, -actual_mm), net, cls, actual_mm, req_mm, at, cur
        for net, cur in items:
            try:
                cur = float(cur)
            except (TypeError, ValueError):
                continue
            if not net or cur <= 0:
                continue
            for cls, kk, is_out in (('外层', 0.048, True), ('内层', 0.024, False)):
                seg = [l for l in lines if l[4] == net and ((l[3] <= 2) == is_out)]
                if not seg:
                    continue
                checked += 1
                ls = min(seg, key=lambda l: l[2])
                w_act = ls[2]
                w_req = ((cur / (kk * (dt ** 0.44))) ** (1.0 / 0.725)) / t_mil
                a_mm, r_mm = _mm(w_act), _mm(w_req)
                if w_act < w_req:
                    nbad += 1
                deficit = r_mm - a_mm
                if we is None or (deficit, -a_mm) > (we[0], we[1]):
                    we = (deficit, -a_mm, net, cls, a_mm, r_mm, (ls[0][0], ls[0][1]), cur, w_req)
        if checked == 0:
            F.append(Finding('trace_current', '走线载流（IPC-2221）', 'dfm', 'info', 'elec',
                             'electrical.json 列了 %d 个网络，但走线里没有匹配到它们的同层走线'
                             '（%s，可能用铺铜走电或尚未布线）' % (len(items), '不判'),
                             None, None, '',
                             evidence=['铜厚 %.2f oz（%.3f mil），允许温升 %.0f K；'
                                       'IPC-2221: I = k·ΔT^0.44·A^0.725，外层 k=0.048 / 内层 0.024'
                                       % (oz, t_mil, dt)],
                             count=len(items)))
        else:
            deficit, _na, net, cls, a_mm, r_mm, atxy, cur, w_req = we
            sev = 'fail' if deficit > 0 else 'info'
            bad = sev == 'fail'
            nd = deficit if bad else None
            head = ('最紧 %s（%s %.2f A，ΔT %.0f K）：实测线宽 %.3f mm（%.0f mil）%s需要 %.3f mm（%.1f mil）'
                    % (net, cls, cur, dt, a_mm, a_mm / geom.MIL,
                       ' < ' if bad else ' ≥ ', r_mm, w_req))
            F.append(Finding('trace_current', '走线载流（IPC-2221）', 'dfm', sev, 'elec',
                             head + '；共查 %d 个"网络×层"，%d 项不足' % (checked, nbad),
                             a_mm, r_mm, '%s/%s' % (net, cls), at=[[atxy[0], atxy[1]]],
                             need=nd,
                             hint=_hint(nd, '把 %s 的%s走线从 %.1f mil 加宽到 ≥%.1f mil（约 +%s mil），'
                                            '或把铜厚从 %.2f oz 加到 %.2f oz、或降低该网电流'
                                        % (net, cls, a_mm / geom.MIL, w_req, _mil(nd), oz,
                                           max(2.0, oz * 2))) if bad else '',
                             evidence=['IPC-2221（外层 k=0.048 / 内层 k=0.024）：I = k·ΔT^0.44·A^0.725，'
                                       'A=线宽×铜厚，1 oz=1.378 mil；电流/温升是 electrical.json 里的设计约束，'
                                       '不是实测'],
                             count=checked))

    # --- 器件限高（可选设计约束 heights.json）：高度 vs 整机/工艺限高 ---
    # 导出里没有器件高度（见 smt_scope），所以 3D 高度干涉与限高一直写"未查"。
    # 一旦用户按 BOM/装配给出位号→高度、整机限高，这条就能把"哪些器件进不了壳 /
    # 过不了回流炉高度上限"直接点名。没有 heights.json 就不出这条（notes 写"未查"）。
    hm = data.get('heights') or {}
    hmap = hm.get('heights') or hm.get('comp_heights') or {}
    limit_h = hm.get('max_height_mm')
    if hmap or limit_h is not None:
        matched, miss = 0, []
        wh = None                              # (deficit_or_height, comp, h)
        for c in comps:
            if c['d'] in hmap:
                matched += 1
                h = float(hmap[c['d']])
                val = (h - float(limit_h)) if limit_h is not None else h
                if wh is None or val > wh[0]:
                    wh = (val, c, h)
        for ref in hmap:
            if not any(c['d'] == ref for c in comps):
                miss.append(ref)
        if wh is not None:
            val, c, h = wh
            sev = 'fail' if (limit_h is not None and h > float(limit_h)) else 'info'
            bad = sev == 'fail'
            nd = (h - float(limit_h)) if bad else None
            F.append(Finding('comp_height', '器件限高（3D 高度）', 'dfm', sev, 'place',
                             '最高 %s：%.2f mm%s%s'
                             % (c['d'], h,
                                (' > 限高 %.2f mm' % float(limit_h)) if bad
                                else ('（限高 %.2f mm 内）' % float(limit_h)
                                      if limit_h is not None else '（heights.json 未给整机限高，只留档）'),
                                ('；另有 %d 个位号在 heights.json 里但板上没找到：%s'
                                 % (len(miss), '、'.join(miss[:6]))) if miss else ''),
                             h, None if limit_h is None else float(limit_h), c['d'],
                             at=[[(c['x0'] + c['x1']) / 2.0, (c['y0'] + c['y1']) / 2.0]],
                             need=nd,
                             hint=_hint(nd, '把 %s 换低矮封装或挪到低区：高度 %.2f mm 降到 ≤%.2f mm'
                                        % (c['d'], h, float(limit_h))) if bad else '',
                             evidence=['高度来自 heights.json（BOM/装配），整机限高 max_height_mm；'
                                       '2D 本体互叠已单独检查，3D 侧对形干涉仍需外壳/支架模型'],
                             count=matched))
        elif miss:
            F.append(Finding('comp_height', '器件限高（3D 高度）', 'dfm', 'info', 'place',
                             'heights.json 的 %d 个位号在板上一个都没匹配到（%s）'
                             % (len(miss), '、'.join(miss[:6])),
                             None, None, '', evidence=['按位号匹配器件包围盒'], count=len(miss)))

    # --- 钢网与贴装的检查范围（明说查了什么、没查什么） ---
    # 和 inner_scope 同一个原则：报告里必须能读出"这行结论覆盖到哪"。
    # 缺数据时不是静默少几条，而是留一行写着为什么没查。
    if smt:
        st = ('已查 面积比/宽厚比（%s，按钢网厚 %.2f mm 折算）' % (osrc, thk)
              if opens else '未查 面积比/宽厚比 —— %s' % osrc)
        if comps:
            pl = ('已查 器件间距/器件到板边/插件-贴片/本体2D重叠/安装孔让位'
                  '（%d 个器件，按位号聚合）' % len(comps))
        else:
            pl = ('未查 器件间距/器件到板边/插件-贴片/本体2D重叠/安装孔让位 —— 数据里没有位号'
                  '（Gerber 包不带器件信息，需要 EDA 导出的四件套）')
        F.append(Finding('smt_scope', '钢网与贴装范围', 'dfm', 'info', 'place',
                         '钢网：%s；贴装：%s。两者都未查 器件高度与 3D 干涉、拼板间碰撞、'
                         '锡膏量/开孔内缩补偿（导出里没有高度、拼板和工艺补偿信息）'
                         % (st, pl),
                         None, None, '',
                         evidence=['阈值的来源见装配档案 jlc-smt 的 _source；'
                                   '钢网厚度由工厂按最小 PITCH 选，这里按档案的单一厚度折算'],
                         count=1))

    # --- 内层检查范围（板上有内层才出现） ---
    # 为什么不是"静默多查几条"，而是一条显式的 INFO：用户必须知道哪些结论出自
    # 内层、哪些没有。不然"4 层板全绿"会被误读成"内层也没问题"。
    inner = inner_layers(data)
    if inner:
        rows = ['%s %d 段走线' % (x['label'], x['segs']) for x in inner]
        # "已查/未查"直接写进 detail：md / txt / html 三种报告都只印 detail，
        # 塞进 evidence 或 where 的话总有一种报告里看不到（where 还会被加上
        # "位置 … mil" 的前后缀，变成"位置 已查 线宽/铜到板边 mil"）。
        F.append(Finding('inner_scope', '内层检查范围', 'dfm', 'info', 'inner',
                         '%d 个内层：%s。已查 线宽、铜到板边；未查 内层焊盘间距、'
                         '过孔环宽（需要内层焊盘几何，交给 EDA 的 DRC）'
                         % (len(inner), '、'.join(rows)),
                         None, None, '',
                         evidence=['内层铜按「描边算铜、不计线宽」处理，和外层同一套规则'],
                         count=len(inner)))

    # --- 铺铜检查范围（明说查了什么、没查什么） ---
    # 铺铜是面：报告里"最近铜"能不能点名到块、孔落没落在铜里，取决于数据源
    # 有没有铜皮多边形。EDA 私有导出没有，这时候必须写"未查"，不能静默少一行
    # ——否则"全绿"会被读成"铜皮也没问题"。
    psrc = _pour_src(data)
    if psrc == 'none':
        pv = ('未查 铺铜到板边、无铜孔是否落在铜里、铺铜与异网走线/焊盘/同层铺铜的间距'
              ' —— 这个数据源不导铺铜（EDA 私有导出只有焊盘/走线/过孔），'
              '要用 Gerber 包或 ODB++ 才看得到铜皮')
    elif psrc == 'empty':
        pv = '已查 铺铜：这个数据源能解析铺铜多边形，但这块板上没有铺铜区'
    else:
        negs = [p for p in pours if p['neg']]
        # 直接复用 pour_edge 已经算好的那一块：这里再 min 一遍会因为两块铺铜的
        # 距离只差浮点末位而选出**另一块**，两行报出不同的名字（实测踩过）。
        pv = ('已查 铺铜到板边（%d 块，最小 %.3f mm @ %s）、无铜孔是否落在铜里、'
              '铺铜与异网走线/焊盘/同层铺铜的间距（边到边；相接/嵌套按同一块铜，跨层不适用；负片跳过）'
              % (len(pours), pour_row[2], pour_row[1]['label']))
        if negs:
            pv += ('；含负片图元（%%LPC）%d 块，按正片近似——"孔在铜里"与间距两项对它们不查'
                   % len(negs))
    F.append(Finding('pour_scope', '铺铜检查范围', 'dfm', 'info', 'edge',
                     '%s。未查 铺铜面积对成本的影响（粗估按板框面积，不算铜重）'
                     % pv,
                     None, None, '',
                     evidence=['铺铜判据是「G36/G37 多边形 + 与它重合的描边环」：'
                               '只有填充没有描边的多边形是异形焊盘，不算铺铜'],
                     count=len(pours) if pours else 1))
    return F
