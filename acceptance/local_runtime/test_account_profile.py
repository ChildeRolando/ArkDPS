"""Provision only the owned loopback fixture's freshly initialized account."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path


TABLE_NAMES = ('character_table', 'char_patch_table', 'charword_table', 'favor_table',
               'gamedata_const', 'item_table', 'skin_table', 'stage_table', 'story_table',
               'uniequip_table')
RESOURCE_STATUS = {
    'gold': 10000000, 'diamondShard': 100000, 'socialPoint': 100000,
    'gachaTicket': 1000, 'tenGachaTicket': 100, 'recruitLicense': 1000,
    'instantFinishTicket': 1000,
}


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def tables_from(server):
    return {name: json.loads((server / 'data/excel' / (name + '.json')).read_bytes())
            for name in TABLE_NAMES}


def obtainable(tables):
    return {key: value for key, value in tables['character_table'].items()
            if key.startswith('char_') and value['isNotObtainable'] is False
            and value['profession'] not in ('TOKEN', 'TRAP')}


def combat_node(char_id, definition, tables, *, template=False, base_char_id=None):
    phase = len(definition['phases']) - 1
    skills = [{'skillId': row['skillId'], 'state': 0, 'unlock': 1,
               'specializeLevel': len(row['levelUpCostCond']) if phase == 2 else 0,
               'completeUpgradeTime': -1} for row in definition.get('skills', [])]
    equipment = {}
    for equip_id, row in tables['uniequip_table']['equipDict'].items():
        owner = row.get('tmplId') or row.get('charId')
        if owner == char_id:
            costs = row.get('itemCost') or {}
            level = max(map(int, costs)) if row['type'] == 'ADVANCED' and costs else 1
            equipment[equip_id] = {'hide': 0 if phase == 2 else 1, 'locked': 0, 'level': level}
    skin_table = tables['skin_table']
    skin_map = skin_table['buildinEvolveMap'].get(char_id, {})
    skin = next((skin_map[str(level)] for level in range(phase, -1, -1) if str(level) in skin_map), None)
    patch_skin = skin_table['buildinPatchMap'].get(base_char_id, {}).get(char_id)
    skin = patch_skin or skin or char_id + '#1'
    if skin not in skin_table['charSkins']:
        raise ValueError('profile_skin_missing: ' + char_id)
    advanced = [key for key in sorted(equipment)
                if tables['uniequip_table']['equipDict'][key]['type'] == 'ADVANCED']
    selected = advanced[0] if advanced else next(iter(equipment), None)
    return {'skinId' if template else 'skin': skin, 'skills': skills,
            'defaultSkillIndex': len(skills) - 1, 'currentEquip': selected, 'equip': equipment}


def build_profile(initialized, tables):
    """Use the pinned grantChar/buildPatch schema while retaining instance references."""
    user = deepcopy(initialized)
    if not user.get('status') or not user.get('troop'):
        raise ValueError('profile_requires_real_first_login')
    constants = tables['gamedata_const']
    favor = tables['favor_table']['maxFavor']
    status, troop = user['status'], user['troop']
    status.update(RESOURCE_STATUS, level=constants['maxPlayerLevel'], exp=0,
                  ap=constants['playerApMap'][-1], maxAp=constants['playerApMap'][-1],
                  practiceTicket=constants['maxPracticeTicket'])
    stories = tables['story_table']
    guide_keys = [key for key in stories if 'guide' in key.lower()]
    status['flags'].update({key: 1 for key in guide_keys})
    status['progress'] = max(row['setProgress'] for row in stories.values())
    chars = troop['chars']
    existing = {row['charId']: key for key, row in chars.items()}
    building = user['building']['chars']
    for char_id, definition in obtainable(tables).items():
        key = existing.get(char_id)
        if key is None:
            key = str(int(char_id.split('_')[1]))
            if key in chars:
                key = str(max(map(int, chars)) + 1)
            chars[key] = {'charId': char_id, 'instId': int(key),
                          'gainTime': status['registerTs'],
                          'voiceLan': tables['charword_table']['charDefaultTypeDict'].get(char_id),
                          'starMark': 0 if definition['skills'] else -1}
        row = chars[key]
        phase = len(definition['phases']) - 1
        row.update(level=definition['phases'][phase]['maxLevel'], exp=0, evolvePhase=phase,
                   favorPoint=favor, potentialRank=definition['maxPotentialLevel'],
                   mainSkillLvl=len(definition['allSkillLvlup']) + 1)
        row.update(combat_node(char_id, definition, tables))
        info = tables['char_patch_table']['infos'].get(char_id)
        if info:
            row['tmpl'] = {}
            for template_id in info['tmplIds']:
                template_def = tables['char_patch_table']['patchChars'].get(template_id, definition)
                row['tmpl'][template_id] = combat_node(template_id, template_def, tables,
                                                      template=True, base_char_id=char_id)
            row.update(currentTmpl=info['default'], skin=None, defaultSkillIndex=-1,
                       skills=[], currentEquip=None, equip={})
        if key not in building:
            building[key] = {
                'charId': char_id, 'lastApAddTime': status['registerTs'], 'ap': 8640000,
                'roomSlotId': '', 'index': -1, 'changeScale': 0,
                'bubble': {name: {'add': -1, 'ts': 0} for name in ('normal', 'assist', 'private')},
                'workTime': 0, 'privateRooms': [],
            }
        troop['charGroup'].setdefault(char_id, {})['favorPoint'] = favor
        user['inventory'].setdefault('p_' + char_id, 0)
        user['dexNav']['character'].setdefault(char_id, {
            'charInstId': int(key), 'count': 1, 'classicCount': 0})
    troop['curCharInstId'] = max(map(int, chars)) + 1
    stages = user['dungeon']['stages']
    definitions = tables['stage_table']['stages']
    for stage_id, definition in definitions.items():
        if definition.get('levelId'):
            row = stages.setdefault(stage_id, {
                'stageId': stage_id, 'completeTimes': 0, 'startTimes': 0,
                'practiceTimes': 0, 'hasBattleReplay': 0})
            row['state'] = 3
    main = [key for key in definitions if key.startswith('main_') and '#' not in key
            and stages.get(key, {}).get('state') == 3]
    status['mainStageProgress'] = max(main)
    for key, row in tables['item_table']['items'].items():
        if row['itemType'] in ('MATERIAL', 'CARD_EXP') and not key.startswith('p_char_'):
            user['inventory'][key] = 9999
    return user


def projection(user, tables):
    """Exclude server timestamps and protocol nicknames, retain the provisioned values."""
    status_keys = (*RESOURCE_STATUS, 'level', 'exp', 'maxAp', 'practiceTicket', 'progress', 'mainStageProgress')
    guide = [key for key in tables['story_table'] if 'guide' in key.lower()]
    return {
        'status': {key: user['status'][key] for key in status_keys},
        'guides': {key: user['status']['flags'].get(key) for key in guide},
        'chars': user['troop']['chars'],
        'groups': user['troop']['charGroup'],
        'dex': user['dexNav']['character'],
        'inventory': {key: user['inventory'].get(key) for key, row in tables['item_table']['items'].items()
                      if row['itemType'] in ('MATERIAL', 'CARD_EXP') and not key.startswith('p_char_')},
        'stages': {key: row.get('state') for key, row in user['dungeon']['stages'].items()},
    }


def validate_profile(user, tables):
    status = user['status']
    expected_status = {**RESOURCE_STATUS, 'level': tables['gamedata_const']['maxPlayerLevel'],
                       'maxAp': tables['gamedata_const']['playerApMap'][-1]}
    if any(type(status.get(key)) is not int or status[key] != value
           for key, value in expected_status.items()):
        raise ValueError('profile_status_resources')
    for key, item in tables['item_table']['items'].items():
        if (item['itemType'] in ('MATERIAL', 'CARD_EXP') and not key.startswith('p_char_')
                and user['inventory'].get(key) != 9999):
            raise ValueError('profile_inventory_resource')
    definitions = obtainable(tables)
    chars = user['troop']['chars']
    if {row['charId'] for row in chars.values()} != set(definitions) or len(chars) != len(definitions):
        raise ValueError('profile_character_set_mismatch')
    for key, row in chars.items():
        char_id = row['charId']
        definition = definitions[char_id]
        phase = len(definition['phases']) - 1
        if (key != str(row['instId']) or row['instId'] != int(key) or row['evolvePhase'] != phase
                or row['level'] != definition['phases'][phase]['maxLevel']
                or row['potentialRank'] != definition['maxPotentialLevel']
                or row['mainSkillLvl'] != len(definition['allSkillLvlup']) + 1
                or row['favorPoint'] != tables['favor_table']['maxFavor']
                or user['troop']['charGroup'][char_id]['favorPoint'] != row['favorPoint']
                or user['building']['chars'][key]['charId'] != char_id
                or user['dexNav']['character'][char_id]['charInstId'] != int(key)):
            raise ValueError('profile_character_limits: ' + char_id)
        nodes = row.get('tmpl') or {char_id: row}
        patch = tables['char_patch_table']['infos'].get(char_id)
        expected_nodes = set(patch['tmplIds']) if patch else {char_id}
        if set(nodes) != expected_nodes or (patch and row.get('currentTmpl') not in nodes):
            raise ValueError('profile_template_set: ' + char_id)
        for node_id, node in nodes.items():
            node_def = tables['char_patch_table']['patchChars'].get(node_id, definition)
            skill_defs = node_def['skills']
            if len(node['skills']) != len(skill_defs):
                raise ValueError('profile_skill_set: ' + node_id)
            for skill, skill_def in zip(node['skills'], skill_defs):
                if (skill['skillId'] != skill_def['skillId'] or skill['unlock'] != 1
                        or skill['specializeLevel'] != (len(skill_def['levelUpCostCond']) if phase == 2 else 0)):
                    raise ValueError('profile_skill_limits: ' + node_id)
            expected_equipment = {key for key, value in tables['uniequip_table']['equipDict'].items()
                                  if (value.get('tmplId') or value['charId']) == node_id}
            if set(node['equip']) != expected_equipment:
                raise ValueError('profile_equip_set: ' + node_id)
            for equip_id, equip in node['equip'].items():
                equip_def = tables['uniequip_table']['equipDict'][equip_id]
                owner = equip_def.get('tmplId') or equip_def['charId']
                limit = max(map(int, equip_def['itemCost'])) if equip_def['type'] == 'ADVANCED' else 1
                if owner != node_id or equip['level'] != limit or equip['locked'] != 0:
                    raise ValueError('profile_equip_limits: ' + equip_id)
            skin = node.get('skinId', node.get('skin'))
            if skin not in tables['skin_table']['charSkins']:
                raise ValueError('profile_unknown_skin')
    for squad in user['troop']['squads'].values():
        for slot in squad.get('slots', []):
            if slot and str(slot['charInstId']) not in chars:
                raise ValueError('profile_dangling_squad')
    for key in tables['story_table']:
        if 'guide' in key.lower() and type(user['status']['flags'].get(key)) is not int:
            raise ValueError('profile_guide_type')
        if 'guide' in key.lower() and user['status']['flags'][key] != 1:
            raise ValueError('profile_guide_unfinished')
    if user['status']['progress'] != max(row['setProgress'] for row in tables['story_table'].values()):
        raise ValueError('profile_story_progress')
    main = [key for key in tables['stage_table']['stages']
            if key.startswith('main_') and '#' not in key
            and user['dungeon']['stages'].get(key, {}).get('state') == 3]
    if user['status']['mainStageProgress'] != max(main):
        raise ValueError('profile_main_stage_progress')


def apply_owned_profile(server, work, port, config, phone, token, db_query, request):
    """Called before releasing the owned service to the client controller."""
    if not phone.startswith('000') or len(phone) != 11 or not phone.isdigit():
        raise ValueError('synthetic_profile_identity_required')
    if config['database']['host'] != '127.0.0.1' or config['server']['http'] != port:
        raise ValueError('profile_loopback_instance_mismatch')

    def query(sql):
        result = db_query(sql)
        if result.returncode:
            raise RuntimeError('private_profile_database_operation_failed')
        return result.stdout.strip()

    uid, stored_phone, stored_token = query('SELECT uid,phone,secret FROM account').split('\t')
    if not uid.isdecimal() or stored_phone != phone or stored_token != token:
        raise ValueError('profile_account_identity_mismatch')
    version = config['version']['Windows']
    login = request(port, '/account/login', {
        'token': token, 'platform': 2, 'clientVersion': version['clientVersion'],
        'assetsVersion': version['resVersion']})
    if login.get('result') != 0 or str(login.get('uid')) != uid:
        raise ValueError('profile_first_login_failed')
    before_hex = query('SELECT HEX(CAST(user AS CHAR)) FROM account WHERE uid=' + uid)
    before = json.loads(bytes.fromhex(before_hex))
    (work / 'profile-before.private.json').write_bytes(bytes.fromhex(before_hex))
    tables = tables_from(server)
    expected = build_profile(before, tables)
    validate_profile(expected, tables)
    if build_profile(expected, tables) != expected:
        raise ValueError('profile_not_idempotent')
    if len(obtainable(tables)) != 438:
        raise ValueError('fixed_profile_character_table_changed')
    raw = json.dumps(expected, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    (work / 'profile-after.private.json').write_bytes(raw)
    # The independent database is owned by this service. The hex literal avoids
    # quoting account data into a command line, and the old hash fences the write.
    update = ("UPDATE account SET user=CONVERT(0x" + raw.hex() + " USING utf8mb4) WHERE uid=" + uid
              + " AND phone='" + phone + "' AND SHA2(CAST(user AS CHAR),256)='"
              + sha256(bytes.fromhex(before_hex)) + "'")
    restore = "UPDATE account SET user=CONVERT(0x" + before_hex + " USING utf8mb4) WHERE uid=" + uid + " AND phone='" + phone + "';\n"
    (work / 'profile-restore.private.sql').write_text(restore, encoding='ascii')
    changed = query('START TRANSACTION; ' + update + '; SELECT ROW_COUNT(); COMMIT;')
    if changed != '1':
        raise ValueError('profile_write_conflict')
    actual_raw = bytes.fromhex(query('SELECT HEX(CAST(user AS CHAR)) FROM account WHERE uid=' + uid))
    (work / 'profile-db.private.json').write_bytes(actual_raw)
    actual = json.loads(actual_raw)
    validate_profile(actual, tables)
    if projection(actual, tables) != projection(expected, tables):
        raise ValueError('profile_database_readback_mismatch')
    sync = request(port, '/account/syncData', {}, headers={'secret': token})
    (work / 'profile-sync.private.json').write_text(json.dumps(sync, ensure_ascii=False), encoding='utf-8')
    validate_profile(sync['user'], tables)
    if sync.get('result') != 0 or projection(sync['user'], tables) != projection(expected, tables):
        raise ValueError('profile_sync_readback_mismatch')
    after_sync_raw = bytes.fromhex(query('SELECT HEX(CAST(user AS CHAR)) FROM account WHERE uid=' + uid))
    (work / 'profile-db-after-sync.private.json').write_bytes(after_sync_raw)
    after_sync = json.loads(after_sync_raw)
    if projection(after_sync, tables) != projection(sync['user'], tables):
        raise ValueError('profile_sync_database_disagreement')
    characters = expected['troop']['chars']
    report = {
        'profile': 'cn-2.8.01-max-test-account-v1', 'applied': True, 'uid_sha256': sha256(uid.encode()),
        'first_login_initialized': True, 'idempotent': True, 'database_verified': True, 'sync_verified': True,
        'guide_flags': len([key for key in tables['story_table'] if 'guide' in key.lower()]),
        'progress': expected['status']['progress'], 'player_level': expected['status']['level'],
        'main_stage_progress': expected['status']['mainStageProgress'],
        'characters': len(characters), 'favor_point': tables['favor_table']['maxFavor'],
        'elite_level_counts': {},
        'modules': sum(len(row['equip']) + sum(len(p['equip']) for p in row.get('tmpl', {}).values())
                       for row in characters.values()),
        'unlocked_stages': sum(row['state'] == 3 for row in expected['dungeon']['stages'].values()),
        'inventory_items': len(projection(expected, tables)['inventory']),
        'resources': RESOURCE_STATUS,
        'before_sha256': sha256(bytes.fromhex(before_hex)), 'after_sha256': sha256(raw),
        'database_sha256': sha256(actual_raw), 'database_after_sync_sha256': sha256(after_sync_raw),
        'table_sha256': {name: sha256((server / 'data/excel' / (name + '.json')).read_bytes()) for name in TABLE_NAMES},
    }
    for row in characters.values():
        key = str(row['evolvePhase']) + '/' + str(row['level'])
        report['elite_level_counts'][key] = report['elite_level_counts'].get(key, 0) + 1
    (work.parent / 'test-account-profile.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    return report
