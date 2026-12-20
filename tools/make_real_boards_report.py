# -*- coding: utf-8 -*-
"""把 validation/results.json + manifest.json 渲染成 docs/real-boards.md。

含：去重口径（44 条目→40 唯一包→38 独立设计/35 仓库）、逐板表（带真实 repo/路径链接）、
规则×板命中矩阵（F=fail，w=warn）、随机抽样 10 项越界人工看图判定表（固定种子），
以及附：按规则定向复核 10 条（覆盖全部 10 条命中过 fail 的规则）。

    python tools/make_real_boards_report.py
"""
import collections
import io
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, 'validation', 'results.json')
MAN = os.path.join(ROOT, 'validation', 'manifest.json')
OUT = os.path.join(ROOT, 'docs', 'real-boards.md')

# 10 条人工复核：2026-12-18 本轮按 Gerber 反数据几何核对（没有源工程/网络表，
# 所以写"真 / 临界 / 误报倾向 / 待确认"，不替设计师拍板）。每条覆盖一个命中过 fail 的规则。
REVIEWS = [
    ('tjko__tiny-picoprobe', 'mask_bridge', '-0.102 mm，P6↔P7（x=6631，y≈-3025/-3060）',
     '待确认（疑封装重叠/有意无桥）',
     'P6/P7 两个 flash 中心同 x，尺寸 66.9×137.8 与 66.9×66.9，y 区间重叠（-3093.9~-2956.1 vs '
     '-3093.5~-3026.5）——像同一连接器/测试盘的两个叠放焊盘，开窗被合并本来就没有桥；'
     '要拿原工程封装才能定性，不能直接当缺陷。'),
    ('8cvishnupriya-hash__esp32c3-wearable-ppg', 'silk_on_pad', '共 229 处（1669 段丝印命中 229 个开窗）',
     '真（提醒级）',
     '丝印线段确实与阻焊开窗相交（按焊盘点名 229 个，不是重复计数）；厂里会裁丝印或印成断字，'
     '不致命但影响位号可读；按 hint 挪位号/缩字号即可。'),
    ('Aria-Watch__Aria-Watch-Borino-PCB', 'tht_annular_min', '0.150 mm @ P143（56 个插件孔）',
     '真·临界',
     '0.150 mm < 下限 0.18、也低于建议 0.25（56 个插件孔里最小的一只，P143）；'
     '按 hint 焊盘 Ø 加 2×0.05 mm 或缩孔（缩到 ≥0.20）即可；像排针/连接器脚，锡量偏薄风险真实存在。'),
    ('Sh4rk-glitch__EGKey__b1', 'pad_trace', '-0.125 mm @ B21↔N199',
     '误报倾向（同网未认出）',
     '负值=走线压进焊盘；Gerber 没有网络名，同网走线与焊盘的连通只靠几何反推，'
     '一旦没并到一组就按"异网间距"报。EDA 真网导出（带 net 名）不会这样报；需查原工程 N199 是否就是 B21 同网。'),
    ('Aria-Watch__Aria-Watch-Borino-PCB', 'stencil_area_ratio', '0.65 @ P2（开口 0.150×1.000 mm，0.10 mm 钢网）',
     '真·临界（差 0.01）',
     '工艺下限 0.66，实算 0.65（长条细间距开孔，0.10 mm 钢网）；按 hint 把钢网降到 ≤0.099 mm '
     '或开孔长宽各放大 1% 就能过；真实但轻微、可解。'),
    ('Prateek-elec__esp-devboard-prateek', 'stencil_aspect_ratio', '1.25 @ (8295,-3535)（开口短边 0.125 mm）',
     '真',
     '0.125 mm 短边 / 0.10 mm 钢网 = 1.25 < 1.50 下限，比紧贴阈值的样本更能说明问题；'
     '细间距焊盘用 0.10 mm 钢网挂不住锡膏，需 ≤0.083 mm 薄钢网或加宽开孔。'),
    ('DuPAL-PAL-DUmper__DuPAL_Board__b1', 'edge_copper', '0.294 mm @ 走线(3541.1,-5217.5) 10 mil 顶层',
     '真·临界（差 0.006 mm）',
     'CNC 锣边下限 0.30，实测 0.294（10 mil 走线距板边过近）；若拼板 V-CUT 要 0.40。'
     '按 hint 往板内收 0.2 mil 即可，属真实边界违例。'),
    ('tjko__tiny-picoprobe', 'trace_width', '0.010 mm @ N89 顶层（42 段 0.4 mil 短线）',
     '误报倾向（疑铜层图形线）',
     '42 段 0.4 mil 折线集中在 x≈4716、y -2998~-3010（板内，不在板边/连接器区），'
     '更像铜层上的 logo/标记/天线图形而非功能走线；若源工程确认它是导线则必断（真）。'),
    ('transistorfet__computie__b2', 'pour_trace', '0.040 mm @ 走线(6542.3,-5126.8) 16 mil ↔ 铺铜区 #6',
     '误报倾向（碎铜皮）',
     '铺铜区 #6 只有 0.7 mm²（顶层），旁边还有 #0-#7 多块 0.1~0.7 mm² 的碎片（像铜字/图形被拆碎）；'
     '同网连通又靠几何推断，微小碎片贴线就被当异网间距。不是电源铺铜的实际间距问题。'),
    ('transistorfet__computie__b2', 'pour_pad', '0.058 mm @ P29 ↔ 铺铜区 #1（顶层 0.1 mm²）',
     '误报倾向（碎铜皮）',
     '铺铜区 #1 仅 0.1 mm²（顶层），是所有 13 块铺铜里最小片；0.1 mm² 级碎片不像铺铜，'
     '更像 Gerber region 碎块/同网未认，建议合并同网连通后再判。'),
]


# 随机抽样 10 项：抽样框 = validation/results.json 中 44 条目全部 FAIL 明细（当前 160 条），
# random.Random(20261220).sample(160, 10)，不按规则分层。判定只看 Gerber 几何 + 官方工艺档。
# (slug, rule, measured, limit, verdict, basis)
SAMPLES = [
    ('transistorfet__computie__b2', 'mask_bridge', '-0.100 mm（P56↔P64）', '0.200 mm',
     '**工艺档偏严**（同网缝合孔）',
     '板角安装孔 Ø5.4 mm 焊环（P64）内嵌 8 颗 Ø0.8 mm 缝合过孔（P55–P63），同一块铜；'
     '开窗本就必须合并，Gerber 无网络名、未把内嵌过孔并入大焊盘才被判成两盘无桥。'),
    ('Mahfuz-Sarker136__ESP32-S3-Custom-Hard', 'mask_bridge', '-1.711 mm（P25↔P105）', '0.100 mm',
     '**真问题**（4 层档）',
     'P105 的阻焊开窗是 4.0 mm 自定义 RoundRect（F_Mask 光圈 ±2.0 mm，单边外扩 1.70 mm），'
     '把相邻 0.64 mm 间距的 P25 开窗整块盖住；放大图里两开窗相交处无桥。若非有意露大铜，需收回开窗。'),
    ('pablov55__Beginner-s-Guide-to-KiCad', 'silk_on_pad', '4 处（161 段丝印）', '0 处',
     '**真问题**（提醒级）',
     '放大图：位号“R2”笔画与 45° 丝印线直接穿过 P0/P3 等 4 个焊盘开窗（P0 处丝印线压住开窗约 1/3），'
     '厂里会裁字/印成断字；挪位号或缩字号即可。'),
    ('Prateek-elec__esp-devboard-prateek', 'tht_annular_min', '0.050 mm @ P18', '0.150 mm',
     '**真问题**',
     '4 层档插件孔：P18 焊盘 Ø0.400 mm / 孔 Ø0.300 mm，环宽仅 0.050 mm；放大图里环宽明显薄于'
     '旁边 P19/P22 等，钻偏易破环。焊盘加到 Ø0.50–0.60 mm 或缩孔到 Ø0.20 mm 即可。'),
    ('iamhabban-blip__airnode-s3__b2', 'silk_on_pad', '96 处（931 段丝印）', '0 处',
     '**真问题**（提醒级）',
     '放大图：两条长丝印线在 P0 开窗内交叉成 X 形并贯穿 P1 附近焊盘；同板共 96 个开窗被丝印覆盖，'
     '属成片压盘，厂里会大范围裁丝印；建议删掉/移走该图形。'),
    ('kishore2797__esp32-voice-relay-kicad__b2', 'silk_on_pad', '50 处（2082 段丝印）', '0 处',
     '**真问题**（提醒级）',
     '放大图：白色“SWITCH”大字压在 P165 焊盘开窗上，W 的竖笔贯穿焊盘；同板共 50 处，'
     '丝印会被裁成断字，影响位号识读。'),
    ('sentairanger__ESP32-Controller', 'edge_copper', '-0.875 mm @ B6', '0.300 mm',
     '**工艺档偏严**（板外孤立微铜点）',
     'B6 是底层 Ø0.075 mm 独立圆点（无走线、无电气连接），位于板框外 0.84 mm；放大图里板边虚线在圆点下方，'
     '裁板时即被切掉，不是可焊焊盘，不构成板边铜间距风险。'),
    ('iamhabban-blip__airnode-s3__b2', 'stencil_area_ratio', '0.65 @ P32', '0.66',
     '**真问题**（临界）',
     '放大图：一排长条焊盘（开口 0.150×1.000 mm，P32 等），按 0.10 mm 标准钢网面积比 0.65，'
     '仅差 0.01；换 0.08 mm 钢网或开口放大 1.5% 即过，属真实但轻微、可解。'),
    ('fm4dd__picon-one-hw', 'mask_bridge', '-0.102 mm @ P179↔P180', '0.200 mm',
     '**工艺档偏严**（同坐标重复焊盘）',
     '放大图只看到 1 个 Ø1.5 mm 圆盘（P180）；P179 与 P180 同坐标、同尺寸、同孔、同 net N157，'
     '是同一焊盘被重复 flash；单个开窗不存在“桥”，规则把重盘当两盘配对。'),
    ('tjko__tiny-picoprobe', 'trace_width', '0.010 mm（0.4 mil）@ N89 顶层', '0.100 mm',
     '**工艺档偏严**（铜层 logo 图形）',
     '放大图是“hardware”花体字轮廓（0.4 mil 线宽）画在顶层铜上，不是功能走线；'
     '蚀刻后这类艺术线本来就会变淡/断开，不影响功能，规则无法区分图形线与走线。'),
]


def main():
    res = json.load(io.open(RES, encoding='utf-8'))
    man = json.load(io.open(MAN, encoding='utf-8'))
    mby = {m['slug']: m for m in man}

    order = sorted(res, key=lambda r: (r.get('repo', '').lower(), r['slug']))
    num = {r['slug']: i + 1 for i, r in enumerate(order)}
    ok = [r for r in order if r['status'] == 'ok']
    err = [r for r in order if r['status'] != 'ok']
    secs = sorted(r['sec'] for r in ok)
    frules = collections.Counter(x for r in ok for x in r.get('fail_rules', []))
    wrules = collections.Counter(x for r in ok for x in r.get('warn_rules', []))
    total_fail = sum(r.get('fail', 0) for r in ok)

    hashes = collections.Counter(m.get('content_hash') for m in man)
    design_groups = collections.defaultdict(list)
    for m in man:
        design_groups[m.get('design_group')].append(m['slug'])
    dup_groups = [v for v in design_groups.values()
                  if len(v) > 1 and len({mby[s].get('content_hash') for s in v}) == 1]
    design_merges = [v for v in design_groups.values()
                     if len({mby[s].get('content_hash') for s in v}) > 1]

    def _glabel(v):
        repo = mby[v[0]].get('repo', '')
        return repo.split('/')[-1] + ' ' + '+'.join(x.split('__')[-1] for x in v)

    L = []
    A = L.append
    A('# 真实开源板验证（%d 条目 / %d 唯一包 / %d 独立设计）' % (len(man), len(hashes), len(design_groups)))
    A('')
    A('- 来源：GitHub 公开仓库 HEAD 抓取（2026-12-16），只取仓库里**已提交的 Gerber/钻孔文件**；'
      '逐板 `owner/repo` + 仓库相对路径 + 可点链接见 `validation/manifest.json`（`repo_url` 与 '
      '`source_url` 已校验 44/44 HTTP 200），板文件在 `validation/boards/`（本地 42 MB，gitignore，可由 manifest 重下）')
    A('- 入口：`pipeline.analyse(board_dir, None, None, slug)` —— Gerber/Excellon 通用链 + 按内层自动选档')
    A('- 跑法：`python tools/validate_real_boards.py`（每块板独立子进程、超时 120 s）→ `validation/results.json`')
    A('- 结果：**首轮 27/%d → 修完 4 个真实问题后 %d/%d 跑通**（0 崩溃、0 拒收）；'
      '每板跑完整 26 条规则流水线，缺数据项由 notes 写"未查"' % (len(man), len(ok), len(man)))
    A('')
    A('## 去重口径（先看这个，别把 44 条目当 44 块独立板）')
    A('')
    A('| 口径 | 数量 | 怎么算 |')
    A('|---|---|---|')
    A('| 采集条目 | %d | 每块"板条目"= 一个含 Gerber/钻孔的目录或 zip（`validation/manifest.json` 一行） |' % len(man))
    A('| 唯一板包（字节去重） | **%d** | 每个板目录按 `sorted(文件名+内容) sha256` 取 `content_hash`；'
      '相同哈希只计一次：%d 对完全重复（%s）。同一板既有 zip 又有解压目录时会出现两份 |'
      % (len(hashes), len(dup_groups),
         '；'.join(_glabel(v) for v in dup_groups) or '无'))
    A('| 独立设计（同产品跨修订/跨阶段合并） | **%d** | 唯一包再去掉同产品多版本：%s → 独立设计 %d，来自 %d 个 GitHub 仓库 |'
      % (len(design_groups),
         '；'.join(_glabel(v) for v in design_merges) or '无',
         len(design_groups), len({m.get('repo') for m in man})))
    A('')
    A('> 后文所有统计（FAIL/WARN/命中规则/逐板表/矩阵）按**采集条目 %d 条**计，便于与 `results.json` 对账；'
      '引用"验证了多少设计"时请写 **%d 个独立设计（%d 个唯一包）**，不要写 44 块独立板。'
      % (len(man), len(design_groups), len(hashes)))
    A('')
    A('## 跑通过程抓到的 4 个真实问题（均已修，旧 16 套回归仍全绿）')
    A('')
    A('| # | 真实板触发 | 原因 | 修复 |')
    A('|---|---|---|---|')
    A('| 1 | KiCad 6 导出的 .gbr 全被判"没找到顶层铜层" | KiCad 6 的 X2 属性是 '
      '`G04 #@! TF.FileFunction,...*`，`sniff_text` 只认 `%TF.FileFunction,...*%` | '
      '`gerber.sniff_text` 增补该写法 |')
    A('| 2 | Altium 风格 `Copper_Signal_Top` / `Soldermask_Bot` / `Legend_Top` 不认 | '
      '层类型在词首、词序相反 | `_ROLE_PATTERNS` 增补 `copper.*top`、`mask.*top`、'
      '`silk\\|legend.*top` 等 + `F_Cu.gbr` / `B_Cu.gbr` |')
    A('| 3 | 单面底层铜板被拒收；`X..Y..D02*` + 单独 `D03*` 时焊盘 0 个 | 主层硬编码顶层铜；'
      '`^(G54)?D(\\d+)$` 选光圈正则把无坐标的 D03 当 "D3 选光圈" 吞掉 | 允许只有底层铜（主层=底层，'
      'notes 写"单面板"）；仅 D≥10 当选光圈，D01/02/03 走操作码（坐标省略=沿用当前点） |')
    A('| 4 | 无钻孔板在成本估算处崩 `TypeError: must be real number, not NoneType` | '
      '`s["min_hole"]` 为 None 仍拿去 `%.3f` 格式化 | `cost.py` 对 None 写"未识别到钻孔，钻孔费按 0 计" |')
    A('')
    A('## 汇总（按采集条目 %d）' % len(man))
    A('')
    A('- 跑通板：FAIL 合计 **%d**、WARN 合计 **%d**；耗时平均 %.2f s、中位 %.2f s、最大 %.1f s'
      % (sum(r['fail'] for r in ok), sum(r['warn'] for r in ok),
         sum(secs) / len(secs), secs[len(secs) // 2], max(secs)))
    A('- 至少 1 个 FAIL 的条目：%d/%d；FAIL 数分布：%s'
      % (sum(1 for r in ok if r['fail'] > 0), len(ok),
         '、'.join('%d 个×%d 条' % (k, v) for k, v in sorted(collections.Counter(r['fail'] for r in ok).items()))))
    A('- FAIL 规则：%s' % '、'.join('%s×%d' % kv for kv in frules.most_common(12)))
    A('- WARN 规则：%s' % ('、'.join('%s×%d' % kv for kv in wrules.most_common(8)) or '无'))
    if err:
        A('- 未跑通：%d 条（%s）' % (len(err), '；'.join(r['slug'] for r in err)))
    A('')
    A('## 规则 × 板命中矩阵')
    A('')
    A('行=命中过 fail/warn 的规则（按 fail 次数降序），列=逐板表里的编号（# 列）；'
      '`F`=该板该规则有 fail，`w`=只有 warn，`·`=未命中。没有出现的规则在 44 条里全未报（info 不列）。')
    A('')
    rules = sorted(set(frules) | set(wrules),
                   key=lambda k: (-frules.get(k, 0), -wrules.get(k, 0), k))
    A('| 规则 | ' + ' | '.join(str(i) for i in range(1, len(order) + 1)) + ' | 命中条目 | fail 次 | warn 次 |')
    A('|---|' + '---|' * len(order) + '---|---:|---:|')
    for rule in rules:
        cells = []
        for r in order:
            fr = r.get('fail_rules') or []
            wr = r.get('warn_rules') or []
            cells.append('F' if rule in fr else ('w' if rule in wr else '·'))
        nb = sum(1 for r in order if rule in (r.get('fail_rules') or [])
                 or rule in (r.get('warn_rules') or []))
        A('| `%s` | %s | %d | %d | %d |'
          % (rule, ' | '.join(cells), nb, frules.get(rule, 0), wrules.get(rule, 0)))
    A('')
    A('## 随机抽样 10 项越界人工看图（固定种子，给判定率）')
    A('')
    A('- 抽样框：`validation/results.json` 里 44 条目全部 FAIL 明细（当前 %d 条）；'
      '`random.Random(20261220).sample(%d, 10)` 简单随机抽样，不按规则分层。' % (total_fail, total_fail))
    A('- 看图方式：按 Gerber 反数据几何重绘每条附近 100–520 mil 的放大图（焊盘/阻焊开窗/丝印/铜层/铺铜），'
      '逐条看重叠关系；没有原工程与网络表。')
    A('- 判定口径：**真问题** = 按公开工艺档确实越界、可能造成制板/贴装/外观后果；'
      '**工艺档偏严** = 主要由规则口径或 Gerber 数据限制（无网络名、重复图元、铜层图形线）造成，'
      '换更宽档或人工看图后不构成缺陷。')
    A('')
    A('| # | 规则 | 板（repo） | 实测值 | 下限 | 人工判定 | 放大看图依据 |')
    A('|---|---|---|---|---|---|---|')
    for i, (slug, rule, meas, lim, verdict, why) in enumerate(SAMPLES, 1):
        m = mby.get(slug, {})
        A('| %d | `%s` | `%s` | %s | %s | %s | %s |'
          % (i, rule, m.get('repo', slug), meas, lim, verdict, why))
    A('')
    n_s_true = sum(1 for x in SAMPLES if '真问题' in x[4])
    n_s_fp = len(SAMPLES) - n_s_true
    A('**抽样小计**：真问题 **%d/%d（%d%%）**（其中 3 条丝印属提醒级、#8 临界差 0.01），'
      '工艺档偏严/非真 **%d/%d（%d%%）**（#1 同网缝合孔、#7 板外微铜点、#9 同坐标重盘、#10 铜层 logo）。'
      % (n_s_true, len(SAMPLES), round(100.0 * n_s_true / len(SAMPLES)),
         n_s_fp, len(SAMPLES), round(100.0 * n_s_fp / len(SAMPLES))))
    A('')
    A('> 计数说明：`151 FAIL` 是 2026-12-18 快照；12-19 修丝印 FS/MO 换算后 9 块板新增 `silk_on_pad`，'
      '当前重跑为 `%d FAIL / %d WARN`（`silk_on_pad` %d、`mask_bridge` %d）。'
      % (total_fail, sum(r.get('warn', 0) for r in ok), frules.get('silk_on_pad', 0), frules.get('mask_bridge', 0)))
    A('')
    A('## 附：按规则定向复核 10 条（非随机，覆盖全部 10 条命中过 fail 的规则）')
    A('')
    A('复核方式：只看 Gerber 反数据几何（焊盘/走线/开窗/铜区/坐标），**没有**原工程与网络表——'
      '所以给"真 / 真·临界 / 误报倾向 / 待确认"，不替设计师拍板。')
    A('')
    A('| # | 板（repo） | 规则 | 实测/对象 | 复核判定 | 依据 |')
    A('|---|---|---|---|---|---|')
    for i, (slug, rule, meas, verdict, why) in enumerate(REVIEWS, 1):
        m = mby.get(slug, {})
        A('| %d | `%s` | `%s` | %s | **%s** | %s |'
          % (i, m.get('repo', slug), rule, meas, verdict, why))
    A('')
    n_true = sum(1 for x in REVIEWS if x[3].startswith('真'))
    n_fp = sum(1 for x in REVIEWS if x[3].startswith('误报'))
    n_hold = len(REVIEWS) - n_true - n_fp
    A('**复核小计**：真 %d（#2 提醒级、#3/#5/#6/#7 临界或可解）、待确认 %d（#1 封装重叠/有意无桥）、'
      '误报倾向 %d（#4 同网未认出、#8 铜层图形线、#9/#10 铺铜碎块）——'
      '这也是"%d 条 FAIL 不能直接当 %d 个缺陷"的依据。' % (n_true, n_hold, n_fp, total_fail, total_fail))
    A('')
    A('## 怎么读这些命中（误报/边界提示）')
    A('')
    A('- **不是每条 FAIL 都是真缺陷**。真实开源板里有大量"设计有意为之"：'
      '`mask_bridge` 在 USB 金手指/测试点/裸焊盘/连接器叠盘处本来就无桥（会报负间隙）；'
      '`silk_on_pad` 是厂里会裁掉的丝印压盘（提醒级）；`edge_copper` 常见于板边连接器/工艺边铜；'
      '`trace_width` 可能来自铜层上画 logo/文字的 0.4 mil 图形线；'
      '`stencil_area_ratio/aspect` 对小间距 QFN 很常见（接收与否看钢网厚度）。')
    A('- **Gerber 链天然缺三类数据**：无位号 → 贴装/2D 结构/限高规则不跑（smt_scope 写"未查"）；'
      '无网络名 → `pad_trace` / `pour_*` 的"同网跳过"只能靠几何接触反推，'
      '部分同网焊盘-走线没认出来就会按异网报（偏保守、易多报，见复核 #4/#9/#10）；'
      '无钢网/阻焊/钻孔层时各自 notes 写"未查"，不假装查过。')
    A('- **这批板的价值**在"解析鲁棒性 + 不崩溃 + 缺数据/口径不漏底"，不在"%d 条 FAIL 都是真错"；'
      '要拿真问题请用 EDA 私有导出（带位号/网络名）或人工看图复核。' % total_fail)
    A('- 仍不做的边界照旧：3D 高度/对形干涉（无高度/外壳）、阻抗/串扰/EMI、直接报价；'
      '内层只查线宽/铜到板边（inner_scope 说明）；底层贴片焊盘计入 pads 但底层阻焊开窗未单独匹配，'
      '开窗扩展量按默认近似。')
    A('')
    A('## 逐板结果（# 与矩阵列号一致）')
    A('')
    A('| # | 板（repo / 链接） | 原路径 | 结果 | FAIL | WARN | 焊盘/走线/铺铜 | 耗时 s | 主要 fail 规则 |')
    A('|---|---|---|---|---|---|---|---|---|')
    for r in order:
        idx = num[r['slug']]
        repo = r.get('repo', '')
        url = r.get('repo_url', '')
        name = '[`%s`](%s)' % (repo, url) if url else '`%s`' % repo
        sp = (r.get('source_path') or '').replace('|', '/')
        if r['status'] != 'ok':
            A('| %d | %s | `%s` | ❌ | - | - | - | %s | %s |'
              % (idx, name, sp, r.get('sec', '-'), r.get('error', '')[:60].replace('|', '/')))
        else:
            A('| %d | %s | `%s` | ✅ | %d | %d | %s/%s/%s | %.1f | %s |'
              % (idx, name, sp, r['fail'], r['warn'], r.get('n_pads', '?'), r.get('n_lines', '?'),
                 r.get('n_pours', '?'), r['sec'],
                 ', '.join(sorted(set(r.get('fail_rules') or []))[:4]) or '-'))
    A('')
    A('## 复现')
    A('')
    A('```bash')
    A('# 板文件按 validation/manifest.json：repo_url 进仓库、source_url 直达原 Gerber（已校验 200）')
    A('python tools/validate_real_boards.py             # 重跑全部（子进程+超时）→ validation/results.json')
    A('python tools/make_real_boards_report.py          # 重渲染本页（含去重/矩阵/复核）')
    A('```')
    A('')
    io.open(OUT, 'w', encoding='utf-8', newline='').write('\n'.join(L))
    print('written', OUT, 'lines', len(L))


if __name__ == '__main__':
    main()
