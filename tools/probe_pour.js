// 探测 EDA 扩展 API：列出与铺铜/重建相关的可用方法。只读，不改任何东西。
const keys = Object.keys(eda).sort();
const out = { namespaces: keys, hits: {} };
for (const k of keys) {
  if (!/^pcb_|dmt_/.test(k)) continue;
  const ns = eda[k];
  if (!ns || typeof ns !== 'object') continue;
  const fns = [];
  let proto = ns;
  for (const p of Object.getOwnPropertyNames(ns)) {
    if (typeof ns[p] === 'function') fns.push(p);
  }
  const hit = fns.filter(f => /pour|rebuild|refresh|rebuildpour|reexecut|resetall/i.test(f));
  if (hit.length) out.hits[k] = hit;
  if (/pour/i.test(k)) out['NS_' + k] = fns;
}
// 铺铜对象命名空间里全量列一遍方法名，便于找“重算/重建”
for (const k of keys) {
  if (!/pour/i.test(k)) continue;
  const ns = eda[k];
  try {
    out['ALL_' + k] = Object.getOwnPropertyNames(Object.getPrototypeOf(ns) || ns)
      .concat(Object.getOwnPropertyNames(ns)).filter(f => typeof ns[f] === 'function');
  } catch (e) { /* 忽略 */ }
}
return out;
