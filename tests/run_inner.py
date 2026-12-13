# -*- coding: utf-8 -*-
"""多层板内层检查自检：内层到底查了没有、查了什么、没查什么。

为什么专门要一个测试：多层板最容易糊弄。"支持四层板"可以只是读包时不报错，
报告里加一句"内层由 EDA 的 DRC 负责"，然后该绿还是绿——用户拿到的是一份看起来
干净、实际没看内层的结论。这里把三件事钉成断言：

  1. 内层的缺陷**真的被检出**：注入一条 3 mil 走线 → trace_width FAIL 且标"内层1"；
     注入一条贴着板边的走线 → edge_copper FAIL 且标"内层2"。
  2. 内层**不冒充外层**：内层走线不参与 pad_trace（内层焊盘几何没有可靠来源），
     内层的 flash 也不会被数成新焊盘（焊盘/过孔数必须和双层时一模一样）。
  3. 报告里**明说范围**：出现 inner_scope 这条 INFO，"已查 线宽/铜到板边"写上，
     "内层焊盘间距、过孔环宽未检查"也写上。

夹具是拿 case1（一块 1650×1350 mil 的双层板）现场克隆出来的：顶层铜 → 内层1，
底层铜 → 内层2，再往内层里注入缺陷。克隆而不是从零画，是为了连铺铜、反焊盘这些
真实几何一起带上——内层的坑基本都在这些地方。

    python tests/run_inner.py
"""
import os
import re
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import fromgerber, gerber, pipeline

CASE = os.path.join(ROOT, 'cases', 'case1')
ZIP = os.path.join(CASE, 'gerber', 'Gerber.zip')

# 注入的两处内层缺陷（mm）。数值对着 jlc-4l-1oz：trace_min 0.09、edge_cnc 0.30
THIN_MM = 0.0762          # 3 mil —— 小于四层板最小线宽，必须 FAIL
EDGE_MM = 0.2032          # 8 mil 线，中心线离板边 0.30 mm → 铜到板边只剩 0.198
EDGE_OFF_MM = 0.3048      # 中心线到板边距离


def _strip(text):
    """去掉会暴露"这是哪一层"的注释，只留画图内容。"""
    return [ln for ln in text.splitlines()
            if not ln.startswith('G04 Layer:') and not ln.startswith(';Layer:')]


def _inject(text, ap_code, ap_def, pts):
    """在文件末尾（M02 之前）追加一条独立走线。

    必须自己带 G01 和孔径选择：原文件的最后一个 D 码可能是个大焊盘，直接加
    D01 会画成一大坨铜，那测试就白做了。
    """
    body = [ln for ln in text.splitlines() if ln.strip() != 'M02*']
    out = list(body)
    out.append('%%ADD%dC,%.6f*%%' % (ap_code, ap_def))
    out.append('G01*')
    out.append('D%d*' % ap_code)
    out.append('X%dY%dD02*' % _xy(pts[0]))
    out.append('X%dY%dD01*' % _xy(pts[1]))
    out.append('M02*')
    return '\n'.join(out) + '\n'


def _xy(p):
    """mm → Gerber 4.6 格式整数（X2702285 = 2.702285 mm）。"""
    return int(round(p[0] * 1e6)), int(round(p[1] * 1e6))


def build(out_dir, out_mm):
    """把 case1 的包改成一个 4 层包，并在内层各注入一处缺陷。"""
    os.makedirs(out_dir, exist_ok=True)
    x0, y0, x1, y1 = out_mm
    ymid = (y0 + y1) / 2.0

    z = zipfile.ZipFile(ZIP)
    for name in z.namelist():
        if name.endswith('/'):
            continue
        raw = z.read(name)
        role = gerber.sniff_text(raw[:4096].decode('utf-8', 'replace')) or gerber.classify(name)
        base = os.path.basename(name)
        if role is None or role == 'paste':
            continue
        text = raw.decode('utf-8', 'replace')
        with open(os.path.join(out_dir, base), 'w', encoding='utf-8', newline='') as f:
            f.write(text)

        if role == 'top_copper':
            # 内层1：克隆顶层，注入 3 mil 细线
            body = _strip(text)
            p0 = (x0 + (x1 - x0) * 0.35, ymid)
            p1 = (x0 + (x1 - x0) * 0.55, ymid)
            txt = _inject('\n'.join(body) + '\n', 98, THIN_MM, (p0, p1))
            _write(out_dir, 'Gerber_InnerLayer1.G1', 'Copper,L2,Inr', txt)
        elif role == 'bot_copper':
            # 内层2：克隆底层，注入贴边线
            body = _strip(text)
            p0 = (x0 + EDGE_OFF_MM, y0 + (y1 - y0) * 0.3)
            p1 = (x0 + EDGE_OFF_MM, y0 + (y1 - y0) * 0.5)
            txt = _inject('\n'.join(body) + '\n', 99, EDGE_MM, (p0, p1))
            _write(out_dir, 'Gerber_InnerLayer2.G2', 'Copper,L3,Inr', txt)
    return out_dir


def _write(d, name, func, text):
    with open(os.path.join(d, name), 'w', encoding='utf-8', newline='') as f:
        f.write('%%TF.FileFunction,%s*%%\n' % func + text)


def _out_mm():
    data, _ = fromgerber.load_package(ZIP)
    return tuple(v * 0.0254 for v in data['out'])


def main():
    if not os.path.exists(ZIP):
        print('缺少夹具 %s' % ZIP)
        return 1

    base, bdata = pipeline.analyse(os.path.join(CASE, 'gerber'), name='base')
    print('\n内层检查（case1 克隆成四层，内层各注入一处缺陷）：')
    print('  双层基准      焊盘 %d  过孔 %d  FAIL %d  WARN %d'
          % (len(bdata['pads']), len(bdata['vias']),
             base.counts()['fail'], base.counts()['warn']))

    d = tempfile.mkdtemp(prefix='inner-')
    bad = []
    try:
        build(d, _out_mm())
        rep, data = pipeline.analyse(d, name='4l')
        c = rep.counts()
        print('  四层克隆      焊盘 %d  过孔 %d  FAIL %d  WARN %d  档案 %s'
              % (len(data['pads']), len(data['vias']), c['fail'], c['warn'],
                 (rep.meta.get('profile') or {}).get('id')))
        print('  内层 %s' % [(x['label'], x['segs'], x['pours']) for x in data['inner']])

        def find(rid):
            for f in rep.findings:
                if f.rule_id == rid:
                    return f
            return None

        # ---- 1. 内层细线被检出，且说清在哪一层 ----
        tw = find('trace_width')
        if tw is None:
            bad.append('内层 3 mil 细线没被 trace_width 检出')
        else:
            ev = ' '.join(tw.evidence or []) + ' ' + (tw.where or '') + ' ' + (tw.hint or '')
            print('  trace_width   %s | %s' % (tw.severity, (tw.evidence or [''])[0]))
            if tw.severity != 'fail':
                bad.append('内层 3 mil 应为 fail，实为 %s' % tw.severity)
            if '内层1' not in ev:
                bad.append('trace_width 没标明在内层1：%s' % ev.strip())
            if abs((tw.measured or 0) - THIN_MM) > 0.002:
                bad.append('trace_width 实测 %.4f，期望 %.4f' % (tw.measured or 0, THIN_MM))

        # ---- 2. 内层铜到板边被检出 ----
        ec = find('edge_copper')
        if ec is None:
            bad.append('内层贴边线没被 edge_copper 检出')
        else:
            ev = ' '.join(ec.evidence or []) + ' ' + (ec.where or '')
            print('  edge_copper   %s | %s' % (ec.severity, (ec.evidence or [''])[0]))
            if ec.severity != 'fail':
                bad.append('内层铜到板边应为 fail，实为 %s' % ec.severity)
            if '内层2' not in ev:
                bad.append('edge_copper 没标明在内层2：%s' % ev.strip())

        # ---- 3. 内层不进 pad_trace（没有可靠的内层焊盘几何） ----
        pt = find('pad_trace')
        if pt is not None:
            blob = ' '.join((pt.evidence or []) + [pt.where or '', pt.hint or ''])
            if '内层' in blob:
                bad.append('pad_trace 跑到了内层：%s' % blob[:80])
            print('  pad_trace     %s | 仅外层（%s）' % (pt.severity, (pt.evidence or [''])[0][:40]))

        # ---- 4. 内层 flash 没被数成焊盘 ----
        if len(data['pads']) != len(bdata['pads']) or len(data['vias']) != len(bdata['vias']):
            bad.append('焊盘/过孔数被内层污染：%d/%d → %d/%d'
                       % (len(bdata['pads']), len(bdata['vias']),
                          len(data['pads']), len(data['vias'])))

        # ---- 5. 内层清单与"查了什么/没查什么"要出现在报告里 ----
        inner = data.get('inner') or []
        if [x['lay'] for x in inner] != [3, 4]:
            bad.append('内层清单不对：%s' % inner)
        if any(x['segs'] <= 0 for x in inner):
            bad.append('内层没解析出线段：%s' % inner)

        sc = find('inner_scope')
        if sc is None:
            bad.append('报告里没有 inner_scope（内层检查范围）这条说明')
        else:
            blob = ' '.join([sc.detail or ''] + (sc.evidence or []))
            print('  inner_scope   %s | %s' % (sc.detail, ' / '.join(sc.evidence or [])))
            if '2 个内层' not in (sc.detail or ''):
                bad.append('inner_scope 没数对层数：%s' % sc.detail)
            if '已查' not in blob:
                bad.append('inner_scope 没写已查项：%s' % blob)
            if '未查' not in blob:
                bad.append('inner_scope 没写未查项（焊盘间距/过孔环宽）：%s' % blob)

        notes = rep.meta.get('notes') or []
        hit = [n for n in notes if '参与 线宽 / 铜到板边 检查' in n]
        if len(hit) != 2:
            bad.append('notes 里内层说明应为 2 条，实为 %d 条：%s' % (len(hit), notes))
        if any('只检查外层' in n for n in notes):
            bad.append('notes 里还留着"只检查外层"的旧说法')

        # ---- 6. 四层板不该用双层工艺档判定 ----
        pid = (rep.meta.get('profile') or {}).get('id')
        if pid != 'jlc-4l-1oz':
            bad.append('四层包没切到四层工艺档，用的是 %s' % pid)
    finally:
        shutil.rmtree(d, ignore_errors=True)

    for b in bad:
        print('    ✗ ' + b)
    print()
    print('全部通过' if not bad else '存在 %d 项失败' % len(bad))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
