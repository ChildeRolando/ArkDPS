"""Opt-in pinned LocalArknights protocol check; never launches a game or follows URLs."""
import hashlib
import json
import re
import secrets
from urllib.parse import urlsplit


def digest(value):
    return hashlib.sha256(str(value).encode('utf-8')).hexdigest()


def url_summary(value):
    if not isinstance(value, str): return {'type':type(value).__name__}
    parsed = urlsplit(value)
    target = None
    if parsed.scheme in ('http','https') and parsed.hostname:
        target = parsed.scheme+'://'+parsed.hostname+(':'+str(parsed.port) if parsed.port else '')+parsed.path
    return {'chars':len(value),'sha256':digest(value),'target':target,
            'loopback':parsed.hostname == '127.0.0.1','requested':False}


def url_fields(value, prefix=''):
    result = {}
    if isinstance(value, dict):
        for key, item in value.items(): result.update(url_fields(item,prefix+'/'+key))
    elif isinstance(value, list):
        for index,item in enumerate(value): result.update(url_fields(item,prefix+'/'+str(index)))
    elif isinstance(value,str) and value.startswith(('http://','https://')):
        result[prefix] = url_summary(value)
    return result


def verify_protocol(request, port, work, config, registered, logged_in, db_query):
    checks, transcript = [], []
    report = {'runtime_ready':False,'client_verified':False,'checks':checks,'pass':False}
    def check(name, condition):
        checks.append({'name':name,'pass':bool(condition)})
        if not condition: raise AssertionError('protocol_'+name)
    def call(path, data=None, *, headers=None):
        reply = request(port,path,data,headers=headers)
        transcript.append({'path':path,'request':data,'headers':headers,'response':reply})
        return reply
    def database(sql):
        result = db_query(sql)
        if result.returncode != 0: raise RuntimeError('protocol_database_query_failed')
        return result.stdout.strip()
    try:
        token = logged_in['data']['token']
        check('registration_password_token_link', registered['result']==0 and logged_in['status']==0
              and registered['token']==token and re.fullmatch('[0-9a-f]{32}',token) is not None)
        row = database('SELECT uid,secret FROM account').split('\t')
        check('single_database_identity',len(row)==2 and row[0].isdigit() and row[1]==token)
        uid = row[0]
        grant = call('/user/oauth2/v2/grant',{'token':token})
        check('grant_code_uid',grant.get('status')==0 and grant.get('type')=='A'
              and grant.get('data',{}).get('code')==token and str(grant['data'].get('uid'))==uid)
        u8 = call('/u8/user/v1/getToken',{'extension':{'code':grant['data']['code']}})
        check('u8_token_uid_channel',u8.get('result')==0 and str(u8.get('uid'))==uid
              and str(u8.get('channelUid'))==uid and u8.get('token')==token and u8.get('isGuest')==0
              and json.loads(u8.get('extension','null'))=={'isGuest':False})
        version = config['version']['Windows']
        login = call('/account/login',{'token':u8['token'],'platform':2,
            'clientVersion':version['clientVersion'],'assetsVersion':version['resVersion']})
        check('account_login_secret_uid',login.get('result')==0 and str(login.get('uid'))==uid
              and login.get('secret')==token and login.get('token')==token and login.get('serviceLicenseVersion')==0)
        check('account_login_nested_data',isinstance(login.get('data'),dict)
              and all(login['data'].get(key)==login.get(key) for key in ('result','uid','secret','token','serviceLicenseVersion')))
        # Unique marker in this new, isolated synthetic account proves syncData is
        # reading this DB user, not merely returning an anonymous default JSON.
        marker = 'ARK50_'+secrets.token_hex(12)
        database("UPDATE account SET user=JSON_SET(user,'$.status.nickName','"+marker+"') WHERE uid="+uid)
        sync = call('/account/syncData',{},headers={'secret':login['secret']})
        user, delta = sync.get('user'), sync.get('playerDataDelta')
        check('sync_result_user',sync.get('result')==0 and isinstance(sync.get('ts'),int) and isinstance(user,dict))
        check('sync_same_database_user',isinstance(user.get('status'),dict) and user['status'].get('nickName')==marker)
        check('sync_core_objects',all(isinstance(user.get(key),dict) for key in ('status','troop','inventory','dungeon')))
        check('sync_delta_objects',isinstance(delta,dict) and set(delta)=={'modified','deleted'}
              and isinstance(delta['modified'],dict) and isinstance(delta['deleted'],dict))
        stored_marker = database("SELECT JSON_UNQUOTE(JSON_EXTRACT(user,'$.status.nickName')) FROM account WHERE uid="+uid)
        check('sync_persisted_user',stored_marker==marker)
        report['identity'] = {'uid_sha256':digest(uid),'credential_sha256':digest(token),
            'token_code_u8_secret_equal':True,'sync_marker_sha256':digest(marker),'database_user_correlated':True,
            'registration_uid_placeholder':registered.get('uid')}
        report['sync'] = {'result':sync['result'],'ts_type':'integer','user_fields':sorted(user),
            'core_types':{key:type(user[key]).__name__ for key in ('status','troop','inventory','dungeon')},
            'delta':{key:{'type':type(delta[key]).__name__,'fields':sorted(delta[key])} for key in delta}}
        latest = call('/api/game/get_latest?platform=Windows')
        info = call('/api/game/get_latest_game_info?platform=Windows')
        check('latest_version_pkg_string',latest.get('action')==0 and latest.get('version')=='80.0.0'
              and latest.get('request_version')=='80.0.0' and latest.get('state')==0 and latest.get('launcher_action')==0
              and 'patch' in latest and latest['patch'] is None and latest.get('pkg',{}).get('packs')=='[]'
              and latest['pkg'].get('file_path')==config.get('file_path') and 'update_info' not in latest)
        package = info.get('update_info',{}).get('package',{})
        check('game_info_version_package_array',info.get('version')=='80.0.0' and info.get('client_version')=='2.8.01'
              and info.get('action')==0 and info.get('update_type')==0 and type(package.get('packs')) is list
              and package['packs']==[] and info['update_info'].get('patch') is None and 'pkg' not in info)
        wrapped = call('/')
        check('cn_signed_string_wrapper',set(wrapped)=={'sign','content'}
              and wrapped['sign']==config['network'].get('sign') and isinstance(wrapped['content'],str))
        cn = json.loads(wrapped['content'])
        flat = call('/api/remote_config/1/prod/default/Windows/network_config')
        check('windows_flat_v080',flat.get('funcVer')=='V080' and 'content' not in flat and 'configs' not in flat
              and cn.get('funcVer')=='V080' and all(flat.get(k)==cn['configs']['V080']['network'].get(k)
                                                  for k in ('gs','as','u8','hv','hu')))
        expected_paths = {'gs':'/','as':'/','u8':'/u8','hv':'/config/prod/official/{0}/version','hu':'/assetbundle/official'}
        for key,path in expected_paths.items():
            parsed = urlsplit(flat[key])
            check('local_network_'+key,parsed.hostname=='127.0.0.1' and parsed.port==port
                  and (parsed.path or '/')==path and not parsed.query and not parsed.username)
        global_reply = call('/config/prod/official/network_config')
        check('global_signed_string_wrapper',set(global_reply)=={'sign','content'}
              and global_reply['sign']==config['global_net'].get('sign') and isinstance(global_reply['content'],str))
        global_net = json.loads(global_reply['content'])
        expected = config['global_net']
        check('official_is_global_net',global_net.get('funcVer')==expected['funcVer']
              and global_net.get('configVer')==expected['configVer'] and global_reply['sign']==expected['sign']
              and set(global_net.get('configs',{}))==set(expected['configs']))
        app = call('/app/v1/config?appCode=ark50-synthetic')
        check('app_config_status',app.get('status')==0 and isinstance(app.get('data'),dict))
        report['versions'] = {
            '/api/game/get_latest':{'version':latest['version'],'request_version':latest['request_version'],
                'packs_type':type(latest['pkg']['packs']).__name__,'patch':latest['patch'],
                'pkg_file_path':url_summary(latest['pkg'].get('file_path'))},
            '/api/game/get_latest_game_info':{'version':info['version'],'client_version':info['client_version'],
                'packs_type':type(package['packs']).__name__,'update_type':info['update_type']}}
        report['bootstrap'] = {'windows_form':'flat V080','cn_form':'sign + content JSON string','cn_sign_type':type(wrapped['sign']).__name__,
            'official_form':'global_net (YoStar), not CN','global_func_ver':global_net['funcVer'],
            'network_paths':expected_paths,'sdk_authentication_roots_proven':False}
        report['external_metadata'] = {'latest_pkg_file_path':url_summary(latest['pkg'].get('file_path')),
            'app_config':url_fields(app),'scope':'Metadata inspected only; URLs not followed. Not whole-chain offline or M2 acceptance.'}
        report['pass'] = True
        return report
    finally:
        (work/'protocol-transcript.private.json').write_text(json.dumps(transcript,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        (work/'protocol-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
