"""Per-reader layouts for the verified Android enemy telemetry fields."""
from dataclasses import dataclass

from . import game_structs as gs


# Compared by declaring type and field name against live Android 2.8.01 ARM64
# IL2CPP metadata, build 544443a5aab1a948fece642668c10c419d6c79ff.
class EnemyFields2801(gs.EnemyFields):
    M_CURRENT_TILE = 0x398
    M_CURSOR = 0x3A8
    M_CACHED_ROUTE = 0x3B0
    M_CACHED_CURSOR_INDEX = 0x3B8
    M_TRACE_TARGET_CURSOR = 0x3C8
    M_BLOCKER = 0x3D8
    M_BLOCK_POSITION = 0x440
    M_POS_IN_LAST_FRAME = 0x450
    M_ALL_SKILLS = 0x490
    ROUTE_END_POS = 0x500
    ROUTE_SPAWN_POS = 0x508
    M_SKILLS = 0x528
    ATTACK_ABILITY_CASTED = 0x540
    COMBAT_ABILITY_CASTED = 0x548
    COMBAT_NEXT_ESCAPE_TIME = 0x550
    DATA = 0x568
    OPTIONS = 0x570
    ATTACK_WRAPPER = 0x5B0
    COMBAT_WRAPPER = 0x5B8
    READ_SIZE = 0x5C8


class BuffFields2801(gs.BuffFields):
    IS_ACTUALLY_ENABLED = 0x1FE
    IS_VALID = 0x201
    IS_EP_BREAK_BUFF = 0x202


class GlobalBuffFields2801(gs.GlobalBuffFields):
    BUFFS = 0x90
    SOURCE_TYPE = 0xDC
    TARGET_MAP = 0x158
    BLACKBOARD = 0x160
    INSTANCE_UID = 0x168
    READ_SIZE = 0x170


class UnitFields2801(gs.UnitFields):
    ANIMATOR = 0x1A0
    CURRENT_MODE = 0x210
    OVERRIDE_ATTACK = 0x218
    OVERRIDE_COMBAT = 0x228


@dataclass(frozen=True)
class EnemyLayout:
    enemy: type[gs.EnemyFields]
    buff: type[gs.BuffFields]
    global_buff: type[gs.GlobalBuffFields]
    unit: type[gs.UnitFields]


ANDROID_2791_ENEMY_LAYOUT = EnemyLayout(
    gs.EnemyFields, gs.BuffFields, gs.GlobalBuffFields, gs.UnitFields)

ANDROID_ENEMY_LAYOUTS = {
    '2.7.91': ANDROID_2791_ENEMY_LAYOUT,
    '2.8.01': EnemyLayout(EnemyFields2801, BuffFields2801, GlobalBuffFields2801, UnitFields2801),
}
