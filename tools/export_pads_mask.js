// 导出焊盘阻焊/钢网开窗扩展 + 位号。→ mask_pads.json
// 阻焊桥检查需要 exp.topSolderMask，board_final 里没有这个字段。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
// 前置 wait_ready.js 已保证工程就绪；这里拿 PCB 并等画布渲染完
const _l = await eda.dmt_Pcb.getAllPcbsInfo();
const _pcbs = _l && _l.value ? _l.value : _l;
const _pcb = (A.pcbUuid && _pcbs.filter(p => p.uuid === A.pcbUuid)[0]) || _pcbs[0];
if (!_pcb) throw new Error('工程里没有 PCB（确认 wait_ready.js 已成功）');
const _tab = await eda.dmt_EditorControl.openDocument(_pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(_tab, 90000);

// 焊盘自己不带位号，只能从器件的引脚反查
const dz = {};
for (const c of await eda.pcb_PrimitiveComponent.getAll()) {
  const pins = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
  for (const p of pins) dz[p.primitiveId] = c.designator;
}

return (await eda.pcb_PrimitivePad.getAll()).map(p => ({
  id: p.primitiveId,
  d: dz[p.primitiveId] || '',
  num: p.padNumber,
  layer: p.layer,
  x: p.x, y: p.y, rot: p.rotation,
  pad: p.pad,
  hole: p.hole,
  net: p.net || '',
  metal: p.metallization,
  // 可能是 null（跟随全局设置），也可能是 { topSolderMask: 2, ... }（mil）
  exp: (p.solderMaskAndPasteMaskExpansion && typeof p.solderMaskAndPasteMaskExpansion === 'object')
        ? p.solderMaskAndPasteMaskExpansion : null
}));
