// 触发原生 DRC 并导出完整违规列表。→ drc.json
// checkDetailed() 是异步的，必须等它跑完再取结果，否则拿到的是上一轮缓存。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
// 前置 wait_ready.js 已保证工程就绪；这里拿 PCB 并等画布渲染完
const _l = await eda.dmt_Pcb.getAllPcbsInfo();
const _pcbs = _l && _l.value ? _l.value : _l;
const _pcb = (A.pcbUuid && _pcbs.filter(p => p.uuid === A.pcbUuid)[0]) || _pcbs[0];
if (!_pcb) throw new Error('工程里没有 PCB（确认 wait_ready.js 已成功）');
const _tab = await eda.dmt_EditorControl.openDocument(_pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(_tab, 90000);

await eda.pcb_Drc.checkDetailed();
await new Promise(r => setTimeout(r, 900));   // 给检查引擎留时间落结果

const r = await eda.pcb_Drc.getDrcResult();
return {
  pcb: _pcb.name,
  state: r.state,
  totalCount: r.totalCount,
  violations: (r.violations || []).map(v => ({
    ruleName: v.ruleName,
    errorType: v.errorType,
    layerIds: v.layerIds,
    position: v.position,
    obj1: v.obj1,
    obj2: v.obj2,
    obj1Type: v.obj1Type,
    obj2Type: v.obj2Type,
    minDistance: v.minDistance,
    clearance: v.clearance,
    globalIndex: v.globalIndex
  }))
};
