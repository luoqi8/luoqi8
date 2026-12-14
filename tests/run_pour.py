# -*- coding: utf-8 -*-
"""铺铜对象化自检：铜皮到底是不是"一块有身份的东西"。

以前铺铜在数据里只是"一堆描边线段 + 几个包围盒"。线段能回答"铜离板边多远"
（数字一直是对的），但回答不了两个问题，而这两个问题正是报告可信度的根：

  1. 这个无铜孔是**落在铜里**、还是仅仅离边界近？包围盒判不出来——孔在大 GND 皮的
     包围盒里、却落在挖空处，是这块板的常态。只有多边形能判。
  2. "最近那块铜"到底是哪块？线段没有名字，只能说"走线 (12.0,405.0) 8 mil"，
     而那 8 mil 是导出笔宽、不是设计线宽。

所以这里把四件事钉成断言：

  1. **升成对象**：8 块铺铜（顶 7 / 底 1），每块带多边形、笔宽、面积、层、label；
  2. **归属正确**：铜到板边的"最近那块铜"必须点名到"铺铜区 #k"，不是"走线"，
     数值不许变（0.257 mm —— 这是几何内核的指纹）；
  3. **判定真的会红**：把一个无铜孔搬进地铜皮里 → npth_in_pour FAIL，并给出
     anti-pad 半径；同一块板上没有孔在铜里时，这条**不出现**（不许凭空报）；
  4. **数据源缺铺铜时说"未查"**：EDA 私有导出（board_final.json）不含铺铜，
     报告必须写"未查 铺铜"，不能静默少一行让"全绿"被读成"铜皮也没事"。

另外两条防回退：
  · 预筛（_pour_near）**不许改答案**——把预筛关掉重跑，数值必须一模一样；
  · 负片（%LPC）在场时"孔在铜里"不可信，规则必须让路、报告里写明按正片近似。

    python tests/run_pour.py
"""
import os
import re
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import dfm, geom, gerber, fromgerber, pipeline, profiles

CASE = os.path.join(ROOT, 'cases', 'case1')
GDIR = os.path.join(CASE, 'gerber')
ZIP = os.path.join(GDIR, 'Gerber.zip')
EDA = os.path.join(CASE, 'geometry')

N_POUR = 8            # case1 实测：顶层 7 块 + 底层 1 块
N_TOP = 7
EDGE_WANT = 0.257     # 铜到板边（mm）：升级铺铜对象后必须不变
TRACE_WANT = 0.254    # 最细线宽 10 mil：铺铜描边（8 mil）不算走线


def _find(rep, rid):
    for f in rep.findings:
        if f.rule_id == rid:
            return f
    return None


def _interior(pour, margin=1.0):
    """在这块铺铜的内部找一个离边界 ≥ margin(mm) 的点（mil）。找不到返回 None。

    不能直接用包围盒中心：地铜皮中间常被挖空（避开过孔/走线），中心往往不在铜里。
    """
    x0, y0, x1, y1 = pour['bbox']
    step = 0.2 / geom.MIL
    m = margin / geom.MIL
    y = y0
    while y <= y1:
        x = x0
        while x <= x1:
            if geom.poly_contains(pour['poly'], x, y) and \
                    geom.poly_pt_dist(pour['poly'], x, y) >= m:
                return (x, y)
            x += step
        y += step
    return None


def _move_hole_into(data, pour, pt):
    """把一个无铜孔搬到 pt（mil）：模拟"这个孔放在了地铜皮上"。"""
    for p in data['pads']:
        if p['hole'] and not p.get('metal'):
            p['x'], p['y'] = pt
            return p
    return None


def main():
    if not os.path.exists(ZIP):
        print('缺少夹具 %s' % ZIP)
        return 1

    bad = []
    print('\n铺铜对象化（case1 Gerber 包）：')
    rep, data = pipeline.analyse(GDIR, name='case1g')
    pours = data.get('pours') or []

    # ---- 1. 铺铜升成对象 ----
    if len(pours) != N_POUR:
        bad.append('铺铜对象数 %d，期望 %d' % (len(pours), N_POUR))
    top = [p for p in pours if p['lay'] == 1]
    bot = [p for p in pours if p['lay'] == 2]
    if len(top) != N_TOP or len(bot) != N_POUR - N_TOP:
        bad.append('铺铜分层不对：顶 %d / 底 %d' % (len(top), len(bot)))
    if any(len(p['poly']) < 3 or p['w'] <= 0 or p['area'] <= 0 for p in pours):
        bad.append('有铺铜对象缺多边形/笔宽/面积')
    if any(not re.search(r'铺铜区 #\d+（.+，[\d.]+ mm²）', p['label']) for p in pours):
        bad.append('label 不是"铺铜区 #k（层，面积）"格式：%s'
                   % [p['label'] for p in pours][:2])
    big = max(pours, key=lambda p: p['area'])
    print('  对象 %d 块（顶 %d / 底 %d），最大 %s，笔宽 %.1f mil'
          % (len(pours), len(top), len(bot), big['label'], big['w']))

    # ---- 2. 铜到板边归属到块，数值不变 ----
    ec = _find(rep, 'edge_copper')
    if ec is None:
        bad.append('没有 edge_copper 条目')
    else:
        print('  edge_copper   %s | 最小 %.3f mm @ %s' % (ec.severity, ec.measured or 0, ec.where))
        if abs((ec.measured or 0) - EDGE_WANT) > 0.002:
            bad.append('铜到板边 %.4f 漂了，期望 %.4f（几何核被改动了）'
                       % (ec.measured or 0, EDGE_WANT))
        if '铺铜区' not in (ec.where or ''):
            bad.append('铜到板边没点到铺铜块：%s' % ec.where)
        if '走线' in (ec.where or ''):
            bad.append('铜到板边还归给走线了：%s' % ec.where)

    # ---- 3. 铺铜单独一行（按块点名），不重复出 fail ----
    pe = _find(rep, 'pour_edge')
    if pe is None:
        bad.append('没有 pour_edge（铺铜到板边按块）条目')
    else:
        print('  pour_edge     %s | %s' % (pe.severity, pe.detail))
        if pe.severity != 'info':
            bad.append('pour_edge 应为 info（fail 由 edge_copper 出，不能数两遍），实为 %s'
                       % pe.severity)
        if '顶层 %d 块' % N_TOP not in (pe.detail or ''):
            bad.append('pour_edge 没数对分层：%s' % (pe.detail or '')[:60])
        if pe.count != N_POUR:
            bad.append('pour_edge count %d，期望 %d' % (pe.count, N_POUR))

    # ---- 4. 描边不算走线：最细线宽仍是 10 mil ----
    tw = _find(rep, 'trace_width')
    if tw is None:
        bad.append('没有 trace_width 条目')
    elif abs((tw.measured or 0) - TRACE_WANT) > 0.002:
        bad.append('最细线宽 %.4f，期望 %.4f（8 mil 的铺铜描边被当成走线了）'
                   % (tw.measured or 0, TRACE_WANT))

    # ---- 5. 干净的板子上，不许凭空报"孔在铜里" ----
    if _find(rep, 'npth_in_pour') is not None:
        bad.append('板上没有孔落在铜里，却报了 npth_in_pour（假阳性）')
    print('  npth_in_pour  无（4 个无铜孔都在铜外）')

    # ---- 6. 注入：把一个无铜孔搬进地铜皮 ----
    tgt, pt = None, None
    for p in sorted(top, key=lambda q: -q['area']):
        pt = _interior(p)
        if pt:
            tgt = p
            break
    if tgt is None:
        bad.append('找不到铺铜内部的注入点（几何解析可能坏了）')
    else:
        hole = _move_hole_into(data, tgt, pt)
        caps = profiles.load('jlc-2l-1oz')[1]
        F = dfm.run(data, caps, data.get('silk_path'))
        hit = None
        for f in F:
            if f.rule_id == 'npth_in_pour':
                hit = f
        if hole is None:
            bad.append('没有无铜孔可注入')
        elif hit is None:
            bad.append('把 %s 搬进 %s 后没报 npth_in_pour' % (hole['num'], tgt['label']))
        else:
            print('  注入后         %s | %s' % (hit.severity, hit.detail))
            print('                 hint: %s' % (hit.hint or '')[:80])
            if hit.severity != 'fail':
                bad.append('孔整孔落在铜里应为 fail，实为 %s' % hit.severity)
            if tgt['label'] not in (hit.detail or '') + ' '.join(hit.evidence or []):
                bad.append('npth_in_pour 没点名是哪块铜皮：%s' % hit.detail)
            if 'anti-pad' not in (hit.hint or ''):
                bad.append('npth_in_pour 没给出隔离环改法：%s' % (hit.hint or '')[:60])
            ap = geom.hole_dim(hole['hole']) * geom.MIL + 2 * caps['npth_void_min']
            if not re.search(r'Ø%.2f mm' % ap, hit.hint or ''):
                bad.append('anti-pad 直径算错（应为 Ø%.2f mm）：%s' % (ap, hit.hint or ''))

            # ---- 7. 预筛不改答案：关掉 _pour_near 重跑，数字必须一模一样 ----
            orig = dfm._pour_near
            dfm._pour_near = lambda *a: True
            try:
                F2 = dfm.run(data, caps, data.get('silk_path'))
            finally:
                dfm._pour_near = orig
            h2 = [f for f in F2 if f.rule_id == 'npth_in_pour']
            v1 = [f for f in F if f.rule_id == 'npth_void_min']
            v2 = [f for f in F2 if f.rule_id == 'npth_void_min']
            if (h2[0].detail if h2 else None) != hit.detail:
                bad.append('预筛（_pour_near）改变了结论：%s ≠ %s'
                           % (hit.detail, h2[0].detail if h2 else 'None'))
            if (v1[0].measured if v1 else None) != (v2[0].measured if v2 else None):
                bad.append('预筛改变了 npth_void_min 的数值')
            print('  预筛校验      关掉预筛后结论一致')

            # ---- 8. 负片在场：这条必须让路，并在报告里写明 ----
            # 要**全部**铺铜都标负片才算"让路"：无铜孔是通孔，同一位置顶层、底层
            # 各有一块铜皮盖着是常态，只标顶层的话底层那块照样该报。
            for p in data['pours']:
                p['neg'] = True
            F3 = dfm.run(data, caps, data.get('silk_path'))
            if any(f.rule_id == 'npth_in_pour' for f in F3):
                bad.append('%LPC 负片在场时仍报 npth_in_pour（按正片近似会把挖空当铜）')
            sc3 = [f for f in F3 if f.rule_id == 'pour_scope']
            if not sc3 or '负片' not in (sc3[0].detail or ''):
                bad.append('负片在场时 pour_scope 没写明"按正片近似/不查"：%s'
                           % (sc3[0].detail if sc3 else '无这条'))
            else:
                print('  负片校验      %s' % (sc3[0].detail or '')[:78])

    # ---- 9. 判据：只有填充、没有描边的多边形不是铺铜（是异形焊盘） ----
    roles = gerber.read_package(ZIP)
    lay_path = roles.get('top_copper')
    if not lay_path:
        bad.append('包里没解析出顶层铜层')
    else:
        lay_top = gerber.parse_gerber(lay_path)
        segs = [s for s in (data.get('pour_segs') or ()) if s[3] == 1]
        n_fill = len(lay_top.region_polys)
        n_no_seg = len(fromgerber._build_pours(lay_top, 1, []))
        n_seg = len(fromgerber._build_pours(lay_top, 1, segs))
        print('  判据          顶层填充多边形 %d，带描边的 %d，无描边时 %d'
              % (n_fill, n_seg, n_no_seg))
        if n_no_seg != 0:
            bad.append('没有描边也认成了铺铜（%d 块）：异形焊盘会被安上"铺铜到板边"' % n_no_seg)
        if n_seg != N_TOP:
            bad.append('带描边的铺铜 %d 块，期望 %d' % (n_seg, N_TOP))

    # ---- 10. %LPC 负片要被认出来（否则"孔在铜里"会误判） ----
    z = zipfile.ZipFile(ZIP)
    gtl = [n for n in z.namelist() if n.lower().endswith('.gtl')]
    if not gtl:
        bad.append('包里没有 .GTL，无法验负片识别')
    else:
        txt = z.read(gtl[0]).decode('utf-8', 'replace')
        d = tempfile.mkdtemp(prefix='pour-')
        try:
            p = os.path.join(d, 'neg.gtl')
            with open(p, 'w', encoding='utf-8', newline='') as f:
                f.write(txt.replace('M02*', '%LPC*%\nM02*'))
            lneg = gerber.parse_gerber(p)
            if not lneg.lpc:
                bad.append('%%LPC 没被数出来（lpc=%d）' % lneg.lpc)
            if len(lneg.region_polys) != n_fill:
                bad.append('负片注入影响了区域解析：%d ≠ %d'
                           % (len(lneg.region_polys), n_fill))
            nb = fromgerber._build_pours(lneg, 1, segs)
            if not nb or not all(x['neg'] for x in nb):
                bad.append('负片标记没带到铺铜对象上：%s'
                           % [(x['label'], x['neg']) for x in nb][:2])
            else:
                print('  负片识别      %d 块铺铜都带上 neg 标记' % len(nb))
        finally:
            for fn in os.listdir(d):
                os.remove(os.path.join(d, fn))
            os.rmdir(d)

    # ---- 11. EDA 侧：看不到铺铜时必须说"未查" ----
    rep4, data4 = pipeline.analyse(EDA, name='case1e')
    if 'pours' in data4:
        bad.append('EDA 私有导出不该有 pours 字段（有的话说明来源判定变了）')
    sc = _find(rep4, 'pour_scope')
    if sc is None:
        bad.append('EDA 侧没有 pour_scope 条目') 
    else:
        print('  EDA 侧 scope   %s' % (sc.detail or '')[:78])
        if '未查' not in (sc.detail or ''):
            bad.append('EDA 侧 pour_scope 没写"未查"：%s' % (sc.detail or ''))
        if '不导铺铜' not in (sc.detail or ''):
            bad.append('EDA 侧 pour_scope 没说清为什么没查：%s' % (sc.detail or ''))
    if _find(rep4, 'pour_edge') is not None:
        bad.append('EDA 侧没有铺铜数据，却出了 pour_edge')
    if _find(rep4, 'npth_in_pour') is not None:
        bad.append('EDA 侧没有铺铜数据，却出了 npth_in_pour')

    for b in bad:
        print('    ✗ ' + b)
    print()
    print('全部通过' if not bad else '存在 %d 项失败' % len(bad))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
