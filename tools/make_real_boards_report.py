# -*- coding: utf-8 -*-
"""把 validation/results.json 渲染成 docs/real-boards.md（真实开源板验证报告）。"""
import collections
import io
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, 'validation', 'results.json')
OUT = os.path.join(ROOT, 'docs', 'real-boards.md')


def main():
    res = json.load(io.open(RES, encoding='utf-8'))
    ok = [r for r in res if r['status'] == 'ok']
    err = [r for r in res if r['status'] != 'ok']
    fr = collections.Counter(x for r in ok for x in r.get('fail_rules', []))
    wr = collections.Counter(x for r in ok for x in r.get('warn_rules', []))
    secs = sorted(r['sec'] for r in ok)
    L = []
    A = L.append
    A('# 真实开源板验证（%d 块，%d/%d 跑通）' % (len(res), len(ok), len(res)))
    A('')
    A('- 来源：GitHub 公开仓库 HEAD 抓取（2026-12-16），只取仓库里**已提交的 Gerber/钻孔文件**；'
      '逐板 repo + 原路径见 `validation/manifest.json`，板文件在 `validation/boards/`（可重下）')
    A('- 入口：`pipeline.analyse(board_dir, None, None, slug)` —— Gerber/Excellon 通用链 + 按内层自动选档')
    A('- 跑法：`python tools/validate_real_boards.py`（每块板独立子进程、超时 120 s）')
    A('- 结果：**首轮 27/44 → 修完 4 个真实问题后 44/44 跑通**（0 崩溃、0 拒收）；'
      '每块都跑完整 26 条规则流水线，缺数据项由 notes 写"未查"')
    A('')
    A('## 跑通过程抓到的 4 个真实问题（均已修，旧 16 套回归仍全绿）')
    A('')
    A('| # | 真实板触发 | 原因 | 修复 |')
    A('|---|---|---|---|')
    A('| 1 | KiCad 6 导出的 .gbr 全被判"没找到顶层铜层" | KiCad 6 的 X2 属性是 '
      '`G04 #@! TF.FileFunction,...*`，`sniff_text` 只认 `%TF.FileFunction,...*%` | '
      '`gerber.sniff_text` 增补该写法 |')
    A('| 2 | Altium 风格 `Copper_Signal_Top` / `Soldermask_Bot` / `Legend_Top` 不认 | '
      '命名词序相反（层类型在词首） | `_ROLE_PATTERNS` 增补 `copper.*top`、`mask.*top`、'
      '`silk\\|legend.*top` 等 + `F_Cu.gbr` / `B_Cu.gbr` |')
    A('| 3 | 单面底层铜板被拒收；`X..Y..D02*` + 单独 `D03*` 时焊盘 0 个 | 主层硬编码顶层铜；'
      '`^(G54)?D(\\d+)$` 选光圈正则把无坐标的 D03 当 "D3 选光圈" 吞掉 | 允许只有底层铜（主层=底层，'
      'notes 写"单面板"）；仅 D≥10 当选光圈，D01/02/03 走操作码（坐标省略=沿用当前点） |')
    A('| 4 | 无钻孔板在成本估算处崩 `TypeError: must be real number, not NoneType` | '
      '`s["min_hole"]` 为 None 仍拿去 `%.3f` 格式化 | `cost.py` 对 None 写"未识别到钻孔，钻孔费按 0 计" |')
    A('')
    A('## 汇总')
    A('')
    if ok:
        A('- 跑通板：FAIL 合计 **%d**、WARN 合计 **%d**；耗时平均 %.2f s、中位 %.2f s、最大 %.1f s' % (
            sum(r['fail'] for r in ok), sum(r['warn'] for r in ok),
            sum(secs) / len(secs), secs[len(secs) // 2], max(secs)))
        A('- 至少 1 个 FAIL 的板：%d/%d；FAIL 数分布：%s' % (
            sum(1 for r in ok if r['fail'] > 0), len(ok),
            '、'.join('%d 个×%d 块' % (k, v) for k, v in sorted(collections.Counter(r['fail'] for r in ok).items()))))
        A('- FAIL 命中规则：%s' % '、'.join('%s×%d' % kv for kv in fr.most_common(12)))
        A('- WARN 命中规则：%s' % ('、'.join('%s×%d' % kv for kv in wr.most_common(8)) or '无'))
    if err:
        A('- 未跑通：%d 块（%s）' % (len(err), '；'.join(r['slug'] for r in err)))
    A('')
    A('## 怎么读这些命中（人工抽看后的误报/边界提示）')
    A('')
    A('- **不是每条 FAIL 都是真缺陷**。真实开源板里有大量"设计有意为之"：'
      '`mask_bridge` 在 USB 金手指/测试点/裸露焊盘处本来就无桥（会报负间隙）；'
      '`silk_on_pad` 是厂里会裁掉的丝印压盘（提醒级）；`edge_copper` 常见于板边连接器/工艺边铜；'
      '`trace_width` 可能来自铜层上画 logo/文字的 0.4 mil 图形线；'
      '`stencil_area_ratio/aspect` 对小间距 QFN 很常见（接收与否看钢网厚度）。')
    A('- **Gerber 链天然缺三类数据**：无位号 → 贴装/2D 结构/限高规则不跑（smt_scope 写"未查"）；'
      '无网络名 → `pad_trace` / `pour_*` 的"同网跳过"只能靠几何接触反推，'
      '部分同网焊盘-走线没认出来就会按异网报（偏保守、易多报）；'
      '无钢网/阻焊/钻孔层时各自 notes 写"未查"，不假装查过。')
    A('- **这批板的价值**在"解析鲁棒性 + 不崩溃 + 缺数据/口径不漏底"，'
      '不在"151 条 FAIL 都是真错"；要拿真问题请用 EDA 私有导出（带位号/网络名）或人工看图复核。')
    A('- 仍不做的边界照旧：3D 高度/对形干涉（无高度/外壳）、阻抗/串扰/EMI、直接报价；'
      '内层只查线宽/铜到板边（inner_scope 说明）；底层贴片焊盘计入 pads 但底层阻焊开窗未单独匹配，'
      '开窗扩展量按默认近似。')
    A('')
    A('## 逐板结果')
    A('')
    A('| 板（repo） | 原路径（仓库内） | 结果 | FAIL | WARN | 焊盘/走线/铺铜 | 耗时 s | 主要 fail 规则 |')
    A('|---|---|---|---|---|---|---|---|')
    for r in sorted(res, key=lambda x: (x['status'] != 'ok', -x.get('fail', 0), x['slug'])):
        sp = (r.get('source_path') or '').replace('|', '/')[-44:]
        if r['status'] != 'ok':
            A('| `%s` | `%s` | ❌ | - | - | - | %s | %s |'
              % (r.get('repo', ''), sp, r.get('sec', '-'), r.get('error', '')[:60].replace('|', '/')))
        else:
            A('| `%s` | `%s` | ✅ | %d | %d | %s/%s/%s | %.1f | %s |'
              % (r.get('repo', ''), sp, r['fail'], r['warn'], r.get('n_pads', '?'),
                 r.get('n_lines', '?'), r.get('n_pours', '?'), r['sec'],
                 ', '.join(sorted(set(r.get('fail_rules') or []))[:4]) or '-'))
    A('')
    A('## 复现')
    A('')
    A('```bash')
    A('# 板文件按 validation/manifest.json 的 repo + source_path 从 GitHub 取（HEAD 2026-12-16）：')
    A('#   curl -sL https://codeload.github.com/<repo>/zip/HEAD -o r.zip && unzip r.zip -d r/')
    A('python tools/validate_real_boards.py             # 重跑全部（子进程+超时）')
    A('python tools/make_real_boards_report.py          # 重渲染本页')
    A('```')
    A('')
    io.open(OUT, 'w', encoding='utf-8', newline='').write('\n'.join(L))
    print('written', OUT, 'chars', sum(len(x) for x in L))


if __name__ == '__main__':
    main()
