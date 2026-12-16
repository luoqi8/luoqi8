# -*- coding: utf-8 -*-
"""成本粗估：把"板的几何"折成"价格区间 + 谁在推高价格"。

**这不是报价单，是一把尺子。** 目的只有两个：
  1. 改完之后能看出"这一改让价格往哪边走"（比如过孔从 Ø0.3 缩到 Ø0.25，钻孔倍率 ×1.8）；
  2. 指出成本敏感项 —— 是哪一项在推高，而不是给一个总数让人无从下手。

所以模型刻意做得**可解释、可替换**：一个面积项 + 一个钻孔项 + 两个工艺倍率 + 起步价托底，
系数全部外置在 `profiles/jlc-cost.json`，报告里逐项印出用了哪个系数。系数是自拟的
相对模型（`_source` 为空并写明），拿到真实报价单后换掉这个文件即可，规则代码不用动。

拼板利用率是纯 2D 计算（`panel()`）：标准面板扣掉工艺边，按 0°/90° 两种排法试，
取能排得多的那个 —— 它回答"这块板的形状和面板配不配"，与价格无关但直接决定摊薄。

摘要形态（报告里也长这样）:

    单片粗估 ¥21 – ¥42（中点 ¥28）
    分解 面积 ¥8.9 · 钻孔 ¥2.5 · 工艺倍率 ×1.00 · 起步价 ¥25 托底
    拼板 200×150 面板可排 16 片，利用率 71%
    推高项 最小孔径 Ø0.305 mm 贴近 Ø0.30 档（钻孔 ×1.0）
"""
import json, math, os

from . import dfm, geom

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'profiles')
DEFAULT_ID = 'jlc-cost'

# 档案缺失时的兜底：宁可给一个标明"用默认系数"的粗估，也不要让报告少一节。
# 这些数和 jlc-cost.json 里的一致；改一处就够（测试盯着两边同步）。
DEFAULT = {
    'panel_w': 200.0, 'panel_h': 150.0, 'rail': 5.0, 'gap': 2.0,
    'layer_factor': {'2': 1.0, '4': 2.1, '6': 3.4},
    'area_price': 4.0,          # 元 / dm²（双面板基准；四层再乘 layer_factor）
    'drill_price': 0.02,        # 元 / 孔
    # 起步价按层数分档：打样价由"层数 × 面积"的起步档决定，钻孔/细线只是加价项。
    # 一块 41.9×34.3 mm 的双面板，几何价值只有 ¥2 上下，报 ¥2 没有意义；
    # 真实打样 5 片单价落在起步档里（双面 ¥8 / 四层 ¥30 量级）。
    'min_price': {'2': 8.0, '4': 30.0, '6': 60.0},
    'hole_factor': [[0.30, 1.8], [0.40, 1.25], [0.60, 1.0]],
    'trace_factor': [[0.12, 1.35], [0.15, 1.15], [0.20, 1.0]],
    'band': [0.7, 1.6],         # 区间：中点 ×(0.7 … 1.6)
}


def load(spec=DEFAULT_ID):
    """读成本系数档案。返回 (meta, cfg)；读不到就用 DEFAULT 并标出来。"""
    cand = [spec, os.path.join(DIR, spec + '.json'), os.path.join(DIR, spec)]
    path = next((p for p in cand if os.path.exists(p)), None)
    cfg = dict(DEFAULT)
    meta = {'id': DEFAULT_ID, 'name': '内置默认成本系数', 'source': [],
            'notes': '没找到成本档案，用内置默认系数（仍是自拟相对模型，不是报价）'}
    if not path:
        return meta, cfg
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    meta = {k[1:]: v for k, v in raw.items() if k.startswith('_')}
    meta.setdefault('id', os.path.basename(path)[:-5])
    meta.setdefault('name', meta['id'])
    meta.setdefault('source', [])
    for k, v in raw.items():
        if not k.startswith('_'):
            cfg[k] = v
    return meta, cfg


# ---------- 2D 拼板 ----------

def panel(bw, bh, cfg):
    """标准面板能排几片 + 利用率。纯 2D，两种朝向各试一次。

    为什么按"扣工艺边后整格排"而不是真做排样搜索：打样拼板是规则阵列
    （V-CUT 一刀切到底），自由排样在 V-CUT 工艺下做不出来。所以这里算的是
    规则阵列的**上界**，利用率偏乐观 —— 报告里写清楚。
    """
    uw = cfg['panel_w'] - 2 * cfg['rail']
    uh = cfg['panel_h'] - 2 * cfg['rail']
    gap = cfg['gap']
    best = None
    for rot, (w, h) in ((0, (bw, bh)), (90, (bh, bw))):
        if w <= 0 or h <= 0:
            continue
        cols = int(math.floor((uw + gap) / (w + gap)))
        rows = int(math.floor((uh + gap) / (h + gap)))
        n = max(cols, 0) * max(rows, 0)
        if n <= 0:
            continue
        util = n * bw * bh / (uw * uh)
        if best is None or n > best['n'] or (n == best['n'] and util > best['util']):
            best = {'n': n, 'cols': cols, 'rows': rows, 'rot': rot,
                    'util': util, 'usable': [uw, uh]}
    if best is None:
        return {'n': 0, 'cols': 0, 'rows': 0, 'rot': 0, 'util': 0.0,
                'usable': [uw, uh], 'fits': False}
    best['fits'] = True
    return best


# ---------- 统计量 ----------

def _min_trace_mil(lines, data):
    """最细的**设计**走线（排除铺铜描边 —— 那是导出笔宽，不是设计线宽）。"""
    pk = set(tuple(l[:4]) for l in (data.get('pour_segs') or ()))
    cand = [l[2] for l in lines if not pk or tuple(l[:4]) not in pk]
    return min(cand) if cand else None


def _stats(data):
    vias = data.get('vias') or []
    pads = data.get('pads') or []
    x0, y0, x1, y1 = data['out']
    holes, min_hole = 0, None
    for v in vias:
        holes += 1
        d = v.get('hole')
        if d:
            min_hole = d if min_hole is None else min(min_hole, d)
    for p in pads:
        h = p.get('hole')
        if not h:
            continue
        holes += 1
        d = geom.hole_dim(h)
        if d:
            min_hole = d if min_hole is None else min(min_hole, d)
    return {
        'bw': (x1 - x0) * geom.MIL, 'bh': (y1 - y0) * geom.MIL,
        'layers': len(dfm.inner_layers(data)) + 2,
        'holes': holes,
        'min_hole': None if min_hole is None else min_hole * geom.MIL,
        'min_trace': None if _min_trace_mil(data.get('lines') or [], data) is None
        else _min_trace_mil(data.get('lines') or [], data) * geom.MIL,
    }


def _factor(v, table):
    """按阈值表取倍率：表里是 [上限, 倍率] 升序，取第一个"v 小于上限"的。"""
    if v is None:
        return 1.0, None
    for lim, k in table:
        if v < lim:
            return float(k), lim
    return 1.0, None


# ---------- 粗估 ----------

def estimate(data, caps=None, pmeta=None, spec=DEFAULT_ID):
    """算一遍成本粗估。返回可直接塞进 report.meta['cost'] 的 dict。"""
    cmeta, cfg = load(spec)
    s = _stats(data)
    bw, bh = s['bw'], s['bh']
    area_cm2 = bw * bh / 100.0
    area_dm2 = area_cm2 / 100.0

    lay = s['layers']
    lf = float((cfg.get('layer_factor') or {}).get(str(lay), 3.4 if lay > 4 else 1.0))
    base = area_dm2 * cfg['area_price'] * lf

    hf, hlim = _factor(s['min_hole'], cfg['hole_factor'])
    drill = s['holes'] * cfg['drill_price'] * hf

    tf, tlim = _factor(s['min_trace'], cfg['trace_factor'])

    raw = (base + drill) * tf
    floors = cfg['min_price']
    floor = float(floors.get(str(lay), floors.get('4', 30.0)) if isinstance(floors, dict)
                  else floors)
    mid = max(floor, raw)
    low = mid * cfg['band'][0]
    high = mid * cfg['band'][1]

    pn = panel(bw, bh, cfg)

    drivers = []
    if lay > 2:
        drivers.append('层数 %d → 板费 ×%.2f（单层基准 %.2f 元/dm²）' % (lay, lf, cfg['area_price']))
    # 无钻孔/未识别到钻孔层的板：如实写"按 0 计"，不能拿 None 去 %.3f 格式化
    # （真实板验证抓到的第一个崩溃：TypeError: must be real number, not NoneType）
    if s['min_hole'] is None:
        drivers.append('未识别到钻孔（钻孔费按 0 计、最小孔径未参与分档）')
    elif hf > 1.0:
        drivers.append('最小孔径 Ø%.3f mm 落在 <%s mm 档 → 钻孔 ×%.2f'
                       % (s['min_hole'], hlim, hf))
    else:
        drivers.append('最小孔径 Ø%.3f mm 未进小孔档（≥%s mm），钻孔 ×1.0'
                       % (s['min_hole'], cfg['hole_factor'][-1][0]))
    if tf > 1.0:
        drivers.append('最细线 %.3f mm 落在 <%s mm 档 → 板费 ×%.2f'
                       % (s['min_trace'], tlim, tf))
    if mid == floor and raw < floor:
        drivers.append('起步价托底：按几何算 ¥%.1f，低于起步价 ¥%.0f（小板的板费与面积几乎无关）'
                       % (raw, floor))
    if pn['fits'] and pn['util'] < 0.5:
        drivers.append('拼板利用率 %.0f%% 偏低：板形与 %.0f×%.0f 面板不配，摊薄差'
                       % (pn['util'] * 100, cfg['panel_w'], cfg['panel_h']))
    if s['holes'] == 0:
        drivers.append('没有钻孔：钻孔项为 0')

    return {
        'size': '%.1f × %.1f mm' % (bw, bh),
        'area_cm2': round(area_cm2, 2),
        'layers': lay,
        'holes': s['holes'],
        'min_hole': None if s['min_hole'] is None else round(s['min_hole'], 4),
        'min_trace': None if s['min_trace'] is None else round(s['min_trace'], 4),
        'unit': {'low': round(low, 1), 'mid': round(mid, 1), 'high': round(high, 1),
                 'currency': 'CNY'},
        'parts': {'area': round(base, 2), 'drill': round(drill, 2),
                  'factor': round(tf, 2), 'raw': round(raw, 2), 'floor': floor},
        'panel': {'n': pn['n'], 'cols': pn['cols'], 'rows': pn['rows'], 'rot': pn['rot'],
                  'util': round(pn['util'], 3), 'fits': pn['fits'],
                  'usable': [round(v, 1) for v in pn['usable']],
                  'panel': [cfg['panel_w'], cfg['panel_h']],
                  'rail': cfg['rail'], 'gap': cfg['gap']},
        'drivers': drivers,
        'model': {'id': cmeta.get('id'), 'name': cmeta.get('name'),
                  'source': cmeta.get('source') or [],
                  'notes': cmeta.get('notes') or ''},
        'caveat': '自拟相对模型，用于比较方案与定位成本敏感项；不是报价，'
                  '下单价受铜厚、颜色、表面处理、数量与拼板方式影响',
    }


# ---------- 出话 ----------

def render_text(c):
    if not c:
        return ''
    u, p = c['unit'], c['parts']
    L = ['成本粗估（不是报价）']
    L.append('  单片 ¥%.0f – ¥%.0f（中点 ¥%.0f）· %.1f cm² · %d 层 · %d 孔'
             % (u['low'], u['high'], u['mid'], c['area_cm2'], c['layers'], c['holes']))
    L.append('  分解 面积 ¥%.2f · 钻孔 ¥%.2f · 工艺倍率 ×%.2f · 起步价 ¥%.0f 托底'
             % (p['area'], p['drill'], p['factor'], p['floor']))
    pn = c['panel']
    if pn['fits']:
        L.append('  拼板 %.0f×%.0f 面板（边 %.0f/间距 %.0f）可排 %d 片（%d×%d，%d°），利用率 %.0f%%'
                 % (pn['panel'][0], pn['panel'][1], pn['rail'], pn['gap'],
                    pn['n'], pn['cols'], pn['rows'], pn['rot'], pn['util'] * 100))
    else:
        L.append('  拼板 %.0f×%.0f 面板排不下这片板' % (pn['panel'][0], pn['panel'][1]))
    for d in c['drivers']:
        L.append('  · %s' % d)
    L.append('  口径 %s' % c['caveat'])
    return '\n'.join(L)


def render_md(c):
    if not c:
        return []
    u, p, pn = c['unit'], c['parts'], c['panel']
    L = ['', '### 成本粗估（不是报价）', '']
    L.append('| 项 | 值 |')
    L.append('|---|---|')
    L.append('| 单片 | ¥%.0f – ¥%.0f（中点 ¥%.0f） |' % (u['low'], u['high'], u['mid']))
    L.append('| 板 | %s · %.1f cm² · %d 层 · %d 孔 |'
             % (c['size'], c['area_cm2'], c['layers'], c['holes']))
    L.append('| 最小孔径 / 最细线 | %s / %s |'
             % ('-' if c['min_hole'] is None else 'Ø%.3f mm' % c['min_hole'],
                '-' if c['min_trace'] is None else '%.3f mm' % c['min_trace']))
    L.append('| 分解 | 面积 ¥%.2f · 钻孔 ¥%.2f · 工艺倍率 ×%.2f · 起步价 ¥%.0f |'
             % (p['area'], p['drill'], p['factor'], p['floor']))
    if pn['fits']:
        L.append('| 拼板 | %.0f×%.0f 面板可排 %d 片（%d×%d，%d°），利用率 %.0f%% |'
                 % (pn['panel'][0], pn['panel'][1], pn['n'], pn['cols'], pn['rows'],
                    pn['rot'], pn['util'] * 100))
    else:
        L.append('| 拼板 | %.0f×%.0f 面板排不下 |' % (pn['panel'][0], pn['panel'][1]))
    L.append('')
    if c['drivers']:
        for d in c['drivers']:
            L.append('- %s' % d)
        L.append('')
    L.append('> %s（系数档案 `%s`；%s）'
             % (c['caveat'], c['model']['id'], c['model']['name']))
    return L


def render_html(c):
    """报告里的一小块：四个数 + 一句口径。不抢版面的主角（结论仍是 FAIL/WARN）。"""
    if not c:
        return ''
    import html as _h
    u, p, pn = c['unit'], c['parts'], c['panel']
    cell = lambda k, v: '<div class="c-item"><div class="c-k">%s</div><div class="c-v">%s</div></div>' % (
        _h.escape(k), v)
    cells = [
        cell('单片粗估', '¥%.0f – %.0f' % (u['low'], u['high'])),
        cell('分解（面积/钻孔）', '¥%.2f / ¥%.2f' % (p['area'], p['drill'])),
        cell('工艺倍率', '×%.2f' % p['factor']),
        cell('拼板', ('%d 片 · 利用率 %.0f%%' % (pn['n'], pn['util'] * 100))
             if pn['fits'] else '面板排不下'),
    ]
    drv = ''.join('<li>%s</li>' % _h.escape(d) for d in c['drivers'])
    return ('<section class="cost"><div class="c-h">成本粗估'
            '<span class="c-tag">不是报价</span></div><div class="c-grid">%s</div>'
            '<ul>%s</ul><div class="c-note">%s</div></section>'
            % (''.join(cells), drv, _h.escape(c['caveat'])))
