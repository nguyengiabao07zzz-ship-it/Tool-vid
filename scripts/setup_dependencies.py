"""Fetch the exact dependencies in the lockfile; never execute downloads."""
import argparse,hashlib,json,pathlib,shutil,urllib.request,zipfile

ROOT=pathlib.Path(__file__).resolve().parents[1]

def digest(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):result.update(block)
    return result.hexdigest()

def destination(name):
    path=(ROOT/name).resolve();path.relative_to(ROOT.resolve());return path

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--offline',action='store_true');args=parser.parse_args()
    cache=ROOT/'.cache'/'downloads';cache.mkdir(parents=True,exist_ok=True)
    lock=json.loads((ROOT/'dependencies.lock.json').read_text(encoding='utf8'))
    if lock['schema']!=1:raise ValueError('Unsupported dependency lock schema')
    for package in lock['packages']:
        path=cache/(package['name']+('.zip' if package.get('archive') else '.bin'))
        if not path.is_file() or digest(path)!=package['sha256']:
            if args.offline:raise RuntimeError('Verified cache is missing: '+package['name'])
            print('Downloading '+package['name'],flush=True)
            temporary=path.with_suffix(path.suffix+'.partial')
            request=urllib.request.Request(package['url'],headers={'User-Agent':'VideoStudio-dependency-setup/0.2'})
            try:
                with urllib.request.urlopen(request,timeout=90) as response,temporary.open('wb') as stream:shutil.copyfileobj(response,stream)
                if digest(temporary)!=package['sha256']:raise RuntimeError('Checksum mismatch: '+package['name'])
                temporary.replace(path)
            finally:
                if temporary.exists():temporary.unlink()
        if package.get('archive'):
            with zipfile.ZipFile(path) as archive:
                for member,name in package['files'].items():
                    target=destination(name);target.parent.mkdir(parents=True,exist_ok=True)
                    with archive.open(member) as source,target.open('wb') as stream:shutil.copyfileobj(source,stream)
        else:
            target=destination(package['destination']);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(path,target)
        print('Verified and installed '+package['name'],flush=True)

if __name__=='__main__':main()
