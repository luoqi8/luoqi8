# -*- coding: utf-8 -*-
"""多模型厂商 Agent 驱动回归：同一任务、三家协议族、13 家预设。

    python tests/run_agent_vendors.py

不起外网、不要真实 key：起一个本地 HTTP mock 分别模拟三家协议的真实回包形状
（OpenAI chat/completions、Anthropic messages、Gemini generateContent），让
`agent/llm_agent.py` 用同一句话、同一套 MCP 工具（5 个只读工具）跑完闭环：
  用户问题 → 模型要调 dfm_scan → MCP 真执行 case3 检查 → 工具结果回给模型 → 最终回答。
断言的是"换厂商协议只换适配，工具链与结论不变"：
  · 三家协议发出的 tools 定义格式各自正确（5 个、schema 在）
  · 鉴权头/位置正确（Bearer / x-api-key + anthropic-version / key query）
  · 工具结果真的来自 dfm_scan：含 "fail": 8 与 "warn": 4（case3 EDA 现行数字）
  · providers.json：≥10 家、覆盖表单 10 家、每家 api/base_url/model/env 合规、都得能跑
  · --list-vendors 可离线列出；缺 key 报错清楚
"""
import io
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, 'agent')):
    if p not in sys.path:
        sys.path.insert(0, p)

import llm_agent   # noqa: E402

FAILS = []

CASE_DIR = os.path.join(ROOT, 'cases', 'case3')
SCAN_ARGS = {'dir': os.path.join(CASE_DIR, 'geometry'),
             'drc': os.path.join(CASE_DIR, 'drc.json'),
             'silk': os.path.join(CASE_DIR, 'gerber', 'Gerber_TopSilkscreenLayer.GTO')}


def ok(cond, msg):
    if cond:
        print('  ok  %s' % msg)
    else:
        FAILS.append(msg)
        print('  FAIL  %s' % msg)


class Mock(BaseHTTPRequestHandler):
    """三家协议的最小仿真：第 1 轮要工具，第 2 轮把工具结果念出来。"""

    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n).decode('utf-8'))
        self.server.records.append({'path': self.path, 'headers': dict(self.headers), 'body': body})
        path = self.path
        if path.endswith('/chat/completions'):
            tool_msgs = [m for m in body['messages'] if m.get('role') == 'tool']
            if not tool_msgs:
                return self._send({'choices': [{'message': {
                    'role': 'assistant', 'content': None,
                    'tool_calls': [{'id': 'call_1', 'type': 'function',
                                    'function': {'name': 'dfm_scan',
                                                 'arguments': json.dumps(SCAN_ARGS)}}]}}]})
            return self._send({'choices': [{'message': {
                'role': 'assistant', 'content': '结论：' + tool_msgs[-1]['content'][:160]}}]})
        if path.endswith('/v1/messages'):
            last = body['messages'][-1]
            has_result = isinstance(last.get('content'), list) and any(
                isinstance(b, dict) and b.get('type') == 'tool_result' for b in last['content'])
            if not has_result:
                return self._send({'content': [{'type': 'tool_use', 'id': 'tu_1',
                                                'name': 'dfm_scan', 'input': SCAN_ARGS}],
                                   'stop_reason': 'tool_use'})
            txt = [b for b in last['content'] if b.get('type') == 'tool_result'][-1]['content']
            return self._send({'content': [{'type': 'text', 'text': '结论：' + txt[:160]}],
                               'stop_reason': 'end_turn'})
        if ':generateContent' in path:
            last = body['contents'][-1]
            fresp = [p for p in last.get('parts', []) if 'functionResponse' in p]
            if not fresp:
                return self._send({'candidates': [{'content': {'parts': [
                    {'functionCall': {'name': 'dfm_scan', 'args': SCAN_ARGS}}]}}]})
            txt = fresp[-1]['functionResponse']['response']['content']
            return self._send({'candidates': [{'content': {'parts': [
                {'text': '结论：' + txt[:160]}]}}]})
        self.send_response(404)
        self.end_headers()


def main():
    os.chdir(ROOT)
    os.environ['NO_PROXY'] = '127.0.0.1,localhost'
    srv = HTTPServer(('127.0.0.1', 0), Mock)
    srv.records = []
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    print('== 预设清单：≥10 家，覆盖表单 10 家 + 网关/本地')
    vendors = llm_agent.load_vendors()
    form10 = ['openai', 'anthropic', 'gemini', 'deepseek', 'qwen', 'kimi', 'glm', 'doubao', 'xai', 'mistral']
    ok(len(vendors) >= 10, '预设 %d 家（>=10）' % len(vendors))
    ok(all(v in vendors for v in form10), '表单 10 家都在预设里：%s' % ', '.join(form10))
    ok(all(v['api'] in llm_agent.RUNNERS for v in vendors.values()), '每家 api 都落在三家协议族之一')
    ok(all(v.get('base_url') and v.get('model') for v in vendors.values()), '每家都有 base_url/model')
    ok(all(('api_key_env' in v) for v in vendors.values()), '每家都声明 key 环境变量（ollama 可空、key_optional）')
    ok(vendors['doubao'].get('_note') and 'endpoint' in vendors['doubao']['_note'],
       '豆包注明模型位填方舟 endpoint id（不是模型名）')

    print('== 三家协议 × 同一任务（case3 检查）')
    q = '检查 cases/case3 这块板能不能直接下单，给出关键结论'
    for api, base in (('openai', 'http://127.0.0.1:%d/v1' % port),
                      ('anthropic', 'http://127.0.0.1:%d' % port),
                      ('gemini', 'http://127.0.0.1:%d/v1beta' % port)):
        srv.records.clear()
        cfg = {'id': 'mock-' + api, 'api': api, 'base_url': base, 'model': 'mock-model',
               'api_key_env': 'MOCK_KEY'}
        text, log = llm_agent.run_agent(cfg, q, api_key='test-key')
        tools = [x for x in log if x[0] == 'tool']
        first = srv.records[0] if srv.records else {}
        hdr = {k.lower(): v for k, v in (first.get('headers') or {}).items()}
        body = first.get('body') or {}
        ok(len(srv.records) == 2, '[%s] 两轮往返（要工具 → 回结果）' % api)
        ok(len(tools) == 1 and tools[0][1]['name'] == 'dfm_scan', '[%s] 模型发起 dfm_scan 工具调用' % api)
        res = tools[0][1]['result'] if tools else ''
        ok('"fail": 8' in res and '"warn": 4' in res and '"drc_blind": 9' in res,
           '[%s] 工具结果来自真实 dfm_scan：case3 FAIL 8 / WARN 4 / 盲区 9' % api)
        ok(text.startswith('结论：') and '"fail": 8' in text, '[%s] 最终回答引用工具数字' % api)
        if api == 'openai':
            names = [t['function']['name'] for t in body.get('tools', [])]
            ok(len(names) == 5 and names[0] == 'dfm_scan', '[openai] tools 转成 function 定义 5 个')
            ok(hdr.get('authorization') == 'Bearer test-key', '[openai] Authorization: Bearer')
            ok('tool_choice' in body and 'tool_call_id' in json.dumps(srv.records[1]['body']),
               '[openai] 第二轮消息带 tool_call_id')
        elif api == 'anthropic':
            names = [t['name'] for t in body.get('tools', [])]
            ok(len(names) == 5 and all('input_schema' in t for t in body['tools']),
               '[anthropic] tools 带 input_schema')
            ok(hdr.get('x-api-key') == 'test-key' and hdr.get('anthropic-version'),
               '[anthropic] x-api-key + anthropic-version')
            ok('tool_result' in json.dumps(srv.records[1]['body']), '[anthropic] 第二轮回 tool_result')
        else:
            decl = body.get('tools', [{}])[0].get('functionDeclarations', [])
            ok(len(decl) == 5 and decl[0]['name'] == 'dfm_scan', '[gemini] functionDeclarations 5 个')
            ok('key=test-key' in first.get('path', ''), '[gemini] key 走 query 参数')
            ok('systemInstruction' in body, '[gemini] system 走 systemInstruction')
            ok('functionResponse' in json.dumps(srv.records[1]['body']), '[gemini] 第二轮回 functionResponse')

    print('== 所有 openai 兼容厂商共用一条适配（只换 base_url/model）')
    compat = [k for k, v in vendors.items() if v['api'] == 'openai']
    ok(len(compat) >= 8, 'openai 兼容厂商 %d 家（含 openai/deepseek/qwen/kimi/glm/doubao/xai/mistral…）' % len(compat))
    bad = []
    for k in compat:
        srv.records.clear()
        cfg = dict(vendors[k], id=k)
        text, log = llm_agent.run_agent(cfg, q, api_key='k', base_url='http://127.0.0.1:%d/v1' % port,
                                        model='mock')
        if not ('"fail": 8' in text and len([x for x in log if x[0] == 'tool']) == 1):
            bad.append(k)
    ok(not bad, '13 家预设里 %d 家 openai 兼容的都跑通同一任务%s' % (len(compat), '' if not bad else '：%s' % bad))

    print('== 离线入口与错误路径')
    rc = llm_agent.main(['--list-vendors'])
    ok(rc == 0, '--list-vendors 离线可跑')
    os.environ.pop('DEEPSEEK_API_KEY', None)
    os.environ.pop('DFM_LLM_API_KEY', None)
    try:
        llm_agent.resolve_vendor('deepseek')
        llm_agent.api_key_for(vendors['deepseek'])
        ok(False, '缺 key 应报错')
    except RuntimeError as e:
        ok('DEEPSEEK_API_KEY' in str(e), '缺 key 报错点名环境变量：%s' % str(e)[:50])
    ok(llm_agent.api_key_for(vendors['ollama']) == '', 'ollama 本地模型允许无 key')
    os.environ['DFM_MODEL_DEEPSEEK'] = 'deepseek-reasoner'
    os.environ['DFM_BASE_URL_DEEPSEEK'] = 'https://proxy.example/v1'
    os.environ['DFM_KEY_DEEPSEEK'] = 'sk-env'
    c2 = llm_agent.resolve_vendor('deepseek')
    ok(c2['model'] == 'deepseek-reasoner' and c2['base_url'] == 'https://proxy.example/v1',
       'DFM_MODEL_/DFM_BASE_URL_ 可单独覆盖该厂商（不改 providers.json）')
    ok(llm_agent.api_key_for(c2) == 'sk-env', 'DFM_KEY_<ID> 可单独给某家 key')
    for k in ('DFM_MODEL_DEEPSEEK', 'DFM_BASE_URL_DEEPSEEK', 'DFM_KEY_DEEPSEEK'):
        os.environ.pop(k, None)
    try:
        llm_agent.resolve_vendor('no_such_vendor')
        ok(False, '未知厂商应报错')
    except KeyError as e:
        ok('未知厂商' in str(e), '未知厂商列出可用列表')

    srv.shutdown()
    print()
    if FAILS:
        print('多模型厂商驱动：FAIL %d 项' % len(FAILS))
        for m in FAILS:
            print('  - %s' % m)
        return 1
    print('多模型厂商驱动：全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
