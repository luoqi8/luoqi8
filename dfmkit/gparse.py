# -*- coding: utf-8 -*-
"""极简 RS-274X 解析器：只解析 EasyEDA Pro 导出的丝印/阻焊层所需子集
支持: %FS[LT][AI]XmnYmn% 任意整数/小数位数（4.6、4.5 都认，按声明换算，不写死 1e6）、
      %MOMM% / %MOIN%（英寸换算成 mm）、%ADDnC,d% 圆形光圈、G01/G02/G03、D01/D02/D03、G54Dn
输出: [((x1,y1),(x2,y2),width_mm), ...] 线段列表（圆弧按 10 度细分）

2026-12-19：EasyEDA Pro 4.1.128 把导出格式从 %FSLAX46Y46% 改成了 %FSLAX45Y45%，
旧代码把 scale 写死 1e6，丝印坐标整体缩成 1/10、全挤到板左下角，
于是"丝印压焊盘"把一块本来没压的板误判成 FAIL（实例：41.9×34.3 的 555 板）。
现在按文件头声明取小数位数，并处理 %MOIN%。
"""
import re, math


def parse(path):
    txt = open(path, 'r', encoding='utf-8', errors='ignore').read()
    m = re.search(r'%FS[LT][AI]X(\d)(\d)Y(\d)(\d)\*?%', txt)
    dec = int(m.group(2)) if m else 6      # 小数位数；缺省按旧的 4.6
    scale = 10 ** dec
    unit_mm = 25.4 if re.search(r'%MOIN', txt) else 1.0   # 文件单位 → mm
    ap = {}
    for m in re.finditer(r'%ADD(\d+)([A-Z]),([0-9.X]+)\*%', txt):
        code, shape, dims = int(m.group(1)), m.group(2), m.group(3)
        vals = [float(v) * unit_mm for v in dims.split('X')]
        ap[code] = (shape, vals)

    segs = []          # (p1, p2, width)
    flashes = []       # (x, y, w, h)
    cur = (0.0, 0.0)
    cur_ap = None
    mode = 1           # 1=G01 2=G02(顺时针) 3=G03(逆时针)

    def w_of(code):
        if code not in ap: return 0.1
        shape, vals = ap[code]
        if shape == 'C': return vals[0]
        if shape in ('R', 'O'): return min(vals[0], vals[1])
        return 0.1

    def num(s):
        return int(s) / scale * unit_mm

    for raw in txt.split('*'):
        s = raw.strip().replace('\n', '').replace('\r', '')
        if not s or s.startswith('%') or s.startswith('G04'):
            continue
        m = re.match(r'^G54D(\d+)$', s) or re.match(r'^D(\d+)$', s)
        if m:
            cur_ap = int(m.group(1)); continue
        mg = re.match(r'^G0([123])', s)
        if mg:
            mode = int(mg.group(1)); s = s[3:]
        m = re.match(r'^(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?D0([123])$', s)
        if not m:
            continue
        x = num(m.group(1)) if m.group(1) else cur[0]
        y = num(m.group(2)) if m.group(2) else cur[1]
        i = num(m.group(3)) if m.group(3) else 0.0
        j = num(m.group(4)) if m.group(4) else 0.0
        d = int(m.group(5))
        w = w_of(cur_ap)
        if d == 2:
            cur = (x, y)
        elif d == 1:
            if mode in (2, 3) and (i or j):
                cx, cy = cur[0] + i, cur[1] + j
                r = math.hypot(cur[0] - cx, cur[1] - cy)
                a0 = math.atan2(cur[1] - cy, cur[0] - cx)
                a1 = math.atan2(y - cy, x - cx)
                if mode == 3:
                    while a1 <= a0: a1 += 2 * math.pi
                else:
                    while a1 >= a0: a1 -= 2 * math.pi
                n = max(2, int(abs(a1 - a0) / math.radians(10)))
                px, py = cur
                for k in range(1, n + 1):
                    a = a0 + (a1 - a0) * k / n
                    qx, qy = cx + r * math.cos(a), cy + r * math.sin(a)
                    segs.append(((px, py), (qx, qy), w))
                    px, py = qx, qy
            else:
                segs.append((cur, (x, y), w))
            cur = (x, y)
        elif d == 3:
            shape, vals = ap.get(cur_ap, ('C', [0.1]))
            if shape == 'C':
                flashes.append((x, y, vals[0], vals[0]))
            elif shape == 'R':
                flashes.append((x, y, vals[0], vals[1]))
            elif shape == 'O':
                flashes.append((x, y, vals[0], vals[1]))
            cur = (x, y)
    return segs, flashes


if __name__ == '__main__':
    import sys
    s, f = parse(sys.argv[1])
    print('segments', len(s), 'flashes', len(f))
    xs = [p[0] for seg in s for p in seg[:2]]
    ys = [p[1] for seg in s for p in seg[:2]]
    print('bbox x %.2f..%.2f  y %.2f..%.2f mm' % (min(xs), max(xs), min(ys), max(ys)))
