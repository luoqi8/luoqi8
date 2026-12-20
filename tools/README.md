# tools/ —— 从嘉立创 EDA 工程导出数据

`dfmkit` 本身不碰 EDA，只吃 JSON。这一组脚本负责把工程导出成 `cases/caseN/` 那种布局。

## 前置

- 本机安装**嘉立创 EDA 专业版**（`lceda-pro.exe`，实测 4.1.128）
- Python 3.8+（只用标准库）
- 工程文件（`.eprj3` 目录式工程，或 `.eprj2` / `.eprj` 单文件）

## 一条命令

```bash
python tools/export.py --project "/path/to/你的工程.eprj3" --out ./out
```

产物：

```
out/
├── geometry/
│   ├── board_final.json     焊盘 / 器件 / 走线 / 过孔 / 板框
│   ├── mask_pads.json       焊盘阻焊开窗扩展 + 位号
│   └── vias_detail.json     过孔孔径 / 焊盘直径
├── drc.json                 原生 DRC 完整违规列表
└── gerber/
    ├── Gerber.zip           原始压缩包
    └── Gerber_TopSilkscreenLayer.GTO   顶层丝印
```

然后分析：

```bash
python -m dfmkit.cli --dir out/geometry --drc out/drc.json \
    --silk out/gerber/Gerber_TopSilkscreenLayer.GTO --project 我的板
```

## 脚本分工

| 脚本 | 产物 | 关键点 |
|---|---|---|
| `wait_ready.js` | 无（返回 PCB 列表） | 新开的窗口工程是 `notLoaded`，不等就绪读到的是空数组 |
| `export_geometry.js` | `board_final.json` | 过孔取 `holeDiameter`，缺它算不出焊环 |
| `export_pads_mask.js` | `mask_pads.json` | 焊盘自己不带位号，靠器件引脚反查 |
| `export_vias.js` | `vias_detail.json` | 只取 `hole` / `d` 两个字段，便于交叉校验 |
| `export_drc.js` | `drc.json` | `checkDetailed()` 是异步的，必须等结果落地 |
| `export_gerber.js` | `Gerber.zip` | 丝印只能从 Gerber 拿，公开 API 建不了丝印图元 |
| `bench.py` | 终端表格 | **不连 EDA**：把 `cases/case3` 铺成 k×k 阵列测规模性能，`--naive` 跑优化前路径做对照 |

**为什么丝印要绕 Gerber**：`pcb_PrimitiveLine.create` 不接受非铜层，`pcb_PrimitiveText` /
`pcb_Layer` 这类接口在公开 API 里不存在。丝印图形存在封装库里，读不到每一段线的坐标。
唯一能拿到完整丝印几何的路子就是导出 GTO，再用 `dfmkit/gparse.py` 解析 RS-274X 子集。

## 会话复用（很重要）

`export.py` 默认**复用编辑器里已经打开该工程的窗口**（30 ms 级），找不到才新开一个无头窗口。

新开窗口要重新加载工程。实测在同一台机器上同时开了 3～4 个窗口后，新窗口的加载会慢到分钟级，
`wait_ready.js` 会等不到就绪而超时。所以：

```bash
# 明确指定会话（最稳）
python tools/export.py --session <sessionId> --out ./out

# 强制新开（不推荐，除非编辑器里确实没开这个工程）
python tools/export.py --project xxx.eprj3 --out ./out --new
```

会话 id 用 `lceda-pro.exe session list` 查。

## 单独跑一个脚本

脚本经 `lceda-pro.exe invoke` 的 `--code-file` 送进编辑器扩展命令空间执行（整条链是**命令行会话桥**：
`lceda-pro.exe open → invoke --code-file → session close`，不是编辑器内置的导出菜单/导出 CLI 命令），
返回值就是 JSON：

```bash
lceda-pro.exe invoke --session <sid> \
  --ext-uuid builtin64cb04221b36f19b0d39f468a \
  --code-file tools/export_drc.js --timeout 240000
```

`--ext-uuid` 不同版本可能不同（帮助里写默认是 `eda`）；本机 4.1.128 实测要显式给
`builtin64cb04221b36f19b0d39f468a`。要改的话用 `export.py --ext-uuid` 覆盖。

## 已验证

用本目录脚本重新导出 `DFM-BadCase` 工程，产物与 `cases/case3/` 完全一致：

| | 新导出 | cases/case3 |
|---|---|---|
| 焊盘 | 97 | 97 |
| 走线 | 229 | 229 |
| 过孔 | 52 | 52 |
| 阻焊开窗 | 101 | 101 |
| DRC 违规 | 54 | 54 |

分析结果也逐条对齐（FAIL 4 项 / WARN 1 项，数值 0.069 / 8 处丝印 / 0.400 / 0.076 完全相同）。
