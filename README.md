# DFM Agent：给嘉立创 EDA 补上“能不能造出来”这一层检查

> #嘉立创EDA AI生态热身赛 · AI Agent 赛道
>
> 开源仓库：https://github.com/luoqi8/luoqi8
>
> **EDA 自带的 DRC 保证电气正确，保证不了能造出来。** 本工具把板厂与贴片工艺边界编码成 26 条可配置规则，与原生 DRC 并联运行，用一份能定位、能照着改的报告回答“这块板下不下得了单”。Python 3.8+，零第三方依赖，运行期不调模型。

<p align="center">
  <img src="docs/tech.png" width="32%" alt="技术图：数据流 / 机制 / 实测 / 边界">
  <img src="docs/arch.png" width="32%" alt="架构图：与 DRC 并联，不是替代">
  <img src="docs/report.png" width="32%" alt="单文件 HTML 报告截图">
</p>

## 1. 解决什么问题

原生 DRC 判的是电气：间距、短路、悬空、线宽。它不判制造：

| 现象 | 原生 DRC | 本工具 |
|---|---|---|
| 过孔焊环只有 3 mil，钻孔公差一压就破环 | 不报 | 报 |
| USB-C 引脚间阻焊桥 0.069 mm，不足 3 mil，厂里直接开通窗（case1 为 0.166 mm，低于 0.20 mm 下限，只提醒） | 不报 | 报（FAIL）；低于下限但未到开通窗线的判提醒 |
| 丝印压在阻焊开窗上，油墨污染焊盘 | 不报 | 报 |
| 无铜安装孔周围铜只掏了 0.246 mm（下限 0.20，只高出 1.8 mil；推荐值 0.25 未达到） | 不报 | 提醒（WARN） |
| 过孔孔径 0.198 mm，低于工艺下限 0.30 mm | 报（`viaSize`） | 报，且合并去重 |
| 走线出板边、线宽 3 mil | 报 | 报，且合并去重 |

这是分工，不是“更强”：本工具不重写间距检查，只补 DRC 结构上不做的那部分。同类命中时按类别合并，重复项保留 DRC 条目、DFM 降级为 INFO 并标 `covered_by`，所以能给出「DRC 覆盖 / DRC 盲区」这个量化口径。

官方 DFM 在个人版不可用：嘉立创 EDA 4.1 的 `pcb_Dfm` 仅在私有化构建可用，实测返回 `{"available": false, "reason": "NOT_PRIVATE"}`，调用 `getDfmRules()` 直接抛错。

最典型的证据是 `cases/case1`（555 呼吸灯板）：**原生 DRC 全绿**，本工具仍查出 FAIL 2 / WARN 8（丝印压焊盘 7 处、器件 J1 距板边 0.720 mm、12 对器件间距不足等）。另有 44 条目真实开源板 Gerber 验证全部跑通（40 唯一包 / 38 独立设计，修出 4 个真实解析 bug，见 `docs/real-boards.md`）。

## 2. 三条使用路径

环境：Python 3.8+，无第三方依赖。四个案例的原始数据已在 `cases/`，不装 EDA 也能复跑。只有 `--project` 从工程导出时需要本机安装嘉立创 EDA 专业版（Windows，`lceda-pro.exe`）。

### 路径一：检测台，拖进去就检测

```bash
python app.py                 # http://127.0.0.1:8000，自动打开浏览器
start_dfm_console.bat         # Windows 也可双击；支持 --port 8080 --no-open
```

**预期结果（`cases/case3`）**：窗口打印检测台地址和上传目录，浏览器自动打开；把 `cases/case3` 整个目录拖进虚线框，点「开始检测」，结论卡显示 `不可直接下单`（8 项越界，4 项踩线，即 FAIL 8 / WARN 4；DFM 检出的 12 项里 9 项为 DRC 盲区）；点「打开完整报告」可看俯视图与定位。可拖入：整套导出目录或 zip、任何 EDA 导出的 Gerber 压缩包（走通用入口）、或单个 `board_final.json`（降级检查，报告头写明缺数据）。若提示 `app.py exited abnormally`，把 `python` 加入 PATH 即可。

检测台支持多块板：单个 zip 或整套散文件直接查；一次拖入多个 zip（或含多个 zip 的文件夹）会自动进入批量模式，按顺序逐块检查并列出汇总表（每块单独出报告，单批最多 25 块，「项目名」输入框在批量模式禁用、按各自 zip 文件名命名）；zip 与其他文件混放仍会被禁用「开始检测」并提示清理。批量结果表逐行显示结论、FAIL/WARN/盲区、耗时和「报告 →」链接；单包报错只影响本行，后台连不上时把剩余包标为「未检测」并停止。命令行批量见路径二 `--many`。

### 路径二：命令行，一条命令出报告

```bash
# 1) 从 EDA 工程导出 → 检查 → 出报告
python run.py --project "/path/to/板.eprj3" --out out/ --open

# 2) 从仓库自带案例开始（不装 EDA）
python run.py --case case3 --out out/case3 --open

# 3) 任何 EDA 导出的 Gerber/钻孔压缩包（不装 EDA、不需 board_final.json）
python run.py --gerber cases/case3/gerber/Gerber.zip --out out/gb --open

# 4) 批量：目录（递归找 zip）/ glob / zip 列表逐包独立查，失败与超时只记自己那一行
python run.py --many boards/                        # 默认逐包落到 out/batch/<包名>/
python run.py --many "boards/*.zip" --out out/batch
python run.py --many a.zip b.zip --profile jlc-2l-1oz --timeout 120

# 四案例回归 + 批量检测自检（安装步骤/运行命令/预期结果见 §3；期望全部 PASS、退出码 0）
python tests/run_cases.py
python tests/run_batch.py
```

输出 `report.html`（单文件、无 CDN、双击可开；俯视图 + 违规定位，可按 FAIL/WARN/DFM/DRC/DRC 盲区筛选）以及 `report.md` / `report.json` / `report.txt`。每条 fail/warn 都带实测值、下限、余量、坐标或位号、改法。case3 的覆盖对照为：

```text
合计：FAIL 8 / WARN 4（DRC 来源 3 条，DFM 来源 20 条）
覆盖对照：DFM 检出 12 项，其中 3 项 DRC 亦能检出、9 项为 DRC 盲区
```

批量检测（`--many`）：`<out>` 默认为 `out/batch`，给了 `--out` 就直接用该目录；每个包一个子目录 `<包名>/`（含 `report.html/md/json/txt`，重名依次加 `-2`、`-3`），根目录另写 `batch.csv`（列：包名、源、结论、FAIL、WARN、盲区、耗时s、错误、产物目录；UTF-8 带 BOM，Excel 可直接开）与 `batch.md`（表格带各包报告链接与合计）。目录输入递归收 `.zip`，没有 zip 时按目录里的板数据找（有 `board_final.json` 走私有导出，否则 Gerber 通用入口）；zip 解开后走与检测台同一套判定（整套数据 zip 也能合并 DRC）。`--many` 只接受 `--out / --profile / --timeout`；退出码：`0` 全部检测完成（板子本身判 FAIL 也算完成），`1` 有包检测失败或超时，`2` 用法或输入有误。自检：`python tests/run_batch.py`。检测台页面也能一次拖入多个 zip 逐块查（最多 25 块）；整目录、超过 25 块或要走 CI 时用命令行 `--many` 更省事（没有单包 64 MB 请求上限）。

### 路径三：AI Agent、二次复核与受限修复

```bash
python -m dfmkit.mcp_server                    # MCP stdio 服务器（无第三方依赖；配置见 agent/mcp.example.json）
python run.py --case case3 --out out/case3 --recheck out/case3/report.json    # 改完复核
python run.py --project "/path/to/板.eprj3" --fix --out out/fix --recheck out/real/report.json  # 受限修复闭环
python -m dfmkit.solve                         # 候选工艺档受限求解
```

- **MCP**：5 个只读工具 `dfm_scan` / `dfm_recheck` / `dfm_repair_plan` / `dfm_cost` / `dfm_profiles`，没有写工程工具（写回只走 `--fix` 的副本、快照与回滚）；配套 Skill 见 `agent/skills/dfm-audit/SKILL.md`。另有 13 家模型厂商 / 3 协议族适配与验证记录（`agent/VERIFY.md`），运行期零模型依赖。
- **二次复核**：两份 `report.json` 做差集，分为已修 / 新增（回归）/ 仍有（变好也算仍有）/ 无法判定（这次没产出，缺丝印·位号·铺铜时）/ 降级为 DRC 覆盖；换工艺档或数据源判“口径不同不能比”。退出码 0/1/2 可挂 CI。
- **受限自动修复**：只收「单一图元 + 单一标量 + 只加大」的白名单 5 类（过孔内径、过孔焊盘、无铜孔径、槽宽、线宽），孔加大时同图元补铜锁焊环；写回工程副本，复核判回归按图元 id 归因并从快照重放，原工程不动。其余类逐条写不改理由。

## 3. 案例实测（`python tests/run_cases.py` 的预期结果）

| 案例 | 性质 | 原生 DRC | 本工具 | DRC 覆盖 | DRC 盲区 | 结果 |
|---|---|---|---|---|---|---|
| case1 | 自己的 555 呼吸灯板（41.9×34.3 mm，31 器件） | 0，passed | FAIL 2 / WARN 8 | 0 | **10** | PASS |
| case2 | 另一工程（94.2×94.4 mm，圆弧框，64 器件） | 1，failed | FAIL 3 / WARN 5 | 0 | 7 | PASS |
| case3 | 人为注入 7 类缺陷的反例板 | 54，failed | FAIL 8 / WARN 4 | 3 | **9** | PASS |
| case4 | 4 层合成板（case2 2×2 拼合 + 内层 + 注入，203.7×204.0 mm，924 焊盘） | 未跑（空结果） | FAIL 4 / WARN 3 | 无 | 无 | PASS |

- case3 的 3 项覆盖与 9 项盲区逐条对应：DRC 的 54 项全落在 3 条规则上，DFM 另外 9 项（过孔焊环、无铜孔掏铜、槽宽、阻焊桥、丝印、器件间距、器件到板边、插件-贴片、安装孔让位）是 DRC 盲区。
- 两条独立数据链（EDA 私有导出与 Gerber/Excellon）在 case3 上 16/16 条规则结论一致；case1 好板 13/16，3 条差异全部归因（私有导出不导铺铜、短段差异、0.4 μm 浮点尾巴）。
- **555 整改闭环**：改后 Gerber 复检 FAIL 2→0；把整改工程回嘉立创 EDA 重导做原生复核：原生 DRC **0**，制板侧 FAIL 0（铜到板边 0.381、丝印压焊盘 0 命中），叠加装配档后仅剩 1 条 `comp_edge`（J1 板边 Type-C 0.720 mm，建议 ≥5 mm；本板手焊不做 SMT，走 SMT 加 ≥5 mm 工艺边即可）。
- **越界的含义**：FAIL 只表示越过某条工艺阈值，下单时可能被厂里询问、加价或开通窗，**不代表造不出来**。44 块真实开源板 160 项 FAIL 随机抽 10 项人工看图：6 项真问题（3 项为丝印提醒级）、4 项为工艺档偏严或规则口径命中；逐条判定表见 `docs/real-boards.md`。
- 性能同刻对照：4×4 阵列 1616 焊盘从 35.72 s 降到 1.51 s；8×8 四层 6464 焊盘 9.57 s。12 项注入清单、逐板证据与推导见 `docs/evidence.md`。

## 4. 26 条规则与依据（24 条核心 + 2 条可选数据规则）

26 条 = **24 条核心**（制板规则 13 条 + 钢网与贴装 5 条 + 2D 结构 2 条 + 铺铜 4 条）+ **2 条可选数据规则**（走线载流 / 器件限高）。每条阈值都指回嘉立创公开工艺页（`_source` 写在档案里）；**依据列带链接的文字可点开官方原文**，无链接的 4 条是几何/机械推导或 IPC 公式，不冒充厂规。钢网与贴装及 `mount_keepout` 用装配档 `jlc-smt`，其余用板材档。

官方原文入口（与档案 `_source` 一致）：[制造工艺要求](https://www.jlc.com/portal/q7i35541.html)、[工艺能力总览](https://www.jlc.com/portal/vtechnology.html)、[阻焊桥/下单说明](https://jlcpcb.com/hk/help/article/instructions-for-ordering)、[钢网厚度原则](https://www.jlc.com/portal/t7i864.html)、[器件间隔](https://jlc.com/portal/server_guide_62744.html)、[插件与贴片（波峰焊）](https://jlc.com/portal/server_guide_62761.html)、[器件到板边](https://www.jlc-dfm.com/help_document/id/q3i49004.html)。

| 规则 | 依据 | 下限（双层 1oz） |
|---|---|---|
| **制板规则 · 13 条** | | |
| 过孔内径 | [单双面最小过孔 0.3/0.5 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.30 |
| 过孔焊环 | [同上推出](https://www.jlc.com/portal/q7i35541.html) | ≥0.10 |
| 过孔孔壁间距 | [过孔孔边间距 ≥0.254 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.254 |
| 插件孔焊环 | [建议 0.25，极限 0.18](https://www.jlc.com/portal/q7i35541.html) | ≥0.18 |
| 无铜孔孔径 | [无铜孔最小 0.5 mm，否则堵孔](https://www.jlc.com/portal/q7i35541.html) | ≥0.50 |
| 无铜孔掏铜 | [干膜封孔，外围掏空 0.2 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.20 |
| 槽孔槽宽 | [有铜槽 0.5 / 无铜槽 1.0 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.50 |
| 导线宽度 | [单双面 0.127，极限 0.10 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.10 |
| 铜到板边 | [CNC 锣边 0.3 / V-CUT 0.4 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.30 |
| 焊盘边到线边 | [最小 0.127 mm](https://www.jlc.com/portal/q7i35541.html) | ≥0.127 |
| 阻焊桥 | [焊盘边到边 ≥0.2 mm 保桥；绿油桥 <3 mil 开通窗](https://jlcpcb.com/hk/help/article/instructions-for-ordering) | ≥0.20 |
| 丝印压焊盘 | [丝印不得进入阻焊开窗（GTO vs 开窗）](https://www.jlc.com/portal/q7i35541.html) | 0 |
| 无铜孔落在铺铜里 | [必须有隔离环（anti-pad = 孔径/2 + 0.2 mm）](https://www.jlc.com/portal/q7i35541.html) | 不允许（0） |
| **钢网与贴装 · 5 条** | | |
| 钢网面积比 | [开口面积 /（开口周长 × 钢网厚）](https://www.jlc.com/portal/t7i864.html) | ≥0.66 |
| 钢网宽厚比 | [开口短边 / 钢网厚](https://www.jlc.com/portal/t7i864.html) | ≥1.5 |
| 器件间距 | [阻容/二极管 ≥1.0 mm，IC ≥3.0 mm，<0.3 mm 吸嘴无法下降](https://jlc.com/portal/server_guide_62744.html) | ≥1.0 / ≥3.0 |
| 器件到板边 | [建议 ≥5 mm；<5 mm 加工艺边；夹边约 3 mm](https://www.jlc-dfm.com/help_document/id/q3i49004.html) | ≥5.0（硬限 2.0） |
| 插件脚到贴片器件 | [5 mm 内有贴片件则无法整板波峰焊（只 warn）](https://jlc.com/portal/server_guide_62761.html) | ≥5.0 |
| **2D 结构 · 2 条** | | |
| 器件本体重叠 | 同面本体包围盒相交：被盖 ≥25% 判 FAIL，轻叠 WARN；跨面重叠无高度不判 | 重叠 <25% |
| 安装孔让位 | 安装孔孔边到最近器件本体，M2 铜柱头 Ø4.5 mm 留 1.2 mm | ≥1.2（硬限 0） |
| **铺铜 · 4 条** | | |
| 铺铜到板边（按块） | [逐块算铺铜外形到板框，边界取描边外扩半笔宽](https://www.jlc.com/portal/q7i35541.html) | ≥0.30 |
| 铺铜到异网走线 | [判铜到铜，不因是铺铜而放宽；0 距离=同网汇流不计](https://www.jlc.com/portal/q7i35541.html) | ≥0.127 |
| 铺铜到异网焊盘 | [同上，焊盘按胶囊/矩形近似取边到边](https://www.jlc.com/portal/q7i35541.html) | ≥0.127 |
| 铺铜到铺铜（同层） | [相接/嵌套=同一块铜不计；分开且间隙不足=异网不足；跨层不适用](https://www.jlc.com/portal/q7i35541.html) | ≥0.127 |
| **可选数据规则 · 2 条** | | |
| 走线载流（可选） | 需 `electrical.json`：IPC-2221 `I=k·ΔT^0.44·A^0.725`，外层 k=0.048 / 内层 0.024 | 实测线宽 ≥ 所需线宽 |
| 器件限高（可选） | 需 `heights.json`（位号→高度 + 整机限高） | 高度 ≤ `max_height_mm` |

铺铜 4 条需要铺铜多边形，EDA 私有导出不导铺铜，因此只在 Gerber 入口生效；缺 `.GTP`、位号或铺铜数据时，报告头会写明“未查”，不假装查过。

## 5. 已知限制

- **数据来源**：EDA 私有导出不导铺铜，铺铜类结论只在 Gerber 入口有；丝印从 GTO 读（EDA 顶层图元 API 取不到）；Gerber 没有网络名与位号，靠几何反推，结果偏保守，26 条里只有 `pad_trace` 依赖网络名。
- **内层范围**：只查线宽与铜到板边；内层焊盘间距、过孔环宽交给 DRC，并在报告里明写“未查”。
- **结构只到 2D**：器件本体用焊盘包围盒近似，能判 2D 重叠与安装孔让位，可选 `heights.json` 查限高；3D 对形干涉、拼板间碰撞不做（导出无高度与外壳模型）。
- **电气只到 DRC + 可选载流**：不查阻抗、串扰、EMI、压降。
- **成本是自拟相对模型**：面积 + 钻孔 + 工艺倍率 + 层数分档起步价，拼板利用率按规则阵列估算；能比较方案，**不是报价**，未建模颜色、表面处理、交期与数量折扣。
- **自动修复受限**：只改白名单 5 类且只加大，写回工程副本；其余类只给改法不自动改；Gerber 入口无法写回工程。
- **求解器受限**：`solve.py` 只枚举候选工艺档并接 `--fix`，不是通用多目标最优，不搜布局、不改器件位置。
- **近似口径**：阻焊桥按焊盘开窗间隙近似，未考虑异形焊盘与开窗联通；钢网按单一厚度折算，不做开孔内缩与锡膏补偿；椭圆焊盘用胶囊/矩形近似。
- **批量检测是逐包串行**：`--many` 每包一个独立子进程、默认单包超时 120 s（`--timeout` 可调），失败或超时的包只记自己那一行；不做并发，也不把多块板并成一份报告；只接受 `--out / --profile / --timeout`（`--case/--project/--dir/--gerber/--fix/--recheck/--open` 等仍走单板）。检测台的多 zip 队列同样逐块串行，单批最多 25 块（页面保留最近 30 次运行产物），每个 zip 仍受单次上传 64 MB 上限；zip 与其他文件混放仍会被拦下。
- **未覆盖**：Mark 点、拼板间距、孔铜厚、板厚孔径比、器件极性与朝向。
- **AI 接入**：内核运行期零模型依赖；厂商 API 真实运行记录需自备 key，当前 `agent/VERIFY.md` 多为 SKIP，仅有本机 DeepSeek 会话实测 PASS。

## 协议与更多说明

MIT。案例中的 555 呼吸灯板工程为本项目原创设计。统一参赛话题：#嘉立创EDA AI生态热身赛。

挑战目标逐句对齐见 `docs/goal-map.md`，验收对照见 `ACCEPTANCE.md`，完整证据链、踩坑经过与优化推导见 `docs/evidence.md`（§22 为原 README 详版归档），数据导出见 `tools/README.md`，真实板验证见 `docs/real-boards.md`。

提交者说明：前 45 次提交的作者名是本地工具默认身份 `dfm-agent`，不代表仓库归属；自 2026-12-20 起提交者使用报名人姓名 `Luo Qi`（GitHub：luoqi8），历史提交未改写，评委核对归属请以 GitHub 账号与后续提交为准。
