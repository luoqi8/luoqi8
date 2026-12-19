# -*- coding: utf-8 -*-
"""一条命令把本仓库推到 GitHub 公开仓库，并回填文档里的 URL 占位。

用法（token 需 classic PAT 的 `repo` 权限，或 fine-grained PAT 的
Administration: Read and write + Contents: Read and write）：

    set GITHUB_TOKEN=ghp_xxx
    python tools/publish_github.py --repo <你的用户名>/<仓库名>

    # 仓库已经自己推好，只想回填 URL：
    python tools/publish_github.py --repo <owner>/<repo> --fill-only
    python tools/publish_github.py --url https://github.com/<owner>/<repo> --fill-only

做的事：
  1. 校验 token（GET /user），确认仓库存在；不存在则在你的账号下建公开仓库
  2. 若仓库是私有的，改成公开（评审要能直接打开；除非传 --private）
  3. git push（token 只在内存里，不写进 .git/config，也不落到命令行历史）
  4. 回填 docs/proposal.md → README 首屏 → ACCEPTANCE.md（开源交付 ✅）
  5. 自动提交这次回填并再推一次（--no-commit 可关）

只依赖标准库 + 本机 git；网络需走代理时和 git 用同一套 HTTPS_PROXY。
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = 'https://api.github.com'
UA = 'dfm-agent-publish'
DESC = 'DFM Agent —— 给嘉立创 EDA 补上「能不能造出来」这一层检查（26 条工艺规则 × 原生 DRC 并联）'
FILES = ('README.md', 'ACCEPTANCE.md', os.path.join('docs', 'proposal.md'))


def say(msg=''):
    print(msg, flush=True)


def die(msg, code=1):
    say('\n[失败] ' + msg)
    sys.exit(code)


# ---------- GitHub API ----------

def api(method, path, token, body=None, raw=False):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header('Authorization', 'Bearer ' + token)
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('User-Agent', UA)
    req.add_header('X-GitHub-Api-Version', '2022-11-28')
    if data is not None:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode('utf-8', 'replace')
            return r.status, (text if raw else json.loads(text or '{}'))
    except urllib.error.HTTPError as e:
        text = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, {'message': text[:300]}
    except urllib.error.URLError as e:
        die('连不上 api.github.com：%s\n  若本机走代理，请先设 HTTPS_PROXY / HTTP_PROXY 再重试。' % e.reason)


def create_repo(token, login, name, private):
    body = {'name': name, 'private': bool(private), 'description': DESC,
            'has_issues': True, 'has_wiki': False, 'auto_init': False}
    code, res = api('POST', '/user/repos', token, body)
    if code == 201:
        return res
    if code == 422 and 'already exists' in json.dumps(res, ensure_ascii=False).lower():
        code, res = api('GET', '/repos/%s/%s' % (login, name), token)
        if code == 200:
            return res
    die('创建仓库失败（HTTP %s）：%s' % (code, res.get('message') or res))


# ---------- 回填文档 ----------

def fill_urls(root, url):
    """把占位符换成真实仓库 URL。幂等：已回填过则原样跳过。返回改动过的文件。"""
    changed = []

    # 1) docs/proposal.md：立项表里的占位
    p = os.path.join(root, 'docs', 'proposal.md')
    if os.path.exists(p):
        s = open(p, encoding='utf-8').read()
        if '【GitHub URL】' in s:
            s = s.replace('【GitHub URL】', url)
            open(p, 'w', encoding='utf-8', newline='\n').write(s)
            changed.append(os.path.relpath(p, root))

    # 2) README.md：标题下的赛事行后补一行仓库地址
    p = os.path.join(root, 'README.md')
    if os.path.exists(p):
        s = open(p, encoding='utf-8').read()
        if url not in s:
            tag = '> `#嘉立创EDA AI生态热身赛` · AI Agent 赛道'
            if tag in s:
                s = s.replace(tag, tag + '\n>\n> 开源仓库：' + url, 1)
            else:
                s = s.replace('\n', '\n\n> 开源仓库：' + url + '\n', 1)
            open(p, 'w', encoding='utf-8', newline='\n').write(s)
            changed.append('README.md')

    # 3) ACCEPTANCE.md：开源交付那一行
    p = os.path.join(root, 'ACCEPTANCE.md')
    if os.path.exists(p):
        s = open(p, encoding='utf-8').read()
        row = '| 开源交付：GitHub 公开仓库 | 公开仓库：%s（代码 + 16 套回归 + 44 板验证数据/脚本） | ✅ |' % url
        new, n = re.subn(r'^\| 开源交付：GitHub 公开仓库 \|.*\|\s*(?:⬜|✅)\s*\|$', row, s, flags=re.M)
        if n and new != s:
            open(p, 'w', encoding='utf-8', newline='\n').write(new)
            changed.append('ACCEPTANCE.md')

    return changed


# ---------- git ----------

def git(args, env_extra=None, ok_codes=(0,), quiet=False):
    env = dict(os.environ)
    env['GIT_TERMINAL_PROMPT'] = '0'
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(['git'] + args, cwd=ROOT, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.decode('utf-8', 'replace').strip()
    if p.returncode not in ok_codes:
        if not quiet:
            say(out)
        die('git %s 失败（退出码 %d）' % (args[0], p.returncode))
    return out


def push_with_token(url, branch, token):
    """token 以 http.extraheader 传，不写进 .git/config / remote URL。"""
    basic = base64.b64encode(('x-access-token:' + token).encode()).decode()
    out = git(['-c', 'credential.helper=',
               '-c', 'http.https://github.com/.extraheader=AUTHORIZATION: basic ' + basic,
               'push', '-u', 'origin', 'HEAD:refs/heads/' + branch])
    # 清理可能出现的 token 片段（理论上不会出现，稳妥起见）
    if token in out:
        out = out.replace(token, '***')
    return out


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

    ap = argparse.ArgumentParser(description='推送到 GitHub 公开仓库并回填文档 URL')
    ap.add_argument('--repo', help='owner/name（owner 一般是你的 GitHub 用户名）')
    ap.add_argument('--url', help='仅 --fill-only 用：已知仓库地址')
    ap.add_argument('--token', default=os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN'),
                    help='GitHub token；默认读 GITHUB_TOKEN / GH_TOKEN')
    ap.add_argument('--private', action='store_true', help='建私有仓库（不推荐，评审打不开）')
    ap.add_argument('--fill-only', action='store_true', help='不推送，只回填文档 URL')
    ap.add_argument('--no-commit', action='store_true', help='回填后不自动提交')
    a = ap.parse_args(argv)

    if not a.repo and not a.url:
        die('请给出 --repo owner/name（或 --fill-only 时给 --url）')

    if a.fill_only:
        url = a.url or ('https://github.com/' + a.repo)
        ch = fill_urls(ROOT, url)
        say('回填 %s：%s' % (url, '、'.join(ch) if ch else '无改动（已回填过）'))
        return 0

    if not a.token:
        die('缺少 token：设置环境变量 GITHUB_TOKEN 后再运行（classic PAT 勾 repo；或 fine-grained 给 Administration + Contents 读写）。\n'
            '  Windows:  set GITHUB_TOKEN=ghp_xxx\n'
            '  bash:     export GITHUB_TOKEN=ghp_xxx')
    if not a.repo or '/' not in a.repo:
        die('--repo 需要写成 owner/name，例如 yourname/dfm-agent')

    # 工作区必须干净：脏着推会把半成品推上去
    st = git(['status', '--porcelain'])
    if st:
        die('工作区还有未提交改动，先 commit 再推：\n' + st)

    code, me = api('GET', '/user', a.token)
    if code != 200:
        die('token 校验失败（HTTP %s）：%s' % (code, me.get('message') or me))
    login = me.get('login')
    say('token 属于：%s' % login)

    owner, name = a.repo.split('/', 1)
    code, repo = api('GET', '/repos/%s/%s' % (owner, name), a.token)
    created = False
    if code == 404:
        if owner.lower() != login.lower():
            die('仓库 %s 不存在，且不属于 token 账号 %s —— 请先到 GitHub 上建好（或把 owner 改成 %s）'
                % (a.repo, login, login))
        repo = create_repo(a.token, login, name, a.private)
        created = True
        say('已创建仓库：%s' % repo['html_url'])
    elif code != 200:
        die('查询仓库失败（HTTP %s）：%s' % (code, repo.get('message') or repo))

    if repo.get('private') and not a.private:
        code, repo = api('PATCH', '/repos/%s/%s' % (owner, name), a.token, {'private': False})
        if code != 200:
            die('仓库当前是私有的，改成公开失败（HTTP %s）：%s\n  请手动到 Settings → 改成 Public 后重跑。'
                % (code, repo.get('message') or repo))
        say('仓库原为私有，已改为公开')

    url = repo['html_url']
    branch = git(['symbolic-ref', '--short', 'HEAD']) or 'master'

    # remote：只设干净 URL，不带 token
    # 注意：git() 把 stderr 并进 stdout，探测不能靠输出是否为空，先列 remote 名
    cur = ''
    if 'origin' in git(['remote']).split():
        cur = git(['remote', 'get-url', 'origin'])
    clone = 'https://github.com/%s/%s.git' % (owner, name)
    if cur:
        if cur != clone:
            git(['remote', 'set-url', 'origin', clone])
            say('origin 已改为 %s' % clone)
    else:
        git(['remote', 'add', 'origin', clone])
        say('已添加 origin → %s' % clone)

    say('推送 %s → %s（%s）…' % (branch, a.repo, '新建' if created else '已有'))
    out = push_with_token(clone, branch, a.token)
    for line in out.splitlines()[-6:]:
        say('  ' + line)

    code, repo = api('GET', '/repos/%s/%s' % (owner, name), a.token)
    if code == 200 and repo.get('private'):
        say('[提醒] 仓库仍是私有的，评审点不开；请到 Settings 改 Public。')

    ch = fill_urls(ROOT, url)
    say('回填文档：%s' % ('、'.join(ch) if ch else '无改动'))
    if ch and not a.no_commit:
        git(['add', '--'] + ch)
        git(['-c', 'user.name=dfm-agent', '-c', 'user.email=dfm-agent@local',
             'commit', '-m', 'docs: 回填公开仓库 URL'])
        say('已提交回填改动，再推一次 …')
        out = push_with_token(clone, branch, a.token)
        say('  ' + out.splitlines()[-1])
    elif ch:
        say('回填改动还没提交：git add %s && git commit -m "docs: 回填公开仓库 URL" && git push' % ' '.join(ch))

    say('\n完成：%s' % url)
    say('可以打开确认：%s（公开仓库、README 能直接看到）' % url)
    say('剩余作者项：录演示视频（docs/video.md）、填 docs/proposal.md 里的姓名/联系方式。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
