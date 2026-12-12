import json
import pytest
from acceptance.local_runtime.prepare_sdk_route import local_service_policy


def service_request(port, path, body=None):
    assert port == 24018
    origin = 'http://127.0.0.1:24018'
    if path.startswith('/api/game/'):
        return {'version': '80.0.0', 'pkg': {'packs': '[]'}}
    if path.endswith('/network_config'):
        return {'funcVer': 'V080', 'gs': origin, 'as': origin, 'u8': origin + '/u8',
                'hv': origin + '/config/prod/official/{0}/version', 'hu': origin + '/assetbundle/official'}
    if path.endswith('/token_by_phone_password'):
        assert body['phone'].startswith('000') and 'password' in body
        return {'status': 0, 'data': {'token': 'a' * 32}}
    assert path == '/user/oauth2/v2/grant' and body == {'token': 'a' * 32}
    return {'status': 0, 'data': {'code': 'a' * 32}}


@pytest.fixture
def account(tmp_path):
    path = tmp_path / 'test-account.private.json'
    path.write_text(json.dumps({'phone': '00012345678', 'password': 'test_' + 'a' * 24}), encoding='utf-8')
    return path


def test_fresh_policy_preserves_actual_query_and_never_reuses_old_token(account):
    path = local_service_policy('http://127.0.0.1:24018', account, service_request)
    policy = json.loads(path.read_text(encoding='utf-8'))
    assert len(policy['routes']) == 11
    for route in policy['routes']:
        assert route['local'].startswith('http://127.0.0.1:24018/')
        if '?token=' in route['original']:
            assert route['local'].split('?')[1] == route['original'].split('?')[1] == 'token=' + 'a' * 32
    assert account.read_text().find('test_') > 0
    assert 'test_' not in path.read_text()
    second = local_service_policy('http://127.0.0.1:24018', account, service_request)
    assert path != second and path.exists()


@pytest.mark.parametrize('service', ['https://127.0.0.1:24018', 'http://localhost:24018',
                                    'http://127.0.0.1:65536', 'http://127.0.0.1:24018/?secret=x'])
def test_invalid_service_never_sends_credentials(account, service):
    def forbidden(*args): pytest.fail('credentials sent to invalid service')
    with pytest.raises(ValueError): local_service_policy(service, account, forbidden)
    assert list(account.parent.glob('client-policy-*')) == []


@pytest.mark.parametrize('fault', ['external_network', 'wrong_version_shape', 'rejected_password', 'wrong_grant'])
def test_contract_mismatch_never_publishes_policy(account, fault):
    def request(port, path, body=None):
        value = service_request(port, path, body)
        if fault == 'external_network' and path.endswith('network_config'): value['as'] = 'https://external.invalid'
        if fault == 'wrong_version_shape' and path.startswith('/api/game/'): value['pkg']['packs'] = []
        if fault == 'rejected_password' and path.endswith('token_by_phone_password'): value['status'] = 1
        if fault == 'wrong_grant' and path.endswith('/grant'): value['data']['code'] = 'b' * 32
        return value
    with pytest.raises(ValueError): local_service_policy('http://127.0.0.1:24018', account, request)
    assert list(account.parent.glob('client-policy-*')) == []


def test_missing_local_service_publishes_nothing(account):
    def unavailable(*args): raise ConnectionRefusedError(10061, 'owned loopback service unavailable')
    with pytest.raises(ConnectionRefusedError):
        local_service_policy('http://127.0.0.1:24018', account, unavailable)
    assert list(account.parent.glob('client-policy-*')) == []
