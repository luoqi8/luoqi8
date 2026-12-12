# 验收表

> 对照赛事「作品提交要求」与立项自述目标逐项自检。所有结论均可由 `python tests/run_cases.py` 复现。

## 一、赛事硬性要求

| 要求 | 本仓库的落实 | 状态 |
|---|---|---|
| 开源交付：GitHub 公开仓库 | 本仓库 | ✅ |
| 中文 README | `README.md` | ✅ |
| 目标验收表 | 本文件 | ✅ |
| 至少 3 个可运行的测试案例（安装步骤 / 运行命令 / 预期结果） | `cases/case1~3`（几何+DRC+GTO+`expected.json`）；运行命令见 README §3；预期结果见下表 | ✅ |
| 可复现：不依赖预设结果 | 测试断言的是"计数/级别/覆盖"这类结构指标，不是截图 | ✅ |
| 真实接入 EDA 工程 | 全部数据由 `tools/export.py` 通过嘉立创 EDA CLI 从真实工程导出；重导出与 `cases/case3` 逐项一致（97/229/52/54） | ✅ |
| 功能演示视频 | 脚本已就绪（`docs/video.md`，6 个分镜、含预期画面）；视频待录制 | ⬜ |
| 统一话题 `#嘉立创EDA AI生态热身赛` | README 首行 | ✅ |
| 模型兼容性说明 | `MODEL.md`（开发模型 DeepSeek-V4.1-Flash；运行期零模型依赖） | ✅ |

## 二、立项目标 vs 实测

| 立项目标 | 判定方式 | 实测 | 状态 |
|---|---|---|---|
| 接入 EDA 工程数据，非模拟 | `tools/` 脚本产出 + `cases/` 原始 JSON | 3 个真实工程（含 1 个人为改坏），导出可复现 | ✅ |
| 识别板厂工艺边界违规 | 12 条规则，阈值外置在档案 | 见 README §4 | ✅ |
| 与原生 DRC 并联而非替代 | `merge.py` 按类别合并，重复项降级 | case3：7 类缺陷中 3 类 DRC 亦报、5 类为盲区 | ✅ |
| 定位到具体对象 | 每条 Finding 带位号/坐标 | 如 `D1.1, J1.1, J1.2, J1.3, J2.2, SW1.4` | ✅ |
| 工艺可切换 | `profiles/*.json` | 双层↔四层切换后 WARN 5→3 | ✅ |
| 可复现 | `tests/run_cases.py` 退出码 | 三案例全部 PASS | ✅ |

## 三、三个测试案例（预期结果）

运行 `python tests/run_cases.py`，当前实测：

| 案例 | 板子 | 原生 DRC | 本工具 | DRC 覆盖 | DRC 盲区 | 结果 |
|---|---|---|---|---|---|---|
| case1 | 555 呼吸灯板 41.9×34.3 mm，31 器件 | 0，passed | FAIL 1 / WARN 5 | 0 | 6 | PASS |
| case2 | 另一工程 94.2×94.4 mm，64 器件，圆弧框 | 1，failed | FAIL 3 / WARN 2 | 0 | 4 | PASS |
| case3 | 反例板（注入 7 类缺陷） | 54，failed | FAIL 7 / WARN 1 | 3 | 5 | PASS |

case3 的注入清单与命中对照：见 `docs/evidence.md`。

## 四、复现步骤

```bash
# 1. 环境：Python 3.8+，无第三方依赖
python -V

# 2. 跑测试（这是唯一的"验收动作"）
python tests/run_cases.py
# 期望：三行 PASS + "全部通过"，退出码 0

# 3. 单案例、指定工艺档案
python -m dfmkit.cli --dir cases/case3/geometry \
  --drc cases/case3/drc.json \
  --silk cases/case3/gerber/Gerber_TopSilkscreenLayer.GTO \
  --project DFM-BadCase --profile jlc-4l-1oz --md out.md
```

## 五、明确不做的事

- 不重写电气 DRC（间距/短路/悬空由 EDA 负责），避免与厂侧双重判定冲突。
- 不做自动修复：微调建议留给工程师，工具只负责"定位 + 给依据"。
- 不追求规则数量：新增规则必须能指回公开工艺依据，且必须有反例验证。
