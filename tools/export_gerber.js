// 导出 Gerber 压缩包。→ <out>/Gerber.zip
// 丝印层只能从 Gerber 取：pcb_PrimitiveLine 不接受非铜层，pcb_PrimitiveText 也不在公开 API 里。
// 所以压焊盘检查必须走这条导出路径。
const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
// 前置 wait_ready.js 已保证工程就绪；这里拿 PCB 并等画布渲染完
const _l = await eda.dmt_Pcb.getAllPcbsInfo();
const _pcbs = _l && _l.value ? _l.value : _l;
const _pcb = (A.pcbUuid && _pcbs.filter(p => p.uuid === A.pcbUuid)[0]) || _pcbs[0];
if (!_pcb) throw new Error('工程里没有 PCB（确认 wait_ready.js 已成功）');
const _tab = await eda.dmt_EditorControl.openDocument(_pcb.uuid);
await eda.dmt_EditorControl.waitForDocumentReady(_tab, 90000);

const OUT = A.out;
if (!OUT) throw new Error('需要 args.out：一个以 / 结尾的绝对目录');
if (!/\/$/.test(OUT)) throw new Error('args.out 必须以 / 结尾');
await eda.sys_FileSystem.createDirectoryInFileSystem(OUT);

// 文件名带工程名，便于追溯；格式参数固定 4.6 + mm，与 dfmkit.gparse 的解析假设一致
const file = await eda.pcb_ManufactureData.getGerberFile(
  (A.zipName || 'Gerber'), false, 'mm', { integerNumber: 4, decimalNumber: 6 });
if (!file) throw new Error('getGerberFile 返回空');
const ok = await eda.sys_FileSystem.saveFileToFileSystem(OUT + 'Gerber.zip', file);

return { pcb: _pcb.name, written: !!ok, size: file.size || 0, path: OUT + 'Gerber.zip' };
