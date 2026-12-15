"""Resolve model code/weights locally. Inference never downloads dependencies."""
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DETECTOR_FILE = 'fasterrcnn_resnet50_fpn_v2_coco-dd69338a.pth'


@contextmanager
def local_backbone():
    import torch
    repo = ROOT / '.deps/dinov3'
    if not (repo / 'hubconf.py').is_file():
        raise FileNotFoundError('Local DINOv3 code missing. Run setup.ps1 once while online.')
    load = torch.hub.load

    def local_load(repository, model, *args, **kwargs):
        # SAM's upstream backbone hardcodes the GitHub hub entry. Redirect only
        # that entry for the duration of model construction, preserving upstream.
        if repository != 'facebookresearch/dinov3':
            raise RuntimeError(f'Unexpected model repository: {repository}')
        kwargs['source'] = 'local'
        if kwargs.get('pretrained', False):
            raise RuntimeError('Backbone weights must come from the local SAM checkpoint.')
        return load(str(repo), model, *args, **kwargs)

    with patch.object(torch.hub, 'load', local_load):
        yield


def load_detector():
    import torch
    import torchvision
    path = ROOT / 'checkpoints' / DETECTOR_FILE
    if not path.is_file():
        raise FileNotFoundError('Local detector checkpoint missing. Run setup.ps1 once while online.')
    model = torchvision.models.detection.fasterrcnn_resnet50_fpn_v2(
        weights=None, weights_backbone=None, num_classes=91)
    with path.open('rb') as stream:
        model.load_state_dict(torch.load(stream, map_location='cpu', weights_only=True))
    return model.eval().cuda()
