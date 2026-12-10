import pytest

from acceptance.local_runtime.coexistence import positive_sample


def test_control_trigger_uses_event_statistics_instead_of_display_counter_rows():
    sample = {'session': [123, 4], 'frame': 500, 'game_time': 16.7,
              'battle_id': 'sandbox-1', 'event_status': 'recording',
              'event_watermark': {'sequence': 9, 'frame': 499},
              # display_sample() emits compatibility counter rows without observed_damage.
              'rows': [{'id': 'char_1045_svash2', 'damage': 999}],
              'statistics': {'rows': {'char_1045_svash2': {'observed_damage': 20}}}}
    trigger = positive_sample(sample)
    assert trigger == {key: sample[key] for key in
                       ('session', 'frame', 'game_time', 'event_status', 'battle_id', 'event_watermark')}
    sample['statistics']['rows'] = {}
    assert positive_sample(sample) is None


@pytest.mark.parametrize('amount', [None, 0, True, float('nan'), float('inf')])
def test_control_trigger_rejects_unknown_or_invalid_observed_amount(amount):
    assert positive_sample({'event_status': 'recording',
                            'statistics': {'rows': {'operator': {'observed_damage': amount}}}}) is None


def test_unavailable_event_source_cannot_trigger_from_stale_positive_statistics():
    assert positive_sample({'event_status': 'gap',
                            'statistics': {'rows': {'operator': {'observed_damage': 20}}}}) is None
