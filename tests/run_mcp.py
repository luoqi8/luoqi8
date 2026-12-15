# -*- coding: utf-8 -*-
"""MCP 接入层回归：`python -m dfmkit.mcp_server` 的 stdio JSON-RPC 全流程。

    python tests/run_mcp.py

不依赖任何 MCP SDK（服务器本身也零依赖）：起子进程，按 MCP stdio 传输的
"一行一条 JSON-RPC"发消息，逐条断言。覆盖：
  initialize / notifications/initialized（无 id 不回）
  tools/list（5 个工具、inputSchema 齐）
  tools/call：dfm_scan（EDA 目录 + Gerber 包两条入口）、dfm_recheck（noop）、
              dfm_repair_plan（候选/拒绝清单）、dfm_cost、dfm_profiles
  错误路径：未知工具 → -32602、缺参数 → isError、坏 JSON → -32700、未知方法 → -32601
  "MCP 只读"：工具清单里没有写工程的工具
"""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
FAILS = []


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


class Client(object):
    def __init__(self):
        self.p = subprocess.Popen([sys.executable, '-m', 'dfmkit.mcp_server'], cwd=ROOT,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding='utf-8')

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + '\n')
        self.p.stdin.flush()

    def recv(self):
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError('server closed: %s' % self.p.stderr.read()[:400])
        return json.loads(line)

    def req(self, mid, method, params=None):
        self.send({'jsonrpc': '2.0', 'id': mid, 'method': method,
                   **({'params': params} if params is not None else {})})
        return self.recv()

    def call(self, mid, name, args=None):
        r = self.req(mid, 'tools/call', {'name': name, 'arguments': args or {}})
        if 'result' in r and isinstance(r['result'], dict) and 'content' in r['result']:
            r['_json'] = (None if r['result'].get('isError')
                          else json.loads(r['result']['content'][0]['text']))
        return r

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        self.p.wait(timeout=15)
        return self.p.returncode


def main():
    c = Client()

    print('== 握手与工具清单')
    r = c.req(1, 'initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                                'clientInfo': {'name': 't', 'version': '0'}})
    res = r.get('result') or {}
    ok(res.get('protocolVersion') == '2025-03-26' and res.get('serverInfo', {}).get('name') == 'dfm-agent',
       'initialize：协议版本回显、serverInfo=dfm-agent')
    ok('tools' in (res.get('capabilities') or {}), 'capabilities 声明 tools')
    c.send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})   # 通知：无 id，不回
    r = c.req(2, 'tools/list')
    tools = [t['name'] for t in r['result']['tools']]
    ok(tools == ['dfm_scan', 'dfm_recheck', 'dfm_repair_plan', 'dfm_cost', 'dfm_profiles'],
       'tools/list 五个工具顺序与名字：%s' % ', '.join(tools))
    ok(all('description' in t and 'inputSchema' in t for t in r['result']['tools']),
       '每个工具都带 description 与 inputSchema')
    ok(not any('fix' == t or 'write' in t or 'apply' in t for t in tools),
       '没有"写工程"的工具 —— MCP 只读（写回仍只走 run.py --fix）')
    ok(c.req(3, 'ping').get('result') == {}, 'ping → {}')

    print('== dfm_scan：EDA 私有导出（case3，带 DRC）')
    r = c.call(4, 'dfm_scan', {'dir': 'cases/case3/geometry', 'drc': 'cases/case3/drc.json',
                               'silk': 'cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO',
                               'name': 'BadCase'})
    d = r['_json']
    ok(d and d['counts']['fail'] == 8 and d['counts']['warn'] == 4,
       'case3：FAIL 8 / WARN 4（与 run_cases 一致）')
    ok(d['coverage']['drc_total'] == 54 and d['coverage']['drc_covered'] == 3
       and d['coverage']['drc_blind'] == 9,
       '覆盖对照：DRC 54 项，覆盖 3，盲区 9')
    ok(d['source'] == 'eda' and d['profile'] == 'jlc-2l-1oz', 'source=eda、自动选 2l 档案')
    blind = [f for f in d['findings']
             if f['severity'] in ('fail', 'warn') and not f['covered_by_drc'] and f['source'] == 'dfm']
    ok(blind and all(f['fix'] for f in blind),
       '每条 DFM fail/warn 都带改法（%d 条盲区逐条有 hint）' % len(blind))
    ok(any(f['rule'] == 'silk_on_pad' and f['at'] for f in d['findings']),
       '发现带坐标 at（可交给 Agent 定位）')

    print('== dfm_scan：Gerber 包（case1，跨链）')
    r = c.call(5, 'dfm_scan', {'gerber': 'cases/case1/gerber/Gerber.zip'})
    g = r['_json']
    ok(g and g['source'] == 'gerber' and g['counts']['fail'] == 2,
       'case1 Gerber：FAIL 2（source=gerber）')
    ok(any(f['rule'] == 'pour_trace' for f in g['findings']),
       'Gerber 链给出了 EDA 链没有的 pour_trace')
    ok(g['cost'] and g['cost']['unit']['mid'] == 8.0, 'scan 摘要顺带成本中点 ¥8')

    print('== dfm_recheck：拿上一份报告做差集（同一份 = noop）')
    # out/ 是产物目录（不在 CI 里）：用同一份几何现场落一份 report.json 当"上一轮"
    import tempfile
    from dfmkit import pipeline as _pl
    rep0, _d0 = _pl.analyse(os.path.join(ROOT, 'cases', 'case1', 'gerber', 'Gerber.zip'),
                            None, None, 'case1')
    tmp = tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8')
    json.dump(rep0.to_dict(), tmp, ensure_ascii=False)
    tmp.close()
    try:
        r = c.call(6, 'dfm_recheck', {'prev': tmp.name,
                                      'gerber': 'cases/case1/gerber/Gerber.zip'})
        rc = r['_json']
        ok(rc and rc['verdict'] in ('noop', 'incomplete') and not rc['introduced']
           and not rc['resolved'],
           '同一份几何复核 → 无已修无新增（verdict=%s；板本身还有 fail 所以是 incomplete）'
           % (rc or {}).get('verdict'))
        ok(rc and rc['counts']['before']['fail'] == rc['counts']['after']['fail'] == 2,
           'counts 前后都是 FAIL 2')
        # 换一块板复核 → 口径变了判不可比（退出/字段 uncomparable）
        r = c.call(61, 'dfm_recheck', {'prev': tmp.name, 'dir': 'cases/case3/geometry'})
        rc2 = r['_json']
        ok(rc2 and rc2['verdict'] == 'uncomparable',
           '拿 case1 的报告复核 case3 → 判不可比（换板框/数据源不硬比）')
    finally:
        os.unlink(tmp.name)

    print('== dfm_repair_plan：只算不写')
    r = c.call(7, 'dfm_repair_plan', {'dir': 'cases/case1/geometry',
                                      'silk': 'cases/case1/gerber/Gerber_TopSilkscreenLayer.GTO'})
    p = r['_json']
    ok(p and [x['rule'] for x in p['candidates']] == ['slot_width', 'via_hole_min'],
       '候选 = 白名单里可自动改的 2 条（slot_width, via_hole_min）')
    ok(p and p['candidates'][1]['after_mm'] > p['candidates'][1]['before_mm'],
       '候选带改前/改后 mm（只加大）')
    ok(p and p['refused'] and all(x['why'] for x in p['refused']),
       '其余 8 条进 refused 且每条有"为什么不改"')
    ok('run.py' in p['next'] and '--fix' in p['next'], '明确写：写回走命令行（MCP 只给计划）')

    print('== dfm_cost / dfm_profiles')
    r = c.call(8, 'dfm_cost', {'dir': 'cases/case1/geometry'})
    cc = r['_json']
    ok(cc and cc['unit']['low'] <= cc['unit']['mid'] <= cc['unit']['high']
       and cc['panel']['n'] == 15, '成本：¥%.0f–%.0f，拼板 15 片/%.0f%%'
       % (cc['unit']['low'], cc['unit']['high'], cc['panel']['util'] * 100))
    ok('不是报价' in cc.get('caveat', ''), '口径带"不是报价"')
    r = c.call(9, 'dfm_profiles')
    pf = r['_json']
    ok([x['id'] for x in pf['profiles']] == ['jlc-2l-1oz', 'jlc-4l-1oz', 'jlc-smt'],
       '档案列表：2l/4l + smt')

    print('== 错误路径')
    r = c.req(10, 'tools/call', {'name': 'no_such_tool', 'arguments': {}})
    ok(r.get('error', {}).get('code') == -32602, '未知工具 → JSON-RPC -32602')
    r = c.call(11, 'dfm_scan', {'dir': 'cases/not_exist'})
    ok(r['result'].get('isError') is True and '不存在' in r['result']['content'][0]['text'],
       '不存在的路径 → isError+说明（不是把服务器打死）')
    r = c.call(12, 'dfm_scan', {})
    ok(r['result'].get('isError') is True, '缺 dir/gerber → isError')
    c.send({'jsonrpc': '2.0', 'id': 13, 'method': 'no/such/method'})
    r = c.recv()
    ok(r.get('error', {}).get('code') == -32601, '未知方法 → -32601')
    c.p.stdin.write('{not json\n'); c.p.stdin.flush()
    r = c.recv()
    ok(r.get('error', {}).get('code') == -32700, '坏 JSON → -32700 且服务继续活着')
    r = c.req(14, 'tools/list')
    ok(len(r['result']['tools']) == 5, '被打断后服务仍可用（tools/list 照常）')

    code = c.close()
    ok(code in (0, None), 'stdin 关闭后正常退出（code=%s）' % code)

    print()
    if FAILS:
        print('MCP：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('MCP：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
