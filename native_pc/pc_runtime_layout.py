"""Layouts selected only after the Windows client file set is verified."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PcLifetimeLayout:
    fixed_type_index: int
    finish_reason_type_index: int
    field_type_table_rva: int
    created_dead_field_type: tuple[int, int]
    finish_reason_field_type: tuple[int, int]
    fixed_value_field_type: tuple[int, int]
    enum_value_field_type: tuple[int, int]
    created_time_offset: int

    def type_rva(self, type_index):
        return dict((self.created_dead_field_type, self.finish_reason_field_type,
                     self.fixed_value_field_type, self.enum_value_field_type))[type_index]


@dataclass(frozen=True)
class PcRuntimeLayout:
    battle_class_slot_rva: int
    class_definition_table_rva: int
    battle_type_index: int
    runtime_init_lock_rva: int
    runtime_init_flags_rva: int
    runtime_init_count_rva: int
    battle_field_count: int
    autochess_manager_field_count: int
    pause_getter: tuple[int, int]
    speed_getter: tuple[int, int]
    flow_type_index: int
    scene_bundle_type_index: int
    flow_field_count: int
    flow_transition_field_index: int
    character_data_offset: int
    enemy_data: tuple[int, int]
    enemy_tile_offset: int
    enemy_field_count: int
    entity_field_count: int
    hp_getter_field_index: int
    practice_type_indices: tuple[int, int, int, int, int, int]
    lifetime: PcLifetimeLayout

    def event_layout(self):
        return {'characterData': self.character_data_offset, 'enemyTile': self.enemy_tile_offset,
                'battleControllerFieldCount': self.battle_field_count,
                'autoChessGameManagerFieldCount': self.autochess_manager_field_count}


LEGACY_PC_LAYOUT = PcRuntimeLayout(
    battle_class_slot_rva=0x8B0FC40, class_definition_table_rva=0x8FD7890,
    battle_type_index=10185, runtime_init_lock_rva=0x8F97EC8,
    runtime_init_flags_rva=0x8FD7C00, runtime_init_count_rva=0x8FD7F88,
    battle_field_count=515, autochess_manager_field_count=152,
    pause_getter=(242, 0x490), speed_getter=(243, 0x498),
    flow_type_index=1327, scene_bundle_type_index=1334, flow_field_count=76,
    flow_transition_field_index=4, character_data_offset=0x538,
    enemy_data=(104, 0x530), enemy_tile_offset=0x360, enemy_field_count=408,
    entity_field_count=410, hp_getter_field_index=125,
    practice_type_indices=(16863, 16842, 16892, 18477, 18476, 9929),
    lifetime=PcLifetimeLayout(fixed_type_index=39085, finish_reason_type_index=10311,
        field_type_table_rva=0x7F16AC0, created_dead_field_type=(54452, 0x8D60CE8),
        finish_reason_field_type=(98015, 0x8D4A1D8), fixed_value_field_type=(60349, 0x8D98088),
        enum_value_field_type=(60333, 0x8D96048), created_time_offset=0x398),
)

# Windows x64 official 2.8.01. Type/field rows were matched by declaring
# type and name in the verified metadata and GameAssembly.dll field tables.
# Module RVAs were independently checked against the matching PE code/data.
PC_2801_LAYOUT = PcRuntimeLayout(
    battle_class_slot_rva=0x8C73AC8, class_definition_table_rva=0x912AC88,
    battle_type_index=10261, runtime_init_lock_rva=0x90EA918,
    runtime_init_flags_rva=0x912B000, runtime_init_count_rva=0x912B388,
    battle_field_count=529, autochess_manager_field_count=151,
    pause_getter=(247, 0x4B8), speed_getter=(248, 0x4C0),
    flow_type_index=1329, scene_bundle_type_index=1336, flow_field_count=82,
    flow_transition_field_index=6, character_data_offset=0x558,
    enemy_data=(108, 0x568), enemy_tile_offset=0x398, enemy_field_count=414,
    entity_field_count=416, hp_getter_field_index=126,
    practice_type_indices=(17038, 17017, 17067, 18698, 18697, 9999),
    lifetime=PcLifetimeLayout(fixed_type_index=39416, finish_reason_type_index=10389,
        field_type_table_rva=0x808CC40, created_dead_field_type=(54956, 0x8EC53C0),
        finish_reason_field_type=(98928, 0x8EFA7A0), fixed_value_field_type=(60899, 0x8EFE0F0),
        enum_value_field_type=(60883, 0x8EFC040), created_time_offset=0x3B8),
)


def layout_for_build(source_build):
    from . import probe_native_pc as access

    if source_build in (access.BUILD_ID, access.BILIBILI_BUILD_ID):
        return LEGACY_PC_LAYOUT
    if source_build == access.PC_2801_BUILD_ID:
        return PC_2801_LAYOUT
    return None
