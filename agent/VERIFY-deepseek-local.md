# 本机 DeepSeek 会话实测记录（同一任务：dfm_scan 查 case3）

- 时间：2026-12-15 23:25:50
- 模型：**DeepSeek-V4.1-Flash**（本机会话驱动模型，见仓库 `MODEL.md`；会话标识 = WorkBuddy 本机 Agent）
- 实测路径（如实）：**会话模型发起 MCP `tools/call` → `python -m dfmkit.mcp_server`（stdio JSON-RPC）→ 工具结果 0.33 s 回传 → 模型据结果作答**
- 不是 `api.deepseek.com` 直连：`agent/providers.json` 的 `deepseek` 预设（`deepseek-chat` + `DEEPSEEK_API_KEY`）仍需你在环境变量里放 key，再跑 `python agent/verify_vendors.py --only deepseek` 才会有直连 PASS 记录
- 另：本机装了 DeepSeek Harness 桌面端（`~/.dsh` 已登录账号），但 `dsh headless` 用桌面登录态报 `ACCOUNT_SIGN_IN_REQUIRED`（该 provider 需要 `DEEPSEEK_API_KEY` 或重登），所以未用无头端出记录

## 发给模型的同一任务

```
请用 dfm_scan 检查这块板：dir=cases/case3/geometry，drc=cases/case3/drc.json，silk=cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO。问：这块板能不能直接下单？给出 FAIL/WARN 数与 DRC 盲区，逐字引用工具返回的数字。
```

## 模型实际发起的 MCP 工具调用

```json
{
 "jsonrpc": "2.0",
 "id": 1,
 "method": "tools/call",
 "params": {
  "name": "dfm_scan",
  "arguments": {
   "dir": "cases/case3/geometry",
   "drc": "cases/case3/drc.json",
   "silk": "cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO",
   "name": "BadCase"
  }
 }
}
```

## 工具返回（MCP `tools/call` result，`isError=False`，往返 0.33 s）

- counts：`{"fail": 8, "warn": 4, "drc_source": 3, "dfm_source": 20}`
- verdict：`不可直接下单 — 8 项越界，4 项踩线`
- coverage：`{"drc_covered": 3, "drc_blind": 9, "drc_total": 54}`

**指纹判定**（与 `agent/verify_vendors.py` 同一口径）：工具结果含 `"fail": 8`、`"warn": 4`、`"drc_blind": 9` → **PASS**。

## DRC 盲区逐条（工具返回 9 项）

| # | 级别 | 规则 | 实测 | 对象 | 改法（工具 fix） |
|---|---|---|---|---|---|
| 1 | fail | comp_edge | 0.720 mm | J1 | 还差 4.280 mm（168.5 mil）。J1 往板内挪 168.5 mil，或者拼板时在板外加 ≥5 mm 工艺边（工艺边… |
| 2 | fail | mask_bridge | 0.069 mm | (77.6,615)/(156.4,615) | 还差 0.131 mm（5.2 mil）。J2.1 ↔ J2.2 两边的阻焊开窗各缩 2.6 mil（各缩一半即可，总间隙 +5… |
| 3 | fail | silk_on_pad | - | 共 8 处 | 把 D1.1、J1.1、J1.2、J1.3、J2.1、J2.2、SW1.4、SW1.5 的丝印移出开窗：位号整体挪开、缩小字号，… |
| 4 | fail | slot_width | 0.400 mm | J1.4 | 还差 0.100 mm（3.9 mil）。J1.4 的有铜槽从 0.400 加宽到 0.50 mm（19.7 mil）；槽宽不够… |
| 5 | fail | via_annular_min | 0.076 mm | 过孔焊环 | 还差 0.024 mm（0.9 mil）。把焊盘直径从 Ø0.351 加到 Ø0.398 mm（+1.9 mil）——只能加大焊… |
| 6 | warn | comp_gap | 1.438 mm | J1 ↔ SW1 | 还差 1.562 mm（61.5 mil）。J1 与 SW1 之间再让开 61.5 mil：挪器件、换小封装，或把其中一颗转到另… |
| 7 | warn | comp_mount_clear | 0.312 mm | MH1 ↔ R4 | 还差 0.888 mm（35 mil）。MH1 周围让出 35 mil（从孔边起算 1.2 mm），或换小一号螺柱 |
| 8 | warn | npth_void_min | 0.246 mm | MH3 | 还差 0.004 mm（0.1 mil）。把 MH3 周围的铜（走线 VBAT 底层 20 mil）再让开 0.1 mil：掏铜… |
| 9 | warn | tht_smd_gap | 1.480 mm | SW1.4 ↔ R6 | 还差 3.520 mm（138.6 mil）。SW1.4 与 R6 之间再让开 138.6 mil，或者把插件工序放到贴片之后、… |

## 模型最终回答（据工具结果作答）

> 不能直接下单：**FAIL 8 / WARN 4**（DFM 20 条来源 + DRC 原生 3 条）；原生 DRC 共 54 项，本工具覆盖 3 项、**DRC 盲区 9 项**。盲区逐条：1) fail comp_edge 0.720 mm @ J1；2) fail mask_bridge 0.069 mm @ (77.6,615)/(156.4,615)；3) fail silk_on_pad - @ 共 8 处；4) fail slot_width 0.400 mm @ J1.4；5) fail via_annular_min 0.076 mm @ 过孔焊环；6) warn comp_gap 1.438 mm @ J1 ↔ SW1；7) warn comp_mount_clear 0.312 mm @ MH1 ↔ R4；8) warn npth_void_min 0.246 mm @ MH3；9) warn tht_smd_gap 1.480 mm @ SW1.4 ↔ R6。改法引用工具 fix 字段（例：还差 4.280 mm（168.5 mil）。J1 往板内挪 168.5 mil，或者拼板时在板外加 ≥5 mm 工艺边（工艺边不算板框，不…）。注意不要把 DRC 的 54 项和这 9 项盲区混为一谈。

---

复跑：`python -m dfmkit.mcp_server` 灌入上面那条 JSON-RPC；或 `python tests/run_agent_vendors.py`（协议层仿真）与 `python agent/verify_vendors.py`（真实 API 需要对应 key）。
