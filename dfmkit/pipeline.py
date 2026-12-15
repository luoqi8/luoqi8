# -*- coding: utf-8 -*-
"""流水线：把"一堆文件"变成"一份 Report"。

被三个入口共用：
  - run.py       命令行
  - app.py       本地界面（上传后检测）
  - tests/       回归

只做组装，不写业务规则：规则在 dfm.py，覆盖合并在 merge.py，出图在 render.py。
"""
import json, os

from . import geom, dfm, drc, merge, profiles, cost
from .cli import load_data
from .core import Report

# 一次检测最少需要什么：board_final.json。其余能缺，缺了降级并在报告里写明。
REQUIRED = ('board_final.json',)


def analyse(gdir, drc_path=None, silk=None, name='project', profile=None,
            caps_override=None, notes=None):
    """返回 (Report, data)。notes 会追加到报告头，用于说明数据缺口。

    数据来源自动判定：
      · 目录里有 board_final.json → 走 EDA 私有导出（字段最全，带网络名）
      · 否则有 .GTL/.DRL 等 → 走 Gerber 通用入口（任何 EDA 都出得来）
    只找到 Gerber 时，网络名要靠几何连通性反推，阻焊开窗扩展量可能要按默认值补，
    这些都会写进报告头，不假装和私有导出一样精确。

    profile 留空表示"按层数自己挑"：包里有内层就用四层板档案。双层档案的
    最小过孔 0.30 / 线宽 0.10 / 保桥 0.20 拿去判四层板会一路误报——四层板这三项
    本来就低一档（0.20 / 0.09 / 0.10）。调用方明确指定了档案就尊重它，不覆盖。
    """
    from . import fromgerber

    data = None
    notes = list(notes or [])
    if os.path.exists(os.path.join(gdir, 'board_final.json')):
        data = load_data(gdir)
        if data.get('dropped_vias'):
            notes.append('数据不全：%d 个过孔缺孔径字段（未提供 vias_detail.json），'
                         '过孔内径/焊环/孔壁间距三项未检查' % data['dropped_vias'])
        if not silk:
            notes.append('数据不全：未提供顶层丝印 GTO，丝印压焊盘未检查')
    else:
        try:
            data, gnotes = fromgerber.load_package(gdir)
        except ValueError as e:
            raise ValueError('%s（也没有找到 Gerber 铜层：可以直接拖入导出的 Gerber 压缩包）' % e)
        notes = gnotes + notes
        if not silk:
            # Gerber 包里自带丝印层，直接用，省得用户单独找文件。
            # 不能只扫目录：包是 zip 时文件在临时目录里，扫 gdir 什么也扫不到，
            # 结果 run.py --gerber 比检测台上传少报一条"丝印压焊盘"（6 vs 7）。
            silk = data.get('silk_path')

    if not data.get('electrical'):
        notes.append('数据不全：未提供 electrical.json（各网络电流 / 允许温升）→ 走线载流/温升未检查'
                     '（electrical.json 是设计约束，不是 EDA 导出字段）')
    if not data.get('heights'):
        notes.append('数据不全：未提供 heights.json（器件高度 / 整机限高）→ 器件限高与 3D 高度干涉未检查'
                     '（导出无高度字段，需 BOM/装配给）')

    # 工艺档：调用方指定了就照办；没指定就按层数挑（内层数决定是双层还是多层）
    n_inner = len(dfm.inner_layers(data))
    if not profile:
        profile = 'jlc-4l-1oz' if n_inner else 'jlc-2l-1oz'
        if n_inner:
            notes.append('板上有 %d 个内层，工艺档自动按多层板判定'
                         '（最小过孔/线宽/阻焊桥都换成多层标准）；'
                         '要按别的工艺判，在下方档案里换' % n_inner)
    pmeta, caps = profiles.load(profile)
    if caps_override:
        caps = dict(caps, **caps_override)

    bw = (data['out'][2] - data['out'][0]) * geom.MIL
    bh = (data['out'][3] - data['out'][1]) * geom.MIL
    rep = Report(name, '%.1f × %.1f mm' % (bw, bh))
    rep.meta = {'profile': pmeta, 'banner': list(profiles.describe(pmeta, caps)),
                'pads': len(data['pads']), 'vias': len(data['vias']), 'lines': len(data['lines']),
                'source': 'gerber' if data.get('source') == 'gerber' else 'eda'}
    if rep.meta['source'] == 'gerber':
        rep.meta['banner'].append('数据来源 Gerber/Excellon（通用格式）：网络名由几何连通性反推')
    if notes:
        rep.meta['banner'].extend(notes)
    # 缺口/降级说明单独留一份，给检测台直接用（HTML 报告读的是 banner）
    rep.meta['notes'] = list(notes)

    for f in dfm.run(data, caps, silk):
        rep.add(f)

    if drc_path:
        df, state, total = drc.load(json.load(open(drc_path, encoding='utf-8')))
        rep.meta['drc'] = {'state': state, 'total': total}
        rep.findings = merge.merge(df, rep.findings)

    # 成本粗估：挂在 meta 上（不是 Finding）——它不是一个"问题"，
    # 而是一把尺子：改完能看出价格往哪边走、哪一项在推高。
    rep.meta['cost'] = cost.estimate(data, caps, pmeta)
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

    两种来源都认：
      · board_final.json 四件套（EDA 私有导出，字段最全）
      · Gerber/Excellon 包（通用格式，任何 EDA 都能出）
    都没有才报错，并把"两种都不行"说清楚。
    """
    board = drc_p = silk_p = None
    gerberish = []
    for p in _walk(root):
        low = os.path.basename(p).lower()
        if low == 'board_final.json' and board is None:
            board = p
        elif low == 'drc.json' and drc_p is None:
            drc_p = p
        elif low.endswith('.gto') and silk_p is None:
            silk_p = p
        elif low.endswith(('.gtl', '.gbl', '.gko')) or low.endswith('.drl'):
            gerberish.append(p)

    notes = []
    if board is not None:
        gdir = os.path.dirname(board)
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

    if gerberish:
        # 传包根目录：层文件可能散在子目录里，由 fromgerber 递归识别
        if drc_p is None:
            notes.append('Gerber 包里没有厂家的 DRC 结果：本次只有工艺规则，'
                         'DRC 盲区按全部 DFM 项计')
        if silk_p is None:
            notes.append('包里没有顶层丝印 GTO，丝印压焊盘未检查')
        return root, drc_p, silk_p, notes

    raise ValueError('没找到可用的数据：既没有 board_final.json（EDA 导出），'
                     '也没有 Gerber 层（.GTL/.GKO/.DRL）——'
                     '可以直接把嘉立创/立创/KiCad/Altium 导出的 Gerber 压缩包拖进来')
