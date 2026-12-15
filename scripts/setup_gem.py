"""Prepare pinned GEM-X assets, its SAM feature encoder, detector and local DINOv3 code."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import urllib.request
from huggingface_hub import hf_hub_download

ROOT = Path(__file__).resolve().parents[1]
GEM = ROOT / '.deps/GEM-X'
GEM_REV = '5ccf5ca3746c3620aa4016114f069a5f6ae399cd'
SOMA_REV = '6db1b4e8d737db240e680ca5358ae2897f2d9427'
DINO_REV = '6876159a11b4df116f30f667f8c9888617df0751'
SAM_REV = '1f026b2cc9076fd460243dae553cff9b0dcd199d'
SAM_SHA = 'b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf'
MHR_SHA = '352e271a6c42729c68554ceaea0c955e866970160c31e35506d782dc0f7377bc'
DETECTOR = 'fasterrcnn_resnet50_fpn_v2_coco-dd69338a.pth'
TASKS = [('nvidia/GEM-X', GEM_REV, name, GEM / folder) for name, folder in (
    ('gem_soma.ckpt', 'inputs/pretrained'), ('vitpose.pth', 'inputs/checkpoints/vitpose'),
    ('scale_mean.pth', 'inputs/soma_data'), ('scale_comps.pth', 'inputs/soma_data'))]
TASKS += [('nvidia/SOMA-X', SOMA_REV, name, GEM / 'inputs/soma_assets') for name in (
    'SOMA_neutral.npz', 'correctives_model.pt', 'MHR/SOMA_wrap_lod1.obj',
    'MHR/base_body_lod1.obj', 'MHR/base_body_lod6.obj', 'MHR/mhr_model_lod6.pt', 'README.md')]


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def fetch(task):
    repo, revision, name, folder = task
    path = Path(hf_hub_download(repo, name, revision=revision, local_dir=folder))
    print('ASSET_READY', name, flush=True)
    return {'repo': repo, 'revision': revision, 'file': name, 'sha256': digest(path),
            'path': str(path.relative_to(ROOT)), 'bytes': path.stat().st_size}


def download(url, destination, expected=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.is_file():
        temporary = destination.with_suffix(destination.suffix + '.part')
        urllib.request.urlretrieve(url, temporary)
        if expected and digest(temporary) != expected:
            raise ValueError('Downloaded checkpoint checksum mismatch: ' + str(destination))
        temporary.replace(destination)
    if expected and digest(destination) != expected:
        raise ValueError('Checkpoint checksum mismatch: ' + str(destination))


def check():
    required = [folder / name for _, _, name, folder in TASKS]
    required += [GEM/'inputs/checkpoints/sam-3d-body-dinov3'/name for name in ('model.ckpt','model_config.yaml','LICENSE')]
    required += [GEM/'inputs/soma_assets/MHR/mhr_model_lod1.pt', ROOT/'.deps/dinov3/hubconf.py', ROOT/'checkpoints'/DETECTOR]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.is_file()]
    if missing:
        raise FileNotFoundError('Missing GEM dependencies: ' + ', '.join(missing))
    if digest(GEM/'inputs/checkpoints/sam-3d-body-dinov3/model.ckpt') != SAM_SHA:
        raise ValueError('Unexpected SAM feature checkpoint')
    if digest(GEM/'inputs/soma_assets/MHR/mhr_model_lod1.pt') != MHR_SHA:
        raise ValueError('Unexpected MHR identity checkpoint')
    print('GEM_ASSETS_VERIFIED', len(required), 'local files; SAM feature encoder and MHR identity retained.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Verify local assets without downloading')
    if parser.parse_args().check:
        check()
        return
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(fetch, TASKS))
    sam = GEM/'inputs/checkpoints/sam-3d-body-dinov3'
    print("The SAM checkpoint is licensed under Meta's SAM License, see .deps/GEM-X/third_party/sam-3d-body/LICENSE")
    for name in ('model.ckpt', 'model_config.yaml', 'LICENSE'):
        destination = sam/name
        previous = ROOT/'checkpoints/sam-3d-body'/name
        if not destination.exists() and previous.is_file():
            destination.parent.mkdir(parents=True,exist_ok=True)
            if name=='model.ckpt' and digest(previous)!=SAM_SHA:
                raise ValueError('Unexpected existing SAM feature checkpoint')
            shutil.copyfile(previous,destination)
        download('https://huggingface.co/jetjodh/sam-3d-body-dinov3/resolve/'+SAM_REV+'/'+name,
                 destination,SAM_SHA if name=='model.ckpt' else None)
    mhr=GEM/'inputs/soma_assets/MHR/mhr_model_lod1.pt'
    if not mhr.is_file():
        fetch(('nvidia/SOMA-X',SOMA_REV,'MHR/mhr_model_lod1.pt',GEM/'inputs/soma_assets'))
    if digest(mhr)!=MHR_SHA:
        raise ValueError('Unexpected MHR identity checkpoint')
    dino=ROOT/'.deps/dinov3'
    if not (dino/'hubconf.py').is_file():
        subprocess.run(['git','clone','https://github.com/facebookresearch/dinov3.git',str(dino)],check=True)
        subprocess.run(['git','-C',str(dino),'checkout',DINO_REV],check=True)
    download('https://download.pytorch.org/models/'+DETECTOR,ROOT/'checkpoints'/DETECTOR)
    shutil.copyfile(GEM/'third_party/soma/LICENSE',GEM/'inputs/soma_assets/CODE-LICENSE')
    records += [{'path':str(p.relative_to(ROOT)),'sha256':digest(p)} for p in (sam/'model.ckpt',mhr)]
    manifest=ROOT/'output/setup';manifest.mkdir(parents=True,exist_ok=True)
    (manifest/'assets.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
    check()
    if not (shutil.which('node') or shutil.which('deno')):
        print('YouTube URL input requires Node.js 22+ or Deno.')


if __name__=='__main__':
    main()
