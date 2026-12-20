// 导出板级几何：焊盘 / 器件 / 走线 / 过孔 / 板框。→ board_final.json
// 用法见 tools/README.md；本文件由 lceda-pro 命令行会话桥（invoke --code-file）送进编辑器扩展命令空间执行，返回值即 JSON。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
// 前置 wait_ready.js 已保证工程就绪；这里拿 PCB 并等画布渲染完
const _l = await eda.dmt_Pcb.getAllPcbsInfo();
const _pcbs = _l && _l.value ? _l.value : _l;
const _pcb = (A.pcbUuid && _pcbs.filter(p => p.uuid === A.pcbUuid)[0]) || _pcbs[0];
if (!_pcb) throw new Error('工程里没有 PCB（确认 wait_ready.js 已成功）');
const _tab = await eda.dmt_EditorControl.openDocument(_pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(_tab, 90000);

const comps = await eda.pcb_PrimitiveComponent.getAll();
const pads = [];
const compInfo = [];
for (const c of comps) {
  compInfo.push({ d: c.designator, x: c.x, y: c.y, r: c.rotation, layer: c.layer });
  const pins = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(c.primitiveId);
  for (const p of pins) {
    pads.push({
      d: c.designator, num: p.padNumber, net: p.net || '', layer: p.layer,
      x: p.x, y: p.y, rot: p.rotation, pad: p.pad, hole: p.hole
    });
  }
}

const lines = (await eda.pcb_PrimitiveLine.getAll()).map(l => ({
  net: l.net, layer: l.layer, w: l.lineWidth,
  x1: l.startX, y1: l.startY, x2: l.endX, y2: l.endY
}));

// 过孔带 holeDiameter，缺它就算不出焊环
const vias = (await eda.pcb_PrimitiveVia.getAll()).map(v => ({
  net: v.net, x: v.x, y: v.y, hole: v.holeDiameter, d: v.diameter
}));

const outline = (await eda.pcb_PrimitivePolyline.getAll()).map(p => p.polygon);

return { pcb: { uuid: _pcb.uuid, name: _pcb.name, board: _pcb.parentBoardName },
         pads, comps: compInfo, lines, vias, outline };
