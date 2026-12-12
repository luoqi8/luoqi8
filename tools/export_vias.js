// 导出过孔孔径与焊盘直径。→ vias_detail.json
// 过孔焊环 = (diameter - holeDiameter) / 2，两个字段必须一起取。
// 注意 board_final.vias 里的 d 是 diameter，可与本文件交叉校验。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
// 前置 wait_ready.js 已保证工程就绪；这里拿 PCB 并等画布渲染完
const _l = await eda.dmt_Pcb.getAllPcbsInfo();
const _pcbs = _l && _l.value ? _l.value : _l;
const _pcb = (A.pcbUuid && _pcbs.filter(p => p.uuid === A.pcbUuid)[0]) || _pcbs[0];
if (!_pcb) throw new Error('工程里没有 PCB（确认 wait_ready.js 已成功）');
const _tab = await eda.dmt_EditorControl.openDocument(_pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(_tab, 90000);

const vs = await eda.pcb_PrimitiveVia.getAll();
// 单位统一为 mil（PCB 编辑器内部单位）；4.1.x 的字段名是 holeDiameter / diameter
return vs.map(v => ({ net: v.net, x: v.x, y: v.y, hole: v.holeDiameter, d: v.diameter }));
