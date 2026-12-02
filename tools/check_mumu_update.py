"""Compare the official Android APK's ARM64 runtime with ArkDPS's MuMu registry."""

from __future__ import annotations

import argparse
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile
import zlib


VENDOR = Path(__file__).resolve().parents[1] / 'vendor' / 'ark-source'
sys.path.insert(0, str(VENDOR))
from tools.enemy_health.android_runtime_build import _BUILD_MEMBERS, certified_android_build


OFFICIAL_APK = 'https://ak.hypergryph.com/downloads/android_lastest'
OFFICIAL_HOSTS = {'ak.hypergryph.com', 'launcher.hypergryph.com', 'ak.hycdn.cn'}
ZIP_TAIL_BYTES = 22 + 65535
MAX_APK_BYTES = 8 * 1024**3
MAX_RANGE_BYTES = 32 * 1024**2
MAX_MEMBER_BYTES = 512 * 1024**2
HASH_BLOCK_BYTES = 4 * 1024**2
CONTENT_RANGE = re.compile(r'bytes ([0-9]+)-([0-9]+)/([0-9]+)')


def require_official_https(url):
    address = urlsplit(url)
    if (address.scheme != 'https' or address.hostname not in OFFICIAL_HOSTS
            or address.port not in (None, 443) or address.username is not None
            or address.password is not None):
        raise OSError('APK download redirected outside the official HTTPS hosts')


class OfficialRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_official_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class RemoteApk:
    """Seekable ZIP input that only accepts bounded byte-range responses."""

    def __init__(self, open_url, *, release_only=False):
        self.open_url = open_url
        self.url = OFFICIAL_APK
        self.size = None
        self.etag = None
        self.last_modified = None
        self.position = 0
        self.deadline = time.monotonic() + 180
        if release_only:
            self._range(0, 0)
            self.tail = b''
        else:
            self.tail = self._range()

    def _range(self, start=None, end=None):
        initial = self.size is None
        suffix = start is None
        spec = f'-{ZIP_TAIL_BYTES}' if suffix else f'{start}-{end}'
        headers = {'Range': f'bytes={spec}', 'Accept-Encoding': 'identity'}
        if self.etag and not self.etag.startswith('W/'):
            headers['If-Range'] = self.etag
        elif self.last_modified:
            headers['If-Range'] = self.last_modified
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise OSError('APK range download timed out')
        with self.open_url(Request(self.url, headers=headers), timeout=min(15, remaining)) as response:
            url = response.geturl()
            require_official_https(url)
            content_range = CONTENT_RANGE.fullmatch(response.headers.get('Content-Range', ''))
            if (response.status != 206 or content_range is None
                    or response.headers.get('Content-Encoding', 'identity').lower() != 'identity'):
                raise OSError(f'Official server did not return an unencoded HTTP 206 byte range (HTTP {response.status})')
            first, last, total = map(int, content_range.groups())
            expected = (max(0, total - ZIP_TAIL_BYTES), total - 1) if suffix else (start, end)
            if (not 0 <= first <= last < total <= MAX_APK_BYTES or (first, last) != expected
                    or not initial and (total != self.size or url != self.url)):
                raise OSError('APK Content-Range does not match the requested bytes or archive')
            etag = response.headers.get('ETag')
            last_modified = response.headers.get('Last-Modified')
            if not initial and (self.etag != etag or self.last_modified != last_modified):
                raise OSError('APK source changed during range download')
            length = last - first + 1
            content_length = response.headers.get('Content-Length')
            if length > MAX_RANGE_BYTES or content_length is not None and content_length != str(length):
                raise OSError('APK range response length is invalid')
            data = response.read(length + 1)
            if len(data) != length:
                raise OSError('APK range response body length is invalid')
        if initial:
            self.url, self.size = url, total
            self.etag, self.last_modified = etag, last_modified
        return data

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        position = (0, self.position, self.size)[whence] + offset
        if position < 0:
            raise OSError('APK ZIP seek before start')
        self.position = position
        return position

    def tell(self):
        return self.position

    def read(self, count=-1):
        start = self.position
        available = max(0, self.size - start)
        length = available if count < 0 else min(count, available)
        if length == 0:
            return b''
        if length > MAX_RANGE_BYTES:
            raise OSError('APK ZIP reader requested an oversized range')
        tail_start = self.size - len(self.tail)
        if start >= tail_start:
            data = self.tail[start - tail_start:start - tail_start + length]
        else:
            data = self._range(start, start + length - 1)
        self.position += len(data)
        return data


def member_sha256(archive, name, apk_size):
    entries = [entry for entry in archive.infolist() if entry.filename == name]
    if len(entries) != 1:
        raise zipfile.BadZipFile(f'APK must contain exactly one {name}')
    entry, = entries
    if (not 1 <= entry.file_size <= MAX_MEMBER_BYTES or not 1 <= entry.compress_size <= MAX_MEMBER_BYTES
            or not 0 <= entry.header_offset <= apk_size - 30 - entry.compress_size
            or entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
        raise zipfile.BadZipFile(f'APK member bounds or compression are invalid: {name}')
    digest = hashlib.sha256()
    size = 0
    # ZipFile verifies the local header, member overlap and CRC as the stream is read.
    with archive.open(entry) as stream:
        while chunk := stream.read(HASH_BLOCK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    if size != entry.file_size:
        raise zipfile.BadZipFile(f'APK member size is invalid: {name}')
    return digest.hexdigest()


def check_update(open_url=None, *, release_only=False):
    if open_url is None:
        open_url = build_opener(OfficialRedirects()).open
    apk = RemoteApk(open_url, release_only=release_only)
    report = dict(apk_url=apk.url, apk_size=apk.size, etag=apk.etag)
    if release_only:
        return dict(report, status='release_resolved'), 0
    with zipfile.ZipFile(apk) as archive:
        fingerprint = tuple(member_sha256(archive, name, apk.size) for name in _BUILD_MEMBERS)
    build = certified_android_build(fingerprint)
    report.update(il2cpp_sha256=fingerprint[0], metadata_sha256=fingerprint[1])
    if build is None:
        return dict(report, status='layout_review_needed'), 1
    return dict(report, status='known_layout', reference_version=build.reference_version), 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release-only', action='store_true',
                        help='resolve the official APK URL, size and ETag without checking its layout')
    args = parser.parse_args(argv)
    try:
        report, result = check_update(release_only=args.release_only)
    except (OSError, ValueError, EOFError, NotImplementedError, HTTPException, zipfile.BadZipFile, zlib.error) as exc:
        report, result = dict(status='download_error', error=str(exc)), 2
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return result


if __name__ == '__main__':
    raise SystemExit(main())
