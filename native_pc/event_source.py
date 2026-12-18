"""Select and own the startup runtime for a single PC event source."""

from contextlib import nullcontext
from pathlib import Path


def commit_startup_operation(owner, operation, *, verify=None):
    """Serialize cancellation with a backend's actual Windows commit.

    Native build/birth/prepared-material checks remain inside the same lock;
    a transport-specific verifier is never replaced by readiness alone.
    """
    with owner._condition:
        owner._check_cancelled()
        if verify is not None:
            verify()
        return operation()


def start_runtime_watcher(owner, thread_factory, *, name, failed):
    """Retain a watcher that may have started even when start() raises."""
    thread = None
    try:
        thread = thread_factory(target=owner._run, name=name, daemon=False)
        owner._thread = thread
        thread.start()
    except Exception:
        if thread is None or not thread.is_alive():
            owner._thread = None
            failed()
        raise


def cancel_startup_owner(owner, *, closed, stopping, cleanup_pending):
    """One cancellation transition; resource-specific interruption stays outside."""
    with owner._condition:
        if owner.status == closed:
            return False
        owner._cancel.set()
        if owner.status not in (stopping, cleanup_pending):
            owner._state(stopping)
        owner._condition.notify_all()
        return True


def _native_pc_hook_runtime(game_root, runtime_dir, *, collector_root, startup_trace=None):
    from native_pc.native_hook_runtime import NativeHookRuntime
    return NativeHookRuntime(game_root, runtime_dir=runtime_dir, collector_root=collector_root,
                             startup_trace=startup_trace)


class PcEventSourceCleanupError(RuntimeError):
    pass


class PcEventSource:
    """Own the startup runtime. CollectionSession owns its attached observer."""

    def __init__(self, runtime_dir, *, observer_factory=None, collector_root=None):
        self.runtime_dir = runtime_dir
        self.observer_factory = observer_factory
        self.collector_root = collector_root if collector_root is not None else Path(__file__).resolve().parents[1]
        self.runtime = None
        self.game_root = None
        self.backend = None

    def select(self, *, enabled, game_root=None, backend='native', feed_path=None, explicit_retry=False, startup_trace=None,
               admission=None, cancelled=lambda: False, on_start_error=None):
        if enabled and self.observer_factory is None and (backend != 'native' or feed_path or not game_root):
            raise RuntimeError('此账本候选需要 PC 游戏目录和原生实时事件源。')
        use_runtime = enabled and self.observer_factory is None
        key = Path(game_root).expanduser().resolve() if use_runtime else None
        if self.runtime is not None and (not use_runtime or key != self.game_root or backend != self.backend):
            self.close()
        if enabled and self.observer_factory is not None:
            return self.observer_factory
        if not use_runtime:
            return self.observer_factory if enabled else None
        if self.runtime is None:
            options = {} if startup_trace is None else dict(startup_trace=startup_trace)
            candidate = _native_pc_hook_runtime(game_root, self.runtime_dir,
                                                collector_root=self.collector_root, **options)
            with (admission if admission is not None else nullcontext()):
                # Publish ownership before starting, under the caller's shutdown gate.
                self.runtime, self.game_root, self.backend = candidate, key, backend
                if cancelled():
                    self.close()
                    raise InterruptedError('采集器在启动运行时创建期间关闭')
                try:
                    self.runtime.start()
                except Exception as exc:
                    if on_start_error is None:
                        raise
                    on_start_error(exc)
        elif explicit_retry:
            self.runtime.retry()
        return self.runtime.observer_factory

    def close(self):
        if self.runtime is not None:
            try:
                self.runtime.close()
            except Exception as exc:
                raise PcEventSourceCleanupError(f'PC 启动加载器清理失败：{exc}') from exc
            self.runtime, self.game_root, self.backend = None, None, None
