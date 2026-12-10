"""Build the owned MSVC SDK queue bridge. Does not load any DLL."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
def build(environment,output):
    output.mkdir(parents=True,exist_ok=True)
    source=HERE/'sdk_dispatch.cpp'
    script=output/'build.cmd'
    script.write_text(f'@echo off\ncall "{environment}" >nul\nif errorlevel 1 exit /b %errorlevel%\n'
        f'cl /nologo /std:c++17 /O2 /MT /EHsc /LD "{source}" /Fe:"{output / "ark50_sdk_dispatch.dll"}" '
        f'/Fo:"{output / "sdk_dispatch.obj"}" /link /INCREMENTAL:NO > "{output / "build.log"}" 2>&1\nexit /b %errorlevel%\n',encoding='utf-8')
    subprocess.run(['cmd.exe','/d','/c',str(script)],check=True,timeout=60,cwd=output)
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    receipt={'source_sha256':digest(source),'dll_sha256':digest(output/'ark50_sdk_dispatch.dll'),
        'compiler_environment':str(environment),'abi':'MSVC x64; std::function<void()> = 64 bytes',
        'sdk_abi_evidence':'QtUIFrame@8ccaaf65 workAsynPluginThread_UIFrame RVA 0x2200 copies callable at +0x38 via vtable +0; destroys via +0x20.'}
    (output/'build.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    print(json.dumps(receipt))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--msvc-env',type=Path,required=True); p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(); build(a.msvc_env.resolve(strict=True),a.output.resolve())
