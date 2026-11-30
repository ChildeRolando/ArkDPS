"""Bounded, read-only view of the same computed Attributes cache used at entry.

The caller supplies its already build-gated reader and same-frame transaction;
this module opens no process and calls no game functions. It reads computed
ObscuredFP slots, not handbook/base attributes or attack-interval estimates.
Layout pointers, instance identity, cache length and consumed words must close.
"""
import struct

from . import probe_native_pc_presence as presence

ENTITY_ATTRIBUTES = 0xb0
CACHED_DATA = 0x68
SLOT_SIZE = 0x28
# Shared with enemyEntryAttributes in event_probe_runtime.js and AttributeType.
ATTRIBUTE_SLOTS = {'max_hp': 0, 'atk': 1, 'def': 2, 'res': 3,
                   'move_speed': 6, 'attack_speed': 7}


class AttributeRead(presence.CheckedRead):
    """Optional reads are charged to the owning enemy snapshot's same budget."""

    def __init__(self, read):
        super().__init__(read)
        self.layouts = {}

    def field(self, klass, name, offset):
        key = klass, name, offset
        if key in self.layouts:
            self.guards.extend(self.layouts[key])
            return
        first_guard = len(self.guards)
        count, = struct.unpack('<H', self.guarded(klass + presence.CLASS_FIELD_COUNT, 2))
        presence.require(0 < count <= 512, 'enemy_attribute_field_count')
        table = self.ref(klass + presence.CLASS_FIELDS, guard=True)
        # Resolve the FieldInfo by its actual name/owner/offset instead of
        # inventing an index for another platform's type definition.
        for start in range(0, count, 128):
            fields = self.read(table + start * 32, min(128, count - start) * 32)
            for index in range(0, len(fields), 32):
                name_ref, _, owner, actual, _ = struct.unpack_from('<QQQiI', fields, index)
                if actual == offset and owner == klass and self.named(name_ref, name):
                    self.guards.append((table + start * 32 + index, fields[index:index + 32]))
                    self.guards.append((name_ref, name.encode('ascii') + b'\0'))
                    self.layouts[key] = tuple(self.guards[first_guard:])
                    return
        raise presence.PresenceError('enemy_attribute_field_layout')

    def capture(self, address, expected_uid, entity_class):
        self.guards = []
        trusted = dict(self.layouts)
        complete = False
        try:
            result = self._capture(address, expected_uid, entity_class)
            self.validate()
            complete = True
            return result
        finally:
            if not complete:
                self.layouts = trusted
                self.known_classes.clear()

    def _capture(self, address, expected_uid, entity_class):
        # Reuse the caller's verified Entity ancestry. If this build does not
        # expose the declared layout, do not add any per-instance cache reads.
        self.field(entity_class, 'm_attributes', ENTITY_ATTRIBUTES)
        self.ref(address, guard=True)
        uid, = struct.unpack('<I', self.guarded(address + 0x18, 4))
        presence.require(uid == expected_uid, 'enemy_attribute_identity_changed')
        attributes = self.ref(address + ENTITY_ATTRIBUTES, nullable=True, guard=True)
        if not attributes:
            return {}
        attr_class = self.expect_class(attributes, 'Attributes')
        self.field(attr_class, 'm_cachedData', CACHED_DATA)
        cached = self.ref(attributes + CACHED_DATA, nullable=True, guard=True)
        if not cached:
            return {}
        count, = struct.unpack('<Q', self.guarded(cached + presence.ARRAY_LENGTH, 8))
        presence.require(0 < count <= 64, 'enemy_attribute_cache_count')
        raw = self.guarded(cached + presence.ARRAY_DATA, min(count, 8) * SLOT_SIZE)
        result = {}
        for name, index in ATTRIBUTE_SLOTS.items():
            if index >= count:
                continue
            key, hidden, initialized = struct.unpack_from('<QQB', raw, index * SLOT_SIZE)
            if initialized != 1:
                continue
            bits = key ^ hidden
            signed = bits - (1 << 64) if bits & (1 << 63) else bits
            value = signed / (1 << 32)
            if abs(value) < 1e10 and (name != 'max_hp' or value > 0):
                result[name] = value
        return result
