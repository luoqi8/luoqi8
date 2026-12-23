# 验收表

> 对照赛事「作品提交要求」与立项自述目标逐项自检。所有结论均可由 `python tests/run_cases.py` 复现。

## 一、赛事硬性要求

| 要求 | 本仓库的落实 | 状态 |
|---|---|---|
| 开源交付：GitHub 公开仓库 | 公开仓库：https://github.com/luoqi8/luoqi8（代码 + 17 套回归 + 44 板验证数据/脚本） | ✅ |
| 中文 README | `README.md` | ✅ |
| 目标验收表 | 本文件 | ✅ |
| 至少 3 个可运行的测试案例（安装步骤 / 运行命令 / 预期结果） | `cases/case1~4`（几何 + DRC + `expected.json`，GTO 见 case1~3；case4 为 4 层合成板、无 GTO 且 DRC 空结果已注明）；运行命令见 README §2；预期结果见下表 | ✅ |
| 可复现：不依赖预设结果 | 测试断言的是“计数/级别/覆盖/出图完整性”这类结构指标，不是截图 | ✅ |
| 有可交付的系统形态（非脚本片段） | 三层都在：`app.py` 本地检测台（拖文件→检测→看结论）、`run.py` 一条命令全流程、`dfmkit/render.py` 单文件 HTML 报告（俯视图 + 定位 + 筛选/联动） | ✅ |
| 真实接入 EDA 工程 | cases/case1~3 由 `tools/export.py` 走**嘉立创 EDA 专业版（lceda-pro）命令行会话桥**从真实工程导出（`lceda-pro.exe open → invoke --code-file ×5 → session close`，脚本在编辑器扩展命令空间里执行；不是编辑器内置的导出菜单/导出 CLI 命令）；重导出与 `cases/case3` 逐项一致（焊盘 101 = 97 铜 + 4 机械孔 / 走线 229 / 过孔 52 / DRC 54）。case4 为合成板（`tools/make_case4.py` 已注明）；另 44 块验证板来自 GitHub 公开 Gerber（`docs/real-boards.md`） | ✅ |
| 功能演示视频 | 脚本已就绪（`docs/video.md`，105 秒、7 个分镜、含预期画面与实测性能数字）；官方口径已核：主赛不设时长上限（须覆盖场景/真实操作/异常处理/完成情况），传播活动要求 ≥60 秒；视频待录制 | ⬜ |
| 统一话题 `#嘉立创EDA AI生态热身赛` | README 顶部与末尾以纯文本完整保留话题（去掉反引号）；演示视频的发布话题或简介须同样带上该话题，视频待录 | README ✅ / 视频 ⬜ |
| 模型兼容性说明 | `MODEL.md`（开发模型 DeepSeek-V4.1-Flash；运行期零模型依赖） | ✅ |

## 二、立项目标 vs 实测

| 立项目标 | 判定方式 | 实测 | 状态 |
|---|---|---|---|
| 接入 EDA 工程数据，非模拟 | `tools/` 脚本产出 + `cases/` 原始 JSON | 3 个真实工程（含 1 个人为改坏），导出可复现 | ✅ |
| 识别板厂工艺边界违规 | 26 条规则（24 条核心 + 2 条可选；制板规则 13 / 钢网与贴装 5 / 2D 结构 2 / 铺铜 4），阈值外置在档案（板材档 + 装配档） | 见 README §4 | ✅ |
| 与原生 DRC 并联而非替代 | `merge.py` 按类别合并，重复项降级 | case3：DFM 检出 12 项，其中 3 项 DRC 亦报、9 项为 DRC 盲区（与第三节表格的 9 一致；DRC 的 54 项违规全落在 3 条规则上） | ✅ |
| 定位到具体对象 | 每条 Finding 带位号/坐标 | 如 `D1.1, J1.1, J1.2, J1.3, J2.2, SW1.4`；铜皮级指名到块（`铺铜区 #1（底层，1003.1 mm²）`） | ✅ |
| 工艺可切换 | `profiles/*.json`（板材档与装配档分开，装配档自动叠加） | 双层↔四层档：case1 WARN 8→6、case2 WARN 5→3；钢网厚度换成 0.12 mm 时面积比/宽厚比随之收紧 | ✅ |
| 可复现 | `tests/run_cases.py` 退出码 | 四案例全部 PASS | ✅ |
| 结论一眼看懂 | HTML 报告 + 控制台一句话结论 | 「不可直接下单 — 8 项越界，4 项踩线」 | ✅ |
| 问题能定位 | 每条 fail/warn 带 `at` 坐标，落在俯视图上 | 测试断言“无坐标即失败” | ✅ |
| 问题能落地修 | 每条 fail/warn 带 `hint`：还差多少 mm/mil + 指名对象 + 具体动作 | 断言“无改法即失败”“差值为负即失败”；反向验证过会红 | ✅ |
| 不退化（防假阳性） | `expect_clean`：指定规则必须保持干净 | 反向验证：改坏一个期望值 → 立刻变红、退出码 1 | ✅ |
| 不退化（防漂移） | `expect_values`：实测间距 ±0.002 mm | 空间索引优化前后六项数值完全一致 | ✅ |
| 规模可用 | `tools/bench.py --naive` 同机对照 | 4×4 阵列 1616 焊盘：35.72 s → 1.51 s（24×）；同一行内比较，别跨时刻比秒数 | ✅ |
| 平方项真的消掉了 | `bench.py --mask` 单规则计时 + `tests/run_mask.py` 逐位比对 | 阻焊桥 6×6（3636 焊盘）2.069 s → 0.087 s（23.7×）；真板/随机板/构造板上与全组合结果逐位相同（含是哪一对） | ✅ |
| 不只服务嘉立创 EDA | `--gerber` 通用入口（自写 RS-274X / Excellon 解析） | 直接读 Gerber 包，焊盘 101/101、过孔 52/52、板框一致 | ✅ |
| 通用入口的结论可信 | `tools/crosscheck.py`：两条不共享代码的链对撞 | case3 反例板 16/16 条一致（多出的钢网两项两路径同值、两条 `*_scope` 口径一致）；case1 好板 13/16，3 条差异全部归因（铺铜私有导出不导、短段差异、0.4 μm 浮点） | ✅ |
| 结论不随入口变 | 检测台上传 Gerber 包 vs `run.py --gerber` | 两者都是 FAIL 7 / WARN 1（Gerber 侧没有位号，贴装三条按「未查」写进报告） | ✅ |
| 换套命名/换个 EDA 也认得出层 | `tests/run_naming.py`：全部改名、只留 X2 属性、含内层 | 四次判定一致（101 焊盘 / 52 过孔 / 7 FAIL / 1 WARN） | ✅ |
| 多层板内层真的查了 | `tests/run_inner.py`：case1 克隆成四层，内层1 注 3 mil 细线、内层2 注贴边线 | 两条规则都 FAIL 且标明「内层1 / 内层2」；焊盘/过孔数不变（101/52，内层 flash 不算焊盘） | ✅ |
| 不假装查了没查的东西 | 含内层时报告里有「内层检查范围」INFO + 逐层报告头说明 | 明写「已查 线宽/铜到板边」「内层焊盘间距、过孔环宽未检查，交给 EDA 的 DRC」 | ✅ |
| 工艺档不拿双层标准判多层板 | 有内层时自动切 `jlc-4l-1oz` | 报告头写明自动换档；`run_inner.py` 断言档案 id 为 `jlc-4l-1oz` | ✅ |
| 钢网开孔真的算了 | `tests/run_paste.py`：真数据 + 注入 0.06 mm 小开孔 | case1 最差开口 1.42 / 3.53 全绿；注入后面积比 0.29、宽厚比 0.60 双双 FAIL，并反解出「钢网薄到 ≤0.043 mm」这条改法 | ✅ |
| 钢网两条链同值 | Gerber 的 `.GTP` vs EDA 的 `topPasteMask` | 同一个 U4.1 开窗：两条链都算出面积比 1.42、宽厚比 3.53 | ✅ |
| 贴装（器件间距/到板边/插件-贴片）真的查了 | 按位号聚合成器件包围盒 | case1：间距 1.438 mm（12 对不足）、到板边 0.720 mm（FAIL）、插件-贴片 1.480 mm；case2：1.929 / 2.305 / 1.904 mm | ✅ |
| 机械孔不被当成器件 | `run_paste.py` 断言 case2 的安装孔组 `'1'` 不在器件表里 | 器件数 65 → 64，0.000 mm 的假间距消失 | ✅ |
| 缺数据时明说不查 | 去掉 `.GTP` / 只给 Gerber 包 | 钢网两条消失、scope 写「未查 面积比/宽厚比」；Gerber 包写「未查 器件间距/器件到板边/插件-贴片 —— 没有位号」 | ✅ |
| 铜皮能指名到块 | `tests/run_pour.py`：真 Gerber 包 + 几何级注入（把无铜孔搬进 GND 皮） | 8 块铺铜（顶 7 底 1）；`edge_copper` 的 `where` 是「铺铜区 #1（底层，1003.1 mm²）」且数值不变 0.2565；注入后 `npth_in_pour` FAIL、反解出 anti-pad Ø2.60 mm；`%LPC` 负片时该条让路并写明 | ✅ |
| 铺铜数据缺失也说明白 | EDA 私有导出（`board_final.json`）不含铺铜 | `pour_scope` 写「未查 铺铜到板边、无铜孔是否落在铜里 —— 这个数据源不导铺铜」，而不是静默少两行 | ✅ |
| 改完能判定“修好了没有” | `tests/run_recheck.py`：真数据注入 + 两份报告差集 | 3 mil→10 mil 判「已修」；反向判「回归」；Ø0.198→0.305 只算「仍有+改善」（变好≠修好）；Ø0.2→2.2 一边「已修」一边「新增」（修一处冒一处） | ✅ |
| 「没查」不许冒充「修好」 | 同一块板再跑但不给丝印层 | `silk_on_pad` 整条消失 → 进「无法判定」并写明「报告头新增：数据不全：未提供顶层丝印 GTO」；退出码 1 | ✅ |
| 换口径不给结论 | 双层档案 vs 四层档案 | 直接判「口径不同、不能比」（退出码 2），不把“换了判据”说成“修好了” | ✅ |
| 复核不自证 | `diff(x, x)` | 一条变化都没有（noop/incomplete），因为它只做差集、不重算几何 | ✅ |
| 只改“单向安全”的，其余给理由 | `tests/run_repair.py`：合成工程 + 真工程副本 | 白名单 5 类外全部拒绝且每条带理由；焊环要加倍率 2（半径差）；目标值 = 报告的 measured+need（两套阈值不会打架） | ✅ |
| 加孔同时补铜，焊环不被顶薄 | 同上（补铜断言） | 过孔 12→13.8 mil 时焊盘 24→25.8（环宽锁死 6 mil）；槽加宽时铜皮宽轴 39.37→41.384（交叉配对） | ✅ |
| 写回可审计、可回滚 | 逐行 diff + sha256 | 742 KB 文件只有 2 行变、每行一个数字；`--revert` 回滚后 sha 与改前逐位一致；拒绝写回原工程（目标=源 直接报错） | ✅ |
| 复核否决能按条回滚 | 归因 + `.dfmbak` 快照重放 | 被否规则的图元回到原值，保留的改动连补铜一起落上；重放后再整体回滚仍逐字节还原 | ✅ |
| 真机闭环：改→验→归因→保留干净的 | `out/fix6/repair.md`（LiIon-555-BreathLight） | 第一轮 56 处复核抓到原生 DRC 回归 3 处 → 归因过孔整条撤回 → 二轮已修 1（槽宽 0.500→0.551）新增 0；原工程一个字节未动 | ✅ |
| 整改后回 EDA 重导，两侧证据对齐 | `tools/export.py` 会话桥重导整改副本 → 几何 + `drc.json` + GTO 跑 `dfmkit.cli` | 原生 DRC **0**（passed，totalCount 0）；制板侧 **FAIL 0**（铜到板边 0.381、丝印压焊盘 0 命中）；叠加装配档后唯一 FAIL 为 `comp_edge` 0.720 mm @ J1（板边 Type-C 母座，规则建议 ≥5 mm；手焊不做 SMT，走 SMT 加 ≥5 mm 工艺边即可，J1 不动）；WARN 8 | ✅ |
| 2D 结构真查（本体重叠 / 安装孔让位） | `tests/run_cost.py`：合成器件 + 真工程 | 同面叠 37.5% → FAIL、12.5% → WARN、跨面重叠不判 FAIL（只留档）；安装孔压住本体 FAIL、让位 <1.2mm WARN；**真板命中 MH1 孔边到 R4 仅 0.932 mm** | ✅ |
| 铺铜压线真的查了（不靠网络名） | `tests/run_pour_gap.py`：合成铺铜 + 真 Gerber | 相距 0.051 mm → FAIL、4.83 mm → INFO；穿过边界/整段在铜里（热焊盘辐条）按相连不计；负片跳过；EDA 链明说未查；**case3 抓到 0.003 mm @ (407.9,4.0)** | ✅ |
| 同层铺铜×铺铜按接触反推 | `tests/run_pour_gap.py`：两块同层方块 + 相接/嵌套/跨层 | 间隙 2 mil → FAIL、190 mil → INFO；相接/嵌套 → 同一块铜不计；跨层不查；索引版与 `poly_poly_dist` 60 组一致；**case1 21 对最小 0.968 mm** | ✅ |
| 规模更大也能跑：多层/大板/误报不变量 | `tools/bench.py --layers 4` + `tests/run_scale.py` | 8×8 4 层 6464 焊盘/43968 段 9.57 s；case2 6×6 4 层 8280 焊盘 0.52 s；4×4 全遍历对照 32×；**case4 4×4 从 3.88 s（63.7×）修到 1.05 s（焊盘 16×）；带位号（4096 器件）从 12.9 s 修到 1.34 s（21.7×）**——`_SegGrid` 邻域 + 过孔 x 排序剪枝 + `comp_gap/comp_overlap/tht_smd_gap` x 开窗扫描，9+7 组数据与优化前逐位相同；平铺 4×4 后规则集合与实测值与单板**逐位相同**（跨副本误报不了） | ✅ |
| 面向 AI Agent 的标准接入（MCP + Skill） | `python -m dfmkit.mcp_server` + `tests/run_mcp.py` | stdio JSON-RPC：initialize/tools/list/tools/call；5 个只读工具；EDA 与 Gerber 两条链；复核 noop/不可比；修复计划只算不写；四类错误路径；18 项断言进 CI | ✅ |
| 多模型厂商兼容（同一任务实测记录） | `agent/providers.json` + `llm_agent.py` + `verify_vendors.py` + `tests/run_agent_vendors.py` | 13 家预设 / 3 协议族（openai 兼容 11、anthropic、gemini）；本地 mock 三家协议真实回包形状，同一任务两轮闭环（dfm_scan 命中 FAIL 8 / WARN 4 / drc_blind 9）13 家全过；真实 API 记录器按 key 逐家写 `agent/VERIFY.md`（无 key 如实 SKIP） | ✅ |
| 44 条目真实开源板 Gerber 验证（40 唯一包/38 独立设计，35 仓库） | `tools/validate_real_boards.py` + `validation/manifest.json` + `docs/real-boards.md` | GitHub 35 个公开仓库/44 条目已提交 Gerber（去重口径见报告；链接 44/44 HTTP 200）；首轮 27/44 跑通 → 修 4 个真实 bug（KiCad6 X2、Altium 词序、单面板/独立 D03、cost None）→ 44/44 跑通，0 崩溃；160 FAIL/6 WARN 分布、随机抽 10 项人工判定表（真 6 / 工艺档偏严 4）与误报口径在报告里逐条说明 | ✅ |
| 多块板批量检测（一次跑一批） | `python run.py --many <目录 / glob / zip>` + `tests/run_batch.py` | 9 包混合（zip、解包 Gerber 目录、整套数据目录与 zip、嵌套目录 zip、重名、坏 zip）：8 成功 1 坏包隔离（重名得 dup、dup-2；坏包不拖垮后续）；整套数据目录/zip 都是 FAIL 8 / WARN 4 / 盲区 9（source=eda），Gerber 入口 FAIL 8 / WARN 1 / 盲区 9；`batch.csv` 9 行 + `batch.md` 合计 FAIL 64 · WARN 14 · 盲区 72；退出码 `0` 全完成 / `1` 有失败或超时 / `2` 用法或输入有误；超时包不留旧 report | ✅ |
| 检测台多 zip 逐块排队（不混捡） | `dfmkit/uipage.py` 的 `computeMode()` / `runBatch()` | 全是 zip 且 ≥2 个时进入批量模式：逐块顺序 POST `/api/run`（每请求 1 个文件、`name=''` 按 zip 文件名），结果表逐行给结论/FAIL/WARN/盲区/耗时/报告链接；坏包只记本行，后续继续；后台不可达时剩余标「未检测」并停止；`name` 输入框禁用；>25 个 zip、或 zip 混其他文件禁用「开始检测」并提示；单 zip、散件整套数据、`?id=` 回放不变（无头 Edge 注入脚本验过模式规则、串行队列、坏包隔离、断连停止、单板回归） | ✅ |
| 电气载流/器件限高（可选数据规则） | `electrical.json` / `heights.json` + `tests/run_extra.py` | VBUS 20mil@2A→需 30.8mil FAIL；U3 9.5mm>限高 5mm FAIL；无数据 notes 写未查、不出规则；旧 4 案例计数不变（规则 24 核心 + 2 可选=26） | ✅ |
| 受限方案求解（④⑤缩口径补强） | `python -m dfmkit.solve` + `tests/run_extra.py` | 枚举候选工艺档→逐档评估→按(残留 DFM fail, 告警, 成本粗估)选优→solve.md/json+next --fix；case3 唯一档、可自动修 2、残留 3；2 档对照测试选中放宽档；口径写明“不是通用多目标最优” | ✅ |
| 索引不改变结论 | 同上：200 条随机线段 + 600 个随机点 | 网格版 `seg_gap`/`contains` 与逐边全遍历/`poly_contains` 逐位相同（含多边形缺口）；case1 全量规则 0.62 s（全遍历 7 s 量级） | ✅ |
| 成本粗估有刻度、标口径 | `tests/run_cost.py`：手算拼板 + 单调性 + 托底 | 41.9×34.3 在 200×150 面板 15 片/81%（与手算一致）；四层 ¥30 > 双层 ¥8；小孔钻孔 ×1.8、3mil 细线板费 ×1.35；小板明说“起步价托底”；报告四处（text/md/json/html）都标“不是报价” | ✅ |

## 三、四个测试案例（预期结果）

运行 `python tests/run_cases.py`，当前实测：

| 案例 | 板子 | 原生 DRC | 本工具 | DRC 覆盖 | DRC 盲区 | 结果 |
|---|---|---|---|---|---|---|
| case1 | 555 呼吸灯板 41.9×34.3 mm，31 器件 | 0，passed | FAIL 2 / WARN 8 | 0 | 10 | PASS |
| case2 | 另一工程 94.2×94.4 mm，64 器件，圆弧框 | 1，failed | FAIL 3 / WARN 5 | 0 | 7 | PASS |
| case3 | 反例板（注入 7 类缺陷） | 54，failed | FAIL 8 / WARN 4 | 3 | 9 | PASS |
| case4 | 4 层合成板（case2 2×2 + 内层 + 注入；203.7×204.0 mm，924 焊盘；`tools/make_case4.py` 生成） | 未跑（空结果，不是 DRC 通过） | FAIL 4 / WARN 3 | — | — | PASS |

case3 的注入清单与命中对照：见 `docs/evidence.md`。case4 的注入：`comp_overlap`（R20 压进 R4 39%）、
`comp_mount_clear`（MH1 孔边到 U3 −1.10 mm）、内层 3 mil 细线（`trace_width` 4 层档）都命中，
同时保留 case2 的 `mask_bridge`/`comp_gap`/`comp_edge`/`tht_smd_gap`；`inner_scope` 报 2 个内层。

此外 `tests/run_ui.py` 覆盖检测台的四条上传链路（整套数据 / 仅几何 / zip / **Gerber 包**），
后两者与实际拖进浏览器的输入完全一致；Gerber 包那条路径与“整套数据”给出同一个结论（FAIL 7 / WARN 1），
只是 DRC 盲区多 3 项——因为 Gerber 里没有厂家的 DRC 结果，那 3 条只能由 DFM 自己兜；
而“整套数据”多出的 1 个 FAIL（器件到板边）与 2 个 WARN（器件间距、插件-贴片）反过来暴露了
Gerber 包的信息缺口：没有位号就判不了贴装，报告里会写明这一点，不是静默少几条。

批量检测由 `tests/run_batch.py` 覆盖四组断言：混合输入（9 包 = 6 个 Gerber 入口成功包 + 2 个整套数据目录/zip + 1 个坏 zip，8 成功 1 失败，坏包只记自己那一行）、glob 与默认输出目录、输入/用法错误（退出码 2）、单包超时（退出码 1，且旧的同名 `report.json` 被清掉）。`--many` 的目录与 zip 输入都走与检测台相同的 `locate` 判定，所以整套数据的目录和 zip 给出同一组 FAIL 8 / WARN 4 / 盲区 9；检测台前端在全是 zip 且 ≥2 个时进入批量模式逐块请求（最多 25 块，项目名按各自 zip 文件名），zip 混其他文件仍禁用按钮；单包失败只影响本行，后台不可达时剩余包标「未检测」并停止。

## 四、复现步骤

```bash
# 1. 环境：Python 3.8+，无第三方依赖
python -V

# 2. 跑测试（这是唯一的"验收动作"）
python tests/run_cases.py
# 期望：三行 PASS + "全部通过"，退出码 0

# 3a. 起界面，拖文件检测（不需要装 EDA）
python app.py
# 期望：浏览器打开 http://127.0.0.1:8000，拖入 cases/case3 整个目录 → 结论「不可直接下单 — 8 项越界，4 项踩线」
#      Windows 也可直接双击 start_dfm_console.bat（参数透传给 app.py）

# 3b. 出可视化报告（一条命令，不用装 EDA）
python run.py --case case3 --out out/case3 --open
# 期望：out/case3/report.html 打开后能看到板子俯视图与 8 个 FAIL / 4 个 WARN 标记

# 4. 从真实工程开始（需要本机装嘉立创 EDA 专业版）
python run.py --project "/path/to/板.eprj3" --out out/ --open

# 4b. 不装 EDA：直接把 Gerber 包丢进来（任何 EDA 导出的都行）
python run.py --gerber cases/case3/gerber/Gerber.zip --out out/gb --open
# 期望：与上面 --case case3 同一个结论「不可直接下单 — 8 项越界，4 项踩线」

# 4c. 两条数据链对撞（case3 严格；case1 允许 3 条已归因差异）
python tools/crosscheck.py cases/case3/geometry cases/case3/gerber/Gerber.zip
python tools/crosscheck.py cases/case1/geometry cases/case1/gerber/Gerber.zip --tolerate=3

# 4d. 层识别鲁棒性（改名 / 只留 X2 / 含内层，四次判定应一致）
python tests/run_naming.py

# 4e. 多层板内层检查（内层细线、内层铜到板边都要查出来；内层焊盘间距明说不查）
python tests/run_inner.py

# 4f. 阻焊桥等价性（窗口收缩 vs 全组合，逐位相同）+ 单规则计时
python tests/run_mask.py
python tools/bench.py --mask --sizes 1,2,4,6

# 4g. 钢网与贴装（面积比/宽厚比/器件间距/到板边/插件-贴片 + 缺数据明说不查）
python tests/run_paste.py

# 4h. 铺铜对象化（8 块对象 / 铜到板边点名到块且数值不变 / 孔落进铜皮必红 / 负片让路 / EDA 侧写「未查」）
python tests/run_pour.py

# 4i. 二次复核（改完再跑：两份报告差集，区分已修 / 改坏 / 变好未闭合 / 没看所以消失）
python tests/run_recheck.py
python run.py --case case3 --out out/case3                      # 第一遍
python run.py --case case3 --out out/case3 --recheck out/case3/report.json   # 改完再跑，出 recheck.md

# 4j. 受限自动修复（白名单 / 补铜锁焊环 / 逐字节回滚 / 归因重放 / 拒绝写回原工程）
python tests/run_repair.py
# 真机闭环（需要 EDA；改在副本上，原工程不动，出 repair.md + recheck.md）：
python run.py --project "/path/to/板.eprj3" --fix --out out/fix --recheck out/real/report.json

# 4k. 成本粗估与 2D 结构（拼板手算对齐 / 刻度单调 / 起步价托底 / 本体重叠分级 / 安装孔让位）
python tests/run_cost.py
python run.py --case case1 --out out/case1     # 报告尾段有「成本粗估（不是报价）」

# 4l. 批量检测（逐包独立、坏包/超时隔离；汇总 batch.csv 与 batch.md）
python run.py --many cases/case3/gerber/Gerber.zip
# 期望：退出码 0，out/batch/Gerber/report.html + out/batch/batch.csv、batch.md（FAIL 8 / WARN 1 / 盲区 9）
python tests/run_batch.py
# 期望：4 项全 PASS，退出码 0（混合输入 9 包 8 成功 1 坏包；glob；用法错误退出码 2；超时退出码 1）

# 4m. 检测台多 zip 队列（界面）：python app.py 后把两个 zip 一起拖进虚线框
# 期望：文件列表下方绿色「批量模式」提示、项目名输入禁用；点「开始检测」后逐块出结果表（每行带「报告 →」）；单批最多 25 块

# 5. 单案例、指定工艺档案（不要 HTML）
python -m dfmkit.cli --dir cases/case3/geometry \
  --drc cases/case3/drc.json \
  --silk cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO \
  --project DFM-BadCase --profile jlc-4l-1oz --md out.md
```

## 五、明确不做的事

- 不重写电气 DRC（间距/短路/悬空由 EDA 负责），避免与厂侧双重判定冲突。
- 不做自动修复：微调建议留给工程师，工具只负责“定位 + 给依据”（每条改法都由公式反解出“还差多少”）。
- 不做 3D 结构干涉与拼板利用率：导出里没有器件高度与拼板信息，硬做就是编数据。
- 不追求规则数量：新增规则必须能指回公开工艺依据，且必须有反例验证。
