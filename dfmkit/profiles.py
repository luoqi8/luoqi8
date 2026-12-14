# -*- coding: utf-8 -*-
"""工艺档案（profile）：厂商/层数/铜厚对应的工艺边界，全部外置为 JSON。
规则代码里不再出现任何具体数值，换厂商或换工艺只换档案文件。
"""
import json, os

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'profiles')

# 规则依赖的必填字段（缺一个就拒绝运行，避免默认值悄悄兜底造成误判）
REQUIRED = [
    'via_hole_min', 'via_hole_rec', 'via_annular_min', 'via_annular_rec',
    'via_hole_gap', 'tht_hole_gap', 'tht_annular_min', 'tht_annular_rec',
    'npth_hole_min', 'npth_void_min', 'npth_void_rec',
    'trace_min', 'trace_rec', 'pad_trace_min',
    'edge_cnc', 'edge_vcut',
    'slot_plated_min', 'slot_npth_min',
    'mask_bridge_min', 'mask_bridge_hard',
    'pour_clear_min',
]

# 可选字段的兜底（仅影响判定措辞，不影响工艺数值）
OPTIONAL = {
    'silk_clear': 0.0,        # 丝印与阻焊开窗的最小间隙
    'limit_epsilon': 0.005,   # 判定"正好卡在极限"的容差
    'slot_warn_margin': 0.05,  # 槽宽接近下限多少算预警
}

# ---- 装配（SMT）档案：只讲钢网与贴装，不重复板材工艺 ----
# 为什么单独一份而不是塞进板材档案：钢网厚度/贴装间距跟层数、铜厚无关，
# 跟"这道板要不要贴片"有关。塞进 jlc-2l/4l 就等于把两份数字抄两遍，
# 改一次要改两处，迟早不同步。这里靠 load() 自动叠加：caps['smt']。
SMT_ID = 'jlc-smt'
REQUIRED_SMT = [
    'stencil_thk', 'stencil_area_ratio_min', 'stencil_aspect_ratio_min',
    'comp_gap_hard', 'comp_gap_min', 'comp_gap_ic', 'comp_ic_pads',
    'comp_edge_min', 'comp_edge_hard', 'tht_smd_gap_min',
]


def _read(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _kind_of(path):
    try:
        return _read(path).get('_kind') or 'fab'
    except (OSError, ValueError):
        return 'fab'          # 读不动的档案留给 load() 去报具体错误


def list_ids(kind='fab'):
    """内置档案 id。kind='fab' 只列板材档，'smt' 只列装配档，None 全列。

    下拉框必须分开：把 jlc-smt 列进板材档，选中后缺口径/线宽字段，
    规则会直接 KeyError——比"列不出来"糟糕得多。
    """
    if not os.path.isdir(DIR):
        return []
    ids = sorted(f[:-5] for f in os.listdir(DIR) if f.endswith('.json'))
    if kind is None:
        return ids
    return [i for i in ids if _kind_of(os.path.join(DIR, i + '.json')) == kind]


def _find(spec):
    cand = [spec, os.path.join(DIR, spec), os.path.join(DIR, spec + '.json')]
    return next((p for p in cand if os.path.exists(p)), None)


def load(spec='jlc-2l-1oz', with_smt=True):
    """spec 可以是档案 id，也可以是外部 JSON 路径。

    返回 (meta, caps)。板材档会自动把装配档并进 caps['smt']（并进 meta['smt']），
    这样每个调用方（cli/pipeline/测试/压测）拿到的 caps 是同一份，
    不会出现"检测台查了钢网、命令行没查"这种两套行为。
    """
    if spec is None:
        spec = 'jlc-2l-1oz'
    path = _find(spec)
    if not path:
        raise SystemExit('找不到工艺档案 %r，可用：%s' % (spec, ', '.join(list_ids(None))))

    raw = _read(path)
    kind = raw.get('_kind') or 'fab'
    caps = {k: v for k, v in raw.items() if not k.startswith('_')}
    missing = [k for k in (REQUIRED_SMT if kind == 'smt' else REQUIRED) if k not in caps]
    if missing:
        raise SystemExit('档案 %s 缺少字段：%s' % (os.path.basename(path), ', '.join(missing)))
    for k, v in OPTIONAL.items():
        caps.setdefault(k, v)

    meta = {k[1:]: v for k, v in raw.items() if k.startswith('_')}
    meta['path'] = path
    meta['kind'] = kind
    meta.setdefault('id', os.path.basename(path)[:-5])
    meta.setdefault('name', meta['id'])

    if with_smt and kind != 'smt':
        try:
            smeta, scaps = load(SMT_ID, with_smt=False)
        except SystemExit:
            meta['smt_missing'] = '没找到装配档 %s，钢网/贴装规则按"未检查"写进报告' % SMT_ID
        else:
            caps['smt'] = scaps
            meta['smt'] = smeta
    return meta, caps


def describe(meta, caps):
    """给报告头用的摘要。板材一行 + 边界一行 +（有装配档时）钢网/贴装两行。"""
    if meta.get('kind') == 'smt':
        return [
            '装配档案 %s —— %s' % (meta['id'], meta['name']),
            '钢网 厚 %.2fmm / 面积比 ≥%.2f / 宽厚比 ≥%.2f · 器件间距 %.2f(硬)/%.2f(阻容)/%.2f(IC) mm · '
            '器件到板边 %.2f(硬)/%.2f mm · 插件-贴片 %.2f mm'
            % (caps['stencil_thk'], caps['stencil_area_ratio_min'], caps['stencil_aspect_ratio_min'],
               caps['comp_gap_hard'], caps['comp_gap_min'], caps['comp_gap_ic'],
               caps['comp_edge_hard'], caps['comp_edge_min'], caps['tht_smd_gap_min']),
        ]
    out = [
        '工艺档案 %s —— %s' % (meta['id'], meta['name']),
        '关键边界 过孔 Ø%.2f/环宽 %.2f · 线宽 %.2f · 插件环宽 %.2f · 阻焊桥 %.2f · 板边 %.2f(CNC)/%.2f(V-CUT)'
        % (caps['via_hole_min'], caps['via_annular_min'], caps['trace_min'],
           caps['tht_annular_min'], caps['mask_bridge_min'], caps['edge_cnc'], caps['edge_vcut']),
    ]
    sm = meta.get('smt')
    if sm and caps.get('smt'):
        s = caps['smt']
        out.append('装配档案 %s —— 钢网厚 %.2fmm，面积比 ≥%.2f，宽厚比 ≥%.2f；'
                   '器件间距 %.2f/%.2f/%.2f mm（硬限/阻容/IC），器件到板边 ≥%.2f mm'
                   % (sm['id'], s['stencil_thk'], s['stencil_area_ratio_min'],
                      s['stencil_aspect_ratio_min'], s['comp_gap_hard'], s['comp_gap_min'],
                      s['comp_gap_ic'], s['comp_edge_min']))
    elif meta.get('smt_missing'):
        out.append(meta['smt_missing'])
    return out
