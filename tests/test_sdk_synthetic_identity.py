import hashlib
import json

import pytest

from acceptance.local_runtime.prepare_sdk_route import freeze_synthetic_identity
from acceptance.local_runtime.sdk_route_observer import validate_synthetic_identity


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
