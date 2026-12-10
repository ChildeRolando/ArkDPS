import hashlib
import json

import pytest

from acceptance.local_runtime.prepare_sdk_route import freeze_synthetic_identity
from acceptance.local_runtime.sdk_route_observer import validate_synthetic_identity, validate_policy, public_receipt


def test_frozen_private_identity_uses_controller_relative_contract(tmp_path):
    identity={'phone':'00012345678','password':'synthetic-fixture-password'}
    source=tmp_path/'owned.json'; source.write_text(json.dumps(identity))
    root=tmp_path/'run'; root.mkdir()
    path,descriptor=freeze_synthetic_identity(source,root)
    assert descriptor['path']=='private-inputs/synthetic-account.json'
    assert path==root/descriptor['path']
    assert json.loads(path.read_text())==identity
    assert descriptor['sha256']==hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(FileExistsError): freeze_synthetic_identity(source,root)


@pytest.mark.parametrize('identity',[
    {'phone':'13812345678','password':'synthetic-fixture-password'},
    {'phone':'00012345678','password':'short'},
    {'phone':'00012345678','password':'quote-"-not-a-valid-password'},
    {'phone':'00012345678','password':'synthetic-fixture-password','token':'unexpected'},
])
def test_only_explicit_synthetic_identity_is_accepted(identity):
    with pytest.raises(ValueError,match='only_owned_synthetic_identity_allowed'):
        validate_synthetic_identity(identity)


def test_sdk_basic_preserves_exact_token_query_privately():
    token='0123456789abcdef0123456789abcdef'
    source='https://as.hypergryph.com/user/info/v1/basic?token='+token
    local='http://127.0.0.1:23996/user/info/v1/basic?token='+token
    policy={'schema':1,'candidate':True,'routes':[{'original':source,'local':local}]}
    validate_policy(policy)
    for bad in [local.split('?')[0],local[:-1]+'0',local+'&other=1',local.replace('basic','elsewhere')]:
        with pytest.raises(ValueError): validate_policy({**policy,'routes':[{'original':source,'local':bad}]})
    assert public_receipt({'event_journal':[{'private_target':source,'target':source.split('?')[0]}]})=={
        'event_journal':[{'target':source.split('?')[0]}]}


@pytest.mark.parametrize('seconds',[0,36,45,120])
def test_freeze_rejects_windows_that_exceed_the_fixed_owner_budget(monkeypatch,seconds):
    from acceptance.local_runtime import prepare_sdk_route as prepare
    def unexpected_input_read(*args):
        raise AssertionError('invalid window reached input preparation')
    monkeypatch.setattr(prepare,'assert_plain',unexpected_input_read)
    with pytest.raises(ValueError,match='45-second owner budget'):
        prepare.freeze(None,900,observation_seconds=seconds)
