"""Private Windows SCM entry point. The public HTTP listener belongs to Caddy."""
from pathlib import Path
from threading import Event

from .receiver import LocalServer, Receiver
from .store import database

SERVICE = 'ArkDPSExperience'
PORT = 9086


def run(path, stopping, ready, *, port=PORT):
    # The deployer has already created a writable data directory for this
    # service identity. Do not create files in the executable directory.
    with database(path) as db, LocalServer(('127.0.0.1', port), Receiver) as server:
        server.db = db
        server.timeout = 0.5
        server.service_actions()
        ready(server.server_port)
        while not stopping.is_set():
            server.handle_request()
            server.service_actions()


def main(data_directory):
    import ctypes as c
    from ctypes import wintypes as w

    dll = c.WinDLL('advapi32', use_last_error=True)
    control = c.WINFUNCTYPE(w.DWORD, w.DWORD, w.DWORD, c.c_void_p, c.c_void_p)
    service_main = c.WINFUNCTYPE(None, w.DWORD, c.POINTER(w.LPWSTR))

    class Entry(c.Structure):
        _fields_ = [('name', w.LPWSTR), ('callback', service_main)]

    class Status(c.Structure):
        _fields_ = [(field, w.DWORD) for field in
                    ('kind', 'state', 'controls', 'error', 'specific', 'checkpoint', 'wait')]

    register = dll.RegisterServiceCtrlHandlerExW
    register.argtypes = [w.LPCWSTR, control, c.c_void_p]
    register.restype = w.HANDLE
    publish = dll.SetServiceStatus
    publish.argtypes = [w.HANDLE, c.POINTER(Status)]
    publish.restype = w.BOOL
    dispatch = dll.StartServiceCtrlDispatcherW
    dispatch.argtypes = [c.POINTER(Entry)]
    dispatch.restype = w.BOOL
    stopping = Event()
    handle = None
    stopped, starting, ending, running = 1, 2, 3, 4

    def status(state, error=0):
        pending = state in (starting, ending)
        # Own process, accept STOP and SHUTDOWN once startup is complete.
        value = Status(0x10, state, 5 if state == running else 0, error, 0,
                       int(pending), 12000 if pending else 0)
        if not publish(handle, c.byref(value)):
            raise c.WinError(c.get_last_error())

    @control
    def on_control(code, event_type, event_data, context):
        if code in (1, 5):
            stopping.set()
            status(ending)
        return 0 if code in (1, 4, 5) else 120

    @service_main
    def on_start(argc, argv):
        nonlocal handle
        handle = register(SERVICE, on_control, None)
        if not handle:
            return
        error = 0
        try:
            status(starting)
            run(Path(data_directory) / 'plan.sqlite', stopping, lambda _: status(running))
        except Exception:
            # SCM receives an error code only. No request or SQLite contents.
            error = 1064
        finally:
            status(stopped, error)

    entries = (Entry * 2)(Entry(SERVICE, on_start), Entry())
    if not dispatch(entries):
        raise c.WinError(c.get_last_error())
