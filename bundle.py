"""归档程序源码和已构建的 Windows 目录。"""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import subprocess

def sources():
    base=Path('dist/RiichiStudio')
    subprocess.run(['git','-C','dev/Mortal','archive','--format=zip','--output=../mortal-source.zip','0cff2b52982be5b1163aa9a62fb01f03ce91e0d2'],check=True)
    with ZipFile(base/'source.zip','w',ZIP_DEFLATED) as z:
        for file in [*Path('.').glob('*.py'),Path('requirements.txt'),Path('build.ps1'),Path('make-installer.ps1'),Path('installer.nsi'),*Path('.').glob('*.json'),Path('KONTEN.md'),Path('dev_launcher.cs'),Path('LICENSE'),Path('README.md'),Path('.gitignore'),Path('assets/sanma-v1.json'),Path('test_table_wire.js'),*Path('table_extension').rglob('*'),*Path('third_party').rglob('*')]:
            if file.is_file() and '__pycache__' not in file.parts:
                z.write(file)
        with ZipFile('dev/mortal-source.zip') as mortal:
            for f in mortal.namelist():
                if not f.endswith('/'):
                    z.writestr('dev/Mortal/'+f,mortal.read(f))

def package():
    base=Path('dist/RiichiStudio')
    for name in ('RiichiStudio.exe','_internal/libriichi.pyd','_internal/third_party/vision/templates/meta.json','README.md','notices/python.txt'):
        if not (base/name).is_file():
            raise RuntimeError('缺少 '+name)
    sources()
    target=Path('dist/RiichiStudio-Windows-x64.zip')
    with ZipFile(target,'w',ZIP_DEFLATED,compresslevel=2) as z:
        for f in base.rglob('*'):
            if f.is_file() and '__pycache__' not in f.parts:
                z.write(f,f.relative_to('dist'))
    with ZipFile(target) as z:
        assert z.testzip() is None
        print('验证通过',len(z.namelist()),target.stat().st_size)
if __name__=='__main__':
    import sys
    if sys.argv[1:] != ['--release']:
        raise SystemExit('开发版直接启动根目录的 RiichiStudio.exe，无需打包。仅发行时使用 --release。')
    package()
