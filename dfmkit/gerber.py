# -*- coding: utf-8 -*-
"""RS-274X / Excellon 解析：让工具能直接吃 Gerber，不再绑死某家 EDA 的私有导出。

支持的子集（够做 DFM 检查，不是完整的 Gerber 实现）：
  %FSLAX46Y46*%   坐标格式（前导零省略 / 绝对坐标；小数位动态解析）
  %MOMM*% %MOIN*% 单位（英寸自动 ×25.4）
  %ADD<n><C|R|O|P>...*%      标准 aperture
  %ADD<n><宏名>,...*% + %AM   aperture 宏：按各 primitive 的包围盒求并
  D01/D02/D03     画线 / 移动 / 打点
  G01/G02/G03     直线 / 顺逆圆弧（圆弧按 10° 细分折线）
  G36/G37         region（多边形），取包围盒；数量记进 notes
  G54D<n> / D<n>  选 aperture

明确不做的（会写进 notes，不假装支持）：
  - 极性 %LPC*%（负片铜层），遇到就警告
  - 盲埋孔、阶梯槽、异形槽的精确几何
  - 网络名：Gerber 里根本没有，要靠几何连通性反推（见 nets.py）

坐标一律输出 mm，由上层转 mil。
"""
import math
import os
import re
import zipfile

# ---------------------------------------------------------------- aperture

class Aperture(object):
    """光圈：形状 + 尺寸（mm）。bbox 是相对中心的半宽半高。"""

    __slots__ = ('shape', 'w', 'h', 'bbox', 'macro')

    def __init__(self, shape, w, h, macro=None, bbox=None):
        self.shape = shape
        self.w = w
        self.h = h
        self.macro = macro
        self.bbox = bbox or (w / 2.0, h / 2.0)   # (half_w, half_h)

    def width(self):
        """画线时用的笔宽：圆形取直径，矩形/椭圆取短边。"""
        if self.shape == 'C':
            return self.w
        if self.shape == 'P':
            return self.w
        return min(self.w, self.h)


def _macro_bbox(body, args):
    """把 aperture 宏的 primitive 全部展开，求包围盒半宽半高。

    只关心"这个开窗有多大"，不关心它的精确轮廓——阻焊桥算的是边到边距离，
    bbox 已经够。宏里常见 primitive：
      1  圆       exposure, diameter, cx, cy
      2  矢量线   exposure, width, x1, y1, x2, y2, rot
      20 矢量线   exposure, width, x1, y1, x2, y2, rot
      21 中心矩形 exposure, w, h, cx, cy, rot
      4  轮廓     exposure, n, x1,y1, ..., rot
      5  多边形   exposure, vertices, cx, cy, diameter, rot
    """
    def val(tok, idx):
        """取第 idx 个参数：$1..$n 从 args 取，字面量直接转。"""
        tok = tok.strip()
        if tok.startswith('$'):
            k = int(tok[1:]) - 1
            return float(args[k]) if k < len(args) else 0.0
        # 支持 "0-$3"、"$2x2" 这类简单表达式
        m = re.match(r'^(-?[\d.]+)-(\$?\d+|\$?\d*\.?\d*)$', tok)
        if m:
            return float(m.group(1)) - val(m.group(2), 0)
        try:
            return float(tok)
        except ValueError:
            return 0.0

    xs, ys = [], []
    for stmt in body.split('*'):
        stmt = stmt.strip()
        if not stmt or stmt.startswith('0'):
            # 注释 primitive（0 ...）
            if stmt.startswith('0 '):
                continue
        parts = [p for p in stmt.split(',') if p != '']
        if len(parts) < 2:
            continue
        try:
            code = int(parts[0])
        except ValueError:
            continue
        try:
            if code == 1:                      # 圆
                d, cx, cy = val(parts[2], 0), val(parts[3], 0), val(parts[4], 0)
                r = d / 2.0
                xs += [cx - r, cx + r]
                ys += [cy - r, cy + r]
            elif code in (2, 20):              # 矢量线（带笔宽）
                w = val(parts[2], 0)
                x1, y1 = val(parts[3], 0), val(parts[4], 0)
                x2, y2 = val(parts[5], 0), val(parts[6], 0)
                r = abs(w) / 2.0
                xs += [min(x1, x2) - r, max(x1, x2) + r]
                ys += [min(y1, y2) - r, max(y1, y2) + r]
            elif code == 21:                   # 中心矩形
                w, h = val(parts[2], 0), val(parts[3], 0)
                cx, cy = val(parts[4], 0), val(parts[5], 0)
                xs += [cx - w / 2.0, cx + w / 2.0]
                ys += [cy - h / 2.0, cy + h / 2.0]
            elif code == 4:                    # 轮廓
                n = int(val(parts[2], 0))
                pts = parts[3:3 + 2 * n]
                for i in range(0, len(pts) - 1, 2):
                    xs.append(val(pts[i], 0))
                    ys.append(val(pts[i + 1], 0))
            elif code == 5:                    # 多边形
                d = val(parts[5], 0)
                cx, cy = val(parts[3], 0), val(parts[4], 0)
                r = d / 2.0
                xs += [cx - r, cx + r]
                ys += [cy - r, cy + r]
        except (IndexError, ValueError):
            continue
    if not xs or not ys:
        return None
    hw = max(abs(min(xs)), abs(max(xs)))
    hh = max(abs(min(ys)), abs(max(ys)))
    return (hw, hh)


# ---------------------------------------------------------------- Gerber

class Layer(object):
    def __init__(self):
        self.segs = []       # ((x1,y1),(x2,y2),width_mm)
        self.flashes = []    # {'x','y','w','h','shape','bbox'}
        self.regions = []    # 多边形包围盒 [(x0,y0,x1,y1)]——开窗/钢网只用到 bbox
        # 多边形的**顶点本身**。铺铜对象化要用它：只有包围盒回答不了
        # "这个无铜孔是不是落在铜里"（孔可能在 bbox 里、但落在挖空处），
        # 也量不出"铜皮离孔多远"。
        self.region_polys = []   # [[(x,y), ...], ...]（mm）
        self.lpc = 0             # 负片图元个数（>0 时"孔在铜里"不可信，见 fromgerber）
        # 铺铜多边形的顶点。嘉立创/立创导出铺铜时会做两件事：G36/G37 画填充，
        # 再用一条细线把同一圈轮廓描一遍。描边不是走线——它和填充边界重合，
        # 当成走线会得出"这块板有 8 mil 细线""铜离板边只有 0.26 mm"这种结论
        # （实测 case1：EDA 侧最细 12 mil、离边 0.381 warn，Gerber 侧变成 8 mil、0.2565 fail）。
        self.region_pts = []
        self.note = []
        self.unit_scale = 1.0

    def bbox(self):
        xs, ys = [], []
        for (a, b, w) in self.segs:
            xs += [a[0], b[0]]
            ys += [a[1], b[1]]
        for f in self.flashes:
            xs += [f['x']]
            ys += [f['y']]
        for (x0, y0, x1, y1) in self.regions:
            xs += [x0, x1]
            ys += [y0, y1]
        if not xs or not ys:
            return None
        pad = max((s[2] for s in self.segs), default=0.0) / 2.0
        return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _num(tok, scale):
    return int(tok) / scale


def parse_gerber(path):
    """解析单层 Gerber，返回 Layer。坐标 mm。"""
    txt = open(path, 'r', encoding='utf-8', errors='ignore').read()
    L = Layer()

    # --- 单位与坐标格式 ---
    scale = 1e6
    m = re.search(r'%FSLAX(\d)(\d)Y(\d)(\d)\*%', txt)
    if m:
        scale = 10.0 ** int(m.group(2))       # X 的小数位
    if '%MOIN' in txt:
        L.unit_scale = 25.4
    else:
        L.unit_scale = 1.0
    L.lpc = txt.count('%LPC')
    if L.lpc:
        L.note.append('含负片（%LPC）图元，按正片近似')

    # --- aperture 宏 ---
    macros = {}
    for m in re.finditer(r'%AM([^*%]+)\*(.*?)%', txt, re.S):
        macros[m.group(1).strip()] = m.group(2)

    # --- aperture 定义 ---
    aps = {}
    for m in re.finditer(r'%ADD(\d+)([^*%]+?)\*%', txt):
        code = int(m.group(1))
        body = m.group(2)
        if ',' in body:
            name, dims = body.split(',', 1)
        else:
            name, dims = body, ''
        vals = []
        for v in dims.split('X'):
            v = v.strip()
            try:
                vals.append(float(v))
            except ValueError:
                vals.append(0.0)
        name = name.strip()
        if name in ('C', 'R', 'O', 'P'):
            if name == 'C':
                w = h = vals[0] if vals else 0.1
            elif name == 'R':
                w, h = (vals + [0.1, 0.1])[:2]
            elif name == 'O':
                w, h = (vals + [0.1, 0.1])[:2]
            else:
                w = h = vals[0] if vals else 0.1
            aps[code] = Aperture(name, w, h)
        elif name in macros:
            bb = _macro_bbox(macros[name], vals)
            if bb is None:
                bb = (max(vals) / 2.0 if vals else 0.05, max(vals) / 2.0 if vals else 0.05)
            aps[code] = Aperture('M', bb[0] * 2, bb[1] * 2, macro=name, bbox=bb)
        else:
            # 未知宏：按第一个参数当尺寸，记一笔
            w = vals[0] if vals else 0.1
            aps[code] = Aperture('M', w, w, macro=name)
            L.note.append('未识别的 aperture 宏 %s，按 Ø%.3f 近似' % (name, w))

    # --- 逐条命令 ---
    cur = (0.0, 0.0)
    cur_ap = None
    interp = 1                # 1 直线 2 顺时针 3 逆时针
    in_region = False
    region_pts = []
    fmt = re.compile(r'^(?:G0?([123]))?'
                     r'(?:X([-\d]+))?(?:Y([-\d]+))?(?:I([-\d]+))?(?:J([-\d]+))?'
                     r'D0?([123])$')

    def finish_region():
        if len(region_pts) >= 3:
            xs = [p[0] for p in region_pts]
            ys = [p[1] for p in region_pts]
            L.regions.append((min(xs), min(ys), max(xs), max(ys)))
            # 顶点另存一份：包围盒只能回答"在不在这片范围里"，
            # 回答不了"在不在这个形状里"（bbox 内有挖空是常态）。
            L.region_polys.append(list(region_pts))
            # 顶点也留一份：有的 EDA 导出铺铜时把轮廓再用细光圈描一遍，
            # 那些描边端点就落在这些顶点上（见 Layer.region_pts 的说明）
            L.region_pts.extend(region_pts)
        del region_pts[:]

    for raw in re.split(r'[\*\n\r]+', txt):
        s = raw.strip()
        if not s or s.startswith('G04') or s.startswith('%'):
            continue
        if s == 'G36':
            in_region = True
            continue
        if s == 'G37':
            in_region = False
            finish_region()
            continue
        m = re.match(r'^(?:G54)?D(\d+)$', s)
        if m:
            code = int(m.group(1))
            if code >= 10:
                cur_ap = code
                continue
            # D01/D02/D03 不带坐标时也是操作码（先 D02 定位、再单写 D03 打点是常见写法）——
            # 不能当"选光圈 D3"吞掉；落到下面的 fmt 按"坐标省略=沿用当前点"处理。
            # 真实板验证抓到的（dktronics 单面板：铜层 0 个 flash，焊盘全丢）
        m = fmt.match(s)
        if not m:
            continue
        if m.group(1):
            interp = int(m.group(1))
        x = _num(m.group(2), scale) * L.unit_scale if m.group(2) else cur[0]
        y = _num(m.group(3), scale) * L.unit_scale if m.group(3) else cur[1]
        i = _num(m.group(4), scale) * L.unit_scale if m.group(4) else 0.0
        j = _num(m.group(5), scale) * L.unit_scale if m.group(5) else 0.0
        d = int(m.group(6))

        ap = aps.get(cur_ap)
        w = ap.width() if ap else 0.1

        if d == 2:
            cur = (x, y)
            if in_region:
                region_pts.append(cur)
        elif d == 1:
            if interp in (2, 3) and (i or j):
                cx, cy = cur[0] + i, cur[1] + j
                r = math.hypot(cur[0] - cx, cur[1] - cy)
                a0 = math.atan2(cur[1] - cy, cur[0] - cx)
                a1 = math.atan2(y - cy, x - cx)
                if interp == 3:
                    while a1 <= a0:
                        a1 += 2 * math.pi
                else:
                    while a1 >= a0:
                        a1 -= 2 * math.pi
                n = max(2, int(abs(a1 - a0) / math.radians(10)) + 1)
                px, py = cur
                for k in range(1, n + 1):
                    a = a0 + (a1 - a0) * k / n
                    qx, qy = cx + r * math.cos(a), cy + r * math.sin(a)
                    if in_region:
                        region_pts.append((qx, qy))
                    else:
                        L.segs.append(((px, py), (qx, qy), w))
                    px, py = qx, qy
            else:
                if in_region:
                    region_pts.append((x, y))
                else:
                    L.segs.append((cur, (x, y), w))
            cur = (x, y)
        elif d == 3:
            if ap:
                L.flashes.append({'x': x, 'y': y, 'w': ap.w, 'h': ap.h,
                                  'shape': ap.shape, 'bbox': ap.bbox})
            cur = (x, y)
    return L


# ---------------------------------------------------------------- Excellon

class Drill(object):
    def __init__(self):
        self.holes = []      # {'x','y','d'}；槽孔额外带 'slot'（槽长 mm）
        self.note = []


def parse_drill(path):
    """解析 Excellon 钻孔文件。槽孔用 G85（X..Y..G85X..Y..）表示，一并处理。"""
    txt = open(path, 'r', encoding='utf-8', errors='ignore').read()
    D = Drill()
    tools = {}
    cur = None
    inch = 'INCH' in txt.upper()
    unit = 25.4 if inch else 1.0
    # METRIC,LZ,0000.000000 这种写明了小数位，数值里就是 mm；否则按 μm 计
    decimal = bool(re.search(r'(METRIC|INCH),\s*[LT]Z,\s*0+\.0+', txt)) or \
        bool(re.search(r'(METRIC|INCH),\s*(0+\.0+|000\.000)', txt))
    scale = 1000.0 if not decimal else 1.0

    def conv(tok):
        if tok is None:
            return None
        v = float(tok)
        if '.' in tok or decimal:
            return v * unit
        return v / scale * unit

    for raw in re.split(r'[\n\r]+', txt):
        s = raw.strip()
        if not s or s.startswith(';'):
            continue
        m = re.match(r'^T(\d+)C([\d.]+)$', s)
        if m:
            tools[int(m.group(1))] = float(m.group(2)) * unit
            continue
        m = re.match(r'^T(\d+)$', s)
        if m:
            cur = int(m.group(1))
            continue
        # 槽孔：X..Y..G85X..Y..
        m = re.match(r'^X([-\d.]+)Y([-\d.]+)G85X([-\d.]+)Y([-\d.]+)$', s)
        if m:
            x1, y1 = conv(m.group(1)), conv(m.group(2))
            x2, y2 = conv(m.group(3)), conv(m.group(4))
            d = tools.get(cur, 0.0)
            if d > 0:
                D.holes.append({'x': (x1 + x2) / 2.0, 'y': (y1 + y2) / 2.0, 'd': d,
                                'slot': math.hypot(x2 - x1, y2 - y1) + d,
                                'angle': math.degrees(math.atan2(y2 - y1, x2 - x1))})
            continue
        m = re.match(r'^X([-\d.]+)Y([-\d.]+)$', s)
        if m:
            x, y = conv(m.group(1)), conv(m.group(2))
            d = tools.get(cur, 0.0)
            if d > 0:
                D.holes.append({'x': x, 'y': y, 'd': d})
            continue
    if not tools:
        D.note.append('钻孔文件里没找到刀具定义（T#C#），孔数据为空')
    return D


# ---------------------------------------------------------------- 包识别

# 钢网层（paste）：不是阻焊层，必须挡在 mask 匹配之前——嘉立创导出的
# Gerber_TopPasteMaskLayer.GTP 里含 "Top...Mask"，字母序又排在 TopSolderMask 前面，
# 不先挡就会被当成 top_mask：钢网开孔是焊盘原尺寸，阻焊开窗还要外扩，两者混用
# 会让阻焊桥宽度整体偏小。
# 上层与下层钢网要分开存：钢网厚度/面积比是逐面的，混成一个 'paste' 只剩一层。
_PASTE_PATTERNS = (r'\.gtp$', r'\.gbp$', r'paste')

# 层名 → 角色。不同 EDA 的命名差异很大，按关键字匹配；顺序有意义（先特例后通配）。
_ROLE_PATTERNS = (
    # 兼容 Altium/KiCad 的"词序相反"命名：Copper_Signal_Top / copper_bottom / F_Cu.gbr
    ('top_copper', (r'\.gtl$', r'toplayer', r'top.*copper', r'copper.*top', r'f[._]cu')),
    ('bot_copper', (r'\.gbl$', r'bottomlayer', r'bot.*copper', r'copper.*bot', r'b[._]cu')),
    # 内层铜：Altium 用 .G1/.G2，KiCad 用 In1.Cu，嘉立创用 InnerLayer1.GL1
    ('inner', (r'\.g[1-9]$', r'\.gl[1-9]$', r'inner ?layer', r'in\d+\.cu$')),
    ('top_mask', (r'\.gts$', r'top.*mask', r'(soldermask|mask).*top', r'f\.mask$', r'f\.soldermask$')),
    ('bot_mask', (r'\.gbs$', r'bot.*mask', r'(soldermask|mask).*bot', r'b\.mask$', r'b\.soldermask$')),
    ('top_silk', (r'\.gto$', r'top.*silk', r'(silk|legend).*top', r'f\.silks', r'f\.silkscreen')),
    ('bot_silk', (r'\.gbo$', r'bot.*silk', r'(silk|legend).*bot', r'b\.silks', r'b\.silkscreen')),
    ('outline', (r'\.gko$', r'outline', r'edge.*cuts', r'profile')),
    ('drill_via', (r'via.*\.drl$',)),
    ('drill_pth', (r'pth.*\.drl$', r'\.drl$', r'drill.*plated')),
)


def classify(name):
    low = name.lower()
    base = os.path.basename(low)
    if any(re.search(p, base) for p in _PASTE_PATTERNS):
        return 'paste'            # 钢网层：识别出来但不当阻焊层用
    if 'npth' in base:
        return 'drill_npth'
    for role, pats in _ROLE_PATTERNS:
        for p in pats:
            if re.search(p, base):
                if role == 'drill_pth' and 'npth' in base:
                    return 'drill_npth'
                return role
    return None


def _role_of_function(s):
    """把"层功能"字符串翻成角色。

    三种写法都要认：
      · X2 属性   %TF.FileFunction,Copper,L1,Top*%      （KiCad / 新版 Altium）
      · 注释      G04 Layer: TopSolderMaskLayer*         （嘉立创/立创）
      · 钻孔注释  ;TYPE=NON_PLATED / ;Layer: PTH_Through_Via （Excellon）
    内容比文件名可靠：厂里给的包常常叫 Gerber1.gbr、GBR_TOP.gbr 这类没有规律的名字。
    """
    s = s.strip().lower()
    if not s:
        return None
    if 'drawing' in s or 'document' in s or 'map' in s:
        return None                       # 钻孔图/文档层：不是真的孔或铜
    if 'via' in s and ('pth' in s or 'plated' in s or 'drill' in s):
        return 'drill_via'
    if 'npth' in s or 'non-plated' in s or 'nonplated' in s:
        return 'drill_npth'
    if 'plated' in s or 'pth' in s or 'drill' in s:
        return 'drill_pth'
    if 'paste' in s:
        return 'paste'
    if 'soldermask' in s or 'mask' in s:
        return 'top_mask' if 'top' in s or 'f.' in s else 'bot_mask'
    if 'silk' in s or 'legend' in s:
        return 'top_silk' if 'top' in s or 'f.' in s else 'bot_silk'
    if 'outline' in s or 'profile' in s or 'edge' in s:
        return 'outline'
    if 'copper' in s or 'layer' in s or re.search(r'\.cu$', s):
        if 'top' in s or ',l1,' in s:
            return 'top_copper'
        if 'bot' in s:
            return ('bot_copper' if re.search(r'(,l2,|bottomlayer|bottom)', s)
                    else 'top_copper')
        m = re.search(r',l(\d+),inr', s)
        if m or 'inner' in s or 'inr' in s:
            return 'inner'
    return None


def sniff_text(head):
    """从头几 KB 文本判断层功能。判不出来返回 None，由文件名兜底。"""
    cands = []
    for pat in (r'%TF\.FileFunction,([^*%]+)\*%',        # X2（新 Altium / KiCad 7+）：最权威
                r'TF\.FileFunction,([^*\r\n]+)\*',       # X2（KiCad 6：G04 #@! TF.FileFunction,...*）
                r'G04\s+Layer:\s*([^*\r\n]+)',           # 嘉立创 / 立创注释
                r';\s*Layer\s*[:=]\s*([^\r\n;]+)',       # Excellon 的 ;Layer:
                r';\s*TYPE\s*[:=]\s*([^\r\n;]+)'):       # Excellon 的 ;TYPE=
        m = re.search(pat, head, re.I)
        if m:
            cands.append(m.group(1))
    for s in cands:
        r = _role_of_function(s)
        if r:
            return r
    return None


def sniff(path):
    """读文件头判断这层是什么。判不出来返回 None，由文件名兜底。"""
    try:
        with open(path, 'rb') as f:
            return sniff_text(f.read(4096).decode('utf-8', 'replace'))
    except (OSError, UnicodeError):
        return None


def read_package(path):
    """读一个 Gerber 包：目录或 zip。返回 {role: 文件路径}（zip 会先解到临时目录）。"""
    import tempfile
    import shutil
    tmp = None
    if os.path.isdir(path):
        files = [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs]
        # 很常见的一种情况：用户把厂里给的 zip 下载下来，外面又套了一层文件夹。
        # 目录里没有顶层铜、但恰好有一个 zip，就把它当包接着读。
        if not any(classify(f) == 'top_copper' for f in files):
            zs = sorted(f for f in files if f.lower().endswith('.zip'))
            if len(zs) == 1:
                return read_package(zs[0])
    elif zipfile.is_zipfile(path):
        import atexit
        tmp = tempfile.mkdtemp(prefix='gerber_')
        # 进程退出时清掉：包里解出来的文件在分析期间还要用（丝印），不能当场删
        atexit.register(shutil.rmtree, tmp, True)
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith('/'):
                    continue
                safe = os.path.basename(n)          # 只取文件名，挡掉路径穿越
                if not safe:
                    continue
                with open(os.path.join(tmp, safe), 'wb') as f:
                    f.write(z.read(n))
        files = [os.path.join(tmp, f) for f in os.listdir(tmp)]
    else:
        files = [path]
    roles = {}
    inners = []
    for f in files:
        r = os.path.basename(f).lower()
        if r.endswith(('.zip', '.txt', '.md', '.json', '.pdf', '.gbrjob')):
            continue                      # 说明文件/工程描述，不是层
        r = sniff(f)                      # 先看文件头：名字最不可靠
        cf = classify(f)
        if r in (None, 'drill_pth') and cf == 'drill_via':
            # Excellon 里"过孔孔"和"插件孔"可能都只写 ;TYPE=PLATED，内容分不出来，
            # 这时以文件名为准（PTH_Through_Via / via.drl）
            r = 'drill_via'
        if r is None:
            r = cf
        if r == 'inner':
            inners.append(f)              # 内层铜：单独排队，按层序编号
            continue
        if r == 'paste':
            # 上下钢网分开存（.GTP / .GBP）；只有一层的包也照此归类
            side = 'paste_bot' if os.path.splitext(f)[1].lower() in ('.gbp',) else 'paste_top'
            roles.setdefault(side, f)
            continue
        if r and r not in roles:
            roles[r] = f
    # 内层顺序按文件名排（InnerLayer1/2、In1.Cu/In2.Cu、.G1/.G2 字母序都对）；
    # 排不出来也无所谓——编号只是给人看的
    roles['_inners'] = sorted(inners, key=lambda p: os.path.basename(p).lower())
    roles['_tmp'] = tmp
    roles['_inner'] = len(inners)
    return roles


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print('usage: python -m dfmkit.gerber <file.gtl | 包目录 | 包.zip>')
        sys.exit(1)
    target = sys.argv[1]
    if os.path.isdir(target) or zipfile.is_zipfile(target):
        roles = read_package(target)
        print('识别到的层：')
        for k, v in sorted(roles.items()):
            if k.startswith('_') or v is None:
                continue
            note = '   ← 钢网层，钢网开孔规则用它（不是阻焊层）' \
                if k.startswith('paste') else ''
            print('  %-12s %s%s' % (k, os.path.basename(v), note))
        for i, p in enumerate(roles.get('_inners') or []):
            print('  %-12s %s' % ('内层%d' % (i + 1), os.path.basename(p)))
        print()
        for k, v in sorted(roles.items()):
            if k.startswith('_') or v is None:
                continue
            if k.startswith('drill'):
                D = parse_drill(v)
                ds = sorted(set(round(h['d'], 3) for h in D.holes))
                print('%-12s 孔 %d 个，刀径 %s' % (k, len(D.holes), ds[:6]))
            else:
                L = parse_gerber(v)
                print('%-12s 段 %d  flash %d  region %d  bbox %s'
                      % (k, len(L.segs), len(L.flashes), len(L.regions),
                         None if not L.bbox() else tuple(round(x, 2) for x in L.bbox())))
    else:
        L = parse_gerber(target)
        print('segs %d  flashes %d  regions %d  bbox %s'
              % (len(L.segs), len(L.flashes), len(L.regions), L.bbox()))
        for n in L.note:
            print('note:', n)
