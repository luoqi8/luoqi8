# -*- coding: utf-8 -*-
"""从嘉立创 EDA 专业版工程导出 dfmkit 需要的全部数据。

    python tools/export.py --project <工程.eprj3> --out <目录>

产物布局（与 cases/caseN 一致）：
    <out>/geometry/board_final.json    焊盘/器件/走线/过孔/板框
    <out>/geometry/mask_pads.json      阻焊开窗扩展 + 位号
    <out>/geometry/vias_detail.json    过孔孔径/焊盘直径
    <out>/drc.json                     原生 DRC 完整违规列表
    <out>/gerber/Gerber_TopSilkscreenLayer.GTO   顶层丝印

然后就能跑：
    python -m dfmkit.cli --dir <out>/geometry --drc <out>/drc.json \
        --silk <out>/gerber/Gerber_TopSilkscreenLayer.GTO --project <名字>

依赖：本机安装嘉立创 EDA 专业版（lceda-pro.exe）。CLI 必须在能连到编辑器窗口的会话里跑，
所以这里用一个临时会话：open → invoke×5 → session close，不污染用户已开着的窗口。
"""
import argparse
import json
import os
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
# invoke 默认的 extension id；不同版本若变，用 --ext-uuid 覆盖
EXT_UUID = 'builtin64cb04221b36f19b0d39f468a'
DEFAULT_EXE = [
    r'D:/Program Files/lceda-pro/lceda-pro.exe',
    r'C:/Program Files/lceda-pro/lceda-pro.exe',
    '/Applications/JLCEDA Pro.app/Contents/MacOS/lceda-pro',
]

# 脚本 → 产物相对路径
TIERS = [
    ('export_geometry.js',  'geometry/board_final.json'),
    ('export_pads_mask.js', 'geometry/mask_pads.json'),
    ('export_vias.js',      'geometry/vias_detail.json'),
    ('export_drc.js',       'drc.json'),
]


def find_exe(explicit=None):
    if explicit:
        return explicit
    env = os.environ.get('LCEDA_PRO')
    if env and os.path.exists(env):
        return env
    for p in DEFAULT_EXE:
        if os.path.exists(p):
            return p
    sys.exit('找不到 lceda-pro.exe，请用 --lceda 指定，或设环境变量 LCEDA_PRO')


def run(exe, argv, timeout=300):
    """跑一条 CLI 命令，返回 stdout 最后一行解析出的 JSON。"""
    p = subprocess.run([exe] + argv, capture_output=True, timeout=timeout)
    text = (p.stdout or b'').decode('utf-8', 'replace')
    for line in reversed([l for l in text.splitlines() if l.strip()]):
        line = line.strip()
        if not line.startswith('{'):
            continue
        try:
            return json.loads(line)
        except ValueError:
            continue
    err = (p.stderr or b'').decode('utf-8', 'replace')[-400:]
    sys.exit('命令失败: %s\n%s' % (' '.join(argv[:2]), err))


def _norm(p):
    return os.path.normcase(os.path.abspath(p or '')).replace('\\', '/')


def find_session(exe, project):
    """已在编辑器里打开同一工程时复用那个窗口。

    新开窗口要重新加载工程，实测在同一台机器上开多窗口后会慢到分钟级；
    复用现成会话是 30 ms 级。
    """
    want = _norm(project)
    r = run(exe, ['session', 'list'])
    for s in (r.get('value') or []):
        if s.get('status') == 'alive' and _norm(s.get('path')) == want:
            return s['sessionId']
    return None


def invoke(exe, sid, script, args=None):
    argv = ['invoke', '--session', sid, '--ext-uuid', EXT_UUID,
            '--code-file', os.path.join(HERE, script), '--timeout', '240000']
    if args:
        argv += ['--args', json.dumps(args)]
    r = run(exe, argv)
    if not r.get('ok'):
        sys.exit('%s 执行报错: %s' % (script, json.dumps(r.get('error') or r, ensure_ascii=False)[:400]))
    return r.get('value')


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def main(argv=None):
    global EXT_UUID
    ap = argparse.ArgumentParser()
    ap.add_argument('--project', help='工程文件（.eprj3 / .eprj2 / .eprj）；给了 --session 时可省')
    ap.add_argument('--out', required=True, help='数据输出目录')
    ap.add_argument('--pcb', help='工程里有多个 PCB 时指定 uuid 或名称，默认第一个')
    ap.add_argument('--lceda', help='lceda-pro 可执行文件路径')
    ap.add_argument('--session', help='直接指定会话 id；默认自动复用已打开该工程的窗口')
    ap.add_argument('--new', action='store_true', help='不复用，强制新开一个无头窗口')
    ap.add_argument('--ext-uuid', default=EXT_UUID)
    ap.add_argument('--repour', action='store_true',
                    help='导出前先让铺铜按当前焊盘/过孔重算（改过孔径/槽宽后必须加，'
                         '否则 DRC 会拿旧的 anti-pad 说事）')
    ap.add_argument('--keep-session', action='store_true', help='导出完不关会话（调试用）')
    a = ap.parse_args(argv)

    EXT_UUID = a.ext_uuid
    exe = find_exe(a.lceda)
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)

    opened = False
    sid = a.session
    if sid:
        print('[1/7] 使用指定会话 %s' % sid)
    elif a.project and not a.new:
        sid = find_session(exe, a.project)
        if sid:
            print('[1/7] 复用已打开的窗口 %s' % sid)
    if not sid:
        if not a.project:
            ap.error('需要 --project 指定工程文件（或用 --session 复用已开的窗口）')
        print('[1/7] 没有已打开的窗口，新开一个（无头）…')
        r = run(exe, ['open', '--headless', 'true', '--path', os.path.abspath(a.project)])
        v = r.get('value')
        sid = v.get('sessionId') if isinstance(v, dict) else v
        if not sid:
            sys.exit('open 未返回 sessionId: %s' % json.dumps(r, ensure_ascii=False)[:300])
        opened = True
        print('      session = %s' % sid)

    try:
        print('[2/7] 等工程就绪 …')
        wr = invoke(exe, sid, 'wait_ready.js', {'timeoutMs': 150000})
        if not wr or not wr.get('ready'):
            sys.exit('工程未就绪：%s' % json.dumps(wr, ensure_ascii=False)[:300])
        pcbs = wr['pcbs']
        print('      等了 %d ms，PCB %d 个：%s' % (
            wr.get('waitedMs', 0), len(pcbs), ', '.join(p['name'] for p in pcbs)))

        if a.pcb:
            hit = [p for p in pcbs if a.pcb in (p['uuid'], p['name'])]
            if not hit:
                sys.exit('找不到 PCB %s，可选：%s' % (a.pcb, [p['name'] for p in pcbs]))
            pcb_uuid = hit[0]['uuid']
        else:
            pcb_uuid = pcbs[0]['uuid']
        common = {'pcbUuid': pcb_uuid}

        if a.repour:
            print('[2.5/7] 重铺铜（anti-pad 按当前孔径重算）…')
            invoke(exe, sid, 'repour.js', common)

        for i, (script, rel) in enumerate(TIERS):
            print('[%d/7] %s …' % (i + 3, script))
            val = invoke(exe, sid, script, common)
            save(os.path.join(out, *rel.split('/')), val)

        print('[7/7] export_gerber.js …')
        gdir = os.path.join(out, 'gerber')
        os.makedirs(gdir, exist_ok=True)
        zpath = os.path.join(gdir, 'Gerber.zip')
        invoke(exe, sid, 'export_gerber.js', dict(common, out=gdir.replace('\\', '/') + '/'))
        if not os.path.exists(zpath):
            # EDA 的 sys_FileSystem 只允许写用户目录（文档/桌面），写工作区外的盘会静默失败；
            # 退到用户文档下的暂存目录导出，再拷回 out/gerber。
            stage = os.path.join(os.path.expanduser('~'), 'Documents', 'LCEDA-Pro', '.dfm_export_tmp')
            os.makedirs(stage, exist_ok=True)
            sstage = stage.replace('\\', '/') + '/'
            stale = os.path.join(stage, 'Gerber.zip')
            if os.path.exists(stale):
                os.remove(stale)
            invoke(exe, sid, 'export_gerber.js', dict(common, out=sstage))
            if not os.path.exists(stale):
                sys.exit('Gerber 导出失败：%s 与暂存目录 %s 都没写出 Gerber.zip（检查工程是否已保存、EDA 是否登录）' % (gdir, stage))
            import shutil
            shutil.copy2(stale, zpath)
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if n.upper().endswith('.GTO')]
            if not names:
                sys.exit('Gerber.zip 里没有 .GTO：%s' % z.namelist()[:10])
            for n in names:
                with open(os.path.join(gdir, os.path.basename(n)), 'wb') as f:
                    f.write(z.read(n))
        print('      丝印层 %s' % os.path.basename(names[0]))
    finally:
        if opened and not a.keep_session:
            try:
                run(exe, ['session', 'close', '--session', sid, '--destroy'])
            except SystemExit:
                pass

    print('\n完成 → %s' % out)
    print('下一步：')
    print('  python -m dfmkit.cli --dir %s --drc %s --silk %s --project <名字>' % (
        os.path.join(out, 'geometry'), os.path.join(out, 'drc.json'),
        os.path.join(gdir, 'Gerber_TopSilkscreenLayer.GTO')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
