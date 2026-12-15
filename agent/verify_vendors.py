# -*- coding: utf-8 -*-
"""多模型厂商实测记录器：同一任务、逐家厂商跑一遍，生成 agent/VERIFY.md。

    python agent/verify_vendors.py              # 有 key 的厂商逐家实测，写 agent/VERIFY.md
    python agent/verify_vendors.py --only deepseek,qwen --out agent/VERIFY.md

为什么要有：报名/评测写的是"**以提交作品时的验证记录为准**"——所以记录必须能
当场复跑、逐家留痕、且"没 key 的厂商写待实测，不写成通过"。
判定只看**工具结果的指纹**（dfm_scan 返回 case3：FAIL 8 / WARN 4 / drc_blind 9）：
模型怎么措辞不管，只要它真的调了 dfm_scan 且拿回了这组数，就算这一家跑通。
"""
import argparse
import datetime
import io
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT_DIR = os.path.dirname(os.path.abspath(__file__))
for p in (ROOT, AGENT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import llm_agent  # noqa: E402

TASK = ('请用 dfm_scan 检查这块板：dir=cases/case3/geometry，drc=cases/case3/drc.json，'
        'silk=cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO。问：这块板能不能直接下单？'
        '给出 FAIL/WARN 数与 DRC 盲区，逐字引用工具返回的数字。')
FORM10 = ['openai', 'anthropic', 'gemini', 'deepseek', 'qwen', 'kimi', 'glm', 'doubao', 'xai', 'mistral']


def probe(cfg):
    t = time.time()
    try:
        key = llm_agent.api_key_for(cfg)
    except RuntimeError as e:
        return {'vendor': cfg['id'], 'api': cfg['api'], 'model': cfg['model'],
                'status': 'SKIP', 'detail': '无 key（%s）' % (cfg.get('api_key_env') or '-'),
                'sec': 0.0, 'calls': '', 'answer': ''}
    if cfg.get('key_optional') and not os.environ.get('DFM_VERIFY_LOCAL'):
        # 本地模型不需要 key，但默认不发起连接（避免 CI/无服务时等超时）
        return {'vendor': cfg['id'], 'api': cfg['api'], 'model': cfg['model'],
                'status': 'SKIP', 'detail': '本地模型：设 DFM_VERIFY_LOCAL=1 后再测',
                'sec': 0.0, 'calls': '', 'answer': ''}
    try:
        text, log = llm_agent.run_agent(cfg, TASK, api_key=key)
    except Exception as e:  # noqa: BLE001
        return {'vendor': cfg['id'], 'api': cfg['api'], 'model': cfg['model'],
                'status': 'ERROR', 'detail': '%s: %s' % (type(e).__name__, str(e)[:140]),
                'sec': round(time.time() - t, 1), 'calls': '', 'answer': ''}
    calls = [p for k, p in log if k == 'tool']
    hit = any(c['name'] == 'dfm_scan' and '"fail": 8' in c['result']
              and '"warn": 4' in c['result'] and '"drc_blind": 9' in c['result'] for c in calls)
    return {'vendor': cfg['id'], 'api': cfg['api'], 'model': cfg['model'],
            'status': 'PASS' if hit else 'FAIL',
            'detail': ('工具结果命中 FAIL 8 / WARN 4 / drc_blind 9' if hit
                       else '未命中 dfm_scan 期望数字（调了：%s）' % ([c['name'] for c in calls] or '无工具调用')),
            'sec': round(time.time() - t, 1),
            'calls': ', '.join(c['name'] for c in calls),
            'answer': (text or '').replace('\n', ' ').replace('|', '/')[:90]}


def render(rows, now):
    L = []
    L.append('# 多模型厂商验证记录（同一任务）')
    L.append('')
    L.append('- 生成时间：%s（本机；`python agent/verify_vendors.py` 可复跑）' % now)
    L.append('- 同一任务：`%s`' % TASK)
    L.append('- 判定：模型必须真的调用 MCP 工具 `dfm_scan`，且工具结果含 '
             '`"fail": 8`、`"warn": 4`、`"drc_blind": 9`（case3 EDA 现行数字）才记 PASS；'
             '没 key 记 SKIP（不写成通过）。')
    L.append('')
    L.append('| 厂商 id | 协议族 | 模型 | 结果 | 耗时 s | 工具调用 | 说明 |')
    L.append('|---|---|---|---|---|---|---|')
    for r in rows:
        L.append('| %s | %s | %s | **%s** | %s | %s | %s |'
                 % (r['vendor'], r['api'], r['model'], r['status'], r['sec'] or '-',
                    r['calls'] or '-', r['detail']))
    n_pass = sum(1 for r in rows if r['status'] == 'PASS')
    n_skip = sum(1 for r in rows if r['status'] == 'SKIP')
    L.append('')
    L.append('**汇总**：PASS %d / SKIP（无 key）%d / 其他 %d（共 %d 家预设）。'
             % (n_pass, n_skip, len(rows) - n_pass - n_skip, len(rows)))
    L.append('')
    L.append('## 本机 DeepSeek 会话实测（非 api.deepseek.com 直连）')
    L.append('')
    L.append('模型 DeepSeek-V4.1-Flash（本机 WorkBuddy 会话）用同一任务经 MCP `tools/call` 真跑了 `dfm_scan`：'
             '`FAIL 8 / WARN 4 / drc_blind 9` 指纹命中 → PASS；见 `agent/VERIFY-deepseek-local.md`'
             '（由 `tools/make_verify_deepseek_local.py` 复跑生成；与上表"厂商 API 直连"分开记，不混算）。')
    L.append('')
    L.append('## 协议层仿真验证（不依赖任何 key，CI 必跑）')
    L.append('')
    L.append('`python tests/run_agent_vendors.py`：本地起 HTTP mock 模拟三家协议的**真实回包形状**'
             '（OpenAI chat/completions、Anthropic messages、Gemini generateContent），'
             '用同一任务跑「模型要 dfm_scan → MCP 真执行 case3 检查 → 工具结果回传 → 模型引用数字」'
             '两轮闭环；断言 5 个工具定义格式、鉴权头/位置、工具结果命中 `"fail": 8 / "warn": 4 / '
             '"drc_blind": 9`；并对 13 家预设逐家跑通（11 家 openai 兼容共用一条适配 + Claude / Gemini 原生）。')
    L.append('')
    L.append('> 说明：协议层仿真证明「适配器 + MCP 工具链」对每家成立；上表是**真实厂商 API** 的记录，'
             '需要在有对应 key 的机器上跑本脚本生成——没跑的厂商请如实标 SKIP。')
    L.append('')
    return '\n'.join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', help='逗号分隔的厂商 id（默认全部预设）')
    ap.add_argument('--out', default=os.path.join(AGENT_DIR, 'VERIFY.md'))
    ap.add_argument('--no-write', action='store_true', help='只打印不写文件')
    a = ap.parse_args(argv)

    vendors = llm_agent.load_vendors()
    ids = [x.strip() for x in a.only.split(',')] if a.only else list(vendors)
    os.chdir(ROOT)          # 任务里的 cases/... 是仓库相对路径
    rows = []
    for vid in ids:
        cfg = dict(llm_agent.resolve_vendor(vid, vendors))
        r = probe(cfg)
        rows.append(r)
        print('%-12s %-6s %s' % (r['vendor'], r['status'], r['detail']))
    doc = render(rows, datetime.datetime.now().strftime('%Y-%m-%d %H:%M'))
    if not a.no_write:
        io.open(a.out, 'w', encoding='utf-8', newline='').write(doc)
        print('written', a.out)
    else:
        print(doc)
    return 0


if __name__ == '__main__':
    sys.exit(main())
