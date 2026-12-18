# -*- coding: utf-8 -*-
"""从 Gerber/钻孔包组装出 dfm.run() 需要的数据结构。

为什么要有这一层：现有工具只吃 EasyEDA 的私有导出（board_final.json 等四件套），
等于绑死一家 EDA。Gerber + Excellon 是所有 EDA 都能出的通用格式，能读它就等于
"任何工具画的板子都能查"。

三个必须自己补的东西（Gerber 里没有）：
  1. 焊盘/过孔/插件孔的区分 —— 靠"铜层 flash 位置"与"钻孔位置"匹配；
     有孔且在过孔文件里 → 过孔；有孔在插件文件里 → 插件焊盘；
     有孔在非金属文件里 → 无铜孔；没孔 → 贴片焊盘。
  2. 阻焊开窗尺寸 —— 靠 GTS/GBS 的 flash 与焊盘中心匹配，反推开窗扩展量。
  3. **网络名** —— Gerber 根本没有。不重建的话 pad_trace 会把同一根线上的焊盘
     全判成间距违规（因为无法"同网跳过"）。这里用几何连通性做并查集：
     走线端点在焊盘内 → 同网；两走线端点重合 → 同网；过孔连接上下层。

已知近似（会写进 notes，不假装精确）：
  - 圆弧按 10° 细分折线
  - aperture 宏按包围盒近似（圆角矩形的圆角不单独算）
  - region（铺铜多边形）只记数量，不参与间距计算
  - 网络靠几何推断，两个不同网络恰好接触时会被误并
"""
import math
import os

from . import geom, gerber

MM2MIL = 1.0 / geom.MIL          # mm → mil

# 孔位匹配容差（mm）：浮点累积误差 + 导出时的四舍五入
TOL_MM = 0.05


def _dims_mil(w_mm, h_mm):
    return w_mm * MM2MIL, h_mm * MM2MIL


def _shape_of(f):
    """Gerber aperture → 内部 pad 形态（尺寸 mil）。"""
    w, h = _dims_mil(f['w'], f['h'])
    if f['shape'] == 'C':
        return ['ELLIPSE', w, h]
    if f['shape'] == 'R':
        return ['RECT', w, h]
    if f['shape'] == 'O':
        return ['OVAL', w, h]
    # 宏：按包围盒当矩形，标注在 evidence 里
    return ['RECT', w, h]


def _near(holes, x, y, used):
    """在孔表里找与 (x,y) 重合且未被占用的孔（mm）。"""
    for i, h in enumerate(holes):
        if i in used:
            continue
        if abs(h['x'] - x) <= TOL_MM and abs(h['y'] - y) <= TOL_MM:
            used.add(i)
            return h
    return None


class _NetBuilder(object):
    """并查集：用几何接触关系把焊盘和走线分成网络组。"""

    def __init__(self):
        self.parent = {}

    def find(self, a):
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _build_nets(pads, vias, lines, pours=None):
    """返回 {键: 'N<组号>'}。

    接触判定用毫米级容差：端点距焊盘中心在 pad 半尺寸内即视为连通。
    这是 PCB 里"铜连在一起就是同网"的逆命题，工程上足够用。

    **必须带层判定。** 早年只看 XY，结果顶层走线和底层走线端点撞在同一个坐标
    就算连通，一条顶层的 VBUS 线和一条底层的 GND 线在同一个换层位置"接上"，
    并查集把 VBUS / GND / CC1 / VBAT / THR / DIS 全并成一组（51 个焊盘 / 101 个）。
    组太大又触发 weak_nets 兜底，同网过滤失效，pad_trace 报出 1.6 mil 的假违规。
    层不同就是不同的铜，除非中间有一个通孔（layer=12 的焊盘或过孔）。
    """
    nb = _NetBuilder()
    nodes = []
    for i, p in enumerate(pads):
        nodes.append(('p', i))
    for i, v in enumerate(vias):
        nodes.append(('v', i))
    for i, l in enumerate(lines):
        nodes.append(('l', i))

    def pad_hit(px, py, x, y, hw, hh, rot=0.0):
        a = math.radians(rot or 0.0)
        ca, sa = math.cos(-a), math.sin(-a)
        dx, dy = px - x, py - y
        lx, ly = dx * ca - dy * sa, dx * sa + dy * ca
        return abs(lx) <= hw + 1e-6 and abs(ly) <= hh + 1e-6

    # 焊盘/过孔：第 8 位是所在层（12 = 双面通孔，1/2 = 单面）
    items = []
    for i, p in enumerate(pads):
        w, h = geom.pad_dims(p)
        items.append(('p', i, p['x'], p['y'], w / 2.0, h / 2.0, p.get('rot'),
                      p.get('layer') or 12))
    for i, v in enumerate(vias):
        r = v['d'] / 2.0
        items.append(('v', i, v['x'], v['y'], r, r, 0, 12))

    # 走线端点落进哪个焊盘（同层才算）
    for i, l in enumerate(lines):
        a, b, w, lay, net = l
        for tag, idx, x, y, hw, hh, rot, pl in items:
            if pl != 12 and pl != lay:
                continue
            for pt in (a, b):
                if pad_hit(pt[0], pt[1], x, y, hw, hh, rot):
                    nb.union(('l', i), (tag, idx))
    # 端点重合的走线。网格粒度必须细：用 5 mil 会把"擦肩而过"的两条不同网络
    # 并成一组，最后整块板并成一个网络，同网过滤把真实违规一起跳掉。
    # 网格也要带层：不同层的端点重合 ≠ 连通（缺了这条，实测整块板并成一组）。
    bucket = {}
    for i, l in enumerate(lines):
        for pt in (l[0], l[1]):
            k = (round(pt[0]), round(pt[1]), l[3])    # 1 mil 格 + 层
            bucket.setdefault(k, []).append(('l', i, pt))
    for k, lst in bucket.items():
        if len(lst) < 2:
            continue
        first = lst[0]
        for other in lst[1:]:
            if (abs(first[2][0] - other[2][0]) <= 0.01 and
                    abs(first[2][1] - other[2][1]) <= 0.01):
                nb.union((first[0], first[1]), (other[0], other[1]))

    # ---- 经铺铜连通：与同一块铜皮相触的线/焊盘/过孔并成一组（按多边形接触反推） ----
    # 上面两条（端点落进焊盘 / 端点重合）都要求端点直接相接；但**经铺铜连通的铜**
    # 端点从不相接：走线端点在 anti-pad 里，只压在铜皮上；焊盘只靠辐条连进铜皮。
    # 实测 case1 的 101 个焊盘被拆成 55 组（同一块板 EDA 真网只有 26 个）；底层那块
    # 1003 mm² 铺铜同时贴着 N7(6) / N54(2) / N55(1) / N87(1) 四组走线——它们本来就是
    # 同一个网的铜。不并进来，pad_trace 的"同网跳过"认得的是四个假网络，
    # 同网走线离同网焊盘近一点就会被报成"焊盘到线边"。
    # 判据：线段/焊盘与铜皮多边形距离为 0（相触、穿过，或落在铜里）。
    # 负片铺铜（%LPC）不参与：那是"挖空"，几何上"相触"的是洞不是铜。
    # 跨层不算（铜皮只在它自己那层连铜）。
    if pours:
        from .dfm import _EdgeIndex      # 迟导入：dfm 不反向依赖 fromgerber
        for k, p in enumerate(pours):
            if p.get('neg'):
                continue
            lay = p.get('lay')
            idx = _EdgeIndex(p['poly'])
            tag = ('pour', k)
            for i, l in enumerate(lines):
                if l[3] != lay:
                    continue
                d = idx.seg_gap(l[0], l[1], 1.0)
                if d is not None and d <= 1e-9:
                    nb.union(tag, ('l', i))
            for i, q in enumerate(pads):
                ql = q.get('layer') or 12
                if ql != 12 and ql != lay:
                    continue
                d = idx.pad_gap(q, 1.0)
                if d is not None and d <= 1e-9:
                    nb.union(tag, ('p', i))
            for i, v in enumerate(vias):
                d = idx.pad_gap({'x': v['x'], 'y': v['y'], 'rot': 0,
                                 'pad': ['ELLIPSE', v['d'], v['d'], 0]}, 1.0)
                if d is not None and d <= 1e-9:
                    nb.union(tag, ('v', i))

    # 同位置的 pad 与 via 视为连通（过孔打在焊盘上），容差 0.5 mil。
    # 两个单面焊盘贴在同一坐标但一上一下（双面贴装）不算连通——只有通孔才算。
    pos = {}
    for tag, idx, x, y, hw, hh, rot, pl in items:
        k = (round(x * 2), round(y * 2))
        pos.setdefault(k, []).append((tag, idx, pl))
    for k, lst in pos.items():
        first = lst[0]
        for other in lst[1:]:
            if first[2] != 12 and other[2] != 12 and first[2] != other[2]:
                continue
            nb.union(first[:2], other[:2])

    groups = {}
    out = {}
    for tag, idx in nodes:
        root = nb.find((tag, idx))
        if root not in groups:
            groups[root] = 'N%d' % (len(groups) + 1)
        out[(tag, idx)] = groups[root]
    return out


def _load_optional(path, fn):
    """读 Gerber 包同级的可选设计约束 JSON（electrical.json / heights.json）。

    与 EDA 私有导出同一口径：`cli.load_data()` 从几何目录读，Gerber 链也得能从
    「板目录 / 板 zip / 目录里套的唯一 zip」读——否则 `--gerber` 永远写"未查载流/限高"，
    即使用户把 JSON 放在板包旁边也没用。
    """
    import json as _json
    import zipfile as _zip
    if os.path.isdir(path):
        fp = os.path.join(path, fn)
        if os.path.exists(fp):
            with open(fp, encoding='utf-8') as f:
                return _json.load(f)
        zs = sorted(f for f in os.listdir(path) if f.lower().endswith('.zip'))
        if len(zs) != 1:
            return None
        path = os.path.join(path, zs[0])     # 与 gerber.read_package 的"目录套一层 zip"兜底一致
    if _zip.is_zipfile(path):
        with _zip.ZipFile(path) as z:
            for nm in z.namelist():
                if not nm.endswith('/') and os.path.basename(nm).lower() == fn:
                    return _json.loads(z.read(nm).decode('utf-8'))
    return None


def load_package(path, use_bottom=True):
    """读 Gerber 包（zip 或目录），返回 (data, notes)。

    data 与 dfmkit.cli.load_data() 同构：{pads, vias, lines, out, outline, silk_mm}
    """
    roles = gerber.read_package(path)
    notes = []
    if 'top_copper' not in roles and 'bot_copper' not in roles:
        raise ValueError('包里没找到铜层（.GTL/.GBL / F_Cu/B_Cu）—— 至少要有铜层才能检查')
    # 单面板（只有底层铜、没有顶层铜）：真实开源板验证里遇到的（dktronics 键盘）
    # 以前一律按"缺顶层铜"拒收。这里把底层当主层处理，并在 notes 里写明口径。
    single_bottom = 'top_copper' not in roles
    prim_lay = 2 if single_bottom else 1
    prim = roles.get('top_copper') or roles['bot_copper']
    if single_bottom:
        notes.append('单面板（仅底层铜、无顶层铜）：焊盘/走线/开窗按底层处理；顶层铜相关判定不适用')

    # ---- 板框 ----
    out_mm = None
    if 'outline' in roles:
        L = gerber.parse_gerber(roles['outline'])
        pts = [p for s in L.segs for p in s[:2]]
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            out_mm = (min(xs), min(ys), max(xs), max(ys))
    if out_mm is None:
        notes.append('包里没有板框层（.GKO），板边相关规则（edge_copper）无法检查')
        L = gerber.parse_gerber(prim)
        bb = L.bbox()
        out_mm = bb if bb else (0.0, 0.0, 0.0, 0.0)

    # ---- 钻孔 ----
    via_h = gerber.parse_drill(roles['drill_via']).holes if 'drill_via' in roles else []
    pth_h = gerber.parse_drill(roles['drill_pth']).holes if 'drill_pth' in roles else []
    npth_h = gerber.parse_drill(roles['drill_npth']).holes if 'drill_npth' in roles else []
    if not via_h and not pth_h:
        notes.append('包里没有钻孔文件（.DRL），过孔/插件孔相关规则无法检查')
    # 内层的"查了什么/没查什么"在解析完内层之后统一写进 notes（见下），
    # 这里不再单独留一句"只检查外层"——那样会和实际行为对不上。

    # 过孔文件与 PTH 文件常常重复收录同一批过孔，按位置+直径去重；
    # 槽孔（G85）单独拎出来，别混进圆形孔里去匹配
    used_via = set()
    rest_pth = []
    slot_h = []
    for h in pth_h:
        hit = _near(via_h, h['x'], h['y'], used_via)
        if hit is not None:
            continue
        if h.get('slot'):
            slot_h.append(h)
        else:
            rest_pth.append(h)

    # ---- 顶层铜（单面板时主层 = 底层铜）----
    top = gerber.parse_gerber(prim)
    pours = []
    for n in top.note:
        notes.append('顶层铜：' + n)

    # ---- 阻焊开窗 ----
    # 开窗有两种画法：flash（圆/矩形/宏）和 region（G36/G37 多边形）。
    # 早期只取了 flash，结果一半焊盘匹配不到开窗、退回默认 2 mil 近似，
    # 阻焊桥直接算出负值。region 取包围盒即可——算桥宽只需要边到边距离。
    opens = []
    _mask_role = 'top_mask' if 'top_mask' in roles else ('bot_mask' if single_bottom and 'bot_mask' in roles else None)
    if _mask_role:
        m = gerber.parse_gerber(roles[_mask_role])
        for f in m.flashes:
            opens.append({'x': f['x'], 'y': f['y'], 'w': f['w'], 'h': f['h']})
        for (x0, y0, x1, y1) in m.regions:
            opens.append({'x': (x0 + x1) / 2.0, 'y': (y0 + y1) / 2.0,
                          'w': x1 - x0, 'h': y1 - y0})
    else:
        notes.append('包里没有顶层阻焊（.GTS），阻焊桥按板级默认 2 mil 开窗近似')

    # ---- flash 分类：过孔 / 插件 / 无铜 / 贴片 ----
    # 关键细节：同一个过孔位置上常有两个 flash——过孔环（小）和压在它上面的贴片焊盘（大），
    # 比如散热焊盘打满过孔。所以按孔位分组：最小的那个当环，其余的当焊盘。
    # 不去重的话，52 个过孔会被数成 71 个，焊盘数就少了 19 个。
    by_via = {}
    for f in top.flashes:
        key = None
        for i, h in enumerate(via_h):
            if abs(h['x'] - f['x']) <= TOL_MM and abs(h['y'] - f['y']) <= TOL_MM:
                key = i
                break
        by_via.setdefault(key, []).append(f)

    pads, vias = [], []
    used_pth, used_npth, used_slot = set(), set(), set()
    macro_hits = 0

    for key, group in by_via.items():
        if key is not None:
            group = sorted(group, key=lambda f: f['w'] * f['h'])
            ring = group[0]                       # 最小的 = 过孔环
            h = via_h[key]
            vias.append({'x': ring['x'] * MM2MIL, 'y': ring['y'] * MM2MIL,
                         'd': ring['w'] * MM2MIL, 'hole': h['d'] * MM2MIL, 'net': ''})
            rest = group[1:]                       # 压在过孔上的贴片焊盘
            for f in rest:
                if f['shape'] == 'M':
                    macro_hits += 1
                pads.append({'x': f['x'] * MM2MIL, 'y': f['y'] * MM2MIL,
                             'pad': _shape_of(f), 'hole': None, 'metal': True,
                             'rot': 0, 'layer': 12, 'net': '',
                             'num': 'P%d' % len(pads), 'd': ''})
            continue

        for f in group:
            x, y = f['x'], f['y']
            if f['shape'] == 'M':
                macro_hits += 1
            # 槽孔：DRL 里是 G85，按中点匹配
            sh = _near(slot_h, x, y, used_slot)
            if sh is not None:
                # rot 必须是 0：Gerber 的 aperture 尺寸已经含了朝向
                # （SW1 的槽孔焊盘在 Gerber 里是 O,2.0X3.0 即 78.7×118.1 竖着，
                #  而 JSON 里是 118.1×78.7 + rot=-90 再转一次，两者等价）。
                # 曾经把槽孔角度当成焊盘 rot 继承过来，等于转了两次，
                # 焊盘横竖反了，阻焊桥直接算成负值。
                pads.append({'x': x * MM2MIL, 'y': y * MM2MIL,
                             'pad': _shape_of(f),
                             'hole': ['SLOT', sh['d'] * MM2MIL, sh['slot'] * MM2MIL],
                             'metal': True, 'rot': 0, 'layer': prim_lay,
                             'net': '', 'num': 'P%d' % len(pads), 'd': ''})
                continue
            ph = _near(rest_pth, x, y, used_pth)
            if ph is not None:
                pads.append({'x': x * MM2MIL, 'y': y * MM2MIL,
                             'pad': _shape_of(f), 'hole': ['ROUND', ph['d'] * MM2MIL],
                             'metal': True, 'rot': 0, 'layer': prim_lay, 'net': '',
                             'num': 'P%d' % len(pads), 'd': ''})
                continue
            nh = _near(npth_h, x, y, used_npth)
            pads.append({'x': x * MM2MIL, 'y': y * MM2MIL,
                         'pad': _shape_of(f),
                         'hole': ['ROUND', nh['d'] * MM2MIL] if nh else None,
                         'metal': nh is None, 'rot': 0, 'layer': prim_lay, 'net': '',
                         'num': 'P%d' % len(pads), 'd': ''})

    if macro_hits:
        notes.append('顶层铜有 %d 个 aperture 宏焊盘，尺寸按包围盒近似' % macro_hits)

    # ---- 走线 ----
    lines, pour = _collect_lines(top, prim_lay)
    pours += _build_pours(top, prim_lay, pour)
    if pour:
        notes.append('顶层铜有 %d 段是铺铜轮廓描边：算间距时算铜，但不计入"最细线宽"'
                     % len(pour))
    if use_bottom and 'bot_copper' in roles and not single_bottom:
        bot = gerber.parse_gerber(roles['bot_copper'])
        if bot.regions:
            # 以前这里写的是"已跳过"：那时铺铜没有身份，只能丢掉多边形、留描边。
            # 现在它升成了对象（_build_pours），这几个区域一条都不会丢。
            notes.append('底层铜含 %d 个铺铜区（region），已升成铺铜对象'
                         % len(bot.regions))
        bl, bp = _collect_lines(bot, 2)
        lines += bl
        pour += bp
        pours += _build_pours(bot, 2, bp)
        if bp:
            notes.append('底层铜有 %d 段是铺铜轮廓描边：算间距时算铜，但不计入"最细线宽"'
                         % len(bp))
        # 只在底层出现的贴片焊盘也要收进来（单面贴 + 双面贴的板子）
        top_pos = set((round(f['x'] / 0.05), round(f['y'] / 0.05)) for f in top.flashes)
        extra = 0
        for f in bot.flashes:
            k = (round(f['x'] / 0.05), round(f['y'] / 0.05))
            if k in top_pos:
                continue
            if _near(via_h, f['x'], f['y'], set()) is not None:
                continue
            pads.append({'x': f['x'] * MM2MIL, 'y': f['y'] * MM2MIL,
                         'pad': _shape_of(f), 'hole': None, 'metal': True,
                         'rot': 0, 'layer': 2, 'net': '',
                         'num': 'B%d' % extra, 'd': ''})
            extra += 1
        if extra:
            notes.append('底层另有 %d 个贴片焊盘，已计入' % extra)

    # ---- 内层铜 ----
    # 内层只做"跟焊盘无关"的两件事：线宽、铜到板边（还有铺铜量）。原因是内层
    # 焊盘/过孔环的几何我们没有可靠来源——Gerber 内层上的 flash 是过孔环，
    # 但环宽是否达标取决于设计意图（有些是 anti-pad）。所以内层间距交给 EDA 的 DRC，
    # 报告里用一条 INFO 明确写出"查了什么、没查什么"，不假装全查过。
    inner_meta = []
    for i, p in enumerate(roles.get('_inners') or []):
        lay = 3 + i
        L = gerber.parse_gerber(p)
        il, ip = _collect_lines(L, lay)
        lines += il
        pour += ip
        pours += _build_pours(L, lay, ip)
        inner_meta.append({'label': '内层%d' % (i + 1),
                           'name': os.path.basename(p),
                           'lay': lay,
                           'segs': len(il),
                           'pours': len(ip),
                           'regions': len(L.regions)})
        notes.append('内层%d（%s）：走线 %d 段%s；参与 线宽 / 铜到板边 检查'
                     % (i + 1, os.path.basename(p), len(il),
                        '，铺铜描边 %d 段（算铜，不计线宽）' % len(ip) if ip else ''))

    # ---- 钢网层（GTP/GBP）----
    # 钢网开孔 = 阻焊开窗以外另一件事：阻焊开窗是"别让绿油盖住焊盘"（通常比焊盘大），
    # 钢网开孔是"锡膏印多少"（通常和焊盘 1:1，细间距还会缩）。两者混用会把阻焊桥
    # 算错、也判不了面积比，所以按面单独收，flash 与 region 都算开孔。
    paste = {'top': [], 'bot': [], 'label': ''}
    for side in ('top', 'bot'):
        p = roles.get('paste_' + side)
        if not p:
            continue
        P = gerber.parse_gerber(p)
        ops = paste[side]
        for f in P.flashes:
            ops.append({'x': f['x'] * MM2MIL, 'y': f['y'] * MM2MIL,
                        'w': f['w'] * MM2MIL, 'h': f['h'] * MM2MIL})
        for (x0, y0, x1, y1) in P.regions:
            ops.append({'x': (x0 + x1) / 2.0 * MM2MIL, 'y': (y0 + y1) / 2.0 * MM2MIL,
                        'w': (x1 - x0) * MM2MIL, 'h': (y1 - y0) * MM2MIL})
        paste.setdefault('src', {})[side] = os.path.basename(p)
    if not paste['top'] and not paste['bot']:
        notes.append('包里没有钢网层（.GTP/.GBP）：钢网面积比/宽厚比未检查'
                     '（若要查，导出时勾上 Paste Mask 层）')
    elif not paste['top']:
        notes.append('包里只有底层钢网（.GBP）：顶层钢网开孔未检查')
    elif paste['bot']:
        notes.append('钢网上下两层都收到（顶层 %d / 底层 %d 个开口），面积比按各自面判'
                     % (len(paste['top']), len(paste['bot'])))

    # ---- 开窗扩展量 ----
    # 一个开窗只认一个焊盘（就近匹配），否则密集区一个大开窗会被好几个焊盘共用。
    #
    # 这里有个跨格式的坑：同样叫"阻焊层"，不同工具的画法不一样——
    #   · 有的把开窗画成"焊盘 + 扩展量"（开窗比铜焊盘大，能直接反推 exp）
    #   · 有的把开窗画成"和焊盘一样大"（扩展量根本没体现在 Gerber 里）
    # 后者如果照实算 exp=0，桥宽会偏大最多 4 mil，属于"把问题算没了"的方向，
    # 比误报更危险。所以先看全体焊盘的中位扩展量：接近 0 就判定该包未含扩展，
    # 统一按板级默认值补上，并在 notes 里说清楚。
    exp_default = 2.0
    used_open = set()
    raw_exp = []
    matched = 0
    for p in pads:
        w, h = geom.pad_dims(p)
        best, bestd, bi = None, 9e9, -1
        for i, o in enumerate(opens):
            if i in used_open:
                continue
            dx = abs(o['x'] * MM2MIL - p['x'])
            dy = abs(o['y'] * MM2MIL - p['y'])
            if dx <= 3.0 and dy <= 3.0 and dx + dy < bestd:
                best, bestd, bi = o, dx + dy, i
        if best is not None:
            used_open.add(bi)
            matched += 1
            ow, oh = _dims_mil(best['w'], best['h'])
            ex = max((ow - w) / 2.0, 0.0)
            raw_exp.append(ex)
            p['exp'] = {'topSolderMask': ex, 'bottomSolderMask': ex}
        else:
            p['exp'] = {'topSolderMask': exp_default, 'bottomSolderMask': exp_default}
        p['exp_mil'] = p['exp']['topSolderMask']

    if matched:
        med = sorted(raw_exp)[len(raw_exp) // 2] if raw_exp else 0.0
        if med < 0.5:
            for p in pads:
                if abs(p['exp_mil']) < 0.5:
                    p['exp'] = {'topSolderMask': exp_default, 'bottomSolderMask': exp_default}
                    p['exp_mil'] = exp_default
            notes.append('该包的阻焊层未含开窗扩展（开窗与焊盘等大），'
                         '按板级默认 %.0f mil 计算——阻焊桥结果是保守估计' % exp_default)
        if matched < len(pads):
            notes.append('阻焊层只有 %d 个开窗对得上 %d 个焊盘，其余按默认 %.0f mil 近似'
                         % (matched, len(pads), exp_default))

    # ---- 网络重建 ----
    nets = _build_nets(pads, vias, lines, pours)
    for i, p in enumerate(pads):
        p['net'] = nets.get(('p', i), '')
    for i, v in enumerate(vias):
        v['net'] = nets.get(('v', i), '')
    lines = [(l[0], l[1], l[2], l[3], nets.get(('l', i), ''))
             for i, l in enumerate(lines)]

    for p in pads:
        geom.normalize_pad(p)

    data = {
        'pads': pads,
        'vias': vias,
        'lines': lines,
        'out': (out_mm[0] * MM2MIL, out_mm[1] * MM2MIL,
                out_mm[2] * MM2MIL, out_mm[3] * MM2MIL),
        'outline': [],
        'dropped_vias': 0,
        'source': 'gerber',
        # 铺铜轮廓描边（闭合环）。是铜，但不是走线：只用来把描边排除在"最细线宽"之外
        'pour_segs': pour,
        # 铺铜区对象：{'poly','bbox','w','lay','area','segs','neg','label'}
        # 一块铜皮的**身份**。只有它才能回答"无铜孔是在铜里还是在铜外""最近那块铜是哪块"
        'pours': pours,
        # 内层清单（每层：label/name/lay/segs/pours）。规则层据此报"内层检查范围"
        'inner': inner_meta,
        # 钢网开口（每面一份，flash + region 包围盒，坐标 mil）。没有钢网层时两面都空
        'paste': paste,
        # 包里自带的顶层丝印，调用方不用再去猜文件名（zip 包在临时目录里）
        'silk_path': roles.get('top_silk'),
    }
    # 可选设计约束：Gerber 目录 / zip 里放了 electrical.json / heights.json 就一起带上
    # （EDA/嘉立创导出路径由 cli.load_data 读同一组文件名，口径一致）
    for key, fn in (('electrical', 'electrical.json'), ('heights', 'heights.json')):
        if key not in data:
            val = _load_optional(path, fn)
            if val is not None:
                data[key] = val
    return data, notes


def _poly_area(poly):
    """多边形面积（输入什么单位就输出什么单位的平方）。鞋带公式。"""
    a = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


def _build_pours(layer, lay_id, pour_segs):
    """把一个铜层上的 G36/G37 多边形升成「铺铜区」对象。

    为什么要有这一步：以前铺铜只是"一堆描边线段 + 几个包围盒"。线段能回答
    "铜离板边多远"（所以那些数字一直是对的），但回答不了两个问题：
      · 这个无铜孔是**落在铜里**、还是仅仅离边界近？——孔在包围盒里但落在挖空
        处是常态，只有多边形才能判；
      · 报告里的"最近铜"到底是哪块铜皮？——线段没有身份，只能说"走线 (12,405)"。
    升级之后，条目能指名"铺铜区 #2（顶层，6.0×5.8 mm）"，图上也能画出来。

    判定"这是铺铜"的判据是：**有与它重合的描边环**（`_split_pour` 认出来的
    闭合环，逐端点度数为 2）。只有填充没有描边的多边形是"多边形焊盘"，不是铺铜，
    不能给它安一条"铺铜到板边"的条目——那样会把每个异形焊盘都算成铜皮。

    描边按"落在哪个最小区域里"分配：铺铜包围盒互相嵌套是常态（大 GND 皮包住
    几块小铜），只按"在包围盒内"分会让大皮把别人的描边全吃掉。
    """
    if not layer.region_polys or not pour_segs:
        return []
    polys = [[(p[0] * MM2MIL, p[1] * MM2MIL) for p in poly] for poly in layer.region_polys]
    bbs = []
    for poly in polys:
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        bbs.append((min(xs), min(ys), max(xs), max(ys)))
    order = sorted(range(len(polys)), key=lambda i: (bbs[i][2] - bbs[i][0]) * (bbs[i][3] - bbs[i][1]))
    mine = dict((i, []) for i in order)
    tol = 2.0                      # mil
    for s in pour_segs:
        for i in order:            # 小区域优先：嵌套时描边归最里面那块
            x0, y0, x1, y1 = bbs[i]
            if all(x0 - tol <= p[0] <= x1 + tol and y0 - tol <= p[1] <= y1 + tol
                   for p in s[:2]):
                mine[i].append(s)
                break
    out = []
    for i in order:
        if not mine[i]:
            continue               # 只有填充、没有描边的多边形：多边形焊盘，不是铺铜
        w = max(s[2] for s in mine[i])
        x0, y0, x1, y1 = bbs[i]
        area = _poly_area([(p[0] * geom.MIL, p[1] * geom.MIL) for p in polys[i]])
        out.append({
            'poly': polys[i],              # mil，闭合与否都接受（按环处理）
            'bbox': bbs[i],
            'w': w,                        # 描边笔宽 mil：铜边界 = 中心线外扩 w/2
            'lay': lay_id,
            'area': area,                  # mm²
            'segs': len(mine[i]),
            # 负片图元（%LPC）存在时，"孔落在铜里"不可信——按正片近似会把挖空处
            # 也当成铜。这个标记一路带到规则层，让那条判定改为"不查"
            'neg': bool(getattr(layer, 'lpc', 0)),
        })
    for k, p in enumerate(out):
        p['label'] = '%s #%d（%s，%.1f mm²）' % ('铺铜区', k + 1, _lay_name(lay_id), p['area'])
    return out


def _lay_name(n):
    return '顶层' if n == 1 else ('底层' if n == 2 else '内层%d' % (n - 2))


def _split_pour(segs, regions, tol=0.05):
    """把"铺铜轮廓描边"从走线里分出来，返回 (走线段, 铺铜描边段)。

    嘉立创/立创导出铺铜时会画两遍：G36/G37 画填充，再用一条细线（本例 8 mil）
    沿同一圈轮廓描一遍。描边**还是铜**——算间距、算铜到板边时必须算进去，
    否则会漏报铺铜压无铜孔这种真问题。但它**不是走线**：那条 8 mil 是导出用的
    笔宽，不是设计线宽，拿去当"最细线宽"会得出"这块板有 8 mil 细线"的错误结论
    （实测 EDA 侧最细 12 mil）。

    判定方式：描边一定是**闭合环**（每个端点恰好接两条段），且整环包围盒落在某个
    铺铜区包围盒内（描边照填充多边形画，包围盒必然重合）。有分叉的不是描边。
    """
    if not regions or not segs:
        return segs, []

    def k(p):
        return (round(p[0], 3), round(p[1], 3))

    adj = {}
    for i, (a, b, _w) in enumerate(segs):
        adj.setdefault(k(a), []).append(i)
        adj.setdefault(k(b), []).append(i)

    pour, seen = set(), set()
    for i in range(len(segs)):
        if i in seen:
            continue
        stack, comp, deg = [i], [], {}
        while stack:
            j = stack.pop()
            if j in seen:
                continue
            seen.add(j)
            comp.append(j)
            a, b, _w = segs[j]
            for p in (a, b):
                deg[k(p)] = deg.get(k(p), 0) + 1
                for m in adj[k(p)]:
                    if m not in seen:
                        stack.append(m)
        # 必须**每个**端点都恰好接两条段：闭合环。只有"没有分叉"是不够的——
        # 一条 4 段的折线也是无分叉的，那样会把真的细线（case3 注入的 3 mil）
        # 当成铺铜描边排除掉，缺陷就漏报了。
        if len(comp) < 4 or set(deg.values()) != {2}:
            continue
        pts = [pp for pp in deg]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        for (rx0, ry0, rx1, ry1) in regions:
            if (x0 >= rx0 - tol and y0 >= ry0 - tol and
                    x1 <= rx1 + tol and y1 <= ry1 + tol):
                pour.update(comp)
                break
    if not pour:
        return segs, []
    return ([s for i, s in enumerate(segs) if i not in pour],
            [s for i, s in enumerate(segs) if i in pour])


def _collect_lines(layer, lay_id):
    """把 Gerber 线段收成 dfm 的 line 元组 (a, b, w, layer, net)。坐标 mil。

    返回 (全部铜线段, 其中属于铺铜描边的 4 元组)，后者只用来把描边排除在
    "最细线宽"之外（见 _split_pour）。
    """
    segs = [s for s in layer.segs
            if not (abs(s[0][0] - s[1][0]) < 1e-9 and abs(s[0][1] - s[1][1]) < 1e-9)]
    _, pour = _split_pour(segs, layer.regions)
    conv = lambda ss: [((a[0] * MM2MIL, a[1] * MM2MIL), (b[0] * MM2MIL, b[1] * MM2MIL),
                        w * MM2MIL, lay_id) for (a, b, w) in ss]
    # 注意：铺铜描边仍然要进 lines（它是铜，间距规则必须看到它），
    # pour 只是给它打个标记，让"最细线宽"能把描边排除掉。
    return ([tuple(l) + ('',) for l in conv(segs)], conv(pour))


if __name__ == '__main__':
    import sys
    data, notes = load_package(sys.argv[1])
    print('pads %d  vias %d  lines %d  out %s'
          % (len(data['pads']), len(data['vias']), len(data['lines']),
             tuple(round(v, 1) for v in data['out'])))
    for n in notes:
        print('note:', n)
