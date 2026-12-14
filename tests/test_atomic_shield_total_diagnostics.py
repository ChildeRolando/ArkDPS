"""A bounded capture explanation cannot authorize a native shield total."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from atomic_hp import atomic_settlement_resolutions
from desktop_bridge import _shadow_diagnostics
from event_probe import event_processing_payload
from test_atomic_ledger_package import _shadow


def diagnostic():
    return dict(version=1,status='verified',reason=None,stage='emit',entry_zero=True,
                amount=10,blocks_opened=1,blocks_closed=1,layers=1,gate=None,action_class_index=None)


def test_only_bounded_detached_capture_fields_survive_without_promoting_shadow():
    note = _shadow()
    note['shield_total_capture'] = dict(diagnostic(),pointer='0xbad',shield_total=9999)
    before = deepcopy(note)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert row['shield_total_capture'] == diagnostic()
    assert row['shield_verified'] is False and note == before
    assert 'shield_total_capture' not in _shadow_diagnostics({'hp_context':[_shadow()]},limit=1)[0]


@pytest.mark.parametrize('key,value', [('version',True),('version',2),('status','ready'),
    ('reason','0xbad'),('stage','0xbad'),('entry_zero',1),('entry_zero',False),
    ('amount',True),('amount',float('inf')),('amount',float('nan')),('amount',-1),
    ('blocks_opened',True),('blocks_opened',8193),('blocks_closed',-1),
    ('blocks_closed',0),('layers',2),('gate','0xbad'),('gate',True),
    ('action_class_index',True),('action_class_index',1.5),('action_class_index',-1),
    ('action_class_index',65536),('action_class_index','0xbad')])
def test_bad_optional_capture_note_does_not_hide_the_original_shadow(key,value):
    note = _shadow(); note['shield_total_capture'] = diagnostic()
    note['shield_total_capture'][key] = value
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert 'shield_total_capture' not in row and row['event_sequence'] == 3


def test_unverified_first_gate_and_open_block_are_preserved_as_diagnostic_only():
    note = _shadow()
    note['shield_total_capture'] = dict(diagnostic(),status='unverified',reason='block_unclosed',
                                      stage='block',blocks_closed=0,layers=0)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert row['shield_total_capture'] == note['shield_total_capture']
    assert row['shield_verified'] is False


@pytest.mark.parametrize('status',['verified','unverified'])
@pytest.mark.parametrize('missing',['version','status','reason','stage','entry_zero','amount',
                                    'blocks_opened','blocks_closed','layers','gate','action_class_index'])
def test_a_missing_optional_field_drops_only_the_note_instead_of_crashing_shadow(status,missing):
    note = _shadow()
    capture = diagnostic()
    capture.update(status=status,reason=None if status=='verified' else 'tail_missing')
    capture.pop(missing)
    note['shield_total_capture'] = capture
    before = deepcopy(note)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert 'shield_total_capture' not in row and row['event_sequence'] == 3
    assert note == before


@pytest.mark.parametrize('gate',[
    'ActionNode.__Hotfix0_get_executeCondition','ActionUtil.__Hotfix0_CheckExecute','ActionUtil.__Hotfix0_RunActions',
    'BlockDamage.__Hotfix0_Execute','BlockDamage.__Hotfix0__AssignDynamicVar','BlockDamage.__Hotfix0_get_allowedSource',
    'BlockDamage.__Hotfix0_get_damageMask','BlockDamage.__Hotfix0_get_showShieldUI','Buff.__Hotfix0_OnTakeDamage',
    'IsBlackboardZero.__Hotfix0_get_allowedSource','IsBlackboardZero.__Hotfix0_Execute',
    'Blackboard.__Hotfix0_GetFpOrDefault','Blackboard.__Hotfix0_TryGetFP','Blackboard.__Hotfix0__TryGetNumber',
    'FinishBuff.__Hotfix0_get_allowedSource','FinishBuffsById.__Hotfix0_get_allowedSource',
    'SwitchMode.__Hotfix0_get_allowedSource','CreateEffect.__Hotfix0_get_allowedSource',
    'SetSharedFlag.__Hotfix0_get_allowedSource','SetSharedFlag.__Hotfix0_Execute',
    'Modifier.__Hotfix0_SetSharedFlag','Modifier.__Hotfix1_SetSharedFlag',
    'Buff.__Hotfix0__IsActionValid','Buff.__Hotfix0__RunActions','Buff.__Hotfix0__RunActionsCore',
    'BuffContainer.__Hotfix0_OnTakeDamage','DefaultGameMode.__Hotfix0_OnEntityApplyModifier',
    'DefaultGameMode.__Hotfix0_OnFinalizeEntityDamage','EmptyAnimator.__Hotfix0_OnTakeDamage',
    'Entity.__Hotfix0_ApplyModifier','Entity.__Hotfix0_DoApplyModifier','Entity.__Hotfix0_IsUnhurtableWithModifier',
    'Entity.__Hotfix0_OnAfterOutputDamage','Entity.__Hotfix0_OnAppliedModifier','Entity.__Hotfix0_OnTakeDamage',
    'Entity.__Hotfix0__OnApplyingModifier','Entity.__Hotfix0__OnBeforeApplyingModifier',
    'Entity.__Hotfix0__VerifyAbilityDamageMiss','Entity.__Hotfix0_get_buffContainer','MeshAnimator.__Hotfix0_OnTakeDamage',
    'Modifier.__Hotfix0_get_isCancelled','Modifier.__Hotfix0_get_source','Modifier.__Hotfix0_get_target',
    'SpController.__Hotfix0_OnTakeDamage','SpineAnimator.__Hotfix0_OnTakeDamage',
    'SpineAnimator.__Hotfix0__CheckShowDamageFlash','Unit.__Hotfix0_OnTakeDamage','Unit.__Hotfix0_get_animator'])
def test_a_known_failed_native_gate_is_preserved_without_pointer_values(gate):
    note = _shadow()
    note['shield_total_capture'] = dict(diagnostic(),status='unverified',reason='hotfix_unverified',gate=gate)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert row['shield_total_capture']['gate'] == gate and row['shield_verified'] is False


@pytest.mark.parametrize('index',[None,0,65535])
def test_action_class_index_is_a_bounded_metadata_index_not_a_pointer(index):
    note = _shadow()
    note['shield_total_capture'] = dict(diagnostic(),status='unverified',reason='action_unverified',
                                      action_class_index=index)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert row['shield_total_capture']['action_class_index'] == index


@pytest.mark.parametrize('classes',[[],[14150,14520,None],[0,65535]*32])
def test_complete_action_class_list_is_bounded_detached_diagnostic_only(classes):
    note = _shadow()
    note['shield_total_capture'] = dict(diagnostic(),status='unverified',reason='action_unverified',
                                      action_classes=classes)
    original = deepcopy(note)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert row['shield_total_capture']['action_classes'] == classes
    assert row['shield_verified'] is False and note == original
    row['shield_total_capture']['action_classes'].append(1)
    assert note == original


@pytest.mark.parametrize('classes',[None,True,'0xdead',[True],[-1],[65536],[1.5],[{}],[[1]],[1]*65])
def test_invalid_action_class_list_drops_only_the_extra_detail(classes):
    note = _shadow()
    note['shield_total_capture'] = dict(diagnostic(),status='unverified',reason='action_unverified',
                                      action_classes=classes)
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert 'action_classes' not in row['shield_total_capture']
    assert row['shield_total_capture']['reason'] == 'action_unverified'
    assert row['event_sequence'] == 3 and row['shield_verified'] is False


def test_verified_diagnostic_cannot_supply_a_missing_canonical_total():
    data = json.loads((Path(__file__).parent/'fixtures/atomic/dev24-tw8-components.json').read_text(encoding='utf-8'))
    case = next(item for item in data['cases'] if item['hit_sequence']==3215)
    raw = deepcopy(case['events'])
    hp,components = atomic_settlement_resolutions(raw,8,4,baseline_sequence=case['baseline_sequence'])
    hit = next(event for event in raw if event['sequence']==3215)
    payload = event_processing_payload(dict(hit,shield_total_capture=diagnostic()),atomic_hp=hp)
    assert hp == {3215:0} and components == {}
    assert payload['shield_absorbed'] == 210.77203369140625
    assert 'damage_components' not in payload
    assert raw == case['events']


def test_a_missing_original_is_visible_without_inventing_a_business_sequence_or_binding():
    note = _shadow()
    note['event_sequence'] = None
    note['shield_total_capture'] = dict(diagnostic(),status='unverified',reason='unbound_original')
    row, = _shadow_diagnostics({'hp_context':[note]},limit=1)
    assert row['event_sequence'] is None and row['frame_attribution_verified'] is False
    assert row['shield_total_capture']['reason'] == 'unbound_original'
    assert row['shield_verified'] is False
    note.pop('shield_total_capture')
    assert _shadow_diagnostics({'hp_context':[note]},limit=1) == []


def test_an_unbound_shadow_cannot_use_a_claimed_verified_total_diagnostic():
    note = _shadow(); note['event_sequence'] = None
    note['shield_total_capture'] = diagnostic()
    assert _shadow_diagnostics({'hp_context':[note]},limit=1) == []
