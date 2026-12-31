"""Process introspection hygiene for the injected MuMu agent.

The game process on Android 15 periodically enumerates /proc/self/task and
exits when it finds a thread named like a Frida agent. Frida's Gum.Cloak
registry records every thread the agent owns, and its own ThreadListCloaker
applies that registry to libc directory reads, but Frida tears the cloaker
down when the host session closes while the resident agent's threads stay in
the process. This module loads a small script on the same session that keeps
the registry-based filter installed, and is eternalized before the session
detaches so it lasts for the rest of the process lifetime. The worker bridge
registers the native startup and engine threads in the same registry before
they run, so the live registry covers every thread this observer owns.
"""
from pathlib import Path

SOURCE = Path(__file__).resolve().with_name('cloak.js')
KIND = 'arkdps-cloak'


def source():
    return SOURCE.read_text(encoding='utf-8')


class ProcessCloak:
    """One attached session's installer; eternalized instead of unloaded."""

    def __init__(self, session):
        self.session = session
        self.script = None
        self.state = None
        self.loaded = False
        self.eternalized = False

    def create(self):
        self.script = self.session.create_script(source())
        self.script.on('message', self._message)
        return self

    def load(self):
        self.script.load()
        status = None
        exports = getattr(self.script, 'exports_sync', None)
        getter = getattr(exports, 'status', None) if exports is not None else None
        if callable(getter):
            try:
                status = getter()
            except Exception:
                status = None
        if isinstance(status, dict) and status.get('kind') == KIND:
            self.state = status
        self.loaded = True
        return self

    def start(self):
        return self.create().load()

    def _message(self, message, _data):
        payload = message.get('payload')
        if message.get('type') == 'send' and isinstance(payload, dict) and payload.get('kind') == KIND:
            self.state = payload

    @property
    def destroyed(self):
        return (self.script is None or not self.loaded
                or bool(getattr(self.script, 'is_destroyed', False)))

    def keep(self):
        """Installed here, or unverified status, must outlive the session."""
        return (self.loaded and not self.eternalized and not self.destroyed
                and (self.state is None or self.state.get('installed') is True))

    def eternalize(self):
        self.script.eternalize()
        self.eternalized = True

    def unload(self):
        self.script.unload()
        self.script = None
