# 模型兼容性说明

## 一句话

**这个工具在运行时不需要任何模型。** 它是一组纯 Python 标准库 + 一份 JS 导出脚本，
输入是工程的几何 JSON 和 Gerber，输出是报告。没有 API key、没有推理依赖、不联网。

模型只参与了开发和这里的文档写作。

## 开发期

| 项 | 值 |
|---|---|
| 开发环境 | WorkBuddy（桌面端 Agent） |
| 驱动模型 | DeepSeek-V4.1-Flash |
| 主要工作 | 规则筛选、几何内核的实现与调试、三案例回归、文档 |
| 人做判断的部分 | 参赛方向选择、阈值口径确认（对照嘉立创公开工艺页）、案例挑选、是否接受某项为误报 |

## 运行期依赖

```
Python 3.8+        标准库：argparse / json / math / zipfile / glob
嘉立创 EDA 专业版   仅 tools/ 导出时需要；已有 cases/ 数据时完全不需要
```

没有 `requirements.txt`，因为确实没有第三方包。`pip install` 不需要执行。

## 换模型会不会影响结果

不会。判定逻辑是确定性的几何计算：

```python
if annular < caps['via_annular_min']:
    yield Finding(...)
```

同样的输入永远得到同样的输出，与任何模型无关。三个案例的 `expected.json` 就是这个性质的
回归锚点——`python tests/run_cases.py` 在谁手里跑都是三行 PASS。

## 换 EDA 版本会不会影响结果

会影响 `tools/` 导出这一层，不影响 `dfmkit`。已知的两处版本敏感点：

1. **`--ext-uuid`**：`invoke` 的扩展 id，本机 4.1.128 要显式给
   `builtin64cb04221b36f19b0d39f468a`（帮助文档里写默认是 `eda`）。用 `tools/export.py --ext-uuid` 覆盖。
2. **过孔字段名**：4.1.x 是 `holeDiameter` / `diameter`。如果将来的版本改名，
   `tools/export_vias.js` 里只有一行映射要改。

`dfmkit` 这一层对数据形态是宽容的：`geom.load()` 认 `{ok, value}` 信封也认裸数组，
`normalize_pad()` 认数组也认 JSON 字符串，所以历史数据不用重导。

## 如果要用别的模型继续这个项目

把仓库丢给任意能读代码的 Agent 都能接手，因为它不需要「模型的知识」，只需要：

- `README.md` 的规则表（26 条规则 = 24 条核心：制板规则 13 / 钢网与贴装 5 / 2D 结构 2 / 铺铜 4，另 2 条可选数据规则：走线载流 / 器件限高的 ID 与含义）
- `dfmkit/profiles/*.json` 的阈值来源注释（每条都有 `_source`）
- `tests/run_cases.py` 的回归闸门（改坏了立刻红）

改完之后要判断"修没修好"，别看总数，跑 `tests/run_recheck.py`：
它把「已修 / 改坏 / 变好但没闭合 / 这次没看所以消失」四件事分开——
只看 FAIL 从 8 掉到 5 会把"少看一张图"当成"修了三条"。

唯一需要模型判断的地方是**阈值口径**——工厂工艺能力是业务知识，不在代码里，
所以每条阈值都在 JSON 里写了 `_source` 指向嘉立创的公开页面，方便复核。
