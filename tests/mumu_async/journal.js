'use strict';

// Concatenate the unchanged root event_probe_store.js and PC publication.js
// before this file. Only run after the isolated arithmetic producer has joined.
function verifyOwnedJournal(rows) {
    function check(ok, reason) {
        if (!ok) throw Error('owned arithmetic journal: ' + reason);
    }
    // Check the entire input before giving a single edge to the publisher.
    // A batch has one producer and the exact call grammar in fixture.c.
    check(Array.isArray(rows) && rows.length > 0 && rows.length <= 5120 && rows.length % 10 === 0,
          'invalid batch size');
    const first = rows[0]?.[6];
    check(Number.isInteger(first) && first >= 0 && first <= 0xffffffff, 'invalid first operand');
    const stack = [];
    let calls = 0, ticket = 0, split = 0, total = 0;
    function visit(kind, phase, ...values) {
        const row = rows[ticket++];
        if (phase === 0) stack.push({id: ++calls, parent: stack[stack.length - 1]?.id ?? 0});
        const call = stack[stack.length - 1];
        const expected = [ticket, kind, phase, call.id, call.parent, stack.length, ...values];
        check(Array.isArray(row) && row.length === expected.length &&
              expected.every((v, i) => v === row[i]), 'invalid edge ' + ticket);
        if (phase === 1) stack.pop();
        if (!stack.length && !split && ticket >= rows.length / 2) split = ticket;
        return row;
    }
    for (let i = 0; i < rows.length / 10; i++) {
        const n = first + i;
        visit(1, 0, ...Array.from({length: 12}, (_, j) => n + j));
        const args = visit(1, 1, 78 * n + 572);
        visit(2, 0, n);
        const quad = visit(2, 1, n, n + 1, n + 2, n + 3);
        visit(3, 0, 4 * n + 1, 6);
        const fp = visit(3, 1, 8 * n + 8);
        visit(4, 0, n, n + 31, n + 32);
        visit(5, 0, n, n + 31, n + 32);
        visit(5, 1, 3 * n + 64, n + 31, n + 33);
        const parent = visit(4, 1, 3 * n + 65, n + 31, n + 33);
        total += args[6] + quad[6] + quad[7] + quad[8] + quad[9] + fp[6] / 4 + parent[6];
    }
    check(!stack.length && ticket === rows.length && split > 0 && split < ticket, 'open batch');

    const store = new ArkdpsEventStore();
    const journal = new ArkdpsPublicationJournal({store: store.view()});
    const domain = 'owned_arithmetic';
    function publish(through, terminal) {
        const after = journal.publishedThrough;
        for (let i = after; i < through; i++) store.append({sequence: rows[i][0], arithmetic: rows[i]});
        const [edge, , phase, , , depth] = rows[through - 1];
        check(phase === 1 && depth === 1, 'open prefix');
        // One activity transition per recorded edge. The required clock fields
        // are fixture counters (completed iterations, calls and edge ticks).
        const record = {version: 1, edge: 'leave', ticket: String(edge), closed_after: true,
            active_after: depth - 1, activity_begin: String(rows[through - 2][0]), activity_end: String(edge)};
        const boundary = {domain, sequence: edge, epoch: Math.floor(edge / 10), frame: edge / 2, game_time: edge};
        const mark = {...boundary, active: depth - 1, active_hooks: []};
        const projection = {mark, acknowledged: store.acknowledged, events_after: after, events_through: edge,
            ...store.snapshot(after, edge), read_fields: boundary};
        if (terminal) {
            mark.terminal_boundary = boundary;
            projection.terminal_read = {...mark, terminal_only: true, terminal_read_version: 1,
                retry: false, after: store.retainedFloor, through: edge, ...store.snapshot(store.retainedFloor, edge)};
        }
        const result = journal.publish(record, projection);
        const fence = result.native_publication;
        check(!result.error && !result.retry && fence?.closed_ticket === record.ticket &&
              fence.sequence === edge && fence.terminal_verified === terminal, 'publication rejected');
        return fence.token;
    }
    const prefix = publish(split, false);
    const end = publish(ticket, true);
    check(prefix !== end && journal.mark().native_publication.token === end, 'stale publication');
    const ack = sequence => journal.ack(sequence, n => store.ack(n));
    function confirm(sequence) {
        const result = ack(sequence);
        check(result.error === null && result.acknowledged === sequence && store.retainedFloor === sequence,
              'failed ACK ' + sequence);
    }
    const read = (token, after, through, operation = 'read') =>
        journal.read({operation, publication_token: token, after, through}, n => store.served(n));
    function rejected(result, reason) {
        check(result.retry === true && result.mark_retry_reason === reason && !result.events.length, reason);
    }
    function verifyPage(token, after, through, operation) {
        const page = read(token, after, through, operation);
        check(!page.error && !page.retry && page.after === after && page.through === through &&
              page.domain === domain && page.native_publication.token === token &&
              page.events.length === through - after && page.events.every((item, i) =>
                  item.sequence === after + i + 1 && JSON.stringify(item.arithmetic) === JSON.stringify(rows[after + i])),
              'wrong arithmetic page');
        return page;
    }
    rejected(read(prefix, 0, ticket), 'native_publication_range_unavailable');
    rejected(read(end, split, ticket), 'native_publication_unserved_prefix');
    rejected(read(prefix, 0, split, 'terminal_read'), 'native_terminal_publication_not_ready');
    check(ack(split).error && store.readThrough === 0 && store.acknowledged === 0, 'early ACK');
    // The old mark still serves exactly its own prefix. Mutating one returned
    // page must not alter either the canonical store or a later read.
    verifyPage(prefix, 0, split).events[0].arithmetic[6] = -1;
    verifyPage(prefix, 0, split);
    check(ack(ticket).error && store.readThrough === split && store.acknowledged === 0, 'unserved tail ACK');
    confirm(split);
    rejected(read(prefix, 0, split), 'native_publication_range_unavailable');
    rejected(read(end, split, ticket - 1, 'terminal_read'), 'native_terminal_publication_not_ready');
    const final = verifyPage(end, split, ticket, 'terminal_read');
    check(final.terminal_only && final.terminal_boundary.sequence === ticket &&
          final.native_publication.terminal_verified && store.acknowledged === split, 'batch terminal');
    confirm(ticket);
    confirm(ticket);
    const retired = journal.retireAcknowledged(ticket);
    rejected(read(prefix, 0, split), 'native_publication_token_expired');
    check(retired.retired === 1 && store.retainedBytes === 0 && store.acknowledged === ticket, 'retirement');
    return {domain, first, calls, records: ticket, total, prefix: split, repeated_read: true,
        unserved_ack_rejected: true, old_prefix_retired: true, terminal_verified: final.native_publication.terminal_verified,
        acknowledged: store.acknowledged, retained_bytes: store.retainedBytes};
}
