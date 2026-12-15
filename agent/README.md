# 给 AI Agent 用：MCP 服务器 + Skill

两件东西，都零第三方依赖：

| 文件 | 是什么 |
|---|---|
| `dfmkit/mcp_server.py` | MCP 服务器（stdio JSON-RPC 2.0）：`python -m dfmkit.mcp_server`。5 个只读工具：`dfm_scan` / `dfm_recheck` / `dfm_repair_plan` / `dfm_cost` / `dfm_profiles` |
| `skills/dfm-audit/SKILL.md` | WorkBuddy Skill：告诉 Agent **何时**用、**怎么**转述口径（盲区 ≠ DRC 漏错、成本不是报价、缺数据是"未查"、MCP 只读） |
| `mcp.example.json` | 挂进 MCP 客户端的配置样例（WorkBuddy 并入 `~/.workbuddy/mcp.json` 的 `mcpServers`） |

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

## 边界

- **只读**：服务器里没有"写工程"的工具。写回只走命令行 `run.py --project 板.eprj3 --fix`
  （改在副本、快照可逐字节回滚、改完必复核、判回归按图元 id 归因撤回）——写回是有状态、
  要人盯着的操作，接口边界本身就是护栏。
- **口径**：结果里的 `coverage.drc_covered` / `drc_blind` 是两个数；`notes` 与 `*_scope`
  写明缺什么数据没查；`/cost` 明标"不是报价"。
