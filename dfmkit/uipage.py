# -*- coding: utf-8 -*-
"""检测台的页面模板（单文件，内联 CSS/JS，不引任何外部资源）。

占位符用 __X__ 形式整体替换，不用 % / format —— 免得和 CSS 的花括号转义打架。
"""

INDEX = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DFM Agent · 检测台</title>
<style>
:root{
  --bg:#f4f5f3; --card:#fff; --ink:#1c2321; --dim:#69746f; --line:#dfe3e0;
  --board:#0e5138; --fail:#c62b2b; --warn:#b47000;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.6 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.num,code{font-family:ui-monospace,"SF Mono",Consolas,monospace}
.wrap{max-width:860px;margin:0 auto;padding:34px 24px 60px}
header h1{margin:0 0 4px;font-size:21px;font-weight:650;letter-spacing:.2px}
header .sub{color:var(--dim);font-size:13px}
header .sub b{color:var(--ink)}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;margin-top:18px}
#drop{margin-top:20px;padding:38px 20px;text-align:center;border:2px dashed #c8d2cc;border-radius:10px;
  background:#fbfcfb;transition:.15s;cursor:pointer}
#drop:hover{border-color:#9fb3a9;background:#f7faf8}
#drop.over{border-color:var(--board);background:#eef4f0;transform:scale(1.005)}
#drop .ic{width:44px;height:44px;margin:0 auto 10px;opacity:.55}
#drop .t1{font-size:15px;font-weight:600}
#drop .t2{color:var(--dim);font-size:12.5px;margin-top:6px}
#drop .t2 code{background:#eef1ef;padding:1px 5px;border-radius:3px;font-size:11.5px}
.pick{margin-top:14px;display:flex;gap:8px;justify-content:center}
.btn{border:1px solid var(--line);background:#fff;border-radius:6px;padding:7px 14px;font-size:13px;
  cursor:pointer;color:#33403b}
.btn:hover{border-color:#b5c1ba}
.btn.primary{background:var(--board);border-color:var(--board);color:#fff;font-weight:600;padding:10px 22px;font-size:14px}
.btn.primary:disabled{opacity:.45;cursor:not-allowed}
.btn.ghost{background:transparent}
.row{display:flex;gap:14px;flex-wrap:wrap;align-items:flex-end;padding:14px 16px}
.fld{display:flex;flex-direction:column;gap:5px}
.fld label{font-size:11.5px;color:var(--dim)}
.fld select,.fld input{border:1px solid var(--line);border-radius:6px;padding:7px 9px;font-size:13px;
  background:#fff;color:var(--ink);min-width:190px}
.files{max-height:210px;overflow:auto;padding:0 16px 14px}
.files:empty{display:none}
.f{display:flex;align-items:center;gap:10px;padding:6px 0;border-bottom:1px solid #f0f2f0;font-size:12.5px}
.f:last-child{border-bottom:0}
.f .p{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#3d4a45}
.f .s{color:var(--dim);font-size:11.5px}
.f .x{cursor:pointer;color:#a6b1ab;padding:0 4px}
.f .x:hover{color:var(--fail)}
.hint{padding:0 16px 16px;color:var(--dim);font-size:12px}
.hint em{font-style:normal;color:var(--warn)}
#run{display:flex;align-items:center;gap:12px;padding:0 16px 18px}
#msg{font-size:12.5px;color:var(--dim)}
#msg.err{color:var(--fail)}
.mhint{margin:0 16px 12px;padding:8px 11px;font-size:12px;line-height:1.65;color:var(--warn);
  background:#fff7e8;border:1px solid #f0d9a8;border-radius:6px}
.mhint code{background:#f6ecd8;padding:1px 5px;border-radius:3px;font-size:11.5px}
#res{display:none}
.vd{padding:18px 20px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;
  align-items:center;gap:16px;flex-wrap:wrap}
.vd .v{font-size:19px;font-weight:650}
.vd .v.bad{color:var(--fail)} .vd .v.mid{color:var(--warn)} .vd .v.ok{color:var(--board)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:0;border-bottom:1px solid var(--line)}
.stat{padding:12px 16px;border-right:1px solid var(--line)}
.stat:last-child{border-right:0}
.stat .k{font-size:11.5px;color:var(--dim)}
.stat .n{font-size:22px;font-weight:650;font-variant-numeric:tabular-nums}
.stat .n.f{color:var(--fail)} .stat .n.w{color:var(--warn)} .stat .n.b{color:var(--board)}
.tops{padding:6px 16px 14px}
.tops .t{font-size:11.5px;color:var(--dim);padding:8px 0 4px}
.tp{display:flex;gap:9px;align-items:baseline;padding:5px 0;font-size:12.5px;flex-wrap:wrap}
.tp .b{font-size:10.5px;font-weight:700;color:#fff;border-radius:3px;padding:1px 6px;flex:none}
.tp .b.f{background:var(--fail)} .tp .b.w{background:var(--warn)}
.tp .n{color:#3d4a45;flex:none}
.tp .m{color:var(--dim);font-family:ui-monospace,Consolas,monospace;font-size:11.5px;flex:none}
.hintline{flex-basis:100%;margin:3px 0 5px;padding:5px 9px;font-size:11.5px;line-height:1.55;
          color:#41564c;background:#f3f8f5;border-left:2px solid #a8c7b4;border-radius:0 3px 3px 0}
.hintline .fk{font-weight:600;color:#3f7a5c;margin-right:6px}
.notes{padding:0 16px 14px}
.note{font-size:12px;color:var(--warn);padding:3px 0}
footer{color:var(--dim);font-size:11.5px;padding:24px 4px 0;text-align:center}
.sp{width:14px;height:14px;border:2px solid #cfd8d3;border-top-color:var(--board);border-radius:50%;
  animation:sp .8s linear infinite;display:none}
.sp.on{display:inline-block}
@keyframes sp{to{transform:rotate(360deg)}}
</style></head>
<body>
<div class="wrap">
  <header>
    <h1>DFM Agent · 检测台</h1>
    <div class="sub">把板子的导出数据放上来，检查它<b>能不能造出来</b>。与原生 DRC 并联，不替代它。</div>
  </header>

  <div id="drop">
    <svg class="ic" viewBox="0 0 48 48" fill="none" stroke="#0e5138" stroke-width="2.4"
         stroke-linecap="round" stroke-linejoin="round">
      <path d="M24 32V12"/><path d="M16 20l8-8 8 8"/>
      <path d="M8 30v6a4 4 0 004 4h24a4 4 0 004-4v-6"/>
    </svg>
    <div class="t1">把数据拖到这里</div>
    <div class="t2">Gerber 压缩包（任何 EDA 导出的都行）、<code>tools/export.py</code> 导出的那几个文件、整个目录，或者它们的 zip</div>
    <div class="pick">
      <button class="btn" id="bf">选择文件</button>
      <button class="btn" id="bd">选择文件夹</button>
    </div>
    <input type="file" id="if" multiple hidden>
    <input type="file" id="id" webkitdirectory directory multiple hidden>
  </div>

  <div class="card">
    <div class="files" id="list"></div>
    <div class="mhint" id="mh" style="display:none"></div>
    <div class="row">
      <div class="fld"><label>工艺档案</label><select id="prof"></select></div>
      <div class="fld"><label>项目名（可选）</label><input id="name" placeholder="例如 555-BreathLight"></div>
    </div>
    <div class="hint" id="hint">
      最省事的路子：把厂里/EDA 导出的 <b>Gerber 压缩包</b> 直接丢进来，不装 EDA 也能查。<br>
      有嘉立创 EDA 的私有导出时给 <code>board_final.json</code> 更准；<em>再加 drc.json 和 GTO 才有覆盖对照与丝印检查</em>。
    </div>
    <div id="run">
      <button class="btn primary" id="go" disabled>开始检测</button>
      <span class="sp" id="spin"></span><span id="msg"></span>
    </div>
  </div>

  <div class="card" id="res">
    <div class="vd">
      <div><div class="v" id="vtext">—</div><div class="sub" id="vsub" style="color:#69746f;font-size:12.5px"></div></div>
      <a class="btn primary" id="vlink" target="_blank" rel="noopener">打开完整报告 →</a>
    </div>
    <div class="stats">
      <div class="stat"><div class="k">FAIL</div><div class="n f" id="n_f">0</div></div>
      <div class="stat"><div class="k">WARN</div><div class="n w" id="n_w">0</div></div>
      <div class="stat"><div class="k">DRC 盲区</div><div class="n b" id="n_b">0</div></div>
      <div class="stat"><div class="k">原生 DRC</div><div class="n" id="n_d" style="font-size:17px;padding-top:5px">—</div></div>
    </div>
    <div class="notes" id="notes"></div>
    <div class="tops" id="tops"></div>
  </div>

  <footer>
    报告是单个 HTML 文件，可直接归档或转发；本页面只在本机运行，数据不出本机。
  </footer>
</div>
<script>
var PROFILES = __PROFILES__;
var state = [];   // [{file, path}]

function fmt(n){ return n < 1024 ? n + ' B' : (n/1024 < 1024 ? (n/1024).toFixed(1) + ' KB' : (n/1048576).toFixed(1) + ' MB'); }
function base(p){ return p.split('/').pop(); }

function render(){
  var box = document.getElementById('list');
  box.innerHTML = '';
  state.forEach(function(it, i){
    var d = document.createElement('div'); d.className = 'f';
    d.innerHTML = '<span class="p"></span><span class="s"></span><span class="x">移除</span>';
    d.querySelector('.p').textContent = it.path;
    d.querySelector('.s').textContent = fmt(it.file.size);
    d.querySelector('.x').onclick = function(){ state.splice(i,1); render(); };
    box.appendChild(d);
  });
  document.getElementById('go').disabled = state.length === 0 || checkMix();
}

// 一次只查一块板：多个 zip 或 zip 混着别的文件时不放行，并指到命令行的 --many
function checkMix(){
  var box = document.getElementById('mh');
  var zips = state.filter(function(it){ return /\.zip$/i.test(it.path); }).length;
  var html = '';
  if (zips >= 2){
    html = '检测台一次只查<b>一块板</b>：现在有 ' + zips + ' 个 zip，混在一起不会逐块检查。' +
           '请只留一个 zip；多块板批量查用命令行 <code>python run.py --many &lt;目录&gt;</code>' +
           '（每块板单独出报告，另汇总 batch.csv / batch.md）。';
  } else if (zips === 1 && state.length > 1){
    html = '检测台一次只查<b>一块板</b>：zip 请单独上传，不要和其他文件混在一起（其他文件会干扰解包）。' +
           '多块板批量查用 <code>python run.py --many &lt;目录&gt;</code>。';
  }
  box.innerHTML = html;
  box.style.display = html ? 'block' : 'none';
  return !!html;
}

function addFiles(list){
  for (var i = 0; i < list.length; i++){
    var f = list[i];
    var p = f.webkitRelativePath || f.name;
    if (state.some(function(x){ return x.path === p; })) continue;
    state.push({file: f, path: p});
  }
  render();
}

// 拖目录时要递归读
function walk(entry, prefix, done){
  if (entry.isFile){ entry.file(function(f){ f.__rel = prefix + entry.name; done([f]); }); return; }
  var rd = entry.createReader(), out = [];
  function more(){
    rd.readEntries(function(ents){
      if (!ents.length){
        if (!out.length) return done([]);
        var left = out.length;
        out.forEach(function(e){ walk(e, prefix + entry.name + '/', function(fs){ if (--left === 0) done(fs); }); });
        return;
      }
      for (var i = 0; i < ents.length; i++) out.push(ents[i]);
      more();
    });
  }
  more();
}

var drop = document.getElementById('drop');
['dragenter','dragover'].forEach(function(e){
  drop.addEventListener(e, function(ev){ ev.preventDefault(); drop.classList.add('over'); });
});
['dragleave','drop'].forEach(function(e){
  drop.addEventListener(e, function(ev){ ev.preventDefault(); drop.classList.remove('over'); });
});
drop.addEventListener('drop', function(ev){
  var items = ev.dataTransfer.items;
  if (items && items.length && items[0].webkitGetAsEntry){
    var ents = [];
    for (var i = 0; i < items.length; i++){
      var en = items[i].webkitGetAsEntry();
      if (en) ents.push(en);
    }
    if (!ents.length) return;
    var left = ents.length, all = [];
    ents.forEach(function(en){
      walk(en, '', function(fs){
        fs.forEach(function(f){
          var p = f.__rel || f.name;
          if (state.some(function(x){ return x.path === p; })) return;
          state.push({file: f, path: p});
        });
        if (--left === 0){ render(); }
      });
    });
  } else {
    addFiles(ev.dataTransfer.files);
  }
});

document.getElementById('bf').onclick = function(){ document.getElementById('if').click(); };
document.getElementById('bd').onclick = function(){ document.getElementById('id').click(); };
document.getElementById('if').onchange = function(){ addFiles(this.files); this.value = ''; };
document.getElementById('id').onchange = function(){ addFiles(this.files); this.value = ''; };
document.getElementById('drop').onclick = function(ev){
  if (ev.target.closest('.btn')) return;
  document.getElementById('if').click();
};

function msg(t, err){
  var m = document.getElementById('msg');
  m.textContent = t || ''; m.className = err ? 'err' : '';
}

document.getElementById('go').onclick = function(){
  if (checkMix()) return;
  var go = document.getElementById('go');
  go.disabled = true;
  document.getElementById('spin').classList.add('on');
  msg('正在检测…');
  document.getElementById('res').style.display = 'none';

  var fd = new FormData();
  state.forEach(function(it){ fd.append('files', it.file, base(it.path)); });
  fd.append('paths', JSON.stringify(state.map(function(it){ return it.path; })));
  fd.append('profile', document.getElementById('prof').value);
  fd.append('name', document.getElementById('name').value);

  fetch('/api/run', {method: 'POST', body: fd})
    .then(function(r){ return r.json(); })
    .then(function(j){
      document.getElementById('spin').classList.remove('on');
      go.disabled = false;
      if (!j.ok){ msg(j.error || '检测失败', true); return; }
      msg('完成，用时 ' + j.elapsed + 's');
      show(j);
    })
    .catch(function(e){
      document.getElementById('spin').classList.remove('on');
      go.disabled = false;
      // fetch 本身抛 TypeError（浏览器文案就是 "Failed to fetch"）：请求没到服务端，
      // 基本是后台 python app.py 已退出/窗口被关，而不是文件有问题
      if (e && e.name === 'TypeError') {
        msg('连不上本地检测台：后台的 python app.py 可能已退出（黑窗别关）。' +
            '重新双击 start_dfm_console.bat 后刷新本页，再点「开始检测」。', true);
      } else {
        msg('请求失败：' + e, true);
      }
    });
};

function show(j){
  var c = j.counts, box = document.getElementById('res');
  box.style.display = 'block';
  var v = document.getElementById('vtext');
  v.textContent = j.verdict;
  v.className = 'v ' + (c.fail ? 'bad' : (c.warn ? 'mid' : 'ok'));
  // 数据来源要说清楚：Gerber 入口的网络名是几何反推的，用户有权知道自己看的是哪一路
  var src = (j.source === 'gerber') ? ' · 数据来源 Gerber（网络名由几何反推）' : '';
  document.getElementById('vsub').textContent =
    j.project + ' · ' + j.board + ' · 工艺档案 ' + j.profile + src;
  document.getElementById('n_f').textContent = c.fail;
  document.getElementById('n_w').textContent = c.warn;
  document.getElementById('n_b').textContent = j.blind;
  document.getElementById('n_d').textContent = j.drc_total === 0 ? '无违规' : (j.drc_total + ' 条');
  document.getElementById('vlink').href = '/report/' + j.id;

  var nt = document.getElementById('notes');
  nt.innerHTML = '';
  (j.notes || []).forEach(function(s){
    var d = document.createElement('div'); d.className = 'note'; d.textContent = '· ' + s; nt.appendChild(d);
  });

  var tp = document.getElementById('tops');
  tp.innerHTML = '';
  if (j.tops && j.tops.length){
    var h = document.createElement('div'); h.className = 't'; h.textContent = '需要处理的项'; tp.appendChild(h);
    j.tops.forEach(function(t){
      var d = document.createElement('div'); d.className = 'tp';
      d.innerHTML = '<span class="b ' + (t.sev === 'fail' ? 'f' : 'w') + '"></span>' +
                    '<span class="n"></span><span class="m"></span>';
      d.querySelector('.b').textContent = t.sev === 'fail' ? 'FAIL' : 'WARN';
      d.querySelector('.n').textContent = t.title;
      d.querySelector('.m').textContent = (t.measured === null ? '' :
        t.measured.toFixed(3) + ' / ' + t.limit.toFixed(3) + ' mm');
      if (t.hint){
        var f = document.createElement('div'); f.className = 'hintline';
        var k = document.createElement('span'); k.className = 'fk'; k.textContent = '改法';
        var v = document.createElement('span'); v.textContent = t.hint;
        f.appendChild(k); f.appendChild(v); d.appendChild(f);
      }
      tp.appendChild(d);
    });
  }
  box.scrollIntoView({behavior: 'smooth', block: 'nearest'});
}

(function replay(){
  var m = /[?&]id=([^&]+)/.exec(location.search);
  if (!m) return;
  fetch('/api/result/' + encodeURIComponent(m[1]))
    .then(function(r){ return r.json(); })
    .then(function(j){ if (j.ok){ msg('回看上次结果，用时 ' + j.elapsed + 's'); show(j); } })
    .catch(function(){});
})();

(function initProfiles(){
  var sel = document.getElementById('prof');
  // 第一项留空 = 让后台按包里的层数自己挑。四层包用双层档判定会一路误报
  // （最小过孔 0.30 vs 0.20、线宽 0.10 vs 0.09、保桥 0.20 vs 0.10），
  // 所以默认不写死档案。
  var auto = document.createElement('option');
  auto.value = ''; auto.textContent = '自动（按层数挑：有内层用多层档）';
  sel.appendChild(auto);
  PROFILES.forEach(function(p, i){
    var o = document.createElement('option');
    o.value = p.id; o.textContent = p.name + '（' + p.id + '）';
    sel.appendChild(o);
  });
})();
</script>
</body></html>
"""
