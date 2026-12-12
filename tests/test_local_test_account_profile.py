from copy import deepcopy
import json
import sys

import pytest

from acceptance.local_runtime.test_account_profile import build_profile, combat_node, validate_profile
from acceptance.local_runtime.serve import database_query


@pytest.fixture
def material():
    def character(levels, skill_caps):
        return {
            'isNotObtainable': False, 'profession': 'GUARD', 'maxPotentialLevel': 5,
            'phases': [{'maxLevel': level} for level in levels],
            'skills': [{'skillId': 'skill_' + str(index), 'levelUpCostCond': [{}] * cap}
                       for index, cap in enumerate(skill_caps)],
            'allSkillLvlup': [{}] * (6 if skill_caps else 0),
        }
    definitions = {
        'char_001_robot': character([30], []),
        'char_002_fang': character([40, 55], [0]),
        'char_003_amiya': character([50, 70, 80], [3, 3, 3]),
    }
    tables = {
        'character_table': definitions, 'char_patch_table': {'infos': {}, 'patchChars': {}},
        'charword_table': {'charDefaultTypeDict': dict.fromkeys(definitions, 'CN_MANDARIN')},
        'favor_table': {'maxFavor': 25570},
        'gamedata_const': {'maxPlayerLevel': 120, 'playerApMap': [135], 'maxPracticeTicket': 999},
        'story_table': {'obt/guide/start': {'setProgress': 1}, 'obt/story/end': {'setProgress': 30000}},
        'stage_table': {'stages': {'main_00-01': {'stageType': 'MAIN', 'levelId': 'test-level'}}},
        'item_table': {'items': {'material': {'itemType': 'MATERIAL'}}},
        'skin_table': {
            'charSkins': {name + '#1': {} for name in definitions},
            'buildinEvolveMap': {name: {'0': name + '#1'} for name in definitions},
            'buildinPatchMap': {},
        },
        'uniequip_table': {'equipDict': {
            'initial': {'charId': 'char_003_amiya', 'type': 'INITIAL', 'itemCost': None},
            'advanced': {'charId': 'char_003_amiya', 'type': 'ADVANCED', 'itemCost': {'1': [], '2': [], '3': []}},
        }},
    }
    user = {
        'status': {'registerTs': 123, 'flags': {'init': 1}},
        'troop': {'chars': {'99': {'charId': 'char_003_amiya', 'instId': 99}},
                  'charGroup': {}, 'squads': {'0': {'slots': [{'charInstId': 99}]}}},
        'building': {'chars': {}}, 'inventory': {}, 'dexNav': {'character': {}},
        'dungeon': {'stages': {}},
    }
    return user, tables


def test_profile_uses_each_rarity_caps_and_preserves_existing_squad_references(material):
    user, tables = material
    before = deepcopy(user)
    actual = build_profile(user, tables)
    validate_profile(actual, tables)
    assert user == before
    assert actual['troop']['chars']['99']['charId'] == 'char_003_amiya'
    assert actual['troop']['squads'] == before['troop']['squads']
    assert {row['charId']: (row['evolvePhase'], row['level']) for row in actual['troop']['chars'].values()} == {
        'char_001_robot': (0, 30), 'char_002_fang': (1, 55), 'char_003_amiya': (2, 80)}
    assert actual['troop']['chars']['2']['skills'][0]['specializeLevel'] == 0
    assert actual['troop']['chars']['99']['equip']['initial']['level'] == 1
    assert actual['troop']['chars']['99']['equip']['advanced']['level'] == 3
    assert build_profile(actual, tables) == actual


@pytest.mark.parametrize('fault', ('rarity_cap', 'initial_module', 'squad_reference', 'guide_type',
                                  'missing_module', 'resource_amount'))
def test_independent_table_validation_rejects_invalid_profile(material, fault):
    user, tables = material
    actual = build_profile(user, tables)
    if fault == 'rarity_cap':
        actual['troop']['chars']['1']['level'] = 90
    elif fault == 'initial_module':
        actual['troop']['chars']['99']['equip']['initial']['level'] = 3
    elif fault == 'squad_reference':
        actual['troop']['squads']['0']['slots'][0]['charInstId'] = 9999
    elif fault == 'missing_module':
        del actual['troop']['chars']['99']['equip']['advanced']
    elif fault == 'resource_amount':
        actual['status']['gold'] = 2147483647
    else:
        actual['status']['flags']['obt/guide/start'] = True
    with pytest.raises(ValueError):
        validate_profile(actual, tables)


def test_uninitialized_registration_cannot_be_provisioned(material):
    _, tables = material
    with pytest.raises(ValueError, match='first_login'):
        build_profile({}, tables)


def test_alternate_amiya_skin_uses_base_then_template_map_without_inventing_skin(material):
    _, tables = material
    base, alternate = 'char_002_amiya', 'char_1001_amiya2'
    tables['skin_table']['buildinPatchMap'] = {base: {alternate: alternate + '#2'}}
    tables['skin_table']['charSkins'][alternate + '#2'] = {}
    definition = tables['character_table']['char_003_amiya']
    node = combat_node(alternate, definition, tables, template=True, base_char_id=base)
    assert node['skinId'] == alternate + '#2'
    with pytest.raises(ValueError, match='skin_missing'):
        combat_node(alternate, definition, tables, template=True, base_char_id='wrong-base')


def test_main_stage_progress_excludes_tutorial_and_special_variants(material):
    user, tables = material
    tables['stage_table']['stages'].update({
        'tr_28': {'stageType': 'MAIN', 'levelId': 'tutorial'},
        'main_99-99#challenge': {'stageType': 'MAIN', 'levelId': 'challenge'},
        'main_15-20': {'stageType': 'MAIN', 'levelId': 'ordinary-main'},
    })
    actual = build_profile(user, tables)
    assert actual['status']['mainStageProgress'] == 'main_15-20'
    actual['status']['mainStageProgress'] = 'tr_28'
    with pytest.raises(ValueError, match='main_stage'):
        validate_profile(actual, tables)


@pytest.mark.parametrize('sql', ('SELECT 1;', 'START TRANSACTION; ' + ('中' * 100000) + '; COMMIT;'),
                         ids=['small-query', 'large-utf8-transaction'])
def test_database_sql_uses_utf8_stdin_and_keeps_large_document_out_of_arguments(sql):
    code = ('import sys,json; text=sys.stdin.buffer.read().decode("utf-8"); '
            'print(json.dumps({"text":text,"extra_args":sys.argv[1:]}))')
    actual = database_query([sys.executable, '-c', code], sql)
    assert actual.returncode == 0
    assert json.loads(actual.stdout) == {'text': sql, 'extra_args': []}
