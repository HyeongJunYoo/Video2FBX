The desktop application uses NVIDIA GEM-X and its original required components.
Their individual licenses remain applicable; selecting GEM does not remove the SAM feature encoder or MHR identity dependency.

## Restricted (non-OSI) components

SAM 3D Body (code and checkpoint) and DINOv3 (code) are licensed by Meta under the SAM License and the DINOv3 License. These are not OSI-approved open source licenses. Key terms:

- Commercial use, modification and redistribution are allowed; redistribution must include a copy of the license.
- Prohibited: use by targets of trade sanctions, ITAR-controlled activities, and military, warfare, nuclear, espionage or weapons end uses.
- No reverse engineering of the SAM/DINO Materials.
- Publications based on research using them must acknowledge the use.
- Users indemnify Meta against third-party claims arising from their use or distribution, and Meta may modify the terms.

GEM-X model weights are licensed by NVIDIA under the NVIDIA Open Model License, which is also not OSI-approved. Commercial use is allowed; redistribution requires a copy of the Agreement and the notice "Licensed by NVIDIA Corporation under the NVIDIA Open Model License". Rights terminate if technical limitations or safety guardrails are bypassed without a substantially similar guardrail. Notice file: `licenses/GEM-X-model-NOTICE.txt`.

Full texts are in the release ZIP's `licenses/` folder (`SAM-LICENSE.txt`, `DINOv3-LICENSE.txt`). In a source checkout they are `.deps/GEM-X/third_party/sam-3d-body/LICENSE` and `.deps/dinov3/LICENSE.md`.

## Selected-person tracking

- Production tracker: DAM4SAM at `aad389b85c224bd408da8923e8fcb96410cf7e30`, Apache-2.0. Original source: https://github.com/jovanavidenovic/DAM4SAM.
- `mocap/vendor/dam4sam.py` retains the Apache-derived tracker wrapper with source attribution and changes documented in its header. License: `mocap/vendor/LICENSE-DAM4SAM.txt`.
- Original VOT Toolkit imports are replaced by independently written NumPy/OpenCV mask bounds, rectangle IoU and connected-component operations. VOT is not installed or imported by the production tracking path.
- SAM 2.1 Hiera Large checkpoint: https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_large.pt, Apache-2.0 as declared by Meta's SAM 2 repository/model card. SHA256 `2647878d5dfa5098f2f8649825738a9345572bae2d4350a2468587ece47dd318`.
- The optional SAM CUDA connected-component extension is not built or used. Forward-only state retention preserves the pinned model's initial, recent and occlusion fallback memories.

| Component | Source | License |
|---|---|---|
| SAM 3D Body code | https://github.com/facebookresearch/sam-3d-body | SAM License, `.deps/GEM-X/third_party/sam-3d-body/LICENSE` |
| SAM 3D Body checkpoint (unaltered copy of Meta's gated `facebook/sam-3d-body-dinov3`) | https://huggingface.co/jetjodh/sam-3d-body-dinov3 | SAM License. The launcher asks for consent before the first download. Copy: `licenses/SAM-LICENSE.txt` |
| Momentum Human Rig v1.0.1 assets | https://github.com/facebookresearch/MHR/releases/tag/v1.0.1 | Apache-2.0, `.deps/GEM-X/inputs/soma_assets/MHR/LICENSE.txt` |
| Torch / Torchvision, FasterRCNN pretrained detection | https://github.com/pytorch/vision | BSD-style code; upstream model/data provenance applies |
| Blender Python 4.5.3 | https://pypi.org/project/bpy/4.5.3/ | GPL; external offline export tool |
| PySide6 / Qt for Python 6.12.0 | https://www.qt.io/qt-for-python | LGPLv3/GPLv3/commercial, depending on module; desktop uses Qt Core, Gui and Widgets |
| yt-dlp 2026.8.19 / yt-dlp-ejs | https://github.com/yt-dlp/yt-dlp / https://github.com/yt-dlp/ejs | Unlicense; EJS bundles MIT/ISC components; installed default dependencies retain their licenses |
| Node.js 22.23.3 (downloaded into the app's own cache for YouTube input) | https://nodejs.org/ | MIT and bundled third-party notices; the official archive retains its LICENSE |
| uv 0.11.3 (first-run environment preparation) | https://github.com/astral-sh/uv/tree/0.11.3 | MIT or Apache-2.0; copies are in the distribution's licenses/ directory |
| CPython 3.12.13 / 3.11.15 (app-owned runtimes) | https://github.com/astral-sh/python-build-standalone | Python/PSF and included component licenses retained in the downloaded distributions |
| cc_torch (inside bundled SAM 2 source, `connected_components.cu`) | https://github.com/zsef123/Connected_components_PyTorch | BSD-3-Clause, `licenses/cc_torch-LICENSE.txt` |
| Plain-DETR (inside bundled DINOv3 source, `eval/detection`) | https://github.com/impiga/Plain-DETR | MIT, `licenses/Plain-DETR-LICENSE.txt` |
| Pretendard 1.3.9 (`mocap/fonts/PretendardVariable.ttf`, app UI font) | https://github.com/orioncactus/pretendard/releases/tag/v1.3.9 | SIL Open Font License 1.1, `mocap/fonts/OFL.txt`; copy in `licenses/Pretendard-OFL.txt` |
| Example video | https://github.com/davidpagnon/Sports2D/blob/main/Sports2D/Demo/demo.mp4 | Not redistributed (git-ignored); used locally by verification scripts under `samples/`. Repository BSD-3-Clause notice saved in `samples/Sports2D-LICENSE` |
| README demo footage | https://www.pexels.com/video/men-doing-jumping-jacks-at-the-gym-6326725/ | "Men Doing Jumping Jacks at the Gym" by Pavel Danilyuk, Pexels License (free use and modification, no attribution required). Only screen recordings of the app (`docs/media/*.webp`) are in the repository; the source video is not redistributed |

SAM checkpoint SHA256 verified against the original Meta model metadata:
`b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf`.
Meta's official repository (https://huggingface.co/facebook/sam-3d-body-dinov3) requires Hugging Face account approval, so the launcher downloads an unaltered public copy.
The SAM License permits redistribution with a copy of the Agreement; the copy ships the identical LICENSE and the file hash matches Meta's metadata.

The upstream example video is for local verification, not a grant to resell the actor's motion or claim ownership of the footage.

## Local inference dependencies

DINOv3 backbone implementation is stored at `.deps/dinov3` with upstream license files.
Setup downloads revision `6876159a11b4df116f30f667f8c9888617df0751` from https://github.com/facebookresearch/dinov3.
The existing installation was populated from the DINOv3 code previously cached by Torch Hub.
No separate DINOv3 pretrained weights are loaded; the backbone weights come from the SAM checkpoint.
The Faster R-CNN checkpoint is stored locally at `checkpoints/fasterrcnn_resnet50_fpn_v2_coco-dd69338a.pth`.
Inference loads these local resources without a network download.

## NVIDIA GEM-X runtime

- GEM-X code: https://github.com/NVlabs/GEM-X at `32992550dba114c62243fb55e361311972dce8f9`, Apache-2.0.
- GEM checkpoint: https://huggingface.co/nvidia/GEM-X at `5ccf5ca3746c3620aa4016114f069a5f6ae399cd`. Licensed by NVIDIA Corporation under the NVIDIA Open Model License (https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/). Downloaded directly from NVIDIA on first run; not redistributed by this project.
- SOMA code: https://github.com/NVlabs/SOMA-X at `e0f8ff0ecfa3edbbb6058b1e0f08822ee2f84ee5`, Apache-2.0.
- Matching SOMA assets: https://huggingface.co/nvidia/SOMA-X/tree/6db1b4e8d737db240e680ca5358ae2897f2d9427. That revision's model card declares Apache-2.0. Optional SMPL-family backends are not used.
- MHR identity and the verified original SAM checkpoint are used under their original terms.
- The export preserves the original SOMA skeleton and skin. Its static identity/scale is the official GEM temporal-mean convention. Source animation parameters are not retargeted to a hand-designed rig.
- The setup asset manifest is `output/setup/assets.json`.
- NVIDIA Warp and its kernel compilation use the isolated `.deps/gem-python` environment. An ASCII junction at `%LOCALAPPDATA%/mocap-gem-runtime` works around NVRTC's Unicode include-path limitation.

## GEM-X desktop application

New desktop jobs now use the same pinned official GEM-X model with `postproc=False`.
GEM's required SAM image-feature encoder remains part of its upstream architecture;
the UI preview is the projection of GEM's own SOMA joints, not the preceding detector output. Its 3D view, beside the video, shows those same joints in the Global or Camera export space; a saved space shows the saved rig's SOMA skin as a simplified low-poly mesh.
Global and camera outputs are selectable. The initial default is global; subsequent selections are saved per job and as the new-job preference.
Neither export path adds foot-contact IK, trajectory correction, temporal filtering or retargeting.
The 77-joint SOMA skeleton includes one additional dummy Root node in the native FBX. Its bones are renamed to Mixamo-style names (SOMA `LeftLeg` → `LeftUpLeg`, `LeftShin` → `LeftLeg`, finger metacarpals → `HandMeta1-4`) so Unity's Humanoid rig maps them automatically; joint positions and skin are unchanged.
Previously saved SAM results remain available as read-only previews. Reanalysis with GEM is required for a new export; the standalone SAM/MHR exporter was retired.

## Shared inference runtime (2026-10-21)

Production DAM4SAM workers and GEM-X workers share `.deps/gem-python` (Torch 2.10.0+cu126, Torchvision 0.25.0, OpenCV 4.11.0.86). They still run as separate processes.
