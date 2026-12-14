"""Create a reproducible, server-only cloud assistant bundle. No runtime files."""
from hashlib import sha256
from pathlib import Path
import json
import zipfile

ROOT = Path(__file__).resolve().parents[2]
MEMBERS = ('__init__.py', 'contract.json', 'store.py', 'receiver.py',
           'windows_service.py', 'analytics.py', 'insights.py')


def build(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    files = {f'experience_service/{name}': ROOT / 'experience_service' / name for name in MEMBERS}
    files['bootstrap.py'] = Path(__file__).with_name('bootstrap.py')
    with zipfile.ZipFile(output, 'w') as bundle:
        for key, path in files.items():
            content = path.read_bytes().replace(b'\r\n', b'\n')
            if key.endswith('.py'):
                compile(content, key, 'exec')
            bundle.writestr(zipfile.ZipInfo(key), content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    data = output.read_bytes()
    if len(data) > 22 * 1024:
        raise ValueError('Service bundle exceeds the single-file transport budget')
    return {'size': len(data), 'sha256': sha256(data).hexdigest()}


if __name__ == '__main__':
    print(json.dumps(build(ROOT / 'runtime/experience-check/receiver.zip')))
