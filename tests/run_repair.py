# -*- coding: utf-8 -*-
"""受限自动修复（repair.py）的离线回归。不依赖 EDA，全部在合成工程上跑。

    python tests/run_repair.py            # 离线断言
    python tests/run_repair.py --real     # 追加：真工程副本上试改（有 EDA 工程就行，不导出）

每条断言的失败信息都以「修复：」开头，方便和别的测试混在一个日志里找。
"""
import hashlib, io, json, math, os, shutil, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit.core import Report, Finding
from dfmkit import repair

FAILS = []


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL 修复：%s' % msg)


# ---------- 合成工程 ----------

FAKE = '''{"type":"DOCHEAD","ticket":1}||{"docType":"PCB"}|
{"type":"VIA","ticket":10,"id":"v1"}||{"netName":"GND","centerX":100,"centerY":50,"holeDiameter":12,"viaDiameter":24,"viaType":"NORMAL"}|
{"type":"VIA","ticket":11,"id":"v2"}||{"netName":"VCC","centerX":200,"centerY":50,"holeDiameter":10,"viaDiameter":22,"viaType":"NORMAL"}|
{"type":"PAD","ticket":12,"id":"p1"}||{"netName":"","layerId":12,"num":"4","centerX":10,"centerY":-20,"relativeAngle":90,"hole":{"holeType":"SLOT","width":55.12,"height":19.686},"defaultPad":{"padType":"OVAL","width":39.37,"height":78.74},"plated":true}|
{"type":"PAD","ticket":13,"id":"p2"}||{"num":"5","hole":{"holeType":"SLOT","width":70.866,"height":39.37},"defaultPad":{"padType":"OVAL","width":70.866,"height":86.61},"plated":true}|
{"type":"PAD","ticket":14,"id":"p3"}||{"num":"1","hole":{"holeType":"ROUND","width":0,"height":0},"defaultPad":{"padType":"OVAL","width":23.15,"height":70.86},"plated":true}|
{"type":"LINE","ticket":15,"id":"l1"}||{"netName":"CS","startX":0,"startY":0,"endX":100,"endY":0,"width":8}|
'''


def _make_project(root):
    proj = os.path.join(root, 'board.eprj3')
    os.makedirs(os.path.join(proj, 'pcb'), exist_ok=True)
    with io.open(os.path.join(proj, 'pcb', 'PCB1.epcb2'), 'w',
                 encoding='utf-8', newline='') as f:
        f.write(FAKE)
    return proj


def _sha(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def _rep():
    """照着真机的报告形态给：改前值 + 还差多少。"""
    rep = Report('t', 't')
    rep.meta['source'] = 'eda'
    rep.add(Finding('via_hole_min', '过孔内径', 'dfm', 'warn', 'hole',
                    '52 个过孔全部 Ø0.305 mm', 0.3048, 0.30, need=0.0452, hint=''))
    rep.add(Finding('slot_width', '槽孔槽宽', 'dfm', 'warn', 'slot',
                    '6 个槽孔，最窄 0.500 mm', 0.5, 0.5, need=0.0499756, hint=''))
    rep.add(Finding('comp_edge', '器件到板边', 'dfm', 'fail', 'place',
                    '最小 0.720 mm', 0.72, 5.0, need=4.28, hint=''))
    rep.add(Finding('mask_bridge', '阻焊桥宽度', 'dfm', 'warn', 'mask',
                    '开窗间隙 0.166 mm', 0.166, 0.2, need=0.0336, hint=''))
    rep.add(Finding('trace_width', '导线宽度', 'dfm', 'warn', 'trace',
                    '最细 8 mil', 0.2032, 0.1, need=None, hint=''))
    rep.add(Finding('npth_hole_min', '无铜孔孔径', 'dfm', 'warn', 'npth',
                    '最小 Ø2.20', 2.2, 2.4, need=0.2, hint=''))
    return rep


def main(argv):
    print('== 修复：plan —— 白名单、拒绝清单、目标值')
    rep = _rep()
    cands, refused = repair.plan(rep)
    ok([c.rule for c in cands] == ['npth_hole_min', 'slot_width', 'via_hole_min'],
       'plan 收白名单里的 3 条（npth_hole_min, slot_width, via_hole_min）')
    ok([f.rule_id for f, _ in refused] == ['comp_edge', 'mask_bridge', 'trace_width'],
       'plan 把其余 3 条放进拒绝清单，且各有理由')
    ok(all(w for _, w in refused), '拒绝清单每条都带一句"为什么不改"')
    by = {c.rule: c for c in cands}
    ok(abs(by['via_hole_min'].after_mil - 13.8) < 1e-9,
       '过孔目标 = measured+need 向上取 0.1 mil（13.78 → 13.8）')
    ok(abs(by['slot_width'].after_mm - 0.55118) < 1e-4,
       '槽宽目标 = 21.7 mil = 0.5512 mm')
    ok(by['via_hole_min'].factor == 1 and by['slot_width'].factor == 1,
       '这两条的"量的是直径"，倍率都是 1')

    # via_annular 的倍率是 2：环宽差一半
    rep2 = Report('t', 't')
    rep2.add(Finding('via_annular_min', '过孔焊环', 'dfm', 'warn', 'annular',
                     '环宽 0.152', 0.1524, 0.1, need=0.0203, hint=''))
    c2, _ = repair.plan(rep2)
    ok(len(c2) == 1 and abs(c2[0].after_mil - 7.6) < 1e-9,
       '焊环要加 0.0203 mm，焊盘直径加 2 倍：(0.1524+2×0.0203) mm → 7.6 mil')

    print('== 修复：fix —— 落改、值匹配定位、补铜、源工程不动')
    tmp = tempfile.mkdtemp(prefix='dfm_repair_')
    try:
        src = _make_project(tmp)
        src_sha = _sha(os.path.join(src, 'pcb', 'PCB1.epcb2'))
        dst = os.path.join(tmp, 'copy')
        patch, refused = repair.fix(src, dst, rep, 'PCB1')
        ok(len(patch.edits) == 2, '只落 2 处：v1 过孔 + p1 窄槽（v2/p2 数值不同不受牵连）')
        ev = [e for e in patch.edits if e.rule == 'via_hole_min'][0]
        ok(ev.type == 'VIA' and abs(ev.before - 12.0) < 1e-9 and abs(ev.after - 13.8) < 1e-9,
           'v1 孔径 12 → 13.8 mil')
        ok([('viaDiameter', 24.0, 25.8)] == [(x[0], x[1], x[2]) for x in ev.extras],
           'v1 补铜：焊盘 24 → 25.8（环宽锁死 6 mil）')
        sp = [e for e in patch.edits if e.rule == 'slot_width'][0]
        ok(sp.field == 'hole.height' and abs(sp.before - 19.686) < 1e-9,
           'p1 槽的窄轴 height 19.686 → 21.7')
        ok([('defaultPad.width', 39.37, 41.384)] == [(x[0], x[1], x[2]) for x in sp.extras],
           'p1 补铜落在铜皮 width 轴（交叉配对：铜皮宽对着槽高）')
        ok(_sha(os.path.join(src, 'pcb', 'PCB1.epcb2')) == src_sha,
           '源工程一个字节没动')
        # 改后的文件读得回来、且只有那 2 行变了
        after_lines = io.open(os.path.join(dst, 'pcb', 'PCB1.epcb2'), 'r',
                              encoding='utf-8', newline='').read().split('\n')
        before_lines = FAKE.split('\n')
        diff = [i for i, (x, y) in enumerate(zip(before_lines, after_lines)) if x != y]
        ok(len(diff) == 2, '整个文件只有 2 行被改（"只改一个数"不重排整行）')
        b1 = json.loads(after_lines[1].split('||')[1].strip('|'))
        ok(b1['holeDiameter'] == 13.8 and b1['viaDiameter'] == 25.8,
           '改后行里 holeDiameter=13.8、viaDiameter=25.8（紧凑分隔符保持原样）')
        ok(patch.sha_after and patch.sha_after != patch.sha_before, '账本记了改前/改后 sha')

        print('== 修复：白名单里但没落地的（封装库孔）')
        ok(any('封装库' in why for _, why in patch.skipped),
           'npth_hole_min 没落地，理由点名"孔定义在封装库里"（p3 孔径 0/0）')

        print('== 修复：revert —— 逐字节还原')
        repair.revert(patch)
        ok(_sha(os.path.join(dst, 'pcb', 'PCB1.epcb2')) == patch.sha_before,
           '回滚后 sha256 与修复前一致')

        print('== 修复：reapply —— 归因回滚后从快照重放')
        patch, _ = repair.fix(src, dst, rep, 'PCB1')          # 重新落一遍
        repair.reapply(patch, src, keep_rules={'slot_width'})  # 假装复核否掉了 via_hole_min
        ok(sorted(patch.rejected) == ['via_hole_min'], '账本记下被否的是 via_hole_min')
        ok([e.rule for e in patch.edits] == ['slot_width'], '保留的只剩 slot_width')
        lines = io.open(os.path.join(dst, 'pcb', 'PCB1.epcb2'), 'r',
                        encoding='utf-8', newline='').read().split('\n')
        b1 = json.loads(lines[1].split('||')[1].strip('|'))
        ok(b1['holeDiameter'] == 12 and b1['viaDiameter'] == 24,
           '被否的过孔回到原值（12 / 24）')
        b3 = json.loads(lines[3].split('||')[1].strip('|'))
        ok(b3['hole']['height'] == 21.7 and b3['defaultPad']['width'] == 41.384,
           '保留的槽照常带着补铜落上')
        repair.revert(patch)   # reapply 后账本的 text_before 仍是原文，还能整体还原
        ok(_sha(os.path.join(dst, 'pcb', 'PCB1.epcb2')) == patch.sha_before,
           '重放后再整体回滚，仍逐字节还原')

        print('== 修复：护栏')
        for bad in (src, os.path.join(src, 'pcb')):
            try:
                repair.copy_project(src, bad)
                ok(False, '拒绝写回原工程（%s）' % bad)
            except ValueError:
                ok(True, '拒绝写回原工程（%s）' % os.path.basename(bad))
        try:
            repair.fix(src, src, rep)
            ok(False, 'fix() 也拒绝目标=源')
        except ValueError:
            ok(True, 'fix() 也拒绝目标=源')

        print('== 修复：render_md —— 账目里该有的都在')
        md = repair.render_md(patch, None, refused)
        for word in ('slot_width', '补铜', '没自动改的', '封装库', 'sha256'):
            ok(word in md, 'repair.md 里有「%s」' % word)

        if '--real' in argv and os.path.isdir(
                os.path.join(ROOT, '..', '555呼吸灯板', 'LiIon-555-BreathLight.eprj3')):
            print('== 修复：真工程副本（--real，只改不导出）')
            real = os.path.abspath(os.path.join(ROOT, '..', '555呼吸灯板',
                                                'LiIon-555-BreathLight.eprj3'))
            dst2 = os.path.join(tmp, 'realcopy')
            from dfmkit import recheck as _rc
            rp = _rc.load(os.path.join(ROOT, 'out', 'real', 'report.json')) \
                if os.path.exists(os.path.join(ROOT, 'out', 'real', 'report.json')) else rep
            p2, _ = repair.fix(real, dst2, rp)
            ok(len(p2.edits) == 56, '真工程 56 处 = 52 过孔 + 4 窄槽')
            ok(sorted(p2.rejected if hasattr(p2, 'rejected') else []) == [],
               '真工程这轮没有归因回滚（还没跑复核）')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILS:
        print('修复：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('修复：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
