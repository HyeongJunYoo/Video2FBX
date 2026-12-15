"""Prepare the production DAM4SAM model; inference never downloads assets."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
DAM_REV='aad389b85c224bd408da8923e8fcb96410cf7e30'
ASSETS=[
    ('sam2.1_hiera_large.pt',
     'https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_large.pt',
     '2647878d5dfa5098f2f8649825738a9345572bae2d4350a2468587ece47dd318', 'Apache-2.0'),
]


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true')
    args=parser.parse_args();check=args.check
    folder=ROOT/'checkpoints/tracking';folder.mkdir(parents=True,exist_ok=True)
    rev=subprocess.check_output(['git','-C',str(ROOT/'.deps/DAM4SAM'),'rev-parse','HEAD'],text=True).strip()
    if rev!=DAM_REV:raise ValueError('Unexpected DAM4SAM source revision')
    records=[]
    for name,url,expected,license_text in ASSETS:
        path=folder/name
        if not path.is_file():
            if check:raise FileNotFoundError(path)
            temporary=path.with_suffix('.partial')
            urllib.request.urlretrieve(url,temporary)
            if digest(temporary)!=expected:raise ValueError('Checkpoint checksum mismatch: '+name)
            temporary.replace(path)
        if digest(path)!=expected:raise ValueError('Checkpoint checksum mismatch: '+name)
        records.append(dict(name=name,url=url,sha256=expected,license=license_text,bytes=path.stat().st_size))
    manifest={'dam_revision':DAM_REV,'assets':records,
              'runtime_note':'DAM wrapper uses independent geometry, no VOT runtime; CUDA hole filling disabled.'}
    if not check:(folder/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print('TRACKING_ASSETS_VERIFIED',len(records),flush=True)


if __name__=='__main__':main()
