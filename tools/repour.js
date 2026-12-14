// 让铺铜按当前焊盘/过孔尺寸重算一遍。改完孔再跑 DRC 之前必须做这一步：
// POURED 里的挖孔（anti-pad）是按旧焊盘算出来的缓存，不重铺就会把
// "铜到过孔的边距"报小 —— 这类违规不是设计错了，是铺铜没跟上。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
const _l = await eda.dmt_Pcb.getAllPcbsInfo();
const _pcbs = _l && _l.value ? _l.value : _l;
const _pcb = (A.pcbUuid && _pcbs.filter(p => p.uuid === A.pcbUuid)[0]) || _pcbs[0];
if (!_pcb) throw new Error('工程里没有 PCB');
const _tab = await eda.dmt_EditorControl.openDocument(_pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(_tab, 90000);

const r = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
await new Promise(res => setTimeout(res, 1500));   // 重铺是异步的，给它落盘时间
return { pcb: _pcb.name, repoured: (r && r.value !== undefined) ? r.value : r };
