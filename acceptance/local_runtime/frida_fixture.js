'use strict';

// The controller supplies fixtureIdentity only after verifying its own launch handle.
// These exports exist exclusively in frida_fixture.cpp.
const image = Process.mainModule;
if (Process.platform !== 'windows' || Process.arch !== 'x64' ||
    image.name.toLowerCase() !== 'ark50-owned-fixture.exe' || Process.id !== fixtureIdentity.pid) {
    throw new Error('unowned fixture identity');
}

const events = [];
let invalid = false;

function ownedExport(name) {
    const target = image.getExportByName(name);
    if (target.compare(image.base) < 0 || target.compare(image.base.add(image.size)) >= 0 ||
        Instruction.parse(target).mnemonic === 'jmp') {
        throw new Error('fixture export does not start in an owned function: ' + name);
    }
    return target;
}

function emit(event) {
    if (events.length >= fixtureIdentity.cycles * 3 + 1) {
        invalid = true;
        return;
    }
    events.push(event);
}

Interceptor.attach(ownedExport('Ark50OwnedOpen'), {
    onEnter(args) {
        this.cycle = args[2].toUInt32();
        this.allowed = args[1].toUInt32() === fixtureIdentity.filename.length &&
            args[0].readUtf16String(fixtureIdentity.filename.length) === fixtureIdentity.filename;
    },
    onLeave(result) {
        if (!this.allowed) { invalid = true; return; }
        emit({ operation: 'open', cycle: this.cycle, handle: result.toString(), file: fixtureIdentity.filename });
    },
});

Interceptor.attach(ownedExport('Ark50OwnedRead'), {
    onEnter(args) {
        this.handle = args[0].toString();
        this.cycle = args[1].toUInt32();
    },
    onLeave(result) {
        emit({ operation: 'read', cycle: this.cycle, handle: this.handle, bytes: result.toInt32() });
    },
});

Interceptor.attach(ownedExport('Ark50OwnedClose'), {
    onEnter(args) {
        this.handle = args[0].toString();
        this.cycle = args[1].toUInt32();
    },
    onLeave(result) {
        emit({ operation: 'close', cycle: this.cycle, handle: this.handle, succeeded: result.toInt32() !== 0 });
    },
});

Interceptor.attach(ownedExport('Ark50OwnedGet'), {
    onEnter(args) {
        this.allowed = args[1].toUInt32() === fixtureIdentity.url.length &&
            args[0].readUtf16String(fixtureIdentity.url.length) === fixtureIdentity.url;
        this.response = args[2];
    },
    onLeave(result) {
        if (!this.allowed || result.toInt32() === 0) { invalid = true; return; }
        emit({ operation: 'http', method: 'GET', url: fixtureIdentity.url,
            status: this.response.readU32(), bytes: this.response.add(4).readU32() });
    },
});

// Buffer in process so the QPC samples do not include one IPC round trip per operation.
rpc.exports = {
    receipt() { return { invalid, events }; },
};
send({ type: 'owned_fixture_ready', pid: Process.id, nonce: fixtureIdentity.nonce });
