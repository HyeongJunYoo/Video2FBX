"""Production DAM4SAM adapter used by the desktop worker.

Coordinates always refer to the unchanged source frame. Missing tracks stay missing.
"""
from pathlib import Path
import sys

import numpy as np

from .tracking_geometry import mask_bbox

ROOT = Path(__file__).resolve().parents[1]
BACKEND_VERSION = 1


class DamTracker:
    def __init__(self, initial_box, fps, *, bounded=False):
        import torch
        path = ROOT / '.deps/DAM4SAM'
        sys.path.insert(0, str(path))
        # Our Apache-derived wrapper has independent geometry; no VOT/GPL runtime.
        from .vendor.dam4sam import DAM4SAMTracker
        self.torch = torch
        self.tracker = DAM4SAMTracker('sam21pp-L')
        self.initial_box = np.asarray(initial_box, dtype=np.float32)
        self.initialized = False
        self.bounded=bounded
        self.options = dict(model='sam2.1_hiera_large', dtype='bfloat16', apply_postprocessing=False,
                            history='forward-retained' if bounded else 'upstream')

    def update(self, rgb, boxes, scores, timestamp):
        from PIL import Image
        torch = self.torch
        with torch.inference_mode(), torch.autocast('cuda', dtype=torch.bfloat16):
            if not self.initialized:
                x1, y1, x2, y2 = self.initial_box
                out = self.tracker.initialize(Image.fromarray(rgb), None, bbox=[x1, y1, x2-x1, y2-y1])
                self.initialized = True
            else:
                out = self.tracker.track(Image.fromarray(rgb))
        mask = out['pred_mask']
        box = mask_bbox(mask)
        if self.bounded:
            from .dam_memory import prune_forward_history
            prune_forward_history(self.tracker)
        return dict(box=box, mask=mask, state='observed' if box is not None else 'missing',
                    confidence=float(out.get('mask_quality', 1.)),
                    presence=float(out.get('presence', 1.)), target_id=0)


def create_tracker(backend, initial_box, fps):
    if backend in ('dam','dam_bounded'):
        return DamTracker(initial_box,fps,bounded=backend=='dam_bounded')
    raise ValueError(f'Unsupported production tracker: {backend}')
