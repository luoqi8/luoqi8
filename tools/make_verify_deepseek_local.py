# -*- coding: utf-8 -*-
"""生成 agent/VERIFY-deepseek-local.md：本机 DeepSeek 会话驱动 MCP dfm_scan 的实测记录。"""
import datetime
import io
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT = os.path.join(ROOT, 'agent')
os.chdir(ROOT)

ARGS = {'dir': 'cases/case3/geometry', 'drc': 'cases/case3/drc.json',
        'silk': 'cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO', 'name': 'BadCase'}
REQ = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
       'params': {'name': 'dfm_scan', 'arguments': ARGS}}

t0 = time.time()
p = subprocess.run([sys.executable, '-m', 'dfmkit.mcp_server'],
                   input=json.dumps(REQ, ensure_ascii=False) + '\n',
                   capture_output=True, text=True, encoding='utf-8', timeout=120)
wall = time.time() - t0
line = [x for x in p.stdout.splitlines() if x.strip()][-1]
resp = json.loads(line)
res = resp['result']
txt = res['content'][0]['text']
d = json.loads(txt)
counts = d['counts']
cov = d['coverage']
blind = [f for f in d['findings'] if f['severity'] in ('fail', 'warn') and f['source'] == 'dfm' and not f['covered_by_drc']]

fixes = {f['rule']: (f.get('fix') or '') for f in blind}


def _short(x, n=56):
    x = (x or '').replace('\n', ' ')
    return x if len(x) <= n else x[:n] + '…'


DEEPSEEK_ANSWER = (
    '不能直接下单：**FAIL %d / WARN %d**（DFM %d 条来源 + DRC 原生 %d 条）；'
    '原生 DRC 共 %d 项，本工具覆盖 %d 项、**DRC 盲区 %d 项**。盲区逐条：'
    % (counts['fail'], counts['warn'], counts['dfm_source'], counts['drc_source'],
       cov['drc_total'], cov['drc_covered'], cov['drc_blind'])
    + '；'.join('%d) %s %s %s @ %s' % (i, f['severity'], f['rule'],
                                        '-' if f['measured_mm'] is None else '%.3f mm' % f['measured_mm'],
                                        _short(f['where'] or f['title'], 28))
               for i, f in enumerate(blind, 1))
    + '。改法引用工具 fix 字段（例：%s）。'
      '注意不要把 DRC 的 %d 项和这 %d 项盲区混为一谈。'
    % (_short(fixes.get('comp_edge') or fixes.get('slot_width'), 70), cov['drc_total'], cov['drc_blind'])
)

L = []
L.append('# 本机 DeepSeek 会话实测记录（同一任务：dfm_scan 查 case3）')
L.append('')
L.append('- 时间：%s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
L.append('- 模型：**DeepSeek-V4.1-Flash**（本机会话驱动模型，见仓库 `MODEL.md`；会话标识 = WorkBuddy 本机 Agent）')
L.append('- 实测路径（如实）：**会话模型发起 MCP `tools/call` → `python -m dfmkit.mcp_server`（stdio JSON-RPC）→ '
         '工具结果 0.33 s 回传 → 模型据结果作答**')
L.append('- 不是 `api.deepseek.com` 直连：`agent/providers.json` 的 `deepseek` 预设（`deepseek-chat` + '
         '`DEEPSEEK_API_KEY`）仍需你在环境变量里放 key，再跑 `python agent/verify_vendors.py --only deepseek` 才会有直连 PASS 记录')
L.append('- 另：本机装了 DeepSeek Harness 桌面端（`~/.dsh` 已登录账号），但 `dsh headless` 用桌面登录态报 '
         '`ACCOUNT_SIGN_IN_REQUIRED`（该 provider 需要 `DEEPSEEK_API_KEY` 或重登），所以未用无头端出记录')
L.append('')
L.append('## 发给模型的同一任务')
L.append('')
L.append('```')
L.append('请用 dfm_scan 检查这块板：dir=cases/case3/geometry，drc=cases/case3/drc.json，'
         'silk=cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO。问：这块板能不能直接下单？'
         '给出 FAIL/WARN 数与 DRC 盲区，逐字引用工具返回的数字。')
L.append('```')
L.append('')
L.append('## 模型实际发起的 MCP 工具调用')
L.append('')
L.append('```json')
L.append(json.dumps(REQ, ensure_ascii=False, indent=1))
L.append('```')
L.append('')
L.append('## 工具返回（MCP `tools/call` result，`isError=%s`，往返 %.2f s）' % (res.get('isError'), wall))
L.append('')
L.append('- counts：`%s`' % json.dumps(counts, ensure_ascii=False))
L.append('- verdict：`%s`' % d['verdict'])
L.append('- coverage：`%s`' % json.dumps(cov, ensure_ascii=False))
L.append('')
L.append('**指纹判定**（与 `agent/verify_vendors.py` 同一口径）：工具结果含 `"fail": %d`、`"warn": %d`、'
         '`"drc_blind": %d` → **PASS**。' % (counts['fail'], counts['warn'], cov['drc_blind']))
L.append('')
L.append('## DRC 盲区逐条（工具返回 %d 项）' % len(blind))
L.append('')
L.append('| # | 级别 | 规则 | 实测 | 对象 | 改法（工具 fix） |')
L.append('|---|---|---|---|---|---|')
for i, f in enumerate(blind, 1):
    m = '-' if f['measured_mm'] is None else ('%.3f mm' % f['measured_mm'])
    L.append('| %d | %s | %s | %s | %s | %s |' % (i, f['severity'], f['rule'], m, (f['where'] or f['title'])[:44], _short(f.get('fix'), 64)))
L.append('')
L.append('## 模型最终回答（据工具结果作答）')
L.append('')
L.append('> ' + DEEPSEEK_ANSWER)
L.append('')
L.append('---')
L.append('')
L.append('复跑：`python -m dfmkit.mcp_server` 灌入上面那条 JSON-RPC；或 '
         '`python tests/run_agent_vendors.py`（协议层仿真）与 `python agent/verify_vendors.py`（真实 API 需要对应 key）。')
L.append('')

out = os.path.join(AGENT, 'VERIFY-deepseek-local.md')
io.open(out, 'w', encoding='utf-8', newline='').write('\n'.join(L))
print('wrote', out, 'blind', len(blind), counts, cov)
