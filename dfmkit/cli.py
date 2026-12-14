# -*- coding: utf-8 -*-
"""命令行入口：把几何数据 + DRC 结果喂进同一条流水线，输出统一报告。

用法:
  python -m dfmkit.cli --dir board3 --drc board3_drc.json \
      --silk gb3/Gerber_TopSilkscreenLayer.GTO --project DFM-BadCase --md out.md
"""
import argparse, json, os, sys

from . import geom, dfm, drc, merge, profiles, render
from .core import Report


def load_data(d):
    bf = geom.load(os.path.join(d, 'board_final.json'))
    pads = None
    for name in ('mask_pads.json', 'freepads.json'):
        p = os.path.join(d, name)
        if os.path.exists(p):
            pads = geom.load(p)
            break
    if pads is None:
        pads = bf['pads']
    pads = [geom.normalize_pad(dict(p)) for p in pads]

    dz = {}
    for p in bf['pads']:
        dz[(round(p['x'], 2), round(p['y'], 2))] = p.get('d')
    for p in pads:
        if not p.get('d'):
            p['d'] = dz.get((round(p['x'], 2), round(p['y'], 2)), str(p.get('num', '')))

    vp = os.path.join(d, 'vias_detail.json')
    vias = geom.load(vp) if os.path.exists(vp) else bf['vias']
    # 老导出的 board_final 只存了直径、没存孔径，算不出焊环。
    # 丢掉而不是补一个假孔径——补了就会得出一个看着像真的结论。
    dropped = 0
    if not os.path.exists(vp):
        keep = []
        for v in vias:
            if isinstance(v, dict) and v.get('hole') is not None and v.get('d') is not None:
                keep.append(v)
            else:
                dropped += 1
        vias = keep

    lines = [((l['x1'], l['y1']), (l['x2'], l['y2']), l['w'], l['layer'], l.get('net') or '')
             for l in bf['lines']]
    out = geom.outline_bbox(bf['outline'][0])
    return {'pads': pads, 'vias': vias, 'lines': lines, 'out': out,
            'outline': bf['outline'], 'dropped_vias': dropped}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', help='几何数据目录')
    ap.add_argument('--drc', help='getDrcResult() 的 JSON 文件')
    ap.add_argument('--silk', help='顶层丝印 Gerber(GTO)')
    ap.add_argument('--project', default='project')
    ap.add_argument('--profile', default='jlc-2l-1oz', help='工艺档案 id 或 JSON 路径')
    ap.add_argument('--list-profiles', action='store_true', help='列出内置档案')
    ap.add_argument('--json', help='输出 JSON 路径')
    ap.add_argument('--md', help='输出 Markdown 路径')
    ap.add_argument('--html', help='输出单文件 HTML 报告（板子俯视图 + 违规定位）')
    a = ap.parse_args(argv)

    if a.list_profiles:
        for pid in profiles.list_ids():
            m, c = profiles.load(pid)
            print('%-14s %s' % (pid, m.get('name')))
        for pid in profiles.list_ids('smt'):
            m, _ = profiles.load(pid, with_smt=False)
            print('%-14s %s（装配档：自动叠加到上面任一板材档，不用单独选）'
                  % (pid, m.get('name')))
        return 0

    if not a.dir:
        ap.error('需要 --dir 指定几何数据目录')
    data = load_data(a.dir)
    pmeta, caps = profiles.load(a.profile)

    bw = (data['out'][2] - data['out'][0])
    bh = (data['out'][3] - data['out'][1])
    rep = Report(a.project, '%.1f × %.1f mm' % (bw * geom.MIL, bh * geom.MIL))
    rep.meta = {'profile': pmeta, 'banner': profiles.describe(pmeta, caps),
                'pads': len(data['pads']), 'vias': len(data['vias']), 'lines': len(data['lines'])}

    for f in dfm.run(data, caps, a.silk):
        rep.add(f)

    if a.drc:
        raw = json.load(open(a.drc, encoding='utf-8'))
        df, state, total = drc.load(raw)
        rep.meta['drc'] = {'state': state, 'total': total}
        rep.findings = merge.merge(df, rep.findings)

    print(rep.text())
    if a.json:
        json.dump(rep.to_dict(), open(a.json, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if a.md:
        open(a.md, 'w', encoding='utf-8').write(rep.markdown())
    if a.html:
        silk_name = os.path.basename(a.silk) if a.silk else None
        cmd = 'python -m dfmkit.cli --dir %s --drc %s%s --project %s --profile %s' % (
            os.path.basename(os.path.abspath(a.dir)) or 'geometry',
            os.path.basename(a.drc) if a.drc else '<drc.json>',
            (' --silk %s' % os.path.basename(a.silk)) if a.silk else '',
            a.project, a.profile)
        open(a.html, 'w', encoding='utf-8').write(
            render.html(rep, data, silk_name=silk_name, command=cmd))
    return 0


if __name__ == '__main__':
    sys.exit(main())
