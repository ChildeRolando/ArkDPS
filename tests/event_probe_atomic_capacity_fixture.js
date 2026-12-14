'use strict';

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {harness} = require('./event_probe_atomic_ledger_fixture.js');
const {install} = require('./interleaved_parent_owned_callbacks.js');

const fixed = value => BigInt(Math.round(value * 4294967296));
const ROOT_HP = 144.70000061322935;

function publication(f, mark) {
    const script = fs.readFileSync(
        path.join(__dirname, '..', 'native_pc', 'native_event_runtime', 'publication.js'), 'utf8');
    vm.runInContext(script + '\n__arkdpsPublicationJournal.bindStore(eventStore.view());', f.context);
    f.context.capacityMark = mark;
    function compareReads() {
        const journal = __arkdpsPublicationJournal;
        const published = journal.publish({
            version: 1, edge: 'leave', ticket: '1',
            activity_begin: '2', activity_end: '3', closed_after: true, active_after: 0,
        }, __arkdpsSnapshotPublication(capacityMark));
        const read = {
            operation: 'read', publication_token: published.native_publication.token,
            after: 0, through: capacityMark.sequence,
        };
        const first = journal.read(read, through => eventStore.served(through));
        const second = journal.read(read, through => eventStore.served(through));
        const canonical = JSON.stringify(first.events) === JSON.stringify(eventStore.events);
        const stable = JSON.stringify(first) === JSON.stringify(second);
        const ack = journal.ack(capacityMark.sequence, through => eventStore.ack(through));
        return {
            canonical, stable, acknowledged: ack.acknowledged,
            retainedEvents: eventStore.events.length, retainedContext: eventStore.contexts.length,
        };
    }
    return vm.runInContext('(' + compareReads.toString() + ')()', f.context);
}

// Reconstruct the live LS-4 call shape without live game memory. The outer
// modifier owns a lethal write and fans out before it leaves. A child can
// supply its own HP write, but never another target's root-close observation.
function splash({targetCount, nativePcLayout, owned = false, main = true, hitsPerChild = 3}) {
    const {f, source, enemy} = harness({main, nativePcLayout});
    if (!owned) {
        f.write(f.level.add(0x18), f.text('Obt/Weekly/level_weekly_killcost_4'));
        f.mark();
    }
    const targets = Array.from({length: targetCount}, (_, index) => {
        const target = enemy('enemy_capacity_fixture', 1000 + index);
        f.write(target.add(0x40), fixed(index === 0 ? ROOT_HP : hitsPerChild));
        return target;
    });
    const held = owned ? install(f, [source, ...targets], {hpWriters: true, finishWitnesses: true}) : null;
    const apply = f.callback('ApplyModifier', f.entity);
    const hp = f.callback('SetHpInternal', f.entity);
    const finish = f.callback('OnFinish', f.enemyClass);
    const open = (target, amount) => {
        const modifier = f.modifier(source, target, amount, 0, 2);
        const call = {threadId: 1};
        apply.onEnter.call(call, [target, modifier]);
        return {modifier, call};
    };
    const write = (target, modifier, before, after) => {
        const writer = {threadId: 1};
        hp.onEnter.call(writer, [target]);
        f.write(target.add(0x40), fixed(after));
        f.write(modifier.add(0x48), fixed(after - before));
        return writer;
    };
    const onFinish = target => {
        f.write(target.add(0x158), 2);
        const call = {threadId: 1};
        finish.onEnter.call(call, [target, f.ptr(2)]);
        return call;
    };
    const [root, ...children] = targets;
    const outer = open(root, 1000);
    const rootWriter = write(root, outer.modifier, ROOT_HP, 0);
    const rootFinish = onFinish(root);
    for (const target of children) {
        for (let before = hitsPerChild; before > 0; --before) {
            const child = open(target, 1);
            const writer = write(target, child.modifier, before, before - 1);
            if (before === 1) finish.onLeave.call(onFinish(target));
            hp.onLeave.call(writer);
            apply.onLeave.call(child.call);
        }
    }
    finish.onLeave.call(rootFinish);
    hp.onLeave.call(rootWriter);
    apply.onLeave.call(outer.call);
    const replay = held?.finish();
    const mark = f.mark();
    const batch = f.context.rpc.exports.readEvents(0, mark.sequence);
    return {
        mark, replay, events: batch.events,
        notes: batch.hp_context.filter(note => note.kind === 'atomic_settlement_shadow'),
        droppedContext: batch.hp_context_dropped,
        publication: owned ? publication(f, mark) : undefined,
    };
}

function frameOverflow({nativePcLayout, main, frameLimit}) {
    const {f, source, enemy, spawn, apply, writeHp} = harness({main, nativePcLayout});
    const target = enemy('enemy_capacity_fixture', 1000);
    f.write(target.add(0x40), fixed(frameLimit + 10));
    const parent = f.modifier(source, target, 1, 0, 2);
    const outer = spawn(parent, target);
    for (let i = 0; i < frameLimit; ++i) {
        const modifier = f.modifier(source, target, 1, 0, 2);
        const call = spawn(modifier, target);
        writeHp(target, frameLimit + 9 - i);
        f.write(modifier.add(0x48), fixed(-1));
        apply.onLeave.call(call);
    }
    writeHp(target, 9);
    f.write(parent.add(0x48), fixed(-1));
    apply.onLeave.call(outer);
    const mark = f.mark();
    const batch = f.context.rpc.exports.readEvents(0, mark.sequence);
    return {
        mark, events: batch.events,
        notes: batch.hp_context.filter(note => note.kind === 'atomic_settlement_shadow'),
    };
}

if (require.main === module) {
    const [caseName, layout, rawLimit] = process.argv.slice(2);
    const nativePcLayout = JSON.parse(layout);
    const limit = Number(rawLimit);
    const run = {
        owned_splash: () => splash({targetCount: 24, nativePcLayout, owned: true}),
        large_splash: () => splash({targetCount: limit, nativePcLayout}),
        shadow_targets: () => splash({targetCount: 17, nativePcLayout, main: false, hitsPerChild: 1}),
        shadow_frames: () => frameOverflow({nativePcLayout, main: false, frameLimit: 64}),
        main_targets: () => splash({targetCount: limit + 1, nativePcLayout, hitsPerChild: 1}),
        main_frames: () => frameOverflow({nativePcLayout, main: true, frameLimit: limit}),
    };
    console.log(JSON.stringify(run[caseName]()));
}
