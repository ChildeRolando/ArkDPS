// Additional self-owned recipes for capture_demand_engine_bundle. Reuse
// addresses between hits and overwrite the modifier's state on the next hit.
const direct = routes[0];
const dense = JSON.parse(JSON.stringify(direct));
addDense(dense, 20);
function addDense(route, pairs) {
  const hp = route.findIndex(step => step.hook === hookIds.indexOf(13));
  assertion(hp > 0 && route[hp - 1].hook === hookIds.indexOf(3));
  route.splice(hp, 0, ...Array.from({length:pairs}, () => [en(5, [demandBuff,demandMod]), lv(5)]).flat());
}

// Same by-value shield topology as ledger_resource_flow_fixture.applyBlocks.
// 40 nominal, a 10 point shield and a later independent HP write of 30.
const node = f.alloc(), snapshot = f.alloc(), embedded = snapshot.add(0x20);
const assignment = f.modifier(demandSource, demandTarget, 40, 0, 1);
f.write(node, f.blockDamage);
f.write(node.add(0x18), 1);
f.write(node.add(0x19), 0);
f.write(node.add(0x1a), 0);
f.write(snapshot.add(0x10), demandBuff);
for (const mod of [embedded, assignment]) {
  f.write(mod, demandSource);
  f.write(mod.add(0x10), demandTarget);
  f.write(mod.add(0x30), 40n << 32n);
  f.write(mod.add(0x48), 0n);
  f.write(mod.add(0x50), 0n);
  f.write(mod.add(0x60), 0);
  f.write(mod.add(0x68), 1);
  f.write(mod.add(0x70), 0);
}
const resetMain = [w(demandMod.add(0x30),40n<<32n), w(demandMod.add(0x50),0n)];
for (const route of [direct, dense])
  route.find(step => step.hook === 0).writes.push(...resetMain);
const shieldStart = [
  ...resetMain, w(demandTarget.add(0x40),50n<<32n), w(demandMod.add(0x48),0n),
  w(embedded.add(0x30),40n<<32n), w(embedded.add(0x50),0n), w(demandArray.add(0x28),floatBits(10),4)
];
function absorb(mod) {
  return [w(mod.add(0x30),30n<<32n), w(mod.add(0x50),10n<<32n)];
}
const shield = [
  ...formula(), en(0,A,shieldStart), en(3,A), en(5,[demandBuff,demandMod]),
  en(22,[node,demandBB,f.ptr(0),snapshot]),
  en(6,[node,demandBB,assignment,f.ptr(10n<<32n),f.ptr(10n<<32n)]),
  lv(6,0n,[w(demandArray.add(0x28),floatBits(0),4)]),
  lv(22,0n,absorb(embedded)), lv(5,0n,absorb(demandMod)), lv(3), en(13,[demandTarget]),
  lv(13,0n,[w(demandTarget.add(0x40),20n<<32n)]),
  en(1,O,[w(demandMod.add(0x48),-30n<<32n)]), lv(1), lv(0)
];
// Poison exactly one source identity at entry, restore it before the next
// edge. A late dereference would see only 301 and silently accept that hit.
const conflict = JSON.parse(JSON.stringify(direct));
const apply = conflict.findIndex(step => step.hook === 0);
conflict[apply].writes.push(w(demandMod.add(8),302n,4));
conflict[apply+1].writes.push(w(demandMod.add(8),301n,4));
const destroy = [en(23,[f.controller],[w(f.controller.add(0x228),3,4)]), lv(23)];
routes.splice(0, routes.length, direct, dense, shield, conflict, destroy);
