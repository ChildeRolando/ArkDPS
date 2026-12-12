"""Validator regressions; the opt-in Java/MySQL run supplies the wire evidence."""
import copy
import json
import re
from types import SimpleNamespace

import pytest

from acceptance.local_runtime.protocol_fixture import verify_protocol, url_summary
from acceptance.local_runtime.serve import WINDOWS_ASSETS


@pytest.fixture
def wire(tmp_path):
    token, uid, port = 'a'*32, 17, 19001
    net = {key:'http://127.0.0.1:'+str(port)+path for key,path in {
        'gs':'/','as':'/','u8':'/u8','hv':'/config/prod/official/{0}/version','hu':'/assetbundle/official'}.items()}
    cn = {'funcVer':'V080','configs':{'V080':{'network':net}}}
    global_net = {'sign':'synthetic-sign','funcVer':'V074','configVer':'5','configs':{'V074':{'network':{}}}}
    config = {'version':{'Windows':{'clientVersion':'2.8.01','resVersion':WINDOWS_ASSETS}},
              'network':cn,'global_net':global_net,'file_path':'https://download.invalid/pkg?signature=private'}
    data = {'result':0,'uid':uid,'token':token,'secret':token,'serviceLicenseVersion':0}
    replies = {
        '/user/oauth2/v2/grant':{'status':0,'type':'A','data':{'code':token,'uid':str(uid)}},
        '/u8/user/v1/getToken':{'result':0,'uid':uid,'channelUid':uid,'token':token,'isGuest':0,'extension':'{"isGuest":false}'},
        '/account/login':{**data,'data':data.copy()},
        '/account/syncData':{'result':0,'ts':1,'user':{'status':{},'troop':{},'inventory':{},'dungeon':{}},
                             'playerDataDelta':{'modified':{},'deleted':{}}},
        '/api/game/get_latest?platform=Windows':{'action':0,'version':'80.0.0','request_version':'80.0.0',
            'state':0,'launcher_action':0,'patch':None,'pkg':{'packs':'[]','file_path':config['file_path']}},
        '/api/game/get_latest_game_info?platform=Windows':{'version':'80.0.0','client_version':'2.8.01',
            'action':0,'update_type':0,'update_info':{'patch':None,'package':{'packs':[]}}},
        '/':{'sign':None,'content':json.dumps(cn)},
        '/api/remote_config/1/prod/default/Windows/network_config':{'funcVer':'V080',**net},
        '/config/prod/official/network_config':{'sign':global_net['sign'],'content':json.dumps(global_net)},
        '/app/v1/config?appCode=ark50-synthetic':{'status':0,'data':{
            'agreementUrl':{'privacy':'https://docs.invalid/privacy?token=secret'},
            'customerServiceUrl':'https://service.invalid/help?hg_token={hg_token}'}}
    }
    class Wire:
        marker = None
        break_marker = False
        def query(self, sql):
            if sql == 'SELECT uid,secret FROM account': return SimpleNamespace(returncode=0,stdout=str(uid)+'\t'+token+'\n')
            if sql.startswith('UPDATE account SET user=JSON_SET'):
                self.marker = re.search("nickName','([^']+)'",sql).group(1)
                return SimpleNamespace(returncode=0,stdout='')
            assert sql.startswith('SELECT JSON_UNQUOTE(JSON_EXTRACT')
            return SimpleNamespace(returncode=0,stdout=self.marker+'\n')
        def request(self, actual_port, path, body=None, *, headers=None):
            assert actual_port == port
            reply = copy.deepcopy(replies[path])
            if path == '/account/syncData':
                assert headers == {'secret':token}
                reply['user']['status']['nickName'] = 'anonymous' if self.break_marker else self.marker
            return reply
        def run(self):
            return verify_protocol(self.request,port,tmp_path,config,{'result':0,'uid':0,'token':token},
                {'status':0,'data':{'token':token}},self.query)
    return Wire(), replies, tmp_path


def test_full_validator_preserves_private_chain_but_publishes_only_fingerprints(wire):
    client, replies, path = wire
    report = client.run()
    assert report['pass'] and report['identity']['database_user_correlated']
    assert report['bootstrap']['cn_sign_type'] == 'NoneType'
    public = json.dumps(report)
    assert 'a'*32 not in public and 'hg_token=' not in public and '?token=secret' not in public
    transcript = json.loads((path/'protocol-transcript.private.json').read_text())
    assert transcript[0]['request']['token'] == 'a'*32
    assert next(row for row in transcript if row['path']=='/account/syncData')['headers']['secret'] == 'a'*32


@pytest.mark.parametrize('fault, expected', [
    ('grant_uid','grant_code_uid'),('u8_token','u8_token_uid_channel'),('login_secret','account_login_secret_uid'),
    ('anonymous_sync','sync_same_database_user'),('delta_array','sync_delta_objects'),
    ('latest_array','latest_version_pkg_string'),('info_string','game_info_version_package_array'),
    ('flat_wrapper','cn_signed_string_wrapper'),('unexpected_sign','cn_signed_string_wrapper'),('global_cn','official_is_global_net')])
def test_http_success_cannot_hide_broken_identity_or_response_format(wire, fault, expected):
    client, replies, path = wire
    if fault == 'grant_uid': replies['/user/oauth2/v2/grant']['data']['uid'] = '18'
    if fault == 'u8_token': replies['/u8/user/v1/getToken']['token'] = 'b'*32
    if fault == 'login_secret': replies['/account/login']['secret'] = 'b'*32
    if fault == 'anonymous_sync': client.break_marker = True
    if fault == 'delta_array': replies['/account/syncData']['playerDataDelta']['deleted'] = []
    if fault == 'latest_array': replies['/api/game/get_latest?platform=Windows']['pkg']['packs'] = []
    if fault == 'info_string': replies['/api/game/get_latest_game_info?platform=Windows']['update_info']['package']['packs'] = '[]'
    if fault == 'flat_wrapper': replies['/'] = {'funcVer':'V080'}
    if fault == 'unexpected_sign': replies['/']['sign'] = 'unexpected-sign'
    if fault == 'global_cn':
        row = replies['/config/prod/official/network_config']
        row['content'] = row['content'].replace('V074','V080')
    with pytest.raises(AssertionError,match='protocol_'+expected): client.run()
    report = json.loads((path/'protocol-report.json').read_text())
    assert not report['pass'] and report['checks'][-1] == {'name':expected,'pass':False}


def test_public_url_metadata_removes_queries_and_credentials_without_following():
    report = url_summary('https://account:password@example.invalid/help?token=private#fragment')
    assert report['target'] == 'https://example.invalid/help'
    assert not report['requested'] and not report['loopback']
