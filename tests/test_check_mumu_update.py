import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest


SPEC = importlib.util.spec_from_file_location(
    'check_mumu_update', Path(__file__).resolve().parents[1] / 'tools/check_mumu_update.py')
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)

APK_URL = 'https://ak.hycdn.cn/owned-fixture.apk'
IL2CPP = b'owned ARM64 library' * 1024
METADATA = b'owned IL2CPP metadata' * 64
UNRELATED = b'_' * 256 * 1024


def apk_bytes(*, duplicate=False, compression=zipfile.ZIP_DEFLATED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=compression) as archive:
        archive.writestr(CHECK._BUILD_MEMBERS[0], IL2CPP)
        archive.writestr('assets/unrelated', UNRELATED, compress_type=zipfile.ZIP_STORED)
        archive.writestr(CHECK._BUILD_MEMBERS[1], METADATA)
        if duplicate:
            with pytest.warns(UserWarning, match='Duplicate name'):
                archive.writestr(CHECK._BUILD_MEMBERS[1], METADATA)
    return output.getvalue()


class RangeServer:
    def __init__(self, apk, *, status=206, changed=False, truncated=False, wrong_range=False, url=APK_URL):
        self.apk = apk
        self.status = status
        self.changed = changed
        self.truncated = truncated
        self.wrong_range = wrong_range
        self.url = url
        self.requests = []
        self.bytes_read = 0

    def __call__(self, request, *, timeout):
        spec = request.get_header('Range').removeprefix('bytes=')
        first, last = spec.split('-')
        size = len(self.apk)
        if first:
            first, last = int(first), int(last)
        else:
            first, last = max(0, size - int(last)), size - 1
        self.requests.append((request.full_url, first, last, request.get_header('If-range')))
        body = self.apk[first:last + 1]
        if self.truncated:
            body = body[:-1]
        server = self

        class Response(io.BytesIO):
            def geturl(self):
                return server.url

            def read(self, size=-1):
                data = super().read(size)
                server.bytes_read += len(data)
                return data

        response = Response(body)
        response.status = self.status
        response.headers = {
            'Content-Range': f'bytes {first}-{last - self.wrong_range}/{size}',
            'Content-Length': str(last - first + 1),
            'ETag': '"changed"' if self.changed and len(self.requests) > 1 else '"same"',
        }
        return response


def test_resolve_release_reads_one_byte_without_inferencing_layout():
    server = RangeServer(apk_bytes())
    report, status = CHECK.check_update(server, release_only=True)
    assert status == 0
    assert report == {'status': 'release_resolved', 'apk_url': APK_URL,
                      'apk_size': len(server.apk), 'etag': '"same"'}
    assert server.requests == [(CHECK.OFFICIAL_APK, 0, 0, None)]
    assert server.bytes_read == 1


def test_hashes_only_selected_members_and_uses_registry(monkeypatch):
    apk = apk_bytes()
    server = RangeServer(apk)
    report, status = CHECK.check_update(server)
    expected = (hashlib.sha256(IL2CPP).hexdigest(), hashlib.sha256(METADATA).hexdigest())
    assert status == 1
    assert report['status'] == 'layout_review_needed'
    assert (report['il2cpp_sha256'], report['metadata_sha256']) == expected
    assert server.requests[0][0] == CHECK.OFFICIAL_APK
    assert all(url == APK_URL and validator == '"same"' for url, _, _, validator in server.requests[1:])
    unrelated_inside = apk.index(UNRELATED) + len(UNRELATED) // 2
    assert all(not first <= unrelated_inside <= last for _, first, last, _ in server.requests)

    def registered(actual):
        assert actual == expected
        return SimpleNamespace(reference_version='2.8.01')

    monkeypatch.setattr(CHECK, 'certified_android_build', registered)
    report, status = CHECK.check_update(RangeServer(apk))
    assert status == 0
    assert report['status'] == 'known_layout'
    assert report['reference_version'] == '2.8.01'


@pytest.mark.parametrize('options', [{'status': 200}, {'changed': True}, {'truncated': True}, {'wrong_range': True},
                                    {'url': 'https://example.com/owned-fixture.apk'}])
def test_range_failures_report_download_error(monkeypatch, capsys, options):
    server = RangeServer(apk_bytes(), **options)
    monkeypatch.setattr(CHECK, 'build_opener', lambda handler: SimpleNamespace(open=server))
    assert CHECK.main([]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'download_error' and report['error']
    if options.get('status') == 200:
        assert server.bytes_read == 0


def test_duplicate_and_bad_crc_members_are_rejected():
    with pytest.raises(zipfile.BadZipFile, match='exactly one'):
        CHECK.check_update(RangeServer(apk_bytes(duplicate=True)))
    damaged = bytearray(apk_bytes(compression=zipfile.ZIP_STORED))
    damaged[damaged.index(IL2CPP)] ^= 1
    with pytest.raises(zipfile.BadZipFile, match='CRC'):
        CHECK.check_update(RangeServer(damaged))
