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
]

# 可选字段的兜底（仅影响判定措辞，不影响工艺数值）
OPTIONAL = {
    'silk_clear': 0.0,        # 丝印与阻焊开窗的最小间隙
    'limit_epsilon': 0.005,   # 判定"正好卡在极限"的容差
    'slot_warn_margin': 0.05,  # 槽宽接近下限多少算预警
}


def list_ids():
    if not os.path.isdir(DIR):
        return []
    return sorted(f[:-5] for f in os.listdir(DIR) if f.endswith('.json'))


def load(spec='jlc-2l-1oz'):
    """spec 可以是档案 id，也可以是外部 JSON 路径。"""
    if spec is None:
        spec = 'jlc-2l-1oz'
    cand = [spec, os.path.join(DIR, spec), os.path.join(DIR, spec + '.json')]
    path = next((p for p in cand if os.path.exists(p)), None)
    if not path:
        raise SystemExit('找不到工艺档案 %r，可用：%s' % (spec, ', '.join(list_ids())))

    with open(path, encoding='utf-8') as f:
        raw = json.load(f)

    caps = {k: v for k, v in raw.items() if not k.startswith('_')}
    missing = [k for k in REQUIRED if k not in caps]
    if missing:
        raise SystemExit('档案 %s 缺少字段：%s' % (os.path.basename(path), ', '.join(missing)))
    for k, v in OPTIONAL.items():
        caps.setdefault(k, v)

    meta = {k[1:]: v for k, v in raw.items() if k.startswith('_')}
    meta['path'] = path
    meta.setdefault('id', os.path.basename(path)[:-5])
    meta.setdefault('name', meta['id'])
    return meta, caps


def describe(meta, caps):
    """给报告头用的两行摘要"""
    return [
        '工艺档案 %s —— %s' % (meta['id'], meta['name']),
        '关键边界 过孔 Ø%.2f/环宽 %.2f · 线宽 %.2f · 插件环宽 %.2f · 阻焊桥 %.2f · 板边 %.2f(CNC)/%.2f(V-CUT)'
        % (caps['via_hole_min'], caps['via_annular_min'], caps['trace_min'],
           caps['tht_annular_min'], caps['mask_bridge_min'], caps['edge_cnc'], caps['edge_vcut']),
    ]
