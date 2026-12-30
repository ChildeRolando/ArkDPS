"""Build and sign the owned ARM64 fixture offline with JDK 8 and Android build-tools 30.0.3."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zipfile


SOURCE = Path(__file__).resolve().parent
RUNTIME = SOURCE.parents[1] / 'runtime'
TOOLS = RUNTIME / 'mumu-async' / 'android-11'
RESOURCES = RUNTIME / 'mumu-async' / 'android-30' / 'android.jar'
PLATFORM = RUNTIME / 'mumu-async' / 'android-35' / 'android.jar'
BUILD = RUNTIME / 'mumu-builder'
LIBRARY = 'libark_owned_probe.so'
PACKAGE = 'org.arkdps.owned.armprobe'


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--library', type=Path, required=True)
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--jdk', type=Path, help='JDK 8 root (default: javac on PATH)')
    args = cli.parse_args()
    if args.output.suffix.lower() != '.apk':
        cli.error('--output must name an .apk file')
    image = args.library.read_bytes()
    if (args.library.name != LIBRARY or len(image) < 64 or image[:7] != b'\x7fELF\x02\x01\x01'
            or struct.unpack_from('<HH', image, 16) != (3, 183)):  # ET_DYN, EM_AARCH64
        cli.error(f'--library must be the AArch64 shared object {LIBRARY}')
    javac = args.jdk / 'bin' / 'javac.exe' if args.jdk else shutil.which('javac')
    if not javac:
        cli.error('provide --jdk or place JDK 8 on PATH')
    java_bin = Path(javac).resolve(strict=True).parent
    BUILD.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as directory:
        work = Path(directory)

        def run(*command):
            subprocess.run(command, cwd=work, check=True, timeout=90)

        # Give older Windows Android tools ASCII relative arguments, including
        # when the checkout, library and destination contain Chinese characters.
        # aapt 30 cannot decode API 35's compact resources.arsc. Use API 30
        # only for manifest attributes and keep API 35 for the Java stubs.
        resources = os.path.relpath(RESOURCES, work)
        android = os.path.relpath(PLATFORM, work)
        libs = Path(os.path.relpath(TOOLS / 'lib', work))
        java = java_bin / 'java.exe'
        shutil.copyfile(SOURCE / 'AndroidManifest.xml', work / 'AndroidManifest.xml')
        shutil.copyfile(SOURCE / 'MainActivity.java', work / 'MainActivity.java')
        run(TOOLS / 'aapt.exe', 'package', '-M', 'AndroidManifest.xml', '-I', resources, '-F', 'base.apk')
        run(java_bin / 'javac.exe', '-encoding', 'UTF-8', '-source', '8', '-target', '8',
            '-bootclasspath', android, '-d', '.', 'MainActivity.java')
        run(java, '-cp', libs / 'd8.jar', 'com.android.tools.r8.D8', '--min-api', '24',
            PACKAGE.replace('.', '/') + '/MainActivity.class')
        with zipfile.ZipFile(work / 'base.apk', 'a', compression=zipfile.ZIP_DEFLATED) as apk:
            apk.write(work / 'classes.dex', 'classes.dex')
            apk.writestr('lib/arm64-v8a/' + LIBRARY, image)
        run(TOOLS / 'zipalign.exe', '4', 'base.apk', 'aligned.apk')

        # One local debug identity per worktree so rebuilds keep the same signer.
        # The public Android debug password is for this fixture only.
        key = Path('..') / 'armprobe-debug.jks'
        alias = 'armprobe-debug'
        if not (work / key).exists():
            run(java_bin / 'keytool.exe', '-genkeypair', '-keystore', key, '-alias', alias,
                '-storetype', 'JKS', '-storepass', 'android', '-keypass', 'android',
                '-keyalg', 'RSA', '-keysize', '2048', '-validity', '3650',
                '-dname', 'CN=ArkDPS Owned ARM64 Debug')
        signer = (java, '-jar', libs / 'apksigner.jar')
        run(*signer, 'sign', '--ks', key, '--ks-key-alias', alias, '--ks-pass', 'pass:android',
            '--key-pass', 'pass:android', '--out', 'signed.apk', 'aligned.apk')
        run(*signer, 'verify', '--verbose', 'signed.apk')
        run(TOOLS / 'zipalign.exe', '-c', '4', 'signed.apk')
        args.output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work / 'signed.apk', args.output)
        print(args.output)


if __name__ == '__main__':
    main()
