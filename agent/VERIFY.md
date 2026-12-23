# 多模型厂商验证记录（同一任务）

- 生成时间：2026-12-15 23:25（本机；`python agent/verify_vendors.py` 可复跑）
- 同一任务：`请用 dfm_scan 检查这块板：dir=cases/case3/geometry，drc=cases/case3/drc.json，silk=cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO。问：这块板能不能直接下单？给出 FAIL/WARN 数与 DRC 盲区，逐字引用工具返回的数字。`
- 判定：模型必须真的调用 MCP 工具 `dfm_scan`，且工具结果含 `"fail": 8`、`"warn": 4`、`"drc_blind": 9`（case3 EDA 现行数字）才记 PASS；没 key 记 SKIP（不写成通过）。

| 厂商 id | 协议族 | 模型 | 结果 | 耗时 s | 工具调用 | 说明 |
|---|---|---|---|---|---|---|
| openai | openai | gpt-4o-mini | **SKIP** | - | - | 无 key（OPENAI_API_KEY） |
| anthropic | anthropic | claude-3-5-sonnet-latest | **SKIP** | - | - | 无 key（ANTHROPIC_API_KEY） |
| gemini | gemini | gemini-1.5-flash | **SKIP** | - | - | 无 key（GEMINI_API_KEY） |
| deepseek | openai | deepseek-chat | **SKIP** | - | - | 无 key（DEEPSEEK_API_KEY） |
| qwen | openai | qwen-plus | **SKIP** | - | - | 无 key（DASHSCOPE_API_KEY） |
| kimi | openai | moonshot-v1-8k | **SKIP** | - | - | 无 key（MOONSHOT_API_KEY） |
| glm | openai | glm-4-flash | **SKIP** | - | - | 无 key（ZHIPU_API_KEY） |
| doubao | openai | ep-请填火山方舟接入点ID | **SKIP** | - | - | 无 key（ARK_API_KEY） |
| xai | openai | grok-2-latest | **SKIP** | - | - | 无 key（XAI_API_KEY） |
| mistral | openai | mistral-small-latest | **SKIP** | - | - | 无 key（MISTRAL_API_KEY） |
| siliconflow | openai | Qwen/Qwen2.5-72B-Instruct | **SKIP** | - | - | 无 key（SILICONFLOW_API_KEY） |
| openrouter | openai | deepseek/deepseek-chat | **SKIP** | - | - | 无 key（OPENROUTER_API_KEY） |
| ollama | openai | qwen2.5:7b | **SKIP** | - | - | 本地模型：设 DFM_VERIFY_LOCAL=1 后再测 |

**汇总**：PASS 0 / SKIP（无 key）13 / 其他 0（共 13 家预设）。

## 本机 DeepSeek 会话实测（非 api.deepseek.com 直连）

模型 DeepSeek-V4.1-Flash（本机 WorkBuddy 会话）用同一任务经 MCP `tools/call` 真跑了 `dfm_scan`：`FAIL 8 / WARN 4 / drc_blind 9` 指纹命中 → PASS；见 `agent/VERIFY-deepseek-local.md`（由 `tools/make_verify_deepseek_local.py` 复跑生成；与上表“厂商 API 直连”分开记，不混算）。

## 协议层仿真验证（不依赖任何 key，CI 必跑）

`python tests/run_agent_vendors.py`：本地起 HTTP mock 模拟三家协议的**真实回包形状**（OpenAI chat/completions、Anthropic messages、Gemini generateContent），用同一任务跑「模型要 dfm_scan → MCP 真执行 case3 检查 → 工具结果回传 → 模型引用数字」两轮闭环；断言 5 个工具定义格式、鉴权头/位置、工具结果命中 `"fail": 8 / "warn": 4 / "drc_blind": 9`；并对 13 家预设逐家跑通（11 家 openai 兼容共用一条适配 + Claude / Gemini 原生）。

> 说明：协议层仿真证明「适配器 + MCP 工具链」对每家成立；上表是**真实厂商 API** 的记录，需要在有对应 key 的机器上跑本脚本生成——没跑的厂商请如实标 SKIP。
