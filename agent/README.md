# 给 AI Agent 用：MCP 服务器 + Skill

两件东西，都零第三方依赖：

| 文件 | 是什么 |
|---|---|
| `dfmkit/mcp_server.py` | MCP 服务器（stdio JSON-RPC 2.0）：`python -m dfmkit.mcp_server`。5 个只读工具：`dfm_scan` / `dfm_recheck` / `dfm_repair_plan` / `dfm_cost` / `dfm_profiles` |
| `skills/dfm-audit/SKILL.md` | WorkBuddy Skill：告诉 Agent **何时**用、**怎么**转述口径（盲区 ≠ DRC 漏错、成本不是报价、缺数据是"未查"、MCP 只读） |
| `mcp.example.json` | 挂进 MCP 客户端的配置样例（WorkBuddy 并入 `~/.workbuddy/mcp.json` 的 `mcpServers`） |
| `providers.json` | 多模型厂商预设：3 家协议族、13 家厂商（含表单 10 家），key 走环境变量 |
| `llm_agent.py` | 零依赖 Agent 驱动样例（urllib）：任意厂商 → 5 个 MCP 只读工具，换厂商只换配置 |
| `verify_vendors.py` | 同一任务的**多厂商实测记录器** → 生成 `VERIFY.md`（无 key 如实写 SKIP） |
| `VERIFY.md` | 验证记录（当前无 key：13 家全 SKIP + 协议层仿真结论；填 key 后复跑覆盖） |
| `VERIFY-deepseek-local.md` | 本机 DeepSeek 会话实测（DeepSeek-V4.1-Flash 经 MCP `tools/call` 真跑 dfm_scan：FAIL 8/WARN 4/盲区 9 → PASS）；由 `tools/make_verify_deepseek_local.py` 生成 |

## 挂上（WorkBuddy）

```jsonc
// ~/.workbuddy/mcp.json（已有文件就合并 mcpServers 这一项，不要覆盖别的 server）
{
  "mcpServers": {
    "dfm-agent": {
      "command": "python",
      "args": ["-m", "dfmkit.mcp_server"],
      "cwd": "D:/2026-12-10-22-42-59/dfm-agent"   // 换成 dfm-agent 仓库绝对路径
    }
  }
}
```

然后在连接器管理页对新建的服务器点「信任」。Skill：把 `skills/dfm-audit/` 拷到
`~/.workbuddy/skills/dfm-audit/`（或项目内 `.workbuddy/skills/`）。

## 多模型厂商（报名表「计划接入的全球模型厂商」）

同一套 MCP 工具 / Skill 不绑模型：**3 个协议族**（`openai` 兼容 / `anthropic` messages /
`gemini` generateContent）覆盖 13 家预设，表单最多 10 家可直接填：

| 协议族 | 厂商（表单用名） | id |
|---|---|---|
| openai 兼容 | OpenAI、DeepSeek（深度求索）、阿里巴巴通义千问（Qwen）、月之暗面 Kimi（Moonshot AI）、智谱 AI（GLM）、字节跳动豆包（Doubao）、xAI（Grok）、Mistral AI | `openai` `deepseek` `qwen` `kimi` `glm` `doubao` `xai` `mistral` |
| anthropic | Anthropic（Claude） | `anthropic` |
| gemini | Google（Gemini） | `gemini` |
| 网关/本地 | OpenRouter、硅基流动、Ollama | `openrouter` `siliconflow` `ollama` |

```bash
python agent/llm_agent.py --list-vendors
DEEPSEEK_API_KEY=sk-... python agent/llm_agent.py --vendor deepseek \
    --ask "检查 cases/case3 这块板能不能直接下单" --show-tools
python agent/verify_vendors.py        # 有 key 的逐家实测 → 覆写 agent/VERIFY.md
```

模型名/端点退役时可以只覆盖一家（不改 `providers.json`）：
`DFM_MODEL_<ID>`（如 `DFM_MODEL_ANTHROPIC=claude-sonnet-4-5` 或 `DFM_MODEL_DEEPSEEK=deepseek-chat`）、
`DFM_BASE_URL_<ID>`（走代理/网关）、`DFM_KEY_<ID>`（单独给某家 key）。

**验证记录**（表单写"以提交作品时的验证记录为准"）：
- 协议层（CI 必跑）：`tests/run_agent_vendors.py` 本地 mock 三家协议的真实回包形状，同一任务
  「模型调 `dfm_scan` → MCP 真跑 case3 → 工具结果回传 → 模型引用数字」两轮闭环，13 家预设全过；
- 真实 API：`python agent/verify_vendors.py` 按环境变量里有的 key 逐家实测并写 `VERIFY.md`；
  判定只看工具结果指纹（`"fail": 8 / "warn": 4 / "drc_blind": 9`），没 key 记 SKIP、不写成通过。

## 边界

- **只读**：服务器里没有"写工程"的工具。写回只走命令行 `run.py --project 板.eprj3 --fix`
  （改在副本、快照可逐字节回滚、改完必复核、判回归按图元 id 归因撤回）——写回是有状态、
  要人盯着的操作，接口边界本身就是护栏。
- **口径**：结果里的 `coverage.drc_covered` / `drc_blind` 是两个数；`notes` 与 `*_scope`
  写明缺什么数据没查；`/cost` 明标"不是报价"。
