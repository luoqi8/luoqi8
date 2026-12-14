# -*- coding: utf-8 -*-
"""层名鲁棒性自检：换个 EDA、换套命名，还能不能认对层。

为什么要这个测试：靠文件名猜层是最省事也最脆的做法。厂里给的包经常叫
`Gerber1.gbr`、`GBR_TOP.gbr`、`a01.gbr`，文件名里什么线索都没有。
所以读取时先看**文件头**：X2 的 `%TF.FileFunction,Copper,L1,Top*%`、
嘉立创的 `G04 Layer: TopSolderMaskLayer*`、Excellon 的 `;Layer: PTH_Through_Via`。
文件名只是兜底。

三种情形各验一遍（同一块板，结论必须都是 FAIL 7 / WARN 1 / 101 焊盘）：

  1. 原包（嘉立创命名）
  2. 全部改名成 a01.gbr / d01.drl，**保留**文件头注释 → 靠内容认层
  3. 全部改名 + **删掉**注释，改成 X2 属性 → 靠 X2 认层（KiCad / 新版 Altium 的画法）

    python tests/run_naming.py
"""
import os
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dfmkit import gerber, pipeline

CASE = os.path.join(ROOT, 'cases', 'case3')
ZIP = os.path.join(CASE, 'gerber', 'Gerber.zip')

# 角色 → X2 里的 FileFunction 字符串（按 IPC-2581 / Ucamco 的写法）
X2 = {
    'top_copper': 'Copper,L1,Top',
    'bot_copper': 'Copper,L2,Bot',
    'top_mask': 'Soldermask,Top',
    'bot_mask': 'Soldermask,Bot',
    'top_silk': 'Legend,Top',
    'bot_silk': 'Legend,Bot',
    'outline': 'Profile,NP',
    'drill_pth': 'Plated,1,2,PTH',
    'drill_npth': 'NonPlated,1,2',
}

# fail 8：比 EDA 私有导出的同一块板多一条 `pour_trace`（Gerber 才带铺铜）
EXPECT = {'fail': 8, 'warn': 1, 'pads': 101, 'vias': 52}


def rewrite(src_zip, out_dir, mode):
    """把原包改写成另一种命名/标注方式。

    mode: 'same'（原样）| 'rename'（只改名）| 'x2'（改名 + 只留 X2 属性）
          | 'inner'（同 x2，另加一层内层铜，验证 `Copper,L2,Inr` 不会被当成底铜）
    """
    os.makedirs(out_dir, exist_ok=True)
    z = zipfile.ZipFile(src_zip)
    n_g = n_d = 0
    top_text = None
    for name in z.namelist():
        if name.endswith('/'):
            continue
        raw = z.read(name)
        role = gerber.sniff_text(raw[:4096].decode('utf-8', 'replace')) or gerber.classify(name)
        if role is None or role == 'paste':
            continue                          # 钢网/说明文件不进这个测试
        text = raw.decode('utf-8', 'replace')
        is_drill = role.startswith('drill')
        if role == 'top_copper':
            top_text = text

        if mode == 'same':
            out_name = os.path.basename(name)
        elif is_drill:
            n_d += 1
            out_name = 'd%02d.drl' % n_d
        else:
            n_g += 1
            out_name = 'a%02d.gbr' % n_g

        if mode in ('x2', 'inner') and role in X2:
            head = '%%TF.FileFunction,%s*%%\n' % X2[role]
            keep = [ln for ln in text.splitlines()
                    if not ln.startswith('G04 Layer:')]      # 只留 X2，看它够不够
            text = head + '\n'.join(keep) + '\n'
        with open(os.path.join(out_dir, out_name), 'w', encoding='utf-8', newline='') as f:
            f.write(text)

    if mode == 'inner' and top_text:
        body = [ln for ln in top_text.splitlines() if not ln.startswith('G04 Layer:')]
        with open(os.path.join(out_dir, 'a99.gbr'), 'w', encoding='utf-8', newline='') as f:
            f.write('%TF.FileFunction,Copper,L2,Inr*%\n' + '\n'.join(body) + '\n')
    return out_dir


def analyse(dirpath, tag, want_note=None):
    # 档案钉死双层：这个测试只验"层认不认得出来"，结论条数不该随层数档位变
    rep, data = pipeline.analyse(dirpath, name=tag, profile='jlc-2l-1oz')
    c = rep.counts()
    got = {'fail': c['fail'], 'warn': c['warn'],
           'pads': len(data['pads']), 'vias': len(data['vias'])}
    ok = got == EXPECT
    if want_note:
        banner = '\n'.join(rep.meta.get('banner') or [])
        if want_note not in banner:
            ok = False
            print('     报告头里没有出现「%s」' % want_note)
    print('  %-9s 焊盘 %d  过孔 %d  FAIL %d  WARN %d   %s'
          % (tag, got['pads'], got['vias'], got['fail'], got['warn'], 'PASS' if ok else 'FAIL'))
    if got != EXPECT:
        print('     期望 %s，实得 %s' % (EXPECT, got))
    return ok


def main():
    if not os.path.exists(ZIP):
        print('缺少夹具 %s' % ZIP)
        return 1
    print('\n层识别鲁棒性（同一块板，三种命名/标注方式）：')
    ok = True
    for mode, tag, note in (('same', '原包', None),
                            ('rename', '改名', None),
                            ('x2', 'X2', None),
                            ('inner', '含内层', '内层1')):
        d = tempfile.mkdtemp(prefix='name-')
        try:
            rewrite(ZIP, d, mode)
            ok = analyse(d, tag, note) and ok
        finally:
            shutil.rmtree(d, ignore_errors=True)
    print()
    print('全部通过' if ok else '存在失败项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
