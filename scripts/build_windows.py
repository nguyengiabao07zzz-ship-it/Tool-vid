"""Test, freeze, package and verify a complete Windows release."""
import hashlib,json,os,pathlib,shutil,subprocess,sys,tempfile,zipfile
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from version import __version__

def run(args,**kwargs):subprocess.run(list(map(str,args)),cwd=ROOT,check=True,**kwargs)

def file_hash(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):result.update(block)
    return result.hexdigest()

def main():
    if sys.platform!='win32':raise RuntimeError('Build this application on Windows x64.')
    import tkinter
    tkinter.Tcl()  # Fail early if Python has no working Tcl/Tk installation.
    from engine import validate_bundle
    validate_bundle(True)
    run([sys.executable,'-m','unittest','discover','-s','tests','-v'])
    work=ROOT/'.build';work.mkdir(exist_ok=True)
    numbers=tuple(int(p) for p in __version__.split('.'))
    if len(numbers)!=3:raise ValueError('Use a three-part numeric version in version.py')
    values=numbers+(0,)
    resource=work/'version_info.txt'
    fields={'CompanyName':'Personal Software','FileDescription':'Video Studio Ca Nhan','FileVersion':'.'.join(map(str,values)),'InternalName':'VideoStudio','OriginalFilename':'VideoStudio.exe','ProductName':'Video Studio Ca Nhan','ProductVersion':__version__}
    entries=','.join(f'StringStruct({key!r},{value!r})' for key,value in fields.items())
    resource.write_text(f"VSVersionInfo(ffi=FixedFileInfo(filevers={values!r},prodvers={values!r},mask=0x3f,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),kids=[StringFileInfo([StringTable('040904B0',[{entries}])]),VarFileInfo([VarStruct('Translation',[1033,1200])])])",encoding='utf8')
    # The MRX worker imports these in its separate Python environment.
    run([sys.executable,'-m','PyInstaller','--noconfirm','--onedir','--windowed','--exclude-module','numpy','--exclude-module','onnxruntime','--name','VideoStudio','--version-file',resource,'--distpath',work/'dist','--workpath',work/'freeze','--specpath',work,'app.py'])
    # A new directory every build prevents stale runtime files entering releases.
    staging=pathlib.Path(tempfile.mkdtemp(prefix='package-',dir=work))
    package=staging/f'VideoStudio-{__version__}-win-x64'
    shutil.copytree(work/'dist'/'VideoStudio',package)
    for name in ['tools','licenses','docs','tests']:
        shutil.copytree(ROOT/name,package/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    source_files = [path.name for path in sorted(ROOT.glob('*.py'))]
    for name in [*source_files,'Start.cmd','Start.ps1','Validate-Package.ps1','README.md','THIRD-PARTY.md']:
        shutil.copyfile(ROOT/name,package/name)
    manifest={p.relative_to(package).as_posix():file_hash(p) for p in package.rglob('*') if p.is_file()}
    (package/'SHA256.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
    dist=ROOT/'dist';dist.mkdir(exist_ok=True);archive=dist/(package.name+'.zip')
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=1) as z:
        for path in package.rglob('*'):
            if path.is_file():z.write(path,package.name+'/'+path.relative_to(package).as_posix())
    verification=pathlib.Path(tempfile.mkdtemp(prefix='verify-',dir=work))/'Bản thử'
    with zipfile.ZipFile(archive) as z:z.extractall(verification)
    extracted=verification/package.name
    for name,expected in manifest.items():
        if file_hash(extracted/name)!=expected:raise RuntimeError('Package checksum mismatch: '+name)
    run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',extracted/'Validate-Package.ps1'])
    report=work/'frozen-smoke.json'
    if report.exists():report.unlink()
    run([extracted/'VideoStudio.exe','--self-test',report],timeout=90)
    smoke=json.loads(report.read_text(encoding='utf8'))
    if not smoke.get('ok'):raise RuntimeError('Frozen EXE smoke test failed: '+str(smoke))
    # Exercise the delivered source and native Whisper under a Unicode path too.
    run([sys.executable,'-m','unittest','discover','-s',extracted/'tests','-v'])
    validation={'version':__version__,'regression_suite_passed':True,'fresh_unicode_extraction_verified':True,'manifest_files_verified':len(manifest),'frozen_exe_smoke':smoke,'live_paid_api_tested':False,'authenticode_signed':False}
    with zipfile.ZipFile(archive,'a',zipfile.ZIP_DEFLATED) as z:z.writestr(package.name+'/RELEASE-VALIDATION.json',json.dumps(validation,indent=2))
    archive.with_suffix('.zip.sha256').write_text(file_hash(archive)+'  '+archive.name+'\n',encoding='utf8')
    print('Verified release: '+str(archive),flush=True)

if __name__=='__main__':main()
