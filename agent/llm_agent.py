# -*- coding: utf-8 -*-
"""零依赖的多模型厂商 Agent 驱动样例：任意 LLM 通过同一套 MCP 工具跑 DFM 审计。

三个协议族覆盖全部预设厂商（见 agent/providers.json）：
  · openai     OpenAI / DeepSeek / 通义千问 / Kimi / GLM / 豆包 / xAI / Mistral /
               OpenRouter / 硅基流动 / Ollama 本地 —— POST {base_url}/chat/completions
  · anthropic  Anthropic Claude —— POST {base_url}/v1/messages
  · gemini     Google Gemini —— POST {base_url}/models/{model}:generateContent?key=…

工具不是写死的：每次从 `dfmkit.mcp_server` 的 `tools/list` 取 5 个只读工具与 inputSchema，
按三家协议各自格式转成函数定义；模型发起 tool call 后回到 MCP 服务器执行，结果原样回传。
**DFM 内核运行期仍零模型依赖**——这里是可选的"谁来当大脑"的适配层，换厂商只换配置。

用法（key 只走环境变量，不落盘）：
    python agent/llm_agent.py --list-vendors
    DEEPSEEK_API_KEY=sk-... python agent/llm_agent.py --vendor deepseek \\
        --ask "检查 cases/case3 这块板能不能直接下单，给出关键结论"
    python agent/llm_agent.py --vendor ollama --ask "..."        # 本地模型，无需 key
    python agent/llm_agent.py --vendor qwen --base-url http://…  # 自建网关同理
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
AGENT_DIR = os.path.dirname(os.path.abspath(__file__))

from dfmkit import mcp_server   # noqa: E402

SYSTEM = (
    '你是 PCB 可制造性审计助手。用户给路径时调用 dfm_scan（可带 drc/silk）检查，'
    '改完用 dfm_recheck 复核；成本问题用 dfm_cost；不要编造数字，逐字引用工具返回的实测值、'
    '改法与"DRC 盲区/DRC 覆盖"两个数；成本明标"不是报价"。用中文简洁回答。'
)


# ---------- 厂商预设 ----------

def load_vendors():
    with open(os.path.join(AGENT_DIR, 'providers.json'), encoding='utf-8') as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith('_')}


def resolve_vendor(name, vendors=None):
    vendors = vendors or load_vendors()
    if name not in vendors:
        raise KeyError('未知厂商 %s（可用：%s）' % (name, ', '.join(vendors)))
    cfg = dict(vendors[name])
    cfg['id'] = name
    # 每家可单独覆盖（不用改 providers.json）：模型退役/改名或走代理时只设一个环境变量
    #   DFM_MODEL_<ID>=claude-sonnet-4-5   DFM_BASE_URL_<ID>=https://…   DFM_KEY_<ID>=sk-…
    up = name.upper().replace('-', '_')
    for field, env in (('model', 'DFM_MODEL_' + up), ('base_url', 'DFM_BASE_URL_' + up)):
        if os.environ.get(env):
            cfg[field] = os.environ[env]
    return cfg


def api_key_for(cfg, override=None):
    up = (cfg.get('id') or '').upper().replace('-', '_')
    key = override or os.environ.get(cfg.get('api_key_env') or '', '')
    if not key and up:
        key = os.environ.get('DFM_KEY_' + up, '')
    key = key or os.environ.get('DFM_LLM_API_KEY', '')
    if not key and not cfg.get('key_optional'):
        envs = [x for x in (cfg.get('api_key_env'), ('DFM_KEY_' + up) if up else '', 'DFM_LLM_API_KEY') if x]
        raise RuntimeError('缺少 API key：请设环境变量 %s（或 --api-key）' % ' / '.join(envs))
    return key


# ---------- MCP 工具桥 ----------

def list_tools():
    out = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
    return out['result']['tools']


def call_tool(name, arguments):
    msg = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
           'params': {'name': name, 'arguments': arguments or {}}}
    out = mcp_server.handle(msg)
    res = out.get('result') if isinstance(out, dict) else None
    if not res or 'content' not in res:
        return 'ERROR: %s' % json.dumps(out, ensure_ascii=False)
    txt = res['content'][0].get('text', '')
    return ('ERROR: ' if res.get('isError') else '') + txt


# ---------- 三家协议的入参/回包形态 ----------

def _tools_openai(tools):
    return [{'type': 'function',
             'function': {'name': t['name'], 'description': t.get('description', ''),
                          'parameters': t.get('inputSchema') or {'type': 'object'}}} for t in tools]


def _tools_anthropic(tools):
    return [{'name': t['name'], 'description': t.get('description', ''),
             'input_schema': t.get('inputSchema') or {'type': 'object'}} for t in tools]


def _tools_gemini(tools):
    return [{'functionDeclarations': [
        {'name': t['name'], 'description': t.get('description', ''),
         'parameters': t.get('inputSchema') or {'type': 'object'}} for t in tools]}]


def _post(url, headers, body, timeout=90):
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                                 headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        raise RuntimeError('HTTP %s: %s' % (e.code, e.read().decode('utf-8', 'replace')[:500]))


def _headers_openai(key):
    h = {'Content-Type': 'application/json'}
    if key:
        h['Authorization'] = 'Bearer ' + key
    return h


def _headers_anthropic(key):
    return {'Content-Type': 'application/json', 'x-api-key': key or '',
            'anthropic-version': '2023-06-01'}


# ---------- 三条循环 ----------

def run_openai(base_url, model, key, question, tools, max_steps=8, timeout=90, log=None):
    url = base_url.rstrip('/') + '/chat/completions'
    messages = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': question}]
    for _ in range(max_steps):
        resp = _post(url, _headers_openai(key),
                     {'model': model, 'messages': messages, 'tools': _tools_openai(tools),
                      'tool_choice': 'auto'}, timeout)
        msg = resp['choices'][0]['message']
        messages.append(msg)
        tcs = msg.get('tool_calls') or []
        if log is not None:
            log.append(('assistant', msg))
        if not tcs:
            return msg.get('content') or ''
        for tc in tcs:
            fn = tc['function']
            try:
                args = json.loads(fn.get('arguments') or '{}')
            except ValueError:
                args = {}
            out = call_tool(fn['name'], args)
            if log is not None:
                log.append(('tool', {'name': fn['name'], 'arguments': args, 'result': out}))
            messages.append({'role': 'tool', 'tool_call_id': tc['id'], 'content': out})
    return '（达到最大步数 %d 仍未得到最终回答）' % max_steps


def run_anthropic(base_url, model, key, question, tools, max_steps=8, timeout=90, log=None):
    url = base_url.rstrip('/') + '/v1/messages'
    messages = [{'role': 'user', 'content': question}]
    for _ in range(max_steps):
        resp = _post(url, _headers_anthropic(key),
                     {'model': model, 'max_tokens': 1024, 'system': SYSTEM,
                      'messages': messages, 'tools': _tools_anthropic(tools)}, timeout)
        blocks = resp.get('content') or []
        messages.append({'role': 'assistant', 'content': blocks})
        if log is not None:
            log.append(('assistant', blocks))
        uses = [b for b in blocks if b.get('type') == 'tool_use']
        if not uses:
            return ''.join(b.get('text', '') for b in blocks)
        results = []
        for tu in uses:
            out = call_tool(tu['name'], tu.get('input') or {})
            if log is not None:
                log.append(('tool', {'name': tu['name'], 'arguments': tu.get('input') or {}, 'result': out}))
            results.append({'type': 'tool_result', 'tool_use_id': tu['id'], 'content': out})
        messages.append({'role': 'user', 'content': results})
    return '（达到最大步数 %d 仍未得到最终回答）' % max_steps


def run_gemini(base_url, model, key, question, tools, max_steps=8, timeout=90, log=None):
    url = '%s/models/%s:generateContent?key=%s' % (base_url.rstrip('/'), model, key)
    contents = [{'role': 'user', 'parts': [{'text': question}]}]
    for _ in range(max_steps):
        resp = _post(url, {'Content-Type': 'application/json'},
                     {'systemInstruction': {'parts': [{'text': SYSTEM}]},
                      'contents': contents, 'tools': _tools_gemini(tools)}, timeout)
        parts = resp['candidates'][0]['content']['parts']
        contents.append({'role': 'model', 'parts': parts})
        if log is not None:
            log.append(('assistant', parts))
        fcs = [p['functionCall'] for p in parts if 'functionCall' in p]
        if not fcs:
            return ''.join(p.get('text', '') for p in parts)
        fresp = []
        for fc in fcs:
            args = fc.get('args') or {}
            out = call_tool(fc['name'], args)
            if log is not None:
                log.append(('tool', {'name': fc['name'], 'arguments': args, 'result': out}))
            fresp.append({'functionResponse': {'name': fc['name'], 'response': {'content': out}}})
        contents.append({'role': 'user', 'parts': fresp})
    return '（达到最大步数 %d 仍未得到最终回答）' % max_steps


RUNNERS = {'openai': run_openai, 'anthropic': run_anthropic, 'gemini': run_gemini}


def run_agent(cfg, question, api_key=None, base_url=None, model=None, max_steps=8, timeout=90):
    """cfg 来自 providers.json 的一条；返回 (最终文本, 工具调用日志)。"""
    key = api_key if api_key is not None else api_key_for(cfg)
    api = cfg['api']
    if api not in RUNNERS:
        raise ValueError('不支持的协议族 %s' % api)
    log = []
    text = RUNNERS[api](base_url or cfg['base_url'], model or cfg['model'], key, question,
                        list_tools(), max_steps=max_steps, timeout=timeout, log=log)
    return text, log


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--list-vendors', action='store_true', help='列出所有预设厂商')
    ap.add_argument('--vendor', default=os.environ.get('DFM_LLM_VENDOR', 'deepseek'))
    ap.add_argument('--ask', help='给模型的问题')
    ap.add_argument('--base-url', help='覆盖 base_url（自建网关/代理/本地）')
    ap.add_argument('--model', help='覆盖模型名')
    ap.add_argument('--api-key', help='覆盖环境变量里的 key（不建议落盘）')
    ap.add_argument('--max-steps', type=int, default=8)
    ap.add_argument('--show-tools', action='store_true', help='打印实际发出的工具与调用记录')
    a = ap.parse_args(argv)

    vendors = load_vendors()
    if a.list_vendors:
        print('%-12s %-9s %-28s %s' % ('id', 'api', 'model', 'key 环境变量'))
        for k, v in vendors.items():
            print('%-12s %-9s %-28s %s' % (k, v['api'], v['model'], v.get('api_key_env') or '-'))
        return 0
    if not a.ask:
        ap.error('需要 --ask 问题')
    cfg = resolve_vendor(a.vendor, vendors)
    text, log = run_agent(cfg, a.ask, api_key=(a.api_key if a.api_key else None),
                          base_url=a.base_url, model=a.model, max_steps=a.max_steps)
    if a.show_tools:
        for kind, payload in log:
            if kind == 'tool':
                print('[tool] %s %s -> %s' % (payload['name'],
                                              json.dumps(payload['arguments'], ensure_ascii=False),
                                              payload['result'][:200]))
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
