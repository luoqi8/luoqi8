---
name: dfm-audit
description: PCB 可制造性审计（与原生 DRC 并联的 DFM 检查、二次复核、受限修复计划、成本粗估）。当用户要检查 PCB 工程或 Gerber 的制板、钢网、贴装风险，问“这块板能不能下单”，或改完板子问“修好没有、有没有改坏”时使用。
---

# DFM 审计（dfm-audit）

把「能不能造出来」这一层检查接给 Agent：26 条工艺规则（阈值外置档案）、与原生 DRC
并联并量化盲区、二次复核判定「已修/回归/仍有/无法判定」、受限修复计划、成本粗估。

## 何时用

- 用户给出 EDA 私有导出目录（含 `board_final.json`）或任意 EDA 的 Gerber/Excellon 包（zip/目录），
  问「这块板有没有制板/钢网/贴装风险」「能不能下单」→ `dfm_scan`
- 用户改过板子后问「修好了没有 / 有没有改坏」→ 先 `dfm_scan` 落一份 `report.json`，
  改完再 `dfm_recheck`（`prev` 指上一份）
- 用户问「能不能自动改」「哪些能自动修」→ `dfm_repair_plan`（只算不写）
- 用户问「大概多少钱 / 拼板划不划算 / 谁在推高成本」→ `dfm_cost`（**不是报价**）
- 用户问「有哪些工艺档 / 换四层怎么判」→ `dfm_profiles`，然后用 `profile` 参数重扫

## 两种接入方式

MCP 工具（推荐，见仓内 `agent/mcp.example.json` 挂进 MCP 客户端）：

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `dfm_scan` | 检查、计数、覆盖对照、发现列表（带实测/下限/位置/改法） | `dir` 或 `gerber`；可选 `drc`/`silk`/`profile`/`name` |
| `dfm_recheck` | 与上一份 `report.json` 做差集 | `prev` + 同上 |
| `dfm_repair_plan` | 白名单候选 + 不改的理由（只读） | `report_json` 或扫描参数 |
| `dfm_cost` | 价格区间/分解/拼板利用率/推高项 | 同 `dfm_scan` |
| `dfm_profiles` | 列出工艺档案 | 无 |

命令行（同样能力，零依赖）：

```bash
python run.py --gerber path/to/Gerber.zip --out out/check
python run.py --dir path/to/geometry --drc drc.json --silk top.GTO --out out/check
python run.py --gerber path/to/Gerber.zip --out out/check --recheck out/check/report.json
python -m dfmkit.mcp_server            # stdio MCP 服务器本体
```

## Agent 使用要点（口径别转述错）

1. **MCP 只读**。写回工程只有命令行 `python run.py --project 板.eprj3 --fix --out out/fix`
   ——它改的是副本（原工程 0 字节变动）、有 `.dfmbak` 快照可逐字节回滚、改完必复核、判回归
   按图元 id 归因撤回。Agent 只给"计划"和"复核结论"，不替用户写工程。
2. **「DRC 覆盖 / DRC 盲区」是两个数**。`coverage.drc_covered` 是 DRC 也报的（DFM 已降级为
   INFO 不重复计数），`coverage.drc_blind` 是原生 DRC 完全不查、只有这里查的。转述时不要
   把"DFM 查出 10 项"说成"DRC 漏了 10 个错"——它们是两类判据。
3. **缺数据写「未查」**。看 `notes` 与 findings 里的 `*_scope`：Gerber 包没有位号 → 贴装/2D 结构
   未查；EDA 私有导出不导铺铜 → 铺铜类未查。不要把这些静默说成"没问题"。
4. **复核的口径**：`verdict` 里 `noop`（无变化）/`incomplete`（板本身还有 fail）都表示这次没改坏
   也没修好；`fixed` 才是全部闭合；`regressed` 是改出了新问题；`uncomparable` 是换了档案/数据源/板框，
   不能比。`无法判定`（这次没产出该结论）不算已修。
5. **成本是自拟相对模型**（`profile: jlc-cost`，`caveat` 里写着「不是报价」）；只转述区间、
   推高项与拼板利用率，不要说成报价。
6. 每条 DFM fail/warn 的 `fix` 字段是"还差多少 + 动谁 + 动作"，直接引用，不要自创数值。

## 输出样例（dfm_scan 返回，节选）

```json
{
  "counts": {"fail": 8, "warn": 4, "drc_source": 3, "dfm_source": 20},
  "verdict": "不可直接下单 — 8 项越界，4 项踩线",
  "coverage": {"drc_covered": 3, "drc_blind": 9, "drc_total": 54},
  "findings": [
    {"rule": "slot_width", "severity": "fail", "measured_mm": 0.4, "limit_mm": 0.5,
     "where": "J1.4", "fix": "还差 0.100 mm……", "at": [x, y]}
  ]
}
```
