// 等工程真正就绪，并返回 PCB 列表。→ 驱动脚本的第一步
// 刚 open 出来的会话里工程是 notLoaded，此时 getAllPcbsInfo() 返回 undefined，
// 直接读图元会得到空数组。所以必须先轮询到就绪。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
const limit = A.timeoutMs || 120000;
const t0 = Date.now();
let state = null;
while (Date.now() - t0 < limit) {
  try { state = await eda.dmt_Project.getReadyState(); } catch (e) { state = 'ERR'; }
  try {
    const l = await eda.dmt_Pcb.getAllPcbsInfo();
    const arr = l && l.value ? l.value : l;
    if (Array.isArray(arr) && arr.length) {
      return { ready: true, state, waitedMs: Date.now() - t0, pcbs: arr };
    }
  } catch (e) { /* 工程还没加载完，接口会抛 */ }
  await new Promise(r => setTimeout(r, 800));
}
return { ready: false, state, waitedMs: Date.now() - t0, pcbs: [] };
