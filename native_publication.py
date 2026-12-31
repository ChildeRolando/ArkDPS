"""Journal, scheduling and delivery shared by all native event transports."""
from copy import deepcopy
from itertools import count
import re
import time

from metrics import diagnostic_enabled, timed
from event_probe import (
    CallbackBusyMark, NativePcBinding, ObserverReadRetry, PublicationPending, StreamGap,
    acknowledgement_matches, acquire_native_terminal_tail, atomic_publication_supports_pages,
    check_cursor_lifetime, check_round_start_range, commit_probe_prefix, cursor_reply_succeeded,
    native_queue_reset_receipt,
    read_atomic_publication_pages, read_probe_range, request_capture_pause, reset_probe_cursor,
)


class NativeRequestRejected(ObserverReadRetry):
    """A complete, authenticated reply rejected this operation only."""

    def __init__(self, code):
        super().__init__(f'请求未完成（{code}）')
        self.code = code

    @classmethod
    def from_result(cls, result):
        error = result['native_request_error']
        if (set(result) - {'native_request_error', 'queue_epoch'} or type(error) is not dict
                or ('queue_epoch' in result and (type(result['queue_epoch']) is not int
                    or not 1 <= result['queue_epoch'] <= 2**53-1))):
            raise RuntimeError('invalid native request rejection')
        code = error.get('code')
        if code == 'response_too_large':
            if (set(error) - {'code', 'bytes', 'limit', 'requested_event_count'}
                    or any(type(error.get(key)) is not int or not 0 < error[key] <= 2**53-1
                           for key in ('limit', 'bytes')) or error['bytes'] <= error['limit']
                    or ('requested_event_count' in error and (type(error['requested_event_count']) is not int
                        or not 0 <= error['requested_event_count'] <= 2**53-1))):
                raise RuntimeError('invalid native response limit diagnostic')
        elif (code not in ('request_rejected', 'resume_rejected')
                or set(error) - {'code', 'diagnostic'}
                or ('diagnostic' in error and (type(error['diagnostic']) is not str
                    or len(error['diagnostic']) > 300))):
            raise RuntimeError('invalid native request rejection')
        return cls(code)


_ack_timing_ids = count(1)


def _ack_timing(probe, lifetime, previous, sequence, outcome, reply):
    if getattr(probe, '_timed_ack_lifetime', None) is not lifetime:
        probe._timed_ack_lifetime, probe._timed_ack_id = lifetime, next(_ack_timing_ids)

    def number(value):
        return value if type(value) is int and 0 <= value < 2**53 else None

    requested = number(sequence)
    returned = number(reply.get('acknowledged')) if isinstance(reply, dict) else None
    return dict(ack_version=1, ack_cursor=probe._timed_ack_id,
                ack_same_cursor=probe._cursor_lifetime is lifetime,
                ack_previous=number(previous), ack_requested=requested,
                ack_returned=returned, ack_reply_matches=outcome == 'success' and requested is not None
                and acknowledgement_matches(reply, requested))


class NativePublication:
    """Platform owners supply a transport and a guarded sample binding."""

    require_publication = False
    _wraps_request_timing = False
    _timing_sink = _timing_enabled = None

    def set_request_timing_audit(self, sink=None, *, enabled=None):
        self._timing_sink, self._timing_enabled = sink, enabled

    def _reset_publication(self):
        self._publication_token = self._atomic_publication = None
        self._configured_options = self._sample_options = None
        self._terminal_sample_request = self._sample_request = None
        self.last_terminal_response = self.last_terminal_batch = None
        self.cancel_sampling_confirmation()

    def _reset_queue(self, generation):
        result = self._raw_request('queue_reset', generation=generation)
        if result.get('retry') is True:
            raise ObserverReadRetry('正在等待原生队列排空')
        reset = result.get('native_queue_reset')
        if (not cursor_reply_succeeded(result) or not native_queue_reset_receipt(reset)
                or reset['generation'] != generation + 1
                or reset['sequence'] < max(self._committed_sequence, self._native_queue_floor)
                or (self._queue_reset_resume_floor is not None
                    and reset['sequence'] != self._queue_reset_resume_floor)):
            raise StreamGap('队列恢复回执与当前游标不一致')
        self._native_queue_generation = reset['generation']
        self._native_queue_floor = reset['sequence']
        self.queue_recovery_generation = None
        self._queue_reset_attempted = None
        self._queue_reset_resume_floor = None
        committed, acknowledged = self._committed_sequence, self._acknowledged_sequence
        reset_probe_cursor(self)
        self._committed_sequence, self._acknowledged_sequence = committed, acknowledged
        self.binding.reset()
        self._publication_token = self._terminal_sample_request = self._sample_request = None
        self._atomic_publication = None
        self.cancel_sampling_confirmation()
        self.last_terminal_response = self.last_terminal_batch = None
        return reset

    def _read_wire_range(self, operation, *, timeout=None, **arguments):
        """Retry a large wire reply in contiguous pages of the same journal entry."""
        deadline = time.monotonic() + (self.request_timeout if timeout is None else timeout)
        publication_token = arguments.get('publication_token')
        lifetime = self._cursor_lifetime

        def verify_page(page, start, end):
            events = page.get('events')
            try:
                page_token = self._validated_publication_token(page)
            except RuntimeError as exc:
                raise StreamGap('事件分页缺少发布凭证') from exc
            if (page_token != publication_token
                    or type(page.get('after')) is not int or page['after'] != start
                    or type(page.get('through')) is not int or page['through'] != end
                    or type(events) is not list or len(events) != end - start
                    or any(type(event) is not dict or type(event.get('sequence')) is not int
                           or event['sequence'] != seq
                           for seq, event in enumerate(events, start + 1))
                    or type(page.get('hp_context')) is not list):
                raise StreamGap('事件分页改变了发布身份或事件范围')

        def read(kind, after, through):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ObserverReadRetry('事件分页读取等待下一次采样')
            try:
                check_cursor_lifetime(self, lifetime)
                page = self._raw_request(kind, timeout=remaining, **dict(arguments, after=after, through=through))
                check_cursor_lifetime(self, lifetime)
                return page
            except NativeRequestRejected as exc:
                if exc.code != 'response_too_large':
                    raise
                if publication_token is None or through - after <= 1:
                    raise StreamGap('单条事件或发布元数据超过回复上限') from exc
            middle = after + (through - after) // 2
            if arguments.get('bounded_read_version') == 1:
                # v8 already permits a shorter page. Return it to its owner
                # so every page retains the terminal fence and is checked
                # against the entire capability and quality envelope.
                return read(kind, after, middle)
            left = read('read', after, middle)
            if any(left.get(key) for key in ('retry', 'error', 'stopped')):
                return left
            verify_page(left, after, middle)
            right = read(kind, middle, through)
            if any(right.get(key) for key in ('retry', 'error', 'stopped')):
                return right
            verify_page(right, middle, through)
            if not NativePcBinding._same(left['native_publication'], right['native_publication']):
                raise StreamGap('事件分页改变了发布凭证')
            # A terminal read may end in a separate terminal-only envelope.
            # Both halves of an ordinary read must describe one identical origin.
            if kind == 'read' and not NativePcBinding._same(left.get('initial_boundary'), right.get('initial_boundary')):
                raise StreamGap('事件分页改变了开场边界')
            for field in ('native_frame', 'native_fixed_time', 'native_generation',
                          'native_process_pid', 'native_identity', 'native_stage_id',
                          'native_autochess_context', 'damage_settlement_scope'):
                if not NativePcBinding._same(left.get(field), right.get(field)):
                    raise StreamGap('事件分页改变了战局归属')
            return dict(right, after=after, events=left['events'] + right['events'],
                        hp_context=left['hp_context'] + right['hp_context'])

        return read(operation, arguments['after'], arguments['through'])

    @timed('native_request_and_binding')
    def _request(self, operation, *, timeout=None, bind_read=True, _timing_failure=None, **arguments):
        if _timing_failure is not None:
            _timing_failure['stage'] = 'transport'
        requested_publication = None
        if operation == 'read' and self._publication_token is not None:
            requested_publication = arguments.get('publication_token', self._publication_token)
            arguments['publication_token'] = requested_publication
        request = self._read_wire_range if operation == 'read' else self._raw_request

        def bind(raw):
            if _timing_failure is not None:
                from event_probe import native_pc_producer_retry_diagnostic
                _timing_failure['stage'] = 'host_binding'
                _timing_failure.update(native_pc_producer_retry_diagnostic(operation, raw) or {})
            async_protocol = 'native_async_capture' in raw
            raw.pop('native_async_capture', None)
            scheduler_wait = False
            if operation == 'mark' and self._sampling_supported:
                request = raw.get('native_sample_request')
                if request is not None and (not isinstance(request, str)
                        or re.fullmatch(r'[1-9][0-9]{0,19}', request) is None
                        or int(request) > 0xffffffffffffffff):
                    raise RuntimeError('采样请求身份无效')
                resumable = (raw.get('retry')
                    and raw.get('mark_retry_reason') != 'native_publication_token_expired')
                scheduled = self._sampling_scheduler_supported and arguments.get('sampling') in ('fresh', 'confirm')
                issued = arguments.get('sample_request')
                if (scheduled and resumable and not raw.get('error') and not raw.get('stopped')
                        and issued is not None and request is not None and request != issued):
                    self._sample_request = None
                    self.cancel_sampling_confirmation()
                    raise StreamGap('采样重试返回了不同的请求身份')
                scheduler_wait = (scheduled and request is not None and raw.get('retry') is True
                    and raw.get('stopped') is False and raw.get('error') is None and raw.get('active_hooks') == []
                    and raw.get('mark_retry_reason') == 'native_fresh_publication_not_ready')
                if arguments.get('sampling') == 'confirm':
                    self._confirm_sample_request = request if resumable else None
                if arguments.get('sampling') == 'fresh':
                    # Binding can yield before returning to mark(). Keep the
                    # still-unfulfilled producer request across that retry.
                    self._sample_request = request if resumable else None
            try:
                result = (raw if operation == 'read' and not bind_read and not raw.get('retry')
                          else self.binding.bind(operation, raw))
            except CallbackBusyMark:
                if not scheduler_wait:
                    raise
                # This reply names an unfinished sampling request. Its active count is
                # a snapshot at timeout. It did not reject the mark on a callback fence.
                raise PublicationPending('原生采样发布尚未就绪') from None
            if operation in ('mark', 'read') and not any(result.get(key) for key in ('retry', 'error', 'stopped')):
                publication = result.get('native_publication')
                if publication is not None or async_protocol or self.require_publication:
                    token = self._validated_publication_token(result)
                    if operation == 'mark':
                        self._publication_token = token
                        self._atomic_publication = (deepcopy(publication)
                                                    if atomic_publication_supports_pages(result) else None)
                    elif token != requested_publication:
                        raise RuntimeError('异步采集读取更换了已选定的发布前缀')
            result.pop('native_async_capture', None)
            return result

        if self._wraps_request_timing or self._timing_sink is None or (self._timing_enabled is not None
                and not diagnostic_enabled(self._timing_enabled)):
            return bind(request(operation, timeout=timeout, **arguments))
        started = time.perf_counter()
        if operation == 'ack':
            ack_lifetime = getattr(self, '_cursor_lifetime', None)
            ack_previous = getattr(self, '_acknowledged_sequence', None)
        received = raw = None
        outcome = 'transport_error'
        try:
            raw = request(operation, timeout=timeout, **arguments)
            received = time.perf_counter()
            outcome = 'binding_error'
            result = bind(raw)
            outcome = 'success'
            return result
        except ObserverReadRetry:
            outcome = 'retry'
            raise
        finally:
            finished = time.perf_counter()
            try:
                self._timing_sink('native_hook_request_timing', dict(
                    op=operation, outcome=outcome, started_perf_counter=started,
                    **(_ack_timing(self, ack_lifetime, ack_previous, arguments.get('sequence'), outcome, raw)
                       if operation == 'ack' and ack_lifetime is not None else {}),
                    **({'sampling': arguments['sampling']} if operation == 'mark'
                       and arguments.get('sampling') in ('fresh', 'confirm', 'terminal') else {}),
                    transport_ms=((finished if received is None else received)-started)*1000,
                    binding_ms=None if received is None else (finished-received)*1000,
                    active=raw.get('active') if isinstance(raw, dict) else None,
                    batch_size=len(raw['events']) if isinstance(raw, dict) and isinstance(raw.get('events'), list) else None,
                    reason=raw.get('mark_retry_reason') if isinstance(raw, dict) else None,
                    **({key: raw[key] for key in ('native_quiet_boundary_version', 'native_deferred_callbacks')
                        if type(raw.get(key)) is int} if isinstance(raw, dict) else {})))
            except Exception:
                pass  # Diagnostics must not change delivery or ACK behavior.

    def remember_verified_mark(self, sample, mark, *, window=None):
        return self.binding.remember_verified_mark(sample, mark, window=window)

    def _mark_options(self):
        return {} if self._autochess_enabled is None else dict(autochess_enabled=self._autochess_enabled())

    @staticmethod
    def _validate_mode_control(result, options):
        if (result.get('mode_control_version') != 1 or type(result.get('mode_control_version')) is not int
                or result.get('applied') is not True or type(result.get('mode_epoch')) is not int
                or not 0 <= result['mode_epoch'] <= 9007199254740991
                or result.get('desired_mode') != ('all' if options['autochess_enabled'] else 'local')):
            raise RuntimeError('native mode control did not confirm the requested preference')

    def _scheduled_options(self, options):
        if not self._sampling_scheduler_supported:
            return options
        current = tuple(sorted(options.items()))
        if options and current != self._configured_options:
            if type(options['autochess_enabled']) is not bool:
                raise ValueError('autochess_enabled must be boolean')
            self._validate_mode_control(self._raw_request('configure_mode', **options), options)
            self._configured_options = current
            self._sample_request = self._terminal_sample_request = None
        return {}

    def mark(self):
        return self._open_mark()

    def _open_mark(self, **observation):
        options = self._mark_options()
        wire_options = self._scheduled_options(options)
        self.cancel_sampling_confirmation()
        self._terminal_sample_request = None
        arguments = {}
        if self._sampling_supported:
            current = tuple(sorted(options.items()))
            if current != self._sample_options:
                self._sample_request = None
            self._sample_options = current
            controls = self._capture_control_revision, self._capture_control_generation
            arguments['sampling'] = 'fresh'
            if self._sample_request is not None:
                arguments['sample_request'] = self._sample_request
        result = self._request('mark', native_publication_version=1, **arguments, **wire_options, **observation)
        if self._sampling_supported:
            self._sampling_anchor = result, self._cursor_lifetime, controls
        return result

    def can_retry_guarded_opening(self, opening):
        anchor = self._sampling_anchor
        return (self._sampling_scheduler_supported is True and not self.capture_paused
                and self._confirm_sample_request is None and self._sample_request is None
                and anchor is not None and anchor[0] is opening and anchor[1] is self._cursor_lifetime
                and anchor[2] == (self._capture_control_revision, self._capture_control_generation)
                and self._publication_token is not None
                and self._publication_token == (opening.get('native_publication') or {}).get('token'))

    def confirm_mark(self, opening):
        return self._confirm_mark(opening)

    def _confirm_mark(self, opening, **observation):
        if not getattr(self, '_sampling_supported', False):
            return self.mark()
        anchor = self._sampling_anchor
        if anchor is None or anchor[0] is not opening:
            raise RuntimeError('采样确认不是当前事务的原始标记')
        check_cursor_lifetime(self, anchor[1])
        token = self._validated_publication_token(opening)
        options = self._mark_options()
        if tuple(sorted(options.items())) != self._sample_options:
            self.cancel_sampling_confirmation()
            raise ObserverReadRetry('confirmation mode changed')
        arguments = {}
        if self._confirm_sample_request is not None:
            arguments['sample_request'] = self._confirm_sample_request
        try:
            result = self._request('mark', sampling='confirm', publication_token=token,
                native_publication_version=1, **arguments, **self._scheduled_options(options), **observation)
        except ObserverReadRetry:
            if self._confirm_sample_request is None:
                self.cancel_sampling_confirmation()
            raise
        except Exception:
            self.cancel_sampling_confirmation()
            raise
        self.cancel_sampling_confirmation()
        return result

    def cancel_sampling_confirmation(self):
        # Only host transaction ownership; raw records and ACK never change.
        self._sampling_anchor = None
        self._confirm_sample_request = None

    @staticmethod
    def _validated_publication_token(result):
        publication = result.get('native_publication')
        sampling = isinstance(publication, dict) and publication.get('kind') == 'sampling_checkpoint'
        if (not isinstance(publication, dict) or type(publication.get('version')) is not int
                or publication['version'] != 1 or not isinstance(publication.get('token'), str)
                or re.fullmatch(r'[0-9]{1,20}:[1-9][0-9]{0,15}', publication['token']) is None
                or any(not isinstance(publication.get(key), str)
                       or re.fullmatch(r'(?:0|[1-9][0-9]{0,19})', publication[key]) is None
                       or int(publication[key]) > 0xffffffffffffffff
                       for key in ('closed_ticket', 'activity_begin', 'activity_end'))
                or int(publication['closed_ticket']) <= 0 and not sampling
                or publication['token'].split(':', 1)[0] != publication['closed_ticket']
                or int(publication['activity_end']) != int(publication['activity_begin']) + (0 if sampling else 1)
                or any(type(publication.get(key)) is not int or publication[key] < 0
                       for key in ('sequence', 'epoch'))
                or 'sequence' in result and publication['sequence'] != result['sequence']
                or 'epoch' in result and publication['epoch'] != result['epoch']):
            raise RuntimeError('异步采集缺少完整闭合发布前缀')
        if sampling:
            for key in ('sampling_serial', 'sample_request'):
                value = publication.get(key)
                if (not isinstance(value, str) or re.fullmatch(r'[1-9][0-9]{0,19}', value) is None
                        or int(value) > 0xffffffffffffffff):
                    raise RuntimeError('独立采样缺少现场序号或请求身份')
        elif 'kind' in publication:
            raise RuntimeError('发布前缀类型无效')
        return publication['token']

    @property
    def capture_pause_supported(self):
        version = self.probe_modes.get('capture_pause_version')
        native_version = self.probe_modes.get('native_capture_pause_version')
        return (type(version) is int and version == 1
                and type(native_version) is int and native_version == 1)

    def set_capture_paused(self, paused, revision):
        return request_capture_pause(self, paused, revision)

    def read_terminal_mark(self):
        self.last_terminal_response = None
        raw = self._terminal_raw_mark(timeout=self.terminal_mark_timeout, **self._mark_options())
        raw.pop('native_async_capture', None)
        self.last_terminal_response = deepcopy(raw)
        return self.binding.bind_terminal_mark(raw)

    def _terminal_raw_mark(self, *, timeout=None, **options):
        wire_options = self._scheduled_options(options)
        if not self._sampling_scheduler_supported:
            return self._raw_request('mark', timeout=timeout, **wire_options)
        self._sampling_anchor = None
        self._sample_request = None
        arguments = dict(sampling='terminal', native_publication_version=1)
        if self._terminal_sample_request is not None:
            arguments['sample_request'] = self._terminal_sample_request
        raw = self._raw_request('mark', timeout=timeout, **arguments, **wire_options)
        identity = raw.get('native_sample_request')
        if identity is not None and (not isinstance(identity, str)
                or re.fullmatch(r'[1-9][0-9]{0,19}', identity) is None or int(identity) > 2**64-1):
            raise RuntimeError('终局采样请求身份无效')
        self._terminal_sample_request = (identity if raw.get('retry')
            and raw.get('mark_retry_reason') != 'native_publication_token_expired' else None)
        if not any(raw.get(key) for key in ('retry', 'error', 'stopped')):
            self._publication_token = self._validated_publication_token(raw)
        return raw

    def read_terminal_tail(self, after, *, deadline=None):
        def request(operation, **arguments):
            result = (self._terminal_raw_mark(**arguments) if operation == 'mark'
                      else self._read_wire_range(operation, **arguments))
            result.pop('native_async_capture', None)
            return result
        return acquire_native_terminal_tail(self, request, after, deadline=deadline, page_atomic=True)

    def read_through(self, sequence):
        return self._read_range(max(self._committed_sequence, self._native_queue_floor), sequence)

    def read_baseline(self, sequence):
        if self._ack_error:
            raise RuntimeError(self._ack_error)
        return self._request('read', after=sequence, through=sequence, baseline=True)

    def read_round_start_range(self, after, through):
        check_round_start_range(self, after)
        return self._read_range(after, through)

    def _read_range(self, after, through):
        publication = self._atomic_publication
        if publication is not None and publication['token'] == self._publication_token:
            if self._ack_error:
                raise RuntimeError(self._ack_error)
            deadline = time.monotonic() + self.request_timeout
            lifetime = self._cursor_lifetime

            def request(operation, **arguments):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ObserverReadRetry('bounded atomic HP publication read timed out')
                check_cursor_lifetime(self, lifetime)
                page = self._request(operation, timeout=remaining, bind_read=False, **arguments)
                check_cursor_lifetime(self, lifetime)
                return page

            batch = read_atomic_publication_pages(request, 'read', after, through, publication)
            result = self.binding.bind('read', batch)
            check_cursor_lifetime(self, lifetime)
            return result
        return read_probe_range(self, after, through)

    def commit_events(self, sequence):
        if type(sequence) is int and 0 <= sequence <= self._native_queue_floor and self._native_queue_floor:
            return True  # A discard boundary cannot advance either real watermark.
        return commit_probe_prefix(self, sequence, mismatch='native observer acknowledgement mismatch')
