# -*- coding: utf-8 -*-
"""本地检测台：浏览器里拖文件进来 → 点检测 → 出报告。

    python app.py                 # 起在 http://127.0.0.1:8000 并自动打开
    python app.py --port 8080 --no-open

只用标准库（http.server），不引 Flask/FastAPI。数据不出本机。
上传的东西落在 .uws/runs/<id>/，可以随时整个删掉。
"""
import argparse, json, os, re, sys, threading, time, traceback, webbrowser, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from dfmkit import profiles, render, uipage
from dfmkit.pipeline import analyse, locate, verdict

WORKDIR = os.path.join(ROOT, '.uws')
MAX_BODY = 64 * 1024 * 1024          # 单次上传上限 64 MB
KEEP_RUNS = 30                       # 最多保留多少次检测产物


# ---------- 上传解析 ----------

def parse_multipart(body, boundary):
    """极简 multipart 解析：只取 name / filename / 内容，够用就行。"""
    out = []
    sep = b'--' + boundary
    for seg in body.split(sep)[1:]:
        if seg.startswith(b'--'):        # 结束标记
            break
        if seg.startswith(b'\r\n'):
            seg = seg[2:]
        head, sep2, data = seg.partition(b'\r\n\r\n')
        if not sep2:
            continue
        if data.endswith(b'\r\n'):
            data = data[:-2]
        m = re.search(rb'name="([^"]*)"', head)
        fn = re.search(rb'filename="([^"]*)"', head)
        out.append((m.group(1).decode('utf-8', 'replace') if m else '',
                    fn.group(1).decode('utf-8', 'replace') if fn else None,
                    data))
    return out


def safe_rel(p):
    """只保留相对路径的安全段：挡掉 ../、绝对路径、盘符。"""
    p = unquote(p or '').replace('\\', '/')
    segs = [s for s in p.split('/') if s and s not in ('.', '..')]
    segs = [s for s in segs if not s.startswith('~') and ':' not in s][-4:]
    return os.path.join(*segs) if segs else ''


def _upload_name(files):
    """没填项目名时默认取上传的文件名：单文件取去扩展名的文件名，多文件取共同顶层目录。"""
    rels = [(p or '').replace('\\', '/') for p, _ in files if p]
    if not rels:
        return ''
    if len(rels) == 1:
        base = os.path.basename(rels[0])
        return os.path.splitext(base)[0] or base
    tops = sorted(set(p.split('/')[0] for p in rels))
    if len(tops) == 1 and all('/' in p for p in rels):
        return tops[0]
    base = os.path.basename(rels[0])
    return os.path.splitext(base)[0] or base


# ---------- 检测 ----------

def run_check(run_dir, files, profile, name):
    """files: [(相对路径, bytes)]。返回给前端的字典。"""
    t0 = time.time()
    for rel, data in files:
        dst = os.path.join(run_dir, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, 'wb') as f:
            f.write(data)

    # 单个 zip 就地解包（带 zip-slip 防护）
    if len(files) == 1 and files[0][1][:4] == b'PK\x03\x04':
        zpath = os.path.join(run_dir, files[0][0])
        raw_dir = os.path.join(run_dir, '_unzip')
        with zipfile.ZipFile(zpath) as z:
            for n in z.namelist():
                rel = safe_rel(n)
                if not rel or n.endswith('/'):
                    continue
                dst = os.path.join(raw_dir, rel)
                if not os.path.abspath(dst).startswith(os.path.abspath(raw_dir)):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, 'wb') as f:
                    f.write(z.read(n))
        os.remove(zpath)

    gdir, drc_p, silk_p, notes = locate(run_dir)
    proj = (name or '').strip() or _upload_name(files) or os.path.basename(gdir.rstrip('\\/')) or 'upload'
    rep, data = analyse(gdir, drc_p, silk_p, proj, profile, notes=notes)

    # 档案可能被自动换掉（四层包 → 多层档），显示要用解析后的那个
    profile = (rep.meta.get('profile') or {}).get('id') or profile
    command = '上传目录 %s · 档案 %s' % (proj, profile)
    html = render.html(rep, data, silk_name=os.path.basename(silk_p) if silk_p else None,
                       command=command)
    with open(os.path.join(run_dir, 'report.html'), 'w', encoding='utf-8') as f:
        f.write(html)
    with open(os.path.join(run_dir, 'report.json'), 'w', encoding='utf-8') as f:
        json.dump(rep.to_dict(), f, ensure_ascii=False, indent=1)

    c = rep.counts()
    cov = rep.coverage()
    blind = len([x for x in rep.by(source='dfm') if not x.covered_by and x.severity in ('fail', 'warn')])
    tops = [{'sev': x.severity, 'title': x.title,
             'measured': None if x.measured is None else round(x.measured, 3),
             'limit': None if x.limit is None else round(x.limit, 3),
             'hint': x.hint}
            for x in (rep.by(severity='fail') + rep.by(severity='warn'))][:8]
    payload = {
        'ok': True, 'id': os.path.basename(run_dir),
        'project': rep.project, 'board': rep.board, 'profile': profile,
        'verdict': verdict(rep), 'counts': {'fail': c['fail'], 'warn': c['warn']},
        'blind': blind, 'both': cov['both'],
        'source': rep.meta.get('source', 'eda'),
        'drc_total': (rep.meta.get('drc') or {}).get('total', 0) or 0,
        'notes': rep.meta.get('notes') or notes, 'tops': tops,
        'elapsed': round(time.time() - t0, 2),
    }
    with open(os.path.join(run_dir, 'result.json'), 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return payload


def prune_runs(keep=KEEP_RUNS):
    runs = os.path.join(WORKDIR, 'runs')
    if not os.path.isdir(runs):
        return
    ds = sorted((os.path.join(runs, d) for d in os.listdir(runs)), key=os.path.getmtime)
    for d in ds[:-keep]:
        for root, _, fs in os.walk(d, topdown=False):
            for f in fs:
                try:
                    os.remove(os.path.join(root, f))
                except OSError:
                    pass
            try:
                os.rmdir(root)
            except OSError:
                pass


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = 'dfm-agent'

    def log_message(self, fmt, *args):
        sys.stdout.write('  %s %s\n' % (self.command, self.path))

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        path = self.path.split('?')[0]
        if path in ('/', '/index.html'):
            plist = [{'id': pid, 'name': profiles.load(pid)[0].get('name')}
                     for pid in profiles.list_ids()]
            html = uipage.INDEX.replace('__PROFILES__', json.dumps(plist, ensure_ascii=False))
            return self._send(200, html, 'text/html; charset=utf-8')

        if path.startswith('/report/'):
            rid = safe_rel(path[len('/report/'):])
            f = os.path.join(WORKDIR, 'runs', rid, 'report.html')
            if not os.path.exists(f):
                return self._send(404, '报告不存在或已被清理', 'text/plain; charset=utf-8')
            with open(f, encoding='utf-8') as fh:
                return self._send(200, fh.read(), 'text/html; charset=utf-8')

        if path.startswith('/api/result/'):
            rid = safe_rel(path[len('/api/result/'):])
            f = os.path.join(WORKDIR, 'runs', rid, 'result.json')
            if not os.path.exists(f):
                return self._json(404, {'ok': False, 'error': '结果不存在或已被清理'})
            with open(f, encoding='utf-8') as fh:
                return self._send(200, fh.read())

        if path == '/api/profiles':
            return self._json(200, [{'id': pid, 'name': profiles.load(pid)[0].get('name')}
                                    for pid in profiles.list_ids()])
        return self._send(404, 'not found', 'text/plain; charset=utf-8')

    def do_POST(self):
        if self.path.split('?')[0] != '/api/run':
            return self._send(404, 'not found', 'text/plain; charset=utf-8')
        try:
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0:
                return self._json(400, {'ok': False, 'error': '空请求'})
            if n > MAX_BODY:
                return self._json(413, {'ok': False, 'error': '文件太大（上限 64 MB）'})
            body = self.rfile.read(n)

            ctype = self.headers.get('Content-Type', '')
            m = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', ctype)
            if not m:
                return self._json(400, {'ok': False, 'error': '不是 multipart 请求'})
            boundary = (m.group(1) or m.group(2)).strip().encode()

            files, fields = [], {}
            for nm, fn, data in parse_multipart(body, boundary):
                if fn is not None:
                    files.append([fn, data, nm])
                else:
                    fields[nm] = data.decode('utf-8', 'replace')
            if not files:
                return self._json(400, {'ok': False, 'error': '没有收到文件'})

            try:
                paths = json.loads(fields.get('paths') or '[]')
            except ValueError:
                paths = []
            pairs = []
            for i, (fn, data, _) in enumerate(files):
                rel = safe_rel(paths[i] if i < len(paths) else fn)
                if rel:
                    pairs.append((rel, data))

            run_id = time.strftime('%m%d-%H%M%S') + '-%04x' % (int.from_bytes(os.urandom(2), 'big'))
            run_dir = os.path.join(WORKDIR, 'runs', run_id)
            os.makedirs(run_dir, exist_ok=True)

            prof = (fields.get('profile') or '').strip()
            if prof in ('auto', '自动'):
                prof = ''                 # 旧页面/脚本传 auto：按"未指定"处理，由层数自动挑
            res = run_check(run_dir, pairs, prof or None,
                            fields.get('name') or '')
            prune_runs()
            return self._json(200, res)
        except SystemExit as e:
            # profiles.load 找不到档案时抛 SystemExit；它不是 Exception，
            # 不接住会直接断掉连接，浏览器只看到 "TypeError: Failed to fetch"
            return self._json(400, {'ok': False, 'error': str(e) or '参数不被接受'})
        except ValueError as e:
            return self._json(400, {'ok': False, 'error': str(e)})
        except Exception as e:
            traceback.print_exc()
            return self._json(500, {'ok': False, 'error': '%s: %s' % (type(e).__name__, e)})


def main(argv=None):
    ap = argparse.ArgumentParser(description='DFM Agent 本地检测台')
    ap.add_argument('--port', type=int, default=8000)
    ap.add_argument('--host', default='127.0.0.1', help='默认只监听本机')
    ap.add_argument('--no-open', action='store_true', help='不自动打开浏览器')
    a = ap.parse_args(argv)

    os.makedirs(os.path.join(WORKDIR, 'runs'), exist_ok=True)
    prune_runs()

    httpd = ThreadingHTTPServer((a.host, a.port), Handler)
    url = 'http://%s:%d' % (a.host, a.port)
    print('检测台已启动：%s' % url)
    print('上传文件落在 %s（可随时删除）' % WORKDIR)
    print('Ctrl+C 退出')

    if not a.no_open:
        threading.Thread(target=lambda: (time.sleep(0.6), webbrowser.open(url)), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止')
    finally:
        httpd.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
