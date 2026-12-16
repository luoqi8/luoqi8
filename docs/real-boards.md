# 真实开源板验证（44 块，44/44 跑通）

- 来源：GitHub 公开仓库 HEAD 抓取（2026-12-16），只取仓库里**已提交的 Gerber/钻孔文件**；逐板 repo + 原路径见 `validation/manifest.json`，板文件在 `validation/boards/`（可重下）
- 入口：`pipeline.analyse(board_dir, None, None, slug)` —— Gerber/Excellon 通用链 + 按内层自动选档
- 跑法：`python tools/validate_real_boards.py`（每块板独立子进程、超时 120 s）
- 结果：**首轮 27/44 → 修完 4 个真实问题后 44/44 跑通**（0 崩溃、0 拒收）；每块都跑完整 26 条规则流水线，缺数据项由 notes 写"未查"

## 跑通过程抓到的 4 个真实问题（均已修，旧 16 套回归仍全绿）

| # | 真实板触发 | 原因 | 修复 |
|---|---|---|---|
| 1 | KiCad 6 导出的 .gbr 全被判"没找到顶层铜层" | KiCad 6 的 X2 属性是 `G04 #@! TF.FileFunction,...*`，`sniff_text` 只认 `%TF.FileFunction,...*%` | `gerber.sniff_text` 增补该写法 |
| 2 | Altium 风格 `Copper_Signal_Top` / `Soldermask_Bot` / `Legend_Top` 不认 | 命名词序相反（层类型在词首） | `_ROLE_PATTERNS` 增补 `copper.*top`、`mask.*top`、`silk\|legend.*top` 等 + `F_Cu.gbr` / `B_Cu.gbr` |
| 3 | 单面底层铜板被拒收；`X..Y..D02*` + 单独 `D03*` 时焊盘 0 个 | 主层硬编码顶层铜；`^(G54)?D(\d+)$` 选光圈正则把无坐标的 D03 当 "D3 选光圈" 吞掉 | 允许只有底层铜（主层=底层，notes 写"单面板"）；仅 D≥10 当选光圈，D01/02/03 走操作码（坐标省略=沿用当前点） |
| 4 | 无钻孔板在成本估算处崩 `TypeError: must be real number, not NoneType` | `s["min_hole"]` 为 None 仍拿去 `%.3f` 格式化 | `cost.py` 对 None 写"未识别到钻孔，钻孔费按 0 计" |

## 汇总

- 跑通板：FAIL 合计 **151**、WARN 合计 **6**；耗时平均 2.96 s、中位 1.44 s、最大 16.0 s
- 至少 1 个 FAIL 的板：40/44；FAIL 数分布：0 个×4 块、1 个×2 块、2 个×7 块、3 个×9 块、4 个×10 块、5 个×5 块、6 个×6 块、7 个×1 块
- FAIL 命中规则：mask_bridge×32、silk_on_pad×30、tht_annular_min×25、pad_trace×25、stencil_area_ratio×12、stencil_aspect_ratio×11、edge_copper×10、trace_width×4、pour_trace×1、pour_pad×1
- WARN 命中规则：tht_annular_min×4、mask_bridge×2

## 怎么读这些命中（人工抽看后的误报/边界提示）

- **不是每条 FAIL 都是真缺陷**。真实开源板里有大量"设计有意为之"：`mask_bridge` 在 USB 金手指/测试点/裸露焊盘处本来就无桥（会报负间隙）；`silk_on_pad` 是厂里会裁掉的丝印压盘（提醒级）；`edge_copper` 常见于板边连接器/工艺边铜；`trace_width` 可能来自铜层上画 logo/文字的 0.4 mil 图形线；`stencil_area_ratio/aspect` 对小间距 QFN 很常见（接收与否看钢网厚度）。
- **Gerber 链天然缺三类数据**：无位号 → 贴装/2D 结构/限高规则不跑（smt_scope 写"未查"）；无网络名 → `pad_trace` / `pour_*` 的"同网跳过"只能靠几何接触反推，部分同网焊盘-走线没认出来就会按异网报（偏保守、易多报）；无钢网/阻焊/钻孔层时各自 notes 写"未查"，不假装查过。
- **这批板的价值**在"解析鲁棒性 + 不崩溃 + 缺数据/口径不漏底"，不在"151 条 FAIL 都是真错"；要拿真问题请用 EDA 私有导出（带位号/网络名）或人工看图复核。
- 仍不做的边界照旧：3D 高度/对形干涉（无高度/外壳）、阻抗/串扰/EMI、直接报价；内层只查线宽/铜到板边（inner_scope 说明）；底层贴片焊盘计入 pads 但底层阻焊开窗未单独匹配，开窗扩展量按默认近似。

## 逐板结果

| 板（repo） | 原路径（仓库内） | 结果 | FAIL | WARN | 焊盘/走线/铺铜 | 耗时 s | 主要 fail 规则 |
|---|---|---|---|---|---|---|---|
| `meet-aule__aule-hw` | `\hardware\fab\esp32-audio-module-gerbers.zip` | ✅ | 7 | 0 | 537/1562/2 | 14.5 | edge_copper, mask_bridge, pad_trace, silk_on_pad |
| `8cvishnupriya-hash__esp32c3-wearable-ppg` | `c3-wearable-ppg-HEAD\fabrication\gerbers.zip` | ✅ | 6 | 0 | 552/443/0 | 2.4 | mask_bridge, pad_trace, silk_on_pad, stencil_area_ratio |
| `Aria-Watch__Aria-Watch-Borino-PCB` | `o-PCB-HEAD\production\borino-v0.5-gerber.zip` | ✅ | 6 | 0 | 177/243/0 | 1.8 | mask_bridge, pad_trace, silk_on_pad, stencil_area_ratio |
| `Prateek-elec__esp-devboard-prateek` | `AD\fabrication\esp32-c3-devboard-gerbers.zip` | ✅ | 6 | 0 | 178/86/0 | 0.6 | edge_copper, mask_bridge, silk_on_pad, stencil_area_ratio |
| `iamhabban-blip__airnode-s3` | `airnode-s3-HEAD\fab\airnode-gerbers.zip` | ✅ | 6 | 0 | 272/245/0 | 0.9 | mask_bridge, pad_trace, silk_on_pad, stencil_area_ratio |
| `iamhabban-blip__airnode-s3` | `airnode-s3-HEAD\fab\gerbers` | ✅ | 6 | 0 | 272/245/0 | 0.8 | mask_bridge, pad_trace, silk_on_pad, stencil_area_ratio |
| `transistorfet__computie` | `\hardware\68k-SMT\revisions\68k-SMT-rev1.zip` | ✅ | 6 | 0 | 819/16597/13 | 15.0 | mask_bridge, pad_trace, pour_pad, pour_trace |
| `DuPAL-PAL-DUmper__DuPAL_Board` | `_Board-HEAD\board\DuPal_V3\gerbers\rev_1.zip` | ✅ | 5 | 0 | 695/2044/0 | 6.1 | edge_copper, mask_bridge, pad_trace, silk_on_pad |
| `kanishqtanwar35-hub__esp32s3-usb-imu-board` | `-imu-board-HEAD\hardware\fabrication\gerbers` | ✅ | 5 | 0 | 345/207/0 | 1.3 | mask_bridge, pad_trace, silk_on_pad, stencil_area_ratio |
| `kishore2797__esp32-voice-relay-kicad` | `D\phase1\fab\voice_switch_phase1_gerbers.zip` | ✅ | 5 | 0 | 135/137/0 | 0.7 | mask_bridge, silk_on_pad, stencil_area_ratio, stencil_aspect_ratio |
| `krishnaverma24__CUSTOM-4-LAYER-ESP32` | `ER_PCB_ESP32-TUTORIAL-4-LAYER_2026-07-06.zip` | ✅ | 5 | 0 | 341/679/0 | 1.4 | mask_bridge, pad_trace, stencil_area_ratio, stencil_aspect_ratio |
| `openhp__HeatPumpController` | `er-HEAD\Valden_HeatPumpController_Gerber.zip` | ✅ | 5 | 0 | 314/1911/0 | 3.0 | mask_bridge, pad_trace, silk_on_pad, stencil_area_ratio |
| `Sh4rk-glitch__EGKey` | `GKey-HEAD\EGKey Main File\pcbs\EGKeyGerb.zip` | ✅ | 4 | 0 | 510/1461/0 | 1.4 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `Sh4rk-glitch__EGKey` | `EGKey-HEAD\pcbs\EGKeyGerb.zip` | ✅ | 4 | 0 | 510/1461/0 | 1.6 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `Shreyasnu7__esp32-kicad-sensor-board` | `-node\fabrication\cold-room-node_gerbers.zip` | ✅ | 4 | 0 | 244/545/0 | 0.8 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `Shreyasnu7__esp32-kicad-sensor-board` | `oard-HEAD\cold-room-node\fabrication\gerbers` | ✅ | 4 | 0 | 244/545/0 | 0.7 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `electrified__rc2014-82c55-ide` | `rc2014-82c55-ide-HEAD\gerbers` | ✅ | 4 | 0 | 274/742/0 | 1.4 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `embed108__ESP32-Battery-Sensor-Board` | `tery-Sensor-Board-HEAD\Gerber_Assignment.zip` | ✅ | 4 | 0 | 201/145/0 | 0.5 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `jlcjak__sonic_camera` | `mera-HEAD\mfg\main\soniccam_main_gerbers.zip` | ✅ | 4 | 0 | 612/502/0 | 1.7 | mask_bridge, stencil_area_ratio, stencil_aspect_ratio, tht_annular_min |
| `jlcjak__sonic_camera` | `sonic_camera-HEAD\mfg\main\gerbers` | ✅ | 4 | 0 | 612/502/0 | 1.6 | mask_bridge, stencil_area_ratio, stencil_aspect_ratio, tht_annular_min |
| `neogeodev__NeoChips` | `NeoChips-HEAD\NEO-244\NEO-244_A - CADCAM.ZIP` | ✅ | 4 | 0 | 51/402/7 | 0.2 | edge_copper, mask_bridge, pad_trace, tht_annular_min |
| `transistorfet__computie` | `hardware\68k-SBC\revisions\68kBoard-rev0.zip` | ✅ | 4 | 0 | 706/20810/1 | 16.0 | mask_bridge, pad_trace, silk_on_pad, tht_annular_min |
| `Mahfuz-Sarker136__ESP32-S3-Custom-Hardware-Development-Board-with-Integrated-Si7021-Sensor` | `ith-Integrated-Si7021-Sensor-HEAD\Gerber.zip` | ✅ | 3 | 0 | 112/80/0 | 0.5 | mask_bridge, silk_on_pad, tht_annular_min |
| `harsh-hw-dev__PCB_DESIGN_ALTIUM` | `\GERBER FILE\Project Outputs for RP_2040_Dev` | ✅ | 3 | 0 | 275/444/0 | 2.4 | edge_copper, mask_bridge, pad_trace |
| `kishore2797__esp32-voice-relay-kicad` | `D\phase2\fab\voice_switch_phase2_gerbers.zip` | ✅ | 3 | 0 | 182/193/0 | 0.9 | pad_trace, silk_on_pad, tht_annular_min |
| `moksh-pcb-design__ESP32-WROOM-32-Development-Board-4Layer` | `yer-HEAD\Manufacturing_Files\GERBER_FILE.zip` | ✅ | 3 | 0 | 235/690/0 | 0.6 | edge_copper, mask_bridge, pad_trace |
| `neogeodev__NeoChips` | `NeoChips-HEAD\NEO-257\NEO-257A.ZIP` | ✅ | 3 | 0 | 47/1046/0 | 0.3 | edge_copper, pad_trace, trace_width |
| `ragavi05052006__ESP32-IoT-Sensor-Board-KiCad` | `ESP32-IoT-Sensor-Board-KiCad-HEAD` | ✅ | 3 | 1 | 85/83/0 | 0.2 | mask_bridge, pad_trace, silk_on_pad |
| `sentairanger__ESP32-Controller` | `ESP32-Controller-HEAD\esp32_2.zip` | ✅ | 3 | 0 | 77/5080/0 | 1.1 | edge_copper, mask_bridge, trace_width |
| `tjko__tiny-picoprobe` | `coprobe-HEAD\kerbers\tiny-picoprobe-v1.1.zip` | ✅ | 3 | 0 | 98/6278/1 | 8.0 | mask_bridge, silk_on_pad, trace_width |
| `transistorfet__z280` | `ardware\Z280-SBC\revisions\Z280-SBC-rev1.zip` | ✅ | 3 | 0 | 648/1434/0 | 8.6 | pad_trace, silk_on_pad, tht_annular_min |
| `DuPAL-PAL-DUmper__DuPAL_Board` | `Board-HEAD\board\DuPal_DIP\gerbers\rev_0.zip` | ✅ | 2 | 2 | 190/6949/6 | 2.5 | edge_copper, silk_on_pad |
| `MKme__ESP32` | `rs\ESP32 WROOM-32 Breakout MKME.ORG-B_Cu.zip` | ✅ | 2 | 0 | 310/6158/0 | 3.2 | mask_bridge, silk_on_pad |
| `electrified__rc2014-ym2149` | `m2149-HEAD\gerbers\rc2014-ym2149-gerbers.zip` | ✅ | 2 | 0 | 239/982/0 | 1.5 | silk_on_pad, tht_annular_min |
| `fm4dd__picon-one-hw` | `picon-one-hw-HEAD\picon-one-gerber-v10a.zip` | ✅ | 2 | 1 | 332/9388/76 | 15.8 | mask_bridge, silk_on_pad |
| `limingjie__MJs-PCB-Ruler` | `s-PCB-Ruler-HEAD\MJ's PCB Ruler - Gerber.zip` | ✅ | 2 | 0 | 165/683/0 | 3.4 | edge_copper, mask_bridge |
| `mbeayou__esp32-hifi-bluetooth-speaker-pcb-board` | `esp32-hifi-bluetooth-speaker-pcb-board-HEAD` | ✅ | 2 | 0 | 208/82/0 | 2.9 | mask_bridge, silk_on_pad |
| `pablov55__Beginner-s-Guide-to-KiCad` | `Beginner-s-Guide-to-KiCad-HEAD\tutorial file` | ✅ | 2 | 1 | 13/13/0 | 0.1 | silk_on_pad, tht_annular_min |
| `arm-n__esp32-s3-testboard` | `esp32-s3-testboard-HEAD\gerber` | ✅ | 1 | 1 | 94/76/0 | 0.4 | silk_on_pad |
| `gonzho000__chpc` | `chpc-HEAD\CHPC_v1.3_PCB_Gerber.zip` | ✅ | 1 | 0 | 294/2001/1 | 3.1 | pad_trace |
| `Shahvlsi687__Industrial-ESP32-IoT-Controller-PCB` | `Industrial-ESP32-IoT-Controller-PCB-HEAD` | ✅ | 0 | 0 | 18/0/0 | 0.1 | - |
| `harsh-hw-dev__PCB_DESIGN_ALTIUM` | `EAD\FR120N\Project Outputs for FR120N_MOSFET` | ✅ | 0 | 0 | 28/40/0 | 0.1 | - |
| `pphughes__dktronics` | `dktronics-HEAD\Gerber.zip` | ✅ | 0 | 0 | 224/542/0 | 0.2 | - |
| `sidoh__espmh_pcb` | `espmh_pcb-HEAD\gerber` | ✅ | 0 | 0 | 31/23/0 | 0.1 | - |

## 复现

```bash
# 板文件按 validation/manifest.json 的 repo + source_path 从 GitHub 取（HEAD 2026-12-16）：
#   curl -sL https://codeload.github.com/<repo>/zip/HEAD -o r.zip && unzip r.zip -d r/
python tools/validate_real_boards.py             # 重跑全部（子进程+超时）
python tools/make_real_boards_report.py          # 重渲染本页
```
