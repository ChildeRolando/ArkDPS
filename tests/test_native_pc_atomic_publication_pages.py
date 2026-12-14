"""Bounded v8 publication pages retain one scope and commit only the full prefix."""
from copy import deepcopy

import pytest

from event_probe import StreamGap, TerminalReadRetry
from native_pc.native_hook_source import NativeHookEventProbe
from test_native_pc_terminal_binding import cached, raw_mark, sample
from test_native_pc_terminal_tail import tail_mark


V8 = dict(partial_damage_version=8, atomic_hp_settlement_version=1)


def publication(sequence, epoch=12):
    return dict(version=1, token='17:1', closed_ticket='17', activity_begin='10', activity_end='11',
                sequence=sequence, epoch=epoch, bounded_read_version=1)


@pytest.mark.parametrize('capability', [1, 2, 3, 4, 5, 6, 7, 8])
def test_native_v8_ordinary_pages_complete_before_the_final_ack(monkeypatch, capability):
    _, collector = cached()
    observer = NativeHookEventProbe(collector)
    published = publication(1100)
    observer._publication_token = published['token']
    observer._atomic_publication = published
    requests, bindings = [], []
    delivered = 0

    def request(operation, *, timeout=None, bind_read=True, **args):
        nonlocal delivered
        requests.append((operation, args))
        if operation == 'ack':
            assert args['sequence'] <= delivered
            return dict(acknowledged=args['sequence'])
        assert bind_read is False
        assert timeout > 0 and args['publication_token'] == published['token']
        assert args['bounded_read_version'] == 1
        after, through = args['after'], args['through']
        assert 0 < through - after <= 512
        cut = 1 if after == 0 else through
        events = [dict(sequence=n) for n in range(after + 1, cut + 1)]
        # Match the native worker's delivered-sequence rule. A shortened page
        # does not authorize an ACK by itself; the final exact page does.
        if len(events) == through - after:
            delivered = through
        return dict(V8, atomic_hp_settlement_version=capability,
                    sequence=1100, epoch=12, native_publication=deepcopy(published), active=0,
                    active_hooks=[], after=after, through=cut, events=events, hp_context=[],
                    bounded_read_version=1)

    def bind(operation, batch):
        bindings.append((operation, batch['through']))
        return batch

    monkeypatch.setattr(observer, '_request', request)
    monkeypatch.setattr(observer.binding, 'bind', bind)
    merged = observer.read_through(1100)
    assert merged['after'] == 0 and merged['through'] == delivered == 1100
    assert [event['sequence'] for event in merged['events']] == list(range(1, 1101))
    assert [args['after'] for _, args in requests] == [0, 1, 513, 1025]
    assert bindings == [('read', 1100)]
    assert observer._committed_sequence == observer._acknowledged_sequence == 0
    assert observer.commit_events(1100) is True
    assert [op for op, _ in requests] == ['read'] * 4 + ['ack']


@pytest.mark.parametrize('fault', ['token', 'quality', 'capability', 'unsupported_capability', 'gap', 'no_progress'])
def test_native_v8_ordinary_page_rejects_mixed_or_missing_evidence(monkeypatch, fault):
    _, collector = cached()
    observer = NativeHookEventProbe(collector)
    published = publication(600)
    observer._publication_token = published['token']
    observer._atomic_publication = published

    def request(operation, **args):
        assert operation == 'read'
        after, through = args['after'], args['through']
        value = dict(V8, sequence=600, epoch=12, native_publication=deepcopy(published),
                     bounded_read_version=1, active=0, active_hooks=[], after=after,
                     through=through, events=[dict(sequence=n) for n in range(after + 1, through + 1)],
                     hp_context=[], enemy_damage_ready=True)
        if after:
            if fault == 'token':
                value['native_publication']['token'] = '17:2'
            elif fault == 'quality':
                value['enemy_damage_ready'] = False
            elif fault == 'capability':
                value['atomic_hp_settlement_version'] = 2
            elif fault == 'unsupported_capability':
                value['atomic_hp_settlement_version'] = 5
            elif fault == 'gap':
                value['events'][0]['sequence'] += 1
            elif fault == 'no_progress':
                value.update(through=after, events=[])
        return value

    monkeypatch.setattr(observer, '_request', request)
    monkeypatch.setattr(observer.binding, 'bind', lambda *_: pytest.fail('cannot bind an incomplete prefix'))
    with pytest.raises(StreamGap, match='bounded atomic HP publication'):
        observer.read_through(600)
    assert observer._committed_sequence == observer._acknowledged_sequence == 0


@pytest.mark.parametrize('closing_drift', [False, True])
@pytest.mark.parametrize('capability', [1, 2, 3, 4, 5, 6, 7, 8])
def test_native_v8_terminal_pages_preserve_the_independent_destroy_fence(monkeypatch, closing_drift, capability):
    binding, collector = cached()
    declarations = dict(V8, atomic_hp_settlement_version=capability)
    established = binding.bind('mark', raw_mark(**declarations))
    assert binding.remember_verified_mark(sample(), established)
    observer = NativeHookEventProbe(collector)
    observer.binding = binding
    raw = dict(tail_mark(sequence=1100), **declarations, native_publication=publication(1100))
    requests = []

    def request(operation, **args):
        requests.append((operation, args))
        if operation == 'mark':
            if len(requests) > 1 and closing_drift:
                return dict(tail_mark(sequence=1101, epoch=13), **declarations,
                            native_publication=publication(1101, epoch=13))
            return deepcopy(raw)
        assert operation == 'terminal_read'
        assert args['publication_token'] == raw['native_publication']['token']
        assert args['terminal_through'] == 1100 and args['bounded_read_version'] == 1
        after, through = args['after'], args['through']
        assert 0 < through - after <= 512
        return dict(deepcopy(raw), retry=False, terminal_only=True, after=after, through=through,
                    events=[dict(sequence=n) for n in range(after + 1, through + 1)],
                    hp_context=[], bounded_read_version=1)

    monkeypatch.setattr(observer, '_raw_request', request)
    if closing_drift:
        with pytest.raises(TerminalReadRetry, match='destroy fence changed'):
            observer.read_terminal_tail(5)
    else:
        result = observer.read_terminal_tail(5)
        assert result['after'] == result['before'] == result['terminal_boundary']
        assert result['sequence'] == 1100 and result['read_after'] == 5
        assert result['drain']['atomic_hp_settlement_version'] == capability
        assert [e['sequence'] for e in result['drain']['events']] == list(range(6, 1101))
    assert [op for op, _ in requests] == ['mark'] + ['terminal_read'] * 3 + ['mark']
    assert binding._terminal_cache[1]['sequence'] == 5


def test_native_ordinary_legacy_read_uses_one_original_request(monkeypatch):
    _, collector = cached()
    observer = NativeHookEventProbe(collector)
    call = dict(after=0, through=1100)
    request = dict(events=[])
    monkeypatch.setattr(observer, '_request',
                        lambda operation, **kwargs: request if (operation, kwargs) == ('read', call) else pytest.fail(kwargs))
    assert observer.read_through(1100) is request


@pytest.mark.parametrize("operation", ["read", "terminal_read"])
@pytest.mark.parametrize("drift", [False, True])
def test_atomic_wire_rejection_returns_short_page_to_the_v8_validator(monkeypatch, operation, drift):
    """Oversized v8 replies must never enter the legacy split-and-join path."""
    from event_probe import read_atomic_publication_pages
    from native_pc.native_hook_source import NativeRequestRejected

    _, collector = cached()
    observer = NativeHookEventProbe(collector)
    published = publication(6)
    calls = []

    def request(kind, *, timeout, after, through, **options):
        calls.append((kind, after, through))
        assert options["publication_token"] == published["token"]
        assert options["bounded_read_version"] == 1
        if operation == "terminal_read":
            assert options["terminal_through"] == 6
        if through - after > 3:
            raise NativeRequestRejected("response_too_large")
        return dict(V8, sequence=6, epoch=12, native_publication=deepcopy(published),
                    after=after, through=through, bounded_read_version=1, hp_context=[],
                    enemy_damage_ready=not (drift and after == 3),
                    events=[dict(sequence=n) for n in range(after + 1, through + 1)])

    monkeypatch.setattr(observer, "_raw_request", request)
    if drift:
        with pytest.raises(StreamGap, match="watermark or quality"):
            read_atomic_publication_pages(observer._read_wire_range, operation, 0, 6, published)
    else:
        result = read_atomic_publication_pages(observer._read_wire_range, operation, 0, 6, published)
        assert result["events"] == [dict(sequence=n) for n in range(1, 7)]
    assert calls == [(operation, 0, 6), (operation, 0, 3), (operation, 3, 6)]
    assert observer._committed_sequence == observer._acknowledged_sequence == 0
