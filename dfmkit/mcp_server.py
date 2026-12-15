# -*- coding: utf-8 -*-
"""MCP 服务器（stdio）：把 DFM 审计能力按 Model Context Protocol 暴露给 AI Agent。

零依赖、单文件：只读 stdin 的逐行 JSON-RPC 2.0，往 stdout 回一行 JSON。
（MCP 的 stdio 传输就是"一行一条 JSON 消息、消息内不换行"，不用 Content-Length 帧。）

    python -m dfmkit.mcp_server
    # 或挂进 MCP 客户端（WorkBuddy: 加进 ~/.workbuddy/mcp.json 的 mcpServers）:
    #   {"command": "python", "args": ["-m", "dfmkit.mcp_server"], "cwd": "<仓库路径>"}

五个工具（全是只读/离线；改工程仍走 run.py --fix 的副本护栏，不在 MCP 里开写权限）：
    dfm_scan         检查（EDA 私有导出目录 / Gerber 包）→ 计数、结论、覆盖对照、发现列表
    dfm_recheck      拿上一份 report.json 与本次做差集（已修/回归/仍有/无法判定）
    dfm_repair_plan  列出"可自动改的候选"与"不改的理由"（只算不写）
    dfm_cost         成本粗估（区间 + 谁在推高 + 拼板利用率），明标"不是报价"
    dfm_profiles     列出工艺档案

为什么不让 MCP 直接写工程：写回是**有状态、要护栏**的操作（副本、快照、重铺铜、
复查归因回滚）。Agent 调工具时没法像人一样盯着每一步，所以这里只给只读结论，
写回仍由 `run.py --fix` 驱动——接口边界就是护栏的一部分。
"""
import json
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dfmkit import profiles, recheck, repair, cost, pipeline   # noqa: E402
from dfmkit.core import Report                                 # noqa: E402

SERVER_INFO = {'name': 'dfm-agent', 'version': '1.0.0'}
PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')

_SCAN_ARGS = {
    'dir': {'type': 'string', 'description': 'EDA 私有导出的几何数据目录（含 board_final.json）'},
    'gerber': {'type': 'string', 'description': 'Gerber/Excellon 包（zip 或目录）——任何 EDA 都能出'},
    'drc': {'type': 'string', 'description': '原生 DRC JSON（可选）；不给则只做 DFM 规则'},
    'silk': {'type': 'string', 'description': '顶层丝印 Gerber(.GTO) 路径（可选）'},
    'profile': {'type': 'string', 'description': '工艺档案 id（不填按层数自动选 2l/4l）'},
    'name': {'type': 'string', 'description': '报告里的工程名（可选）'},
}


def _scan_one(args, want_rep=False):
    """按参数跑一次检查。返回 (Report, data, meta_summary)。"""
    d = args.get('dir')
    gz = args.get('gerber')
    if not d and not gz:
        raise ValueError('必须给 dir（EDA 私有导出目录）或 gerber（Gerber 包）之一')
    target = d or gz
    if not os.path.exists(target):
        raise FileNotFoundError('路径不存在：%s' % target)
    name = args.get('name') or os.path.splitext(os.path.basename(os.path.abspath(target)))[0]
    rep, data = pipeline.analyse(target, args.get('drc'), args.get('silk'), name,
                                 args.get('profile'))
    return rep, data


def _summary(rep):
    c = rep.counts()
    cov = rep.coverage()
    rows = []
    for f in sorted(rep.findings, key=lambda x: ({'fail': 0, 'warn': 1, 'info': 2}[x.severity],
                                                  x.source, x.rule_id)):
        if f.severity == 'info' and f.source != 'dfm':
            continue
        rows.append({
            'rule': f.rule_id, 'title': f.title, 'severity': f.severity, 'source': f.source,
            'measured_mm': None if f.measured is None else round(f.measured, 4),
            'limit_mm': None if f.limit is None else round(f.limit, 4),
            'where': f.where, 'detail': (f.detail or '')[:200],
            'fix': (f.hint or '')[:200] or None,
            'at': f.at[:2] if f.at else None,
            'covered_by_drc': f.covered_by or None,
        })
    return {
        'project': rep.project, 'board': rep.board,
        'profile': (rep.meta.get('profile') or {}).get('id'),
        'source': rep.meta.get('source'),
        'counts': {'fail': c['fail'], 'warn': c['warn'], 'drc_source': c['drc'], 'dfm_source': c['dfm']},
        'verdict': pipeline.verdict(rep),
        'coverage': {'drc_covered': cov['both'], 'drc_blind': cov['dfm_only'],
                     'drc_total': (rep.meta.get('drc') or {}).get('total', 0)},
        'notes': list(rep.meta.get('notes') or []),
        'findings': rows[:80],
        'findings_total': len(rows),
        'cost': {k: rep.meta.get('cost', {}).get(k) for k in
                 ('unit', 'area_cm2', 'layers', 'holes')} if rep.meta.get('cost') else None,
    }


# ---------- 工具 ----------

def tool_scan(args):
    rep, _data = _scan_one(args)
    return _summary(rep)


def tool_recheck(args):
    prev_path = args.get('prev')
    if not prev_path:
        raise ValueError('必须给 prev（上一轮的 report.json 路径）')
    if not os.path.exists(prev_path):
        raise FileNotFoundError('找不到上一轮报告：%s' % prev_path)
    prev = recheck.load(prev_path)
    rep, _data = _scan_one(args)
    res = recheck.diff(prev, rep)
    return {
        'verdict': res['verdict'],
        'counts': res['counts'],
        'resolved': [{'rule': bf.rule_id, 'before_mm': None if bf.measured is None else round(bf.measured, 4),
                      'after_mm': None if (af is None or af.measured is None) else round(af.measured, 4)}
                     for bf, af in res['resolved'] + res['resolved_bare']],
        'introduced': [{'rule': (af or bf).rule_id, 'severity': (af or bf).severity,
                        'detail': ((af or bf).detail or '')[:200]}
                       for bf, af in res['introduced']],
        'still': [{'rule': bf.rule_id, 'before_mm': None if bf.measured is None else round(bf.measured, 4),
                   'after_mm': None if (af is None or af.measured is None) else round(af.measured, 4)}
                  for bf, af in res['still']],
        'uncomparable': res['verdict'] == 'uncomparable',
        'summary': _summary(rep)['verdict'],
    }


def tool_repair_plan(args):
    """只算不写：白名单里哪些能自动改、其余为什么不改。"""
    path = args.get('report_json')
    if path:
        if not os.path.exists(path):
            raise FileNotFoundError('找不到 report.json：%s' % path)
        rep = recheck.load(path)
    else:
        rep, _data = _scan_one(args)
    cands, refused = repair.plan(rep)
    return {
        'candidates': [{'rule': c.rule, 'kind': c.kind, 'before_mm': round(c.before_mm, 4),
                        'after_mm': round(c.after_mm, 4), 'why': c.why} for c in cands],
        'refused': [{'rule': f.rule_id, 'severity': f.severity, 'why': why} for f, why in refused],
        'next': '写回请用命令行：python run.py --project <工程.eprj3> --fix --out <目录> '
                '（改在副本上、原工程不动；MCP 只给计划不开写权限）',
    }


def tool_cost(args):
    rep, data = _scan_one(args)
    c = rep.meta.get('cost')
    if not c:
        c = cost.estimate(data, (rep.meta.get('profile') or {}).get('caps')
                          or profiles.load(rep.meta.get('profile', {}).get('id')
                                           or 'jlc-2l-1oz')[1])
    return c


def tool_profiles(_args):
    out = []
    for pid in profiles.list_ids('fab'):
        m, _ = profiles.load(pid)
        out.append({'id': pid, 'name': m.get('name'), 'kind': 'fab'})
    for pid in profiles.list_ids('smt'):
        m, _ = profiles.load(pid, with_smt=False)
        out.append({'id': pid, 'name': m.get('name'), 'kind': 'smt'})
    return {'profiles': out}


TOOLS = [
    {'name': 'dfm_scan', 'description':
        '检查一块 PCB 的制板/钢网/贴装可制造性（与原生 DRC 并联）。输入 EDA 私有导出目录'
        '（dir）或任何 EDA 的 Gerber 包（gerber），返回 FAIL/WARN 计数、结论、DRC 覆盖与盲区、'
        '逐条发现（含实测/下限/位置/改法）。',
     'inputSchema': {'type': 'object', 'properties': _SCAN_ARGS,
                     'anyOf': [{'required': ['dir']}, {'required': ['gerber']}]}},
    {'name': 'dfm_recheck', 'description':
        '二次复核：把上一次的 report.json（prev）与当前几何做差集，回答"改完修好没有、有没有改坏"。'
        '区分 已修 / 新增回归 / 仍有 / 无法判定；口径变了（换档案/数据源/板框）判不可比。',
     'inputSchema': {'type': 'object', 'properties': dict(
         _SCAN_ARGS, prev={'type': 'string', 'description': '上一轮的 report.json 路径'}),
         'required': ['prev']}},
    {'name': 'dfm_repair_plan', 'description':
        '受限自动修复的**计划**（只算不写）：列出可自动改的白名单候选项（改前/改后 mm）'
        '与其余条目"为什么不改"。写回工程请用命令行 run.py --fix（副本 + 回滚护栏）。',
     'inputSchema': {'type': 'object', 'properties': dict(
         _SCAN_ARGS, report_json={'type': 'string',
                                  'description': '现成的 report.json（给了就不必再传 dir/gerber）'})}},
    {'name': 'dfm_cost', 'description':
        '成本粗估（**不是报价**）：单片价格区间、分解（面积/钻孔/工艺倍率/起步价）、'
        '拼板利用率、以及"哪一项在推高成本"。',
     'inputSchema': {'type': 'object', 'properties': _SCAN_ARGS,
                     'anyOf': [{'required': ['dir']}, {'required': ['gerber']}]}},
    {'name': 'dfm_profiles', 'description': '列出内置工艺档案（板材档 jlc-2l/4l-1oz + 装配档 jlc-smt）。',
     'inputSchema': {'type': 'object', 'properties': {}}},
]
_DISPATCH = {
    'dfm_scan': tool_scan,
    'dfm_recheck': tool_recheck,
    'dfm_repair_plan': tool_repair_plan,
    'dfm_cost': tool_cost,
    'dfm_profiles': tool_profiles,
}


# ---------- JSON-RPC 循环 ----------

def _reply(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def handle(msg):
    """处理一条 JSON-RPC 消息；通知（无 id）不回。返回要回的对象或 None。"""
    if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0':
        return {'jsonrpc': '2.0', 'id': None,
                'error': {'code': -32600, 'message': 'Invalid Request'}}
    method = msg.get('method')
    mid = msg.get('id')
    is_notice = 'id' not in msg or mid is None
    params = msg.get('params') or {}

    def ok(result):
        return None if is_notice else {'jsonrpc': '2.0', 'id': mid, 'result': result}

    def err(code, message):
        return None if is_notice else {'jsonrpc': '2.0', 'id': mid,
                                       'error': {'code': code, 'message': message}}

    if method == 'initialize':
        want = params.get('protocolVersion')
        ver = want if want in PROTOCOLS else PROTOCOLS[0]
        return ok({'protocolVersion': ver, 'capabilities': {'tools': {}},
                   'serverInfo': SERVER_INFO,
                   'instructions': '先用 dfm_scan 检查；改完用 dfm_recheck 复核。'
                                   '写回工程只走命令行 run.py --fix（MCP 只读）。'})
    if method in ('notifications/initialized', 'initialized'):
        return None
    if method == 'ping':
        return ok({})
    if method == 'tools/list':
        return ok({'tools': TOOLS})
    if method == 'tools/call':
        name = params.get('name')
        fn = _DISPATCH.get(name)
        if not fn:
            return err(-32602, '未知工具：%s（可用：%s）' % (name, ', '.join(_DISPATCH)))
        args = params.get('arguments') or {}
        try:
            res = fn(args)
        except Exception as e:                       # 工具层错误按 MCP 规定放 result.isError
            return ok({'content': [{'type': 'text',
                                    'text': '%s: %s' % (type(e).__name__, e)}],
                       'isError': True})
        return ok({'content': [{'type': 'text',
                                'text': json.dumps(res, ensure_ascii=False)}],
                   'isError': False})
    if method == 'resources/list':
        return ok({'resources': []})
    if method in ('prompts/list',):
        return ok({'prompts': []})
    return err(-32601, 'Method not found: %s' % method)


def serve(stdin=None, stdout=None):
    """逐行读 JSON-RPC。任何一条消息的异常都不许把服务打死。"""
    global sys
    fin = stdin or sys.stdin
    fout = stdout or sys.stdout
    for line in fin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {'jsonrpc': '2.0', 'id': None,
                   'error': {'code': -32700, 'message': 'Parse error'}}
        else:
            try:
                out = handle(msg)
            except Exception:
                out = {'jsonrpc': '2.0', 'id': msg.get('id') if isinstance(msg, dict) else None,
                       'error': {'code': -32603,
                                 'message': traceback.format_exc(limit=2)}}
        if out is not None:
            if fout is sys.stdout:
                _reply(out)
            else:
                fout.write(json.dumps(out, ensure_ascii=False) + '\n')
                fout.flush()


if __name__ == '__main__':
    serve()
