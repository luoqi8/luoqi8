# -*- coding: utf-8 -*-
"""流水线：把"一堆文件"变成"一份 Report"。

被三个入口共用：
  - run.py       命令行
  - app.py       本地界面（上传后检测）
  - tests/       回归

只做组装，不写业务规则：规则在 dfm.py，覆盖合并在 merge.py，出图在 render.py。
"""
import json, os

from . import geom, dfm, drc, merge, profiles
from .cli import load_data
from .core import Report

# 一次检测最少需要什么：board_final.json。其余能缺，缺了降级并在报告里写明。
REQUIRED = ('board_final.json',)


def analyse(gdir, drc_path=None, silk=None, name='project', profile='jlc-2l-1oz',
            caps_override=None, notes=None):
    """返回 (Report, data)。notes 会追加到报告头，用于说明数据缺口。"""
    data = load_data(gdir)
    pmeta, caps = profiles.load(profile)
    if caps_override:
        caps = dict(caps, **caps_override)

    bw = (data['out'][2] - data['out'][0]) * geom.MIL
    bh = (data['out'][3] - data['out'][1]) * geom.MIL
    rep = Report(name, '%.1f × %.1f mm' % (bw, bh))
    rep.meta = {'profile': pmeta, 'banner': list(profiles.describe(pmeta, caps)),
                'pads': len(data['pads']), 'vias': len(data['vias']), 'lines': len(data['lines'])}
    if data.get('dropped_vias'):
        notes = list(notes or []) + [
            '数据不全：%d 个过孔缺孔径字段（未提供 vias_detail.json），过孔内径/焊环/孔壁间距三项未检查'
            % data['dropped_vias']]
    if notes:
        rep.meta['banner'].extend(notes)

    for f in dfm.run(data, caps, silk):
        rep.add(f)

    if drc_path:
        df, state, total = drc.load(json.load(open(drc_path, encoding='utf-8')))
        rep.meta['drc'] = {'state': state, 'total': total}
        rep.findings = merge.merge(df, rep.findings)
    return rep, data


def verdict(rep):
    c = rep.counts()
    if c['fail']:
        return '不可直接下单 — %d 项越界，%d 项踩线' % (c['fail'], c['warn'])
    if c['warn']:
        return '可下单，但有 %d 项踩在工艺边缘' % c['warn']
    return '无越界项'


def _walk(root):
    for d, _, fs in os.walk(root):
        for f in fs:
            yield os.path.join(d, f)


def locate(root):
    """在上传目录里找一套数据。返回 (gdir, drc, silk, notes)。

    容忍"只给了一个 board_final.json"——降级跑几何规则，并把缺口写进报告。
    """
    board = drc_p = silk_p = None
    for p in _walk(root):
        low = os.path.basename(p).lower()
        if low == 'board_final.json' and board is None:
            board = p
        elif low == 'drc.json' and drc_p is None:
            drc_p = p
        elif low.endswith('.gto') and silk_p is None:
            silk_p = p
    if board is None:
        raise ValueError('没找到 board_final.json —— 请上传导出的几何数据（或整个工程目录/压缩包）')

    gdir = os.path.dirname(board)
    notes = []
    if drc_p is None:
        notes.append('数据不全：未提供 drc.json，本次只有几何规则生效，无 DRC 合并与覆盖对照')
    if silk_p is None:
        notes.append('数据不全：未提供顶层丝印 GTO，丝印压焊盘未检查')
    have = lambda n: os.path.exists(os.path.join(gdir, n))
    if not have('mask_pads.json'):
        notes.append('数据不全：缺 mask_pads.json，阻焊桥按板级默认 2 mil 开窗近似')
    if not have('vias_detail.json'):
        # board_final 有可能只存了直径没存孔径（早期导出），那种情况下过孔算不出焊环
        miss_hole = False
        try:
            bf = json.load(open(board, encoding='utf-8'))
            bf = bf.get('value', bf) if isinstance(bf, dict) else bf
            vs = bf.get('vias') or []
            miss_hole = bool(vs) and any(v.get('hole') is None for v in vs if isinstance(v, dict))
        except Exception:
            pass
        if miss_hole:
            notes.append('数据不全：过孔只有直径、没有孔径，过孔内径/焊环/孔壁间距三项未检查')
        else:
            notes.append('数据不全：缺 vias_detail.json，过孔数据取自 board_final')
    return gdir, drc_p, silk_p, notes
