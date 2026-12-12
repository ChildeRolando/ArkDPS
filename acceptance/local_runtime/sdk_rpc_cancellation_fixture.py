"""Opt-in actual Frida RPC cancellation checks; no process attach or SDK/game load."""
import argparse
import json
from pathlib import Path
import secrets
import sys
import tempfile
from threading import Timer
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from acceptance.local_runtime import sdk_route_observer as observer
from native_pc.frida_runtime import NativePcFridaRuntime, FRIDA_VERSION


def run():
    import frida
    if frida.__version__ != FRIDA_VERSION or sys.version_info[:3] != (3,12,10):
        raise ValueError('prepared_runtime_required')
    manager=frida.get_device_manager()
    results=[]
    real_timer=observer.Timer
    try:
        for with_runtime, reason in [(False,'timer'),(True,'timer'),(True,'runtime_close')]:
            requested=[]
            def short_timer(seconds, callback):
                requested.append(seconds)
                return Timer(.05 if reason=='timer' else 2,callback)
            observer.Timer=short_timer
            runtime=NativePcFridaRuntime(Path(tempfile.gettempdir())/'ark50-no-game',
                runtime_dir=Path(tempfile.gettempdir())/'ark50-no-session') if with_runtime else None
            closer=None
            started=time.monotonic()
            try:
                with observer.bounded_rpc(frida,runtime):
                    current=frida.Cancellable.get_current()
                    if runtime is not None and current not in runtime._rpc_cancellations:
                        raise AssertionError('actual RPC token is not runtime registered')
                    if reason=='runtime_close':
                        closer=Timer(.05,runtime.cancel); closer.start()
                    # This real Frida native API blocks waiting for a nonexistent
                    # device, and _invoke passes the active innermost token.
                    manager.get_device_by_id('ark50-absent-'+secrets.token_hex(8),timeout=1000)
                raise AssertionError('blocking RPC unexpectedly succeeded')
            except frida.OperationCancelledError:
                elapsed=time.monotonic()-started
                if elapsed >= .8 or requested != [8]:
                    raise AssertionError('actual RPC cancellation deadline failed')
                if runtime is not None and runtime._rpc_cancellations:
                    raise AssertionError('RPC token retained after unwind')
                results.append({'runtime':with_runtime,'cause':reason,'cancelled':True,'seconds':elapsed})
            finally:
                if closer is not None: closer.cancel(); closer.join()
    finally:
        observer.Timer=real_timer
        manager.close()
    print(json.dumps({'pass':True,'frida':frida.__version__,'cases':results,'runtime_ready':False},indent=2))


if __name__=='__main__': run()
