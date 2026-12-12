"""Run the pinned ARK-40 local server and verify it with a synthetic account."""

import argparse
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from difflib import unified_diff
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit
from zipfile import ZipFile


PIN = '7bb8769dab9ea6c77e71b4dc6b2a13d0dd5afb62'
JAR = 'hypergryph-v 0.5.3.0 Beta.jar'
JAR_SHA = '8f0763ecf61af0b433520dc2f13491829caa9e0eca96adfa9e76ecc1ef75ea47'
MYSQL_ZIP_SHA = '28e9eda019d88eff4478d811ea2110b83f02a3966be157fe91cc55def3ab0d4d'
SERVER_ZIP_SHA = '5873f7ec7d424bbc30026f435437217049d9ac190366b03b0d4c4438c343219c'
WINDOWS_ASSETS = '26-11-27-15-08-30-14016618'
WINDOWS_ASSETS_MANIFEST_SHA = '050137925e2c636f5020673e5050f36e1c5ac0ba871461718352ddd86462b8b0'
WINDOWS_MANIFEST_VERSIONS = {
    WINDOWS_ASSETS_MANIFEST_SHA: WINDOWS_ASSETS,
    '7a5a871211f06f0e5372b895d0a8780c383ff518f4b495676466c174a2a00a23': '26-12-04-09-50-50-85827892',
}
WINDOWS_OVERLAY_INDEX_SHA = 'c16aa186ce6a96e5e09c298d617fc569522044f0965b4de3981f1cc7585fdc24'
WINDOWS_OVERLAY = PurePosixPath('Arknights_Data/PersistentData/Bundles')
WINDOWS_BOOTSTRAP = '/api/remote_config/1/prod/default/Windows/network_config'
CORE_TARGETS = ('gs', 'u8', 'hv', 'hu')


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def require_hash(path, expected):
    if sha256(path) != expected:
        raise ValueError(f'Checksum mismatch for {path.name}')


def select_manifest(manifest):
    """Only manifest-only runs may use the newer, already installed PC resource set."""
    if manifest is None:
        return WINDOWS_ASSETS, WINDOWS_ASSETS_MANIFEST_SHA
    data = manifest.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    version = WINDOWS_MANIFEST_VERSIONS.get(digest)
    if version is None or json.loads(data).get('versionId') != version:
        raise ValueError('Unknown or inconsistent Windows resource manifest')
    return version, digest


def write_json(path, contents):
    path.write_text(json.dumps(contents, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def database_query(command, query):
    return subprocess.run(command, input=query, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding='utf-8', timeout=15,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def stage_windows_overlay(client, index, destination):
    index_bytes = index.read_bytes()
    if hashlib.sha256(index_bytes).hexdigest() != WINDOWS_OVERLAY_INDEX_SHA:
        raise ValueError('Frozen Windows overlay index checksum mismatch')
    staged = {}
    for row in json.loads(index_bytes):
        path = PurePosixPath(row['path'])
        relative = path.relative_to(WINDOWS_OVERLAY)
        # The pinned server route accepts a single flat filename, so retain directory names.
        name = '_'.join(relative.parts)
        if (not name or '..' in name or '\\' in name or ':' in name or name.casefold() in staged
                or name.casefold() == 'ark40-absent.dat' or row['size'] <= 0):
            raise ValueError(f'Invalid or duplicate Windows resource route for {path}')
        staged[name.casefold()] = (name, path, row)
    destination.mkdir(parents=True)
    for name, path, row in staged.values():
        source = client.joinpath(*path.parts)
        if source.stat().st_size != row['size']:
            raise ValueError(f'Frozen Windows resource size mismatch for {path}')
        target = destination / name
        shutil.copyfile(source, target)
        require_hash(target, row['sha256'])
    require_hash(destination / 'hot_update_list.json', WINDOWS_ASSETS_MANIFEST_SHA)
    name, path, row = min((entry for entry in staged.values() if entry[1].suffix == '.ab'),
                          key=lambda entry: (entry[2]['size'], entry[0]))
    return {'index_sha256': WINDOWS_OVERLAY_INDEX_SHA, 'files': len(staged),
            'bytes': sum(row['size'] for _, _, row in staged.values()),
            'probe': {'name': name, **row}}


def extract(archive_path, prefix, destination, include):
    with ZipFile(archive_path) as archive:
        for entry in archive.infolist():
            if entry.is_dir() or not entry.filename.startswith(prefix):
                continue
            name = PurePosixPath(entry.filename[len(prefix):])
            if name.is_absolute() or '..' in name.parts or any(':' in p or '\\' in p for p in name.parts):
                raise ValueError(f'Unexpected archive path {name}')
            if include(name):
                output = destination.joinpath(*name.parts)
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, output.open('wb') as target:
                    shutil.copyfileobj(source, target)


def new_ports(http_port):
    with socket.socket() as db, socket.socket() as http:
        http.bind(('127.0.0.1', http_port))
        db.bind(('127.0.0.1', 0))
        return db.getsockname()[1], http.getsockname()[1]


def loopback_jar(server_zip, original, javac, work):
    package = 'com/hypergryph/arknights/'
    beans = ('game/autochessRoom/RoomServer', 'game/autochessBattle/AutoChessBattleServer')
    patches = {bean: ('public void afterPropertiesSet() throws Exception {',
                      'public void afterPropertiesSet() throws Exception {\n'
                      '        if (Boolean.getBoolean("ark40.loopback")) { return; }') for bean in beans}
    patches['http'] = ('        Connector httpConnector = initiateHttpConnector();\n'
                       '        allowBracketChars(httpConnector);\n'
                       '        tomcat.addAdditionalTomcatConnectors(httpConnector);',
                       '        if (!Boolean.getBoolean("ark40.loopback")) {\n'
                       '            Connector httpConnector = initiateHttpConnector();\n'
                       '            allowBracketChars(httpConnector);\n'
                       '            tomcat.addAdditionalTomcatConnectors(httpConnector);\n'
                       '        }')
    patches['asset/official'] = ('        File file = new File(dir, fileName);',
                                 '        File file = new File(dir, fileName);\n'
                                 '        if (Boolean.getBoolean("ark40.loopback") && (!file.isFile() || file.length() == 0)) {\n'
                                 '            response.sendError(HttpStatus.NOT_FOUND.value());\n'
                                 '            return;\n'
                                 '        }')
    build = work / 'loopback-build'
    originals = build / 'dependencies'
    extract(original, 'BOOT-INF/', originals, lambda p: p.parts[0] in {'classes', 'lib'})
    changes = []
    sources = []
    with ZipFile(server_zip) as archive:
        for name, (before, after) in patches.items():
            relative = package + name + '.java'
            source = archive.read(f'LocalArknights-{PIN}/src/main/java/{relative}').decode('utf-8')
            if source.count(before) != 1:
                raise ValueError(f'Expected one loopback patch site in {relative}')
            patched = source.replace(before, after)
            changes.extend(unified_diff(source.splitlines(keepends=True), patched.splitlines(keepends=True),
                                        f'a/{relative}', f'b/{relative}'))
            output = build / 'src' / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(patched, encoding='utf-8')
            sources.append(str(output))
    (work / 'loopback-source.diff').write_text(''.join(changes), encoding='utf-8')
    compiled = build / 'compiled'
    compiled.mkdir()
    subprocess.run([str(javac), '--release', '17', '-parameters', '-encoding', 'UTF-8', '-cp',
                    f'{originals / "classes"};{originals / "lib" / "*"}', '-d', str(compiled), *sources],
                   timeout=60, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    replacements = {'BOOT-INF/classes/' + p.relative_to(compiled).as_posix(): p
                    for p in compiled.rglob('*.class')}
    result = original.with_name('ark40-localarknights-loopback.jar')
    with ZipFile(original) as archive, ZipFile(result, 'w') as output:
        if not replacements.keys() <= set(archive.namelist()):
            raise ValueError('Local fixture would add unexpected classes to upstream JAR')
        for entry in archive.infolist():
            patch = replacements.get(entry.filename)
            output.writestr(entry, patch.read_bytes() if patch else archive.read(entry))
    return result


def set_endpoints(config, host_url, port):
    config['server'].update(url=host_url, ip='127.0.0.1', http=port, https=port, port=port,
                            enableServer=True, captcha=False, GMKey=secrets.token_hex(24))
    config['assets'].update(cdnBase='http://127.0.0.1:1/disabled', enableRedirect=False,
                            redirectUrl='', localFiles=[])
    config['battle']['debug'] = False
    for channel in config['network']['configs'].values():
        for key, value in channel['network'].items():
            if isinstance(value, str) and value.startswith(('http://', 'https://', '{server}')):
                path = urlsplit(value.replace('{server}', host_url).replace('{port}', str(port))).path
                channel['network'][key] = host_url + path


def start(stack, command, log, cwd, *, env=None):
    output = stack.enter_context(log.open('wb'))
    process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                               stdout=output, stderr=subprocess.STDOUT,
                               creationflags=subprocess.CREATE_NO_WINDOW, env=env)
    stack.callback(stop, process)
    return process


def stop(process):
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=15)


def shutdown_database(process, admin, defaults):
    result = subprocess.run([str(admin), f'--defaults-file={defaults}', 'shutdown'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode == 0:
        process.wait(timeout=15)


def identity(process):
    times = [wintypes.FILETIME() for _ in range(4)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    if not kernel.GetProcessTimes(int(process._handle), *(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    ticks = times[0].dwLowDateTime + (times[0].dwHighDateTime << 32)
    started = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks // 10)
    return {'pid': process.pid, 'created_utc': started.isoformat()}


def wait_for(process, ready, label, timeout=75):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f'{label} process exited with {process.returncode}')
        if ready():
            return
        time.sleep(0.5)
    raise TimeoutError(f'{label} failed to become ready within {timeout} seconds')


def request(port, path, data=None, *, raw=False, status=200, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        if data is None:
            conn.request('GET', path, headers=headers or {})
        else:
            conn.request('POST', path, json.dumps(data), {'Content-Type': 'application/json', **(headers or {})})
        response = conn.getresponse()
        if response.status != status:
            raise RuntimeError(f'{path} returned HTTP {response.status}')
        body = response.read()
        return body if raw else json.loads(body)
    finally:
        conn.close()


def listener_addresses(pid):
    # A hidden console can emit a localized OEM header even under Python UTF-8
    # mode. Match only the ASCII TCP columns, and strictly decode the address.
    rows = subprocess.run(['netstat', '-ano'], capture_output=True,
                          timeout=10, check=True).stdout.splitlines()
    owner = str(pid).encode('ascii')
    return sorted({fields[1].decode('ascii') for row in rows for fields in [row.split()]
                   if len(fields) == 5 and fields[0] == b'TCP' and fields[4] == owner
                   and fields[2] in {b'0.0.0.0:0', b'[::]:0'}})


def verify_fixture(request_client, port, work, service_receipt, bootstrap_reply, version):
    fixture = request_client(port)
    client = fixture['client']
    trace = client.get('registration', {}).get('trace')
    matching = []
    if trace:
        # The response can arrive before Tomcat finishes writing the access row.
        access_log = work / 'first-hop-access.log'
        deadline = time.monotonic() + 2
        while True:
            if access_log.is_file():
                matching = [row for row in access_log.read_text(encoding='utf-8').splitlines()
                            if row.startswith(trace + ' ')]
            if len(matching) >= 2 or not client['config_accepted'] or time.monotonic() >= deadline:
                break
            time.sleep(0.05)

    bootstrap = {key: bootstrap_reply[key] for key in ('funcVer', *CORE_TARGETS)}
    fixture['localarknights'] = {'commit': PIN, 'service': service_receipt['service'], 'access_log_rows': matching,
                                'loopback_jar_sha256': service_receipt['loopback_jar_sha256'],
                                'bootstrap_response': bootstrap, 'version_response': version}
    expected_access = [f'{trace} 127.0.0.1 GET {path} 200' for path in
                       (WINDOWS_BOOTSTRAP, '/config/prod/official/Windows/version')]
    fixture['correlated'] = (fixture['client_exit_code'] == 0 and client['config_accepted']
                             and matching == expected_access and client['config'] == bootstrap
                             and client['advertised_client'] == version['clientVersion'])
    write_json(work / 'first-hop-fixture.json', fixture)
    if not fixture['correlated']:
        raise RuntimeError('Owned first-hop fixture request, response or server trace did not match')


def run(java, inputs, resource_manifest, run_root, *, resource_client=None, resource_index=None,
        http_port=0, hold_seconds=0, first_hop_fixture=False, protocol_fixture=False, stop_file=None,
        test_account_profile=False):
    if test_account_profile and not protocol_fixture:
        raise ValueError('test_account_profile_requires_owned_protocol_fixture')
    if resource_manifest is not None and (resource_client is not None or resource_index is not None):
        raise ValueError('Manifest-only and staged resource runs are mutually exclusive')
    assets_version, manifest_sha = select_manifest(resource_manifest)
    db_port, port = new_ports(http_port)
    mysql_zip, server_zip = inputs / 'mysql-8.0.46-winx64.zip', inputs / 'localarknights.zip'
    require_hash(mysql_zip, MYSQL_ZIP_SHA)
    require_hash(server_zip, SERVER_ZIP_SHA)
    run_root.mkdir(parents=True, exist_ok=True)
    public_work = Path(tempfile.mkdtemp(prefix='run-', dir=run_root))
    work = public_work / 'private' if protocol_fixture else public_work
    work.mkdir(exist_ok=True)
    print(f'Run artifacts: {public_work}', flush=True)
    server, mysql, database = work / 'server', work / 'mysql', work / 'database'
    extract(mysql_zip, 'mysql-8.0.46-winx64/', mysql,
            lambda p: p.parts[0] in {'bin', 'lib', 'share'} and p.suffix != '.pdb')
    extract(server_zip, f'LocalArknights-{PIN}/LocalArknights_rootlocation/', server,
            lambda p: str(p) in {'config.json', JAR} or
            (p.parts[0] == 'data' and not re.search(r'\.bak(?:_|$)|\.before\d+\.json$', p.name)))
    require_hash(server / JAR, JAR_SHA)
    local_jar = loopback_jar(server_zip, server / JAR, java.with_name('javac.exe'), work)
    asset_dir = server / 'assets' / assets_version / 'direct'
    overlay = None
    if resource_client is not None:
        overlay = stage_windows_overlay(resource_client, resource_index, asset_dir)
    elif resource_manifest:
        asset_dir.mkdir(parents=True)
        shutil.copyfile(resource_manifest, asset_dir / 'hot_update_list.json')
        require_hash(asset_dir / 'hot_update_list.json', manifest_sha)

    url = f'http://127.0.0.1:{port}'
    db_user, db_password, root_password = 'ark40', secrets.token_hex(18), secrets.token_hex(18)
    config_path = server / 'config.json'
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if config['version']['Windows'] != {'clientVersion': '2.8.01', 'resVersion': WINDOWS_ASSETS}:
        raise ValueError('Unexpected pinned server Windows version')
    config['version']['Windows']['resVersion'] = assets_version
    set_endpoints(config, url, port)
    config['database'].update(host='127.0.0.1', port=db_port, dbname='ark40',
                              user=db_user, password=db_password)
    write_json(config_path, config)
    bootstrap = work / 'mysql-init.sql'
    bootstrap.write_text(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{root_password}';\n"
                         "CREATE DATABASE ark40 CHARACTER SET utf8mb4;\n"
                         f"CREATE USER 'ark40'@'localhost' IDENTIFIED BY '{db_password}';\n"
                         "GRANT ALL ON ark40.* TO 'ark40'@'localhost';\n", encoding='ascii')
    account_file = work / 'mysql-client.ini'
    account_file.write_text(f'[client]\nuser={db_user}\npassword={db_password}\n'
                            f'host=127.0.0.1\nport={db_port}\nprotocol=TCP\n', encoding='ascii')
    admin_file = work / 'mysql-root.ini'
    admin_file.write_text(account_file.read_text(encoding='ascii').replace(f'user={db_user}', 'user=root')
                          .replace(db_password, root_password), encoding='ascii')
    bin_path = mysql / 'bin'
    options = [str(bin_path / 'mysqld.exe'), '--no-defaults', '--no-monitor',
               f'--basedir={mysql}', f'--datadir={database}']
    with (work / 'database-init.log').open('wb') as log:
        subprocess.run([*options, '--initialize-insecure', '--console'], stdout=log, stderr=subprocess.STDOUT,
                       timeout=70, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    receipt = {'runtime_ready': False, 'client_ready': False, 'localarknights_commit': PIN,
               'upstream_jar_sha256': JAR_SHA, 'loopback_jar_sha256': sha256(local_jar),
               'database_target': f'127.0.0.1:{db_port}', 'service_target': url}
    db = app = None
    try:
        with ExitStack() as stack:
            db = start(stack, [*options, '--console', '--bind-address=127.0.0.1', f'--port={db_port}',
                               '--mysqlx=OFF', '--skip-log-bin', f'--init-file={bootstrap}'],
                       work / 'database.log', work)
            db_cli = [str(bin_path / 'mysql.exe'), f'--defaults-file={account_file}', 'ark40',
                      '--batch', '--skip-column-names', '--default-character-set=utf8mb4']

            def db_query(query):
                return database_query(db_cli, query)

            wait_for(db, lambda: db_query('SELECT 1').returncode == 0, 'MySQL')
            receipt['database'] = identity(db)
            receipt['mysql_version'] = db_query('SELECT VERSION()').stdout.strip()
            receipt['database']['listeners'] = listener_addresses(db.pid)
            if receipt['database']['listeners'] != [f'127.0.0.1:{db_port}']:
                raise RuntimeError('Could not prove MySQL listener is owned and bound only to loopback')
            stack.callback(shutdown_database, db, bin_path / 'mysqladmin.exe', admin_file)

            java_env = os.environ.copy()
            for name in ('JAVA_TOOL_OPTIONS', '_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS'):
                java_env.pop(name, None)
            java_options = ['--server.address=127.0.0.1']
            if first_hop_fixture or protocol_fixture:
                if __package__ in (None, ''):
                    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
                from acceptance.local_runtime.first_hop import TRACE_HEADER, run_fixture

                java_options += ['--server.tomcat.accesslog.enabled=true',
                                 f'--server.tomcat.accesslog.directory={work}',
                                 '--server.tomcat.accesslog.prefix=first-hop-access',
                                 '--server.tomcat.accesslog.suffix=.log',
                                 '--server.tomcat.accesslog.rotate=false',
                                 '--server.tomcat.accesslog.buffered=false',
                                 ('--server.tomcat.accesslog.pattern=%{' + TRACE_HEADER + '}i %a %m %U %s' if first_hop_fixture
                                  else '--server.tomcat.accesslog.pattern=%t %a %m %U %s %b')]
            app = start(stack, [str(java), '-Dfile.encoding=UTF-8', '-Dark40.loopback=true', '-jar', str(local_jar),
                                *java_options], work / 'server.log', server, env=java_env)
            receipt['service'] = identity(app)

            def app_ready():
                try:
                    reply = request(port, '/')
                    return 'configs' in json.loads(reply['content']) and db_query('SELECT 1 FROM account LIMIT 0').returncode == 0
                except OSError:
                    return False

            wait_for(app, app_ready, 'LocalArknights')
            receipt['service']['listeners'] = listener_addresses(app.pid)
            if receipt['service']['listeners'] != [f'127.0.0.1:{port}']:
                raise RuntimeError('Could not prove LocalArknights listener is owned and bound only to loopback')

            phone = '000' + f'{secrets.randbelow(10**8):08d}' if protocol_fixture else '00000000000'
            password = secrets.token_urlsafe(24)
            registered = request(port, '/user/register', {'account': phone, 'password': password, 'smsCode': '000000'})
            logged_in = request(port, '/user/auth/v1/token_by_phone_password', {'phone': phone, 'password': password})
            rejected = request(port, '/user/auth/v1/token_by_phone_password', {'phone': phone, 'password': 'wrong'})
            account_count = db_query('SELECT COUNT(*) FROM account')
            receipt.update(registration_result=registered.get('result'), login_status=logged_in.get('status'),
                           wrong_password_status=rejected.get('status'),
                           account_count=int(account_count.stdout.strip()))
            if (registered.get('result') != 0 or logged_in.get('status') != 0 or not logged_in.get('data', {}).get('token')
                    or rejected.get('status') != 1 or receipt['account_count'] != 1):
                raise RuntimeError('Synthetic account registration, login or database row was not verified')
            write_json(work / 'test-account.private.json', {'phone': phone, 'password': password})
            dump = work / 'account-baseline.private.sql'
            with dump.open('wb') as stream:
                subprocess.run([str(bin_path / 'mysqldump.exe'), f'--defaults-file={account_file}',
                                '--no-tablespaces', '--single-transaction', 'ark40'], stdout=stream,
                               stderr=subprocess.DEVNULL, timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
            receipt['database_snapshot_sha256'] = sha256(dump)

            network = json.loads(request(port, '/')['content'])
            endpoints = network['configs']['V080']['network']
            receipt['advertised_core_targets'] = {key: endpoints.get(key) for key in CORE_TARGETS}
            for target in receipt['advertised_core_targets'].values():
                if not target or urlsplit(target).hostname != '127.0.0.1' or urlsplit(target).port != port:
                    raise RuntimeError('Local service advertised a non-local core endpoint')
            bootstrap_reply = request(port, WINDOWS_BOOTSTRAP)
            if (bootstrap_reply.get('funcVer') != 'V080'
                    or {key: bootstrap_reply.get(key) for key in CORE_TARGETS} != receipt['advertised_core_targets']):
                raise RuntimeError('Windows bootstrap disagreed with the verified local core endpoints')
            receipt['server_bootstrap_url'] = url + WINDOWS_BOOTSTRAP
            receipt['service_healthy'] = True
            receipt['local_account_verified'] = True
            version = request(port, '/config/prod/official/Windows/version')
            receipt['advertised_windows_client'] = version['clientVersion']
            receipt['advertised_windows_resources'] = version['resVersion']
            if version['clientVersion'] != '2.8.01' or version['resVersion'] != assets_version:
                raise RuntimeError('Unexpected version returned by the local service')
            if first_hop_fixture:
                verify_fixture(run_fixture, port, work, receipt, bootstrap_reply, version)
                receipt['first_hop_fixture_correlated'] = True
            asset_path = f'/assetbundle/official/Windows/assets/{assets_version}'
            if resource_manifest or overlay:
                data = request(port, asset_path + '/hot_update_list.json', raw=True)
                receipt['served_resource_manifest_sha256'] = hashlib.sha256(data).hexdigest()
                if receipt['served_resource_manifest_sha256'] != manifest_sha:
                    raise RuntimeError('Resource manifest response did not match the staged file')
            if overlay:
                probe = overlay['probe']
                path = asset_path + '/' + quote(probe['name'], safe='')
                data = request(port, path, raw=True)
                digest = hashlib.sha256(data).hexdigest()
                if len(data) != probe['size'] or digest != probe['sha256']:
                    raise RuntimeError('Resource response did not match the frozen asset')
                receipt['staged_windows_resources'] = {**overlay, 'probe': {
                    **probe, 'url_path': path, 'http_status': 200, 'response_sha256': digest}}
            request(port, asset_path + '/ark40-absent.dat', raw=True, status=404)
            receipt['missing_asset_status'] = 404
            if protocol_fixture:
                if __package__ in (None, ''):
                    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
                from acceptance.local_runtime.protocol_fixture import verify_protocol
                receipt['protocol_fixture'] = verify_protocol(request, port, work, config, registered, logged_in, db_query)
            if test_account_profile:
                from acceptance.local_runtime.test_account_profile import apply_owned_profile
                receipt['test_account_profile'] = apply_owned_profile(
                    server, work, port, config, phone, logged_in['data']['token'], db_query, request)
            if hold_seconds:
                print(f'Local service and account verified at {url}. Holding for {hold_seconds} seconds.', flush=True)
                # The ready probe here belongs to the server. It does not assert any client state.
                deadline = time.monotonic() + hold_seconds
                while time.monotonic() < deadline:
                    if stop_file is not None and stop_file.is_file():
                        receipt['hold_stop_requested'] = True
                        break
                    if app.poll() is not None or db.poll() is not None:
                        raise RuntimeError('An owned process exited during the requested hold')
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
    except Exception as error:
        receipt['error'] = str(error)
        if protocol_fixture and (work / 'protocol-report.json').is_file():
            receipt['protocol_fixture'] = json.loads((work / 'protocol-report.json').read_text(encoding='utf-8'))
        raise
    finally:
        receipt['owned_process_exit_codes'] = {label: process.poll() for label, process in
                                               (('database', db), ('service', app)) if process is not None}
        if protocol_fixture:
            receipt['owned_listeners_after_exit'] = {label: listener_addresses(process.pid) for label, process in
                (('database', db), ('service', app)) if process is not None}
            receipt['cleanup_confirmed'] = (all(code is not None for code in receipt['owned_process_exit_codes'].values())
                and all(not rows for rows in receipt['owned_listeners_after_exit'].values()))
        write_json(public_work / 'service-receipt.json', receipt)
        if protocol_fixture and not receipt['cleanup_confirmed']:
            raise RuntimeError('Owned service/database cleanup not confirmed')
    print(json.dumps(receipt, indent=2), flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--java', required=True, type=Path, help='Path to local java.exe, JDK 17 or newer')
    cli.add_argument('--inputs', type=Path, required=True, help='Directory containing the two pinned archives')
    cli.add_argument('--run-root', type=Path, required=True, help='Directory for fresh run artifacts')
    cli.add_argument('--resource-manifest', type=Path, help='Copy of the pinned Windows hot_update_list.json')
    cli.add_argument('--resource-client', type=Path, help='Client root containing the frozen Windows overlay bytes')
    cli.add_argument('--resource-index', type=Path, help='Frozen staged-overlay.sha256.json from the client probe')
    cli.add_argument('--http-port', type=int, default=0, help='Fixed loopback service port, or 0 to allocate one')
    cli.add_argument('--hold-seconds', type=int, default=0, help='Keep the verified runtime alive in this foreground run')
    cli.add_argument('--stop-file', type=Path, help='Fresh stop marker below --run-root; releases only this owned service hold')
    cli.add_argument('--first-hop-fixture', action='store_true', help='Correlate an owned fixture with server access logs')
    cli.add_argument('--protocol-fixture', action='store_true', help='Verify full synthetic local authentication and Windows protocol shapes; private run data stays in private/')
    cli.add_argument('--test-account-profile', action='store_true',
                     help='Provision and verify the owned synthetic account after its real first login')
    args = cli.parse_args()
    if not 0 <= args.http_port <= 65535 or not 0 <= args.hold_seconds <= 600:
        cli.error('--http-port must be 0–65535 and --hold-seconds must be 0–600')
    if args.stop_file is not None:
        args.stop_file = args.stop_file.resolve()
        if not args.stop_file.is_relative_to(args.run_root.resolve()) or args.stop_file.exists():
            cli.error('--stop-file must be fresh and below --run-root')
    if bool(args.resource_client) != bool(args.resource_index) or (args.resource_client and args.resource_manifest):
        cli.error('Provide --resource-client and --resource-index together, or use --resource-manifest alone')
    run(args.java.resolve(strict=True), args.inputs.resolve(strict=True), args.resource_manifest,
        args.run_root.resolve(), resource_client=args.resource_client, resource_index=args.resource_index,
        http_port=args.http_port, hold_seconds=args.hold_seconds,
        first_hop_fixture=args.first_hop_fixture, protocol_fixture=args.protocol_fixture, stop_file=args.stop_file,
        test_account_profile=args.test_account_profile)
