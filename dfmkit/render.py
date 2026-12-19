# -*- coding: utf-8 -*-
"""单文件 HTML 报告：把 Finding 落到板子俯视图上。

设计约束：
- 一个文件，零外部依赖（不引 CDN、不引字体），双击就能看。
- 不追求做 PCB 查看器：只画能定位违规所需的四类图元（板框/走线/焊盘/过孔）。
- 所有坐标内部是 mil，SVG 用 mil 作 viewBox 单位，出图前统一翻转 y（PCB 的 y 向上）。
"""
import math, html as _html, datetime

from . import geom
from .core import CAT

SEV_LABEL = {'fail': 'FAIL', 'warn': 'WARN', 'info': 'INFO'}
SEV_ORDER = {'fail': 0, 'warn': 1, 'info': 2}


# ---------- 几何 → SVG 路径 ----------

def _arc(x, y, ex, ey, sweep, fy):
    """LCEDA 多边形里的 ARC：给的是扫描角(度)+终点，由弦长反推半径。"""
    chord = math.hypot(ex - x, ey - y)
    th = abs(float(sweep))
    if chord < 1e-9 or th < 1e-6:
        return 'L %.2f %.2f' % (ex, fy(ey))
    if th >= 359.9:
        th = 359.9
    r = chord / (2.0 * math.sin(math.radians(th) / 2.0))
    large = 1 if th > 180 else 0
    # y 翻转后旋转方向反向：原 sweep 为正(逆时针) → SVG 里取 0
    sflag = 1 if float(sweep) < 0 else 0
    return 'A %.3f %.3f 0 %d %d %.2f %.2f' % (r, r, large, sflag, ex, fy(ey))


def outline_path(polys, fy):
    out = []
    for poly in polys:
        pg = poly.get('polygon') if isinstance(poly, dict) else poly
        if not pg or len(pg) < 4:
            continue
        x, y = float(pg[0]), float(pg[1])
        d = ['M %.2f %.2f' % (x, fy(y))]
        i = 2
        while i < len(pg):
            t = pg[i]
            if t == 'L':
                i += 1
                while i + 1 < len(pg) and not isinstance(pg[i], str):
                    x, y = float(pg[i]), float(pg[i + 1])
                    d.append('L %.2f %.2f' % (x, fy(y)))
                    i += 2
            elif t == 'ARC':
                sweep, ex, ey = pg[i + 1], float(pg[i + 2]), float(pg[i + 3])
                d.append(_arc(x, y, ex, ey, sweep, fy))
                x, y = ex, ey
                i += 4
            else:
                i += 1
        d.append('Z')
        out.append(' '.join(d))
    return ' '.join(out)


def _pad_el(p, fy):
    """焊盘 → SVG 图元。圆/椭圆用 ellipse，其余用旋转后的四点多边形。"""
    w, h = geom.pad_dims(p)
    cx, cy = p['x'], fy(p['y'])
    rot = -(p.get('rot') or 0)
    tp = p.get('pad') or ['RECT']
    if geom.is_round(p) or tp[0] == 'ELLIPSE':
        tr = (' transform="rotate(%.2f %.2f %.2f)"' % (rot, cx, cy)) if rot else ''
        return '<ellipse cx="%.2f" cy="%.2f" rx="%.2f" ry="%.2f"%s/>' % (cx, cy, w / 2.0, h / 2.0, tr)
    q = geom.pad_rect(p)
    pts = ' '.join('%.2f,%.2f' % (x, fy(y)) for x, y in q)
    return '<polygon points="%s"/>' % pts


def _hole_el(p, fy):
    h = p.get('hole')
    if not h:
        return ''
    cx, cy = p['x'], fy(p['y'])
    if h[0] == 'SLOT':
        w, hh = float(h[1]), float(h[2])
        r = min(w, hh) / 2.0
        rot = -(p.get('rot') or 0)
        return ('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" rx="%.2f" ry="%.2f"'
                ' transform="rotate(%.2f %.2f %.2f)"/>'
                % (cx - w / 2.0, cy - hh / 2.0, w, hh, r, r, rot, cx, cy))
    r = geom.hole_dim(h) / 2.0
    return '<circle cx="%.2f" cy="%.2f" r="%.2f"/>' % (cx, cy, r)


# ---------- 报告主体 ----------

def _fmt(v, unit=' mm'):
    return '-' if v is None else ('%.3f%s' % (v, unit))


def _finding_rows(rep):
    return sorted(rep.findings, key=lambda f: (SEV_ORDER[f.severity], f.source, f.rule_id))


def _cost_block(c):
    """成本粗估那一小块。没有 cost（老快照/关掉了）就整块不出，不留空壳。"""
    if not c:
        return ''
    u = c.get('unit') or {}
    if not u:
        return ''
    p, pn = c.get('parts') or {}, c.get('panel') or {}
    cell = ('<div class="c-item"><div class="c-k">%s</div><div class="c-v">%s</div></div>')
    items = ''.join([
        cell % ('单片粗估', '¥%.0f – %.0f' % (u.get('low', 0), u.get('high', 0))),
        cell % ('分解（面积 / 钻孔）', '¥%.2f / ¥%.2f' % (p.get('area', 0), p.get('drill', 0))),
        cell % ('工艺倍率', '×%.2f' % p.get('factor', 1)),
        cell % ('拼板', ('%d 片 · %.0f%%' % (pn['n'], pn['util'] * 100))
                if pn.get('fits') else '排不下'),
    ])
    drv = ''.join('<li>%s</li>' % _html.escape(d) for d in (c.get('drivers') or []))
    return ('<div class="cost"><div class="c-h">成本粗估'
            '<span class="c-tag">不是报价</span></div>'
            '<div class="c-grid">%s</div>%s'
            '<div class="c-note">%s</div></div>'
            % (items, ('<ul>%s</ul>' % drv) if drv else '',
               _html.escape(c.get('caveat', ''))))


def html(rep, data, silk_name=None, command=None):
    out = data['out']
    x0, y0, x1, y1 = out
    W, H = x1 - x0, y1 - y0
    pad = max(W, H) * 0.04
    fy = lambda y: y1 - y

    # --- 图元层 ---
    lines_svg, pads_svg, vias_svg = [], [], []
    # 铺铜画在走线**下面**（它本来就是底噪）：一块皮一个 path，fill-rule=evenodd
    # 让同一块皮里的挖空环自动成为洞。EDA 私有导出不导铺铜，这里就是空表。
    pours_svg = []
    for p in (data.get('pours') or ()):
        d = 'M' + ' L'.join('%.2f %.2f' % (x, fy(y)) for (x, y) in p['poly']) + ' Z'
        pours_svg.append('<path class="pour lay-%d" fill-rule="evenodd" d="%s"><title>%s</title></path>'
                         % (p['lay'], d, _html.escape(p['label'])))
    for (a, b, w, lay, net) in data['lines']:
        cls = 'tr tr-t' if lay == 1 else 'tr'
        lines_svg.append('<line class="%s" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke-width="%.2f"/>'
                         % (cls, a[0], fy(a[1]), b[0], fy(b[1]), max(w, 1)))
    for p in data['pads']:
        pads_svg.append('<g class="pad">%s%s</g>' % (_pad_el(p, fy), _hole_el(p, fy)))
    for v in data['vias']:
        cx, cy = v['x'], fy(v['y'])
        vias_svg.append('<g class="via"><circle cx="%.2f" cy="%.2f" r="%.2f"/>'
                        '<circle class="vh" cx="%.2f" cy="%.2f" r="%.2f"/></g>'
                        % (cx, cy, v['d'] / 2.0, cx, cy, v['hole'] / 2.0))

    # --- 标记层 ---
    rows = _finding_rows(rep)
    marks, link_lines = [], []
    r_out = max(W, H) * 0.021          # 光圈半径，随板子尺寸缩放
    for i, f in enumerate(rows):
        # INFO 是"达标留档"，不是缺陷：不画标记，避免把合格点看成问题
        if f.severity == 'info':
            continue
        pts = [[float(x), float(y)] for x, y in f.at]
        if not pts:
            continue
        for j, (mx, my) in enumerate(pts[:12]):
            marks.append(
                '<g class="mk sev-%s" data-i="%d"><title>%s · %s</title>'
                '<circle class="halo" cx="%.2f" cy="%.2f" r="%.2f"/>'
                '<circle class="dot" cx="%.2f" cy="%.2f" r="%.2f"/></g>'
                % (f.severity, i, _html.escape(f.title),
                   _html.escape(('%s.%s' % (f.measured, f.limit)) if f.measured is not None else f.detail[:40]),
                   mx, fy(my), r_out, mx, fy(my), r_out * 0.34))
        if len(pts) > 1:
            mx0, my0 = pts[0]
            mx1, my1 = pts[1]
            link_lines.append('<line class="mk-link sev-%s" data-i="%d" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>'
                              % (f.severity, i, mx0, fy(my0), mx1, fy(my1)))

    # --- 列表 ---
    items = []
    for i, f in enumerate(rows):
        has_at = bool(f.at) and f.severity != 'info'
        cov = ('<span class="cov">已由 %s 覆盖</span>' % _html.escape(f.covered_by)) if f.covered_by else ''
        val = ''
        if f.measured is not None and f.limit is not None:
            # WARN 的判定线可能是"推荐值"（高于硬限）：卡片上必须写 推荐/下限 对应的那个数，
            # 否则会出现"实测 0.305 / 下限 0.300、余量 +0.005"却标 WARN 的自相矛盾
            lim = f.bar if f.bar is not None else f.limit
            lab = '下限' if abs(lim - f.limit) < 1e-9 else '推荐'
            margin = f.measured - lim
            val = ('<div class="val">实测 <span class="num">%.3f</span> / %s <span class="num">%.3f</span> mm'
                   '<span class="mg %s">余量 %+.3f mm</span></div>'
                   % (f.measured, lab, lim, 'neg' if margin < 0 else 'pos', margin))
        hint = ''
        if f.hint and (f.severity in ('fail', 'warn') or f.covered_by):
            rec = ''
            if (f.measured is not None and f.limit is not None and f.severity == 'warn'
                    and f.measured >= f.limit and f.bar is None):
                rec = '<span class="rec">已过硬限，此处针对推荐值</span>'
            hint = '<div class="fix"><span class="fixk">改法</span>%s%s</div>' % (_html.escape(f.hint), rec)
        items.append(
            '<li class="item sev-%s%s" data-i="%d" data-sev="%s" data-src="%s" data-blind="%d">'
            '<div class="it-hd"><span class="sev">%s</span><span class="src %s">%s</span>'
            '<span class="title">%s</span>%s</div>'
            '%s<div class="detail">%s</div>%s%s%s</li>'
            % (f.severity, ' has-at' if has_at else '', i, f.severity, f.source,
               1 if (f.source == 'dfm' and not f.covered_by and f.severity in ('fail', 'warn')) else 0,
               SEV_LABEL[f.severity], f.source, 'DRC' if f.source == 'drc' else 'DFM',
               _html.escape(f.title), cov, val, _html.escape(f.detail),
               ('<div class="where">位置 %s <span class="u">mil</span></div>' % _html.escape(f.where))
               if f.where else '',
               ''.join('<div class="ev">· %s</div>' % _html.escape(e) for e in f.evidence[:2]),
               hint))

    c = rep.counts()
    cov = rep.coverage()
    drc_total = (rep.meta.get('drc') or {}).get('total')
    blind = len([f for f in rep.by(source='dfm')
                 if not f.covered_by and f.severity in ('fail', 'warn')])
    banner = rep.meta.get('banner') or []
    cats = {}
    for f in rows:
        if f.severity in ('fail', 'warn'):
            cats[CAT.get(f.category, f.category)] = cats.get(CAT.get(f.category, f.category), 0) + 1
    cat_line = ' · '.join('%s %d' % (k, v) for k, v in sorted(cats.items(), key=lambda t: -t[1]))

    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    cmd = command or 'python -m dfmkit.cli --dir <几何目录> --drc <drc.json> --silk <GTO>'

    return _TPL % {
        'title': _html.escape('%s · DFM 报告' % rep.project),
        'project': _html.escape(rep.project),
        'board': _html.escape(rep.board),
        'cats': _html.escape(cat_line),
        'banner': ''.join('<div>%s</div>' % _html.escape(b) for b in banner),
        'fail': c['fail'], 'warn': c['warn'], 'info': len(rep.by(severity='info')),
        'drc': c['drc'], 'dfm': c['dfm'],
        'drc_total': '无违规' if not drc_total else '%s 条' % drc_total,
        'blind': blind, 'both': cov['both'],
        'vb': '%.2f %.2f %.2f %.2f' % (x0 - pad, -pad, W + 2 * pad, H + 2 * pad),
        'board_path': outline_path(data.get('outline') or [], fy),
        'lines': ''.join(lines_svg), 'pads': ''.join(pads_svg), 'vias': ''.join(vias_svg),
        'pours': ''.join(pours_svg),
        'marks': ''.join(marks), 'links': ''.join(link_lines),
        'items': ''.join(items),
        'stamp': stamp, 'silk': _html.escape(silk_name or '未提供'),
        'cmd': _html.escape(cmd),
        'n_pads': len(data['pads']), 'n_vias': len(data['vias']), 'n_lines': len(data['lines']),
        'cost': _cost_block(rep.meta.get('cost')),
    }


_TPL = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(title)s</title>
<style>
:root{
  --bg:#f4f5f3; --card:#fff; --ink:#1c2321; --dim:#69746f; --line:#dfe3e0;
  --fail:#c62b2b; --warn:#b47000; --info:#7a8480;
  --board:#0e5138; --board-line:#0a3a28; --copper:#2f8f63; --gold:#d8b04c;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.55 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.num,code{font-family:ui-monospace,"SF Mono",Consolas,monospace}
header{padding:22px 28px 14px;border-bottom:1px solid var(--line);background:var(--card)}
h1{margin:0;font-size:19px;font-weight:650;letter-spacing:.2px}
h1 .tag{font-size:11px;font-weight:500;color:var(--dim);border:1px solid var(--line);
  border-radius:20px;padding:2px 9px;margin-left:10px;vertical-align:2px}
.meta{margin-top:6px;color:var(--dim);font-size:12.5px}
.meta b{color:var(--ink);font-weight:600}
.banner{margin:14px 28px 0;padding:10px 14px;background:#eef2ef;border:1px solid var(--line);
  border-left:3px solid var(--board);border-radius:4px;color:#3a4642;font-size:12.5px}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;padding:14px 28px 4px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:10px 13px}
.stat .k{font-size:11.5px;color:var(--dim)}
.stat .v{font-size:24px;font-weight:650;line-height:1.2;font-variant-numeric:tabular-nums}
.stat.f .v{color:var(--fail)} .stat.w .v{color:var(--warn)} .stat.b .v{color:var(--board)}
main{display:grid;grid-template-columns:minmax(340px,44%%) 1fr;gap:16px;padding:16px 28px 8px;align-items:start}
.view{position:sticky;top:16px;background:var(--card);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.vh{display:flex;justify-content:space-between;align-items:center;padding:10px 13px;border-bottom:1px solid var(--line)}
.vh .t{font-weight:600;font-size:13px}
.vh .h{color:var(--dim);font-size:11.5px}
svg{display:block;width:100%%;height:auto;background:#fbfcfb}
.board{fill:var(--board);stroke:var(--board-line);stroke-width:6}
.tr{stroke:var(--copper);stroke-linecap:round;stroke-linejoin:round;opacity:.95}
.tr-t{stroke:#3fa578}
.pour{fill:var(--copper);stroke:none;opacity:.22}
.pour.lay-2{opacity:.13}
.pad polygon,.pad ellipse{fill:var(--gold);stroke:#a8862f;stroke-width:1}
.pad rect{fill:var(--board);stroke:#0a3a28;stroke-width:1}
.pad circle{fill:var(--board)}
.via circle{fill:var(--gold)}
.via .vh{fill:var(--board)}
.mk .halo{fill:none;stroke-width:2.2;opacity:.55}
.mk .dot{stroke:#fff;stroke-width:1.2}
.mk.sev-fail .halo,.mk.sev-fail .dot{stroke:var(--fail)} .mk.sev-fail .dot{fill:var(--fail)}
.mk.sev-warn .halo,.mk.sev-warn .dot{stroke:var(--warn)} .mk.sev-warn .dot{fill:var(--warn)}
.mk.sev-info .halo,.mk.sev-info .dot{stroke:var(--info)} .mk.sev-info .dot{fill:var(--info)}
.mk.sev-info .halo{opacity:.28} .mk.sev-info .dot{opacity:.6}
.mk-link{stroke-width:2;stroke-dasharray:5 4;opacity:.75}
.mk-link.sev-fail{stroke:var(--fail)} .mk-link.sev-warn{stroke:var(--warn)}
.mk.active .halo{stroke-width:4;opacity:1;animation:bz 1.6s ease-out infinite}
.mk.active .dot{stroke-width:2}
@keyframes bz{0%%{transform-box:fill-box;transform-origin:center;transform:scale(1)}
  70%%{transform-box:fill-box;transform-origin:center;transform:scale(1.45);opacity:.15}
  100%%{transform-box:fill-box;transform-origin:center;transform:scale(1);opacity:0}}
.legend{display:flex;flex-wrap:wrap;gap:12px;padding:9px 13px;border-top:1px solid var(--line);
  font-size:11.5px;color:var(--dim)}
.legend i{display:inline-block;width:9px;height:9px;border-radius:50%%;margin-right:5px;vertical-align:1px}
.list{background:var(--card);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.cost{border:1px solid var(--line);border-radius:6px;background:#fbfcfb;
  padding:10px 13px;margin-bottom:12px;font-size:12.5px}
.cost .c-h{font-weight:650;font-size:13px;margin-bottom:8px;display:flex;align-items:center;gap:8px}
.cost .c-tag{font-size:10.5px;font-weight:500;color:var(--warn);border:1px solid #e3cf9f;
  background:#fdf6e5;border-radius:20px;padding:1px 8px}
.cost .c-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.cost .c-item{background:#fff;border:1px solid var(--line);border-radius:5px;padding:6px 9px}
.cost .c-k{font-size:11px;color:var(--dim)}
.cost .c-v{font-size:14px;font-weight:650;font-variant-numeric:tabular-nums}
.cost ul{margin:8px 0 0;padding-left:18px;color:#3a4642}
.cost li{margin:1px 0}
.cost .c-note{margin-top:7px;color:var(--dim);font-size:11.5px}
.filters{display:flex;flex-wrap:wrap;gap:7px;padding:10px 13px;border-bottom:1px solid var(--line)}
.chip{font-size:12px;padding:3px 10px;border:1px solid var(--line);border-radius:20px;
  background:#fbfcfb;color:#46514d;cursor:pointer;user-select:none}
.chip:hover{border-color:#c3cbc6}
.chip.on{background:var(--board);border-color:var(--board);color:#fff}
ol{margin:0;padding:0;list-style:none}
.item{padding:11px 14px;border-bottom:1px solid #eef1ef;cursor:default}
.item.has-at{cursor:pointer}
.item:hover{background:#f7f9f7}
.item.active{background:#eef4f0;box-shadow:inset 3px 0 0 var(--board)}
.item[hidden]{display:none}
.it-hd{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.sev{font-size:10.5px;font-weight:700;letter-spacing:.4px;padding:1px 6px;border-radius:3px;color:#fff}
.sev-fail .sev{background:var(--fail)} .sev-warn .sev{background:var(--warn)} .sev-info .sev{background:var(--info)}
.src{font-size:10.5px;font-weight:600;color:var(--dim);border:1px solid var(--line);border-radius:3px;padding:0 5px}
.src.dfm{color:var(--board);border-color:#bcd3c7}
.title{font-weight:600;font-size:13.5px}
.cov{font-size:11px;color:var(--dim);background:#f0f2f0;border-radius:3px;padding:1px 6px}
.val{margin-top:5px;font-size:12.5px;color:#3f4a46}
.val .num{font-weight:650;color:var(--ink)}
.mg{margin-left:8px;font-weight:600}
.mg.neg{color:var(--fail)} .mg.pos{color:#2c7a55}
.detail{margin-top:4px;font-size:12.5px;color:#4c5854}
.where,.ev{margin-top:3px;font-size:11.5px;color:var(--dim)}
.where .u{font-size:10.5px;opacity:.7;margin-left:3px}
.fix{margin-top:6px;font-size:12px;line-height:1.55;color:#2f4a3d;background:#f2f7f4;
     border-left:2px solid #7fae95;padding:6px 9px;border-radius:0 3px 3px 0}
.fixk{font-weight:600;margin-right:6px;color:#3f7a5c}
.fix .rec{display:block;margin-top:3px;font-size:11px;color:var(--dim)}
.sev-fail .fix{background:#fdf4f2;border-left-color:#c98074;color:#5a3630}
.sev-fail .fixk{color:#a6503f}
footer{padding:14px 28px 26px;color:var(--dim);font-size:11.5px}
footer code{background:#eef1ef;padding:2px 6px;border-radius:3px;font-size:11px;color:#3a4642}
@media(max-width:860px){main{grid-template-columns:1fr}.view{position:static}.stats{grid-template-columns:repeat(2,1fr)}}
</style></head>
<body>
<header>
  <h1>%(project)s<span class="tag">DFM 工艺报告</span></h1>
  <div class="meta">板框 <b>%(board)s</b> · 焊盘 %(n_pads)d · 走线 %(n_lines)d · 过孔 %(n_vias)d ·
    丝印 %(silk)s · 生成于 %(stamp)s</div>
</header>
<div class="banner">%(banner)s</div>
<div class="stats">
  <div class="stat f"><div class="k">FAIL</div><div class="v">%(fail)d</div></div>
  <div class="stat w"><div class="k">WARN</div><div class="v">%(warn)d</div></div>
  <div class="stat"><div class="k">INFO（达标留档）</div><div class="v">%(info)d</div></div>
  <div class="stat b"><div class="k">DRC 盲区</div><div class="v">%(blind)d</div></div>
  <div class="stat"><div class="k">原生 DRC</div><div class="v" style="font-size:15px;padding-top:6px">%(drc_total)s</div>
    <div class="k" style="margin-top:2px">与本工具重合 %(both)d 项</div></div>
</div>
<main>
  <div class="view">
    <div class="vh"><span class="t">板框俯视图</span><span class="h">点击右侧条目定位</span></div>
    <svg viewBox="%(vb)s" xmlns="http://www.w3.org/2000/svg">
      <path class="board" d="%(board_path)s"/>
      <g class="pours">%(pours)s</g>
      <g class="trs">%(lines)s</g>
      <g class="vias">%(vias)s</g>
      <g class="pads">%(pads)s</g>
      <g class="links">%(links)s</g>
      <g class="markers">%(marks)s</g>
    </svg>
    <div class="legend">
      <span><i style="background:var(--board)"></i>板框</span>
      <span><i style="background:var(--copper)"></i>走线</span>
      <span><i style="background:var(--copper);opacity:.35"></i>铺铜</span>
      <span><i style="background:var(--gold)"></i>焊盘/过孔</span>
      <span><i style="background:var(--fail)"></i>FAIL</span>
      <span><i style="background:var(--warn)"></i>WARN</span>
      <span style="opacity:.8">INFO 项只在列表里</span>
      <span style="margin-left:auto;opacity:.8">坐标为 PCB 内部单位 mil（1 mil = 0.0254 mm）</span>
    </div>
  </div>
  <div class="list">
%(cost)s
    <div class="filters">
      <span class="chip on" data-f="all">全部</span>
      <span class="chip" data-f="fail">只看 FAIL</span>
      <span class="chip" data-f="warn">只看 WARN</span>
      <span class="chip" data-f="dfm">DFM 检出</span>
      <span class="chip" data-f="drc">DRC 检出</span>
      <span class="chip" data-f="blind">DRC 盲区</span>
    </div>
    <ol>%(items)s</ol>
  </div>
</main>
<footer>
  复现：<code>%(cmd)s</code><br>
  阈值来自工艺档案，可整体替换（双面板/四层板）；每条阈值在 <code>dfmkit/profiles/*.json</code> 里有 <code>_source</code> 指向依据页。
  本报告为单文件，无外部依赖。
</footer>
<script>
(function(){
  var items = [].slice.call(document.querySelectorAll('.item'));
  var marks = [].slice.call(document.querySelectorAll('.mk'));
  var links = [].slice.call(document.querySelectorAll('.mk-link'));
  var chips = [].slice.call(document.querySelectorAll('.chip'));

  function activate(i, fromList){
    items.forEach(function(el){ el.classList.toggle('active', +el.dataset.i === i); });
    marks.forEach(function(el){ el.classList.toggle('active', +el.dataset.i === i); });
    if(!fromList){
      var t = items.filter(function(el){ return +el.dataset.i === i; })[0];
      if(t) t.scrollIntoView({block:'nearest', behavior:'smooth'});
    }
  }
  items.forEach(function(el){
    if(!el.classList.contains('has-at')) return;
    el.addEventListener('click', function(){ activate(+el.dataset.i, true); });
  });
  marks.forEach(function(el){
    el.addEventListener('click', function(e){ e.stopPropagation(); activate(+el.dataset.i, false); });
  });

  function apply(f){
    var show = function(el){
      var sev = el.dataset.sev, src = el.dataset.src, blind = el.dataset.blind === '1';
      if(f === 'all') return true;
      if(f === 'fail' || f === 'warn') return sev === f;
      if(f === 'dfm' || f === 'drc') return src === f;
      if(f === 'blind') return blind;
      return true;
    };
    items.forEach(function(el){ el.hidden = !show(el); });
    marks.forEach(function(el){
      var sev = el.classList.contains('sev-fail') ? 'fail'
              : el.classList.contains('sev-warn') ? 'warn' : 'info';
      var ok = f === 'all' || ((f === 'fail' || f === 'warn') ? sev === f : true);
      el.style.display = ok ? '' : 'none';
    });
    links.forEach(function(el){
      var sev = el.classList.contains('sev-fail') ? 'fail' : 'warn';
      var ok = f === 'all' || ((f === 'fail' || f === 'warn') ? sev === f : true);
      el.style.display = ok ? '' : 'none';
    });
  }
  chips.forEach(function(c){
    c.addEventListener('click', function(){
      chips.forEach(function(x){ x.classList.remove('on'); });
      c.classList.add('on');
      apply(c.dataset.f);
    });
  });
})();
</script>
</body></html>
"""
