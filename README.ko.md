# Video2FBX

[English](README.md) | **한국어**

> 비공식 개인 프로젝트이며 NVIDIA, Meta, Autodesk와 관련이 없습니다. GEM-X, SAM, FBX 등은 각 소유자의 상표입니다.

MP4 또는 YouTube 영상에서 선택한 사람의 움직임을 분석하고, 뼈대를 미리 본 뒤 **FBX 애니메이션으로 저장**하는 Python 데스크톱 앱입니다. 분석과 내보내기는 로컬 PC에서 실행하며 Unity 설치는 필요하지 않습니다.

## 설치 및 실행

배포 ZIP은 GitHub [Releases](../../releases)에서 받습니다 (`Video2FBX-<버전>-win-x64.zip`).
전체 압축을 풀고 **Start Video2FBX.cmd**를 더블클릭하면, 첫 실행에서 앱 전용 Python·AI 패키지·모델·Node.js를 자동으로 준비합니다.
Python, Git, uv를 별도로 설치할 필요가 없습니다.

Windows 64비트와 호환 NVIDIA GPU·드라이버, 최초 인터넷 연결, 약 20GB 이상의 여유 공간이 필요합니다.
배포본은 `%LOCALAPPDATA%\GEMXMocap`에 실행 환경과 모델·작업 기록을 보관합니다.
업데이트할 때 새 ZIP을 다른 폴더에 풀어 실행해도 기존 환경·모델·기록을 재사용합니다.
자세한 사용·빌드·검증 내용은 [배포 안내](docs/distribution.ko.md)를 참고하세요.

아래는 **소스에서 개발할 때**의 설치 방법입니다.

Windows, NVIDIA CUDA GPU, Git, [uv](https://docs.astral.sh/uv/)가 필요합니다. 최초 설치에는 인터넷이 필요하며, YouTube 입력에는 Node.js 22 이상 또는 Deno도 필요합니다.

프로젝트 폴더의 PowerShell에서 설치합니다.

```powershell
.\setup.ps1
```

설치 후 **`Open-Mocap.cmd`를 더블클릭**해 실행합니다.

GEM-X 분석과 DAM4SAM 인물 추적은 `.deps/gem-python`의 Python·CUDA 패키지를 공유합니다.
각 단계는 별도 프로세스로 실행하므로 단계가 끝나면 GPU 메모리를 반환합니다.

## 사용 방법

앱 화면은 영어로 표시됩니다.

1. **영상 입력**: MP4를 창에 끌어다 놓거나 **Open file**로 선택하거나, 공개 YouTube / MP4 직접 URL을 입력합니다.

   ![MP4를 창에 끌어다 놓기](docs/media/1-input.webp)

2. **구간 선택**: 타임라인의 시작·끝 깃발을 끌어 분석할 범위를 정합니다. 재생하면 깃발 사이만 재생되어 구간을 확인할 수 있습니다. **Next**를 누르면 다음 단계로 넘어가며, 깃발을 옮기지 않으면 영상 전체를 씁니다.

   ![시작·끝 깃발을 끌고 구간 재생](docs/media/2-range.webp)

3. **인물 선택**: 분석할 사람을 클릭하고 **Analyze**를 누릅니다. 추적 확인 화면이 나오면 대상과 구간을 확인하고 진행합니다.

   ![왼쪽 사람 선택](docs/media/3-person.webp)

4. **분석**: 로컬 PC에서 6단계로 분석하며 몇 분 걸립니다. 아래 영상은 빨리 감기입니다.

   ![분석 진행 (빨리 감기)](docs/media/4-analyze.webp)

5. **미리보기**: 원본 영상 위 뼈대를 재생해 움직임을 확인합니다. 영상 옆 3D 보기는 FBX에 저장될 관절을 보여주며, **Global**과 **Camera**를 바꿔 가며 비교할 수 있습니다. 저장한 위치 기준은 SOMA 메시로 보여줍니다.

   ![결과 재생과 Global/Camera 전환](docs/media/5-preview.webp)

6. **보정**: **GEM-X refinement**는 기본으로 켜져 있습니다. 손·발 접촉을 기준으로 이동과 관절을 보정하며, 끄고 비교할 수 있습니다.
7. **FBX 저장**: **Save FBX**(Ctrl+S)를 누르고 이름, 저장 위치, 위치 기준을 지정합니다.

   ![FBX 저장](docs/media/6-save.webp)

데모 영상은 `scripts/record_readme_demo.py`로 녹화했으며, 원본은 Pavel Danilyuk의 ["Men Doing Jumping Jacks at the Gym"](https://www.pexels.com/video/men-doing-jumping-jacks-at-the-gym-6326725/)(Pexels License)입니다.

위치 기준은 **Global**(공간 기준 이동, 최초 기본값)과 **Camera**(카메라 기준 이동) 중 선택합니다. Global은 긴 영상에서 위치가 조금씩 어긋날 수 있고, Camera는 깊이가 흔들릴 수 있습니다. 위치 기준은 FBX에만 적용되며, 영상 위 미리보기는 항상 카메라에 투영한 뼈대를 보여줍니다.

영상에 전신이 잘 보일수록 유리하며, 가림이나 빠른 회전에서는 자세·깊이 추정에 오류가 생길 수 있습니다.

## 사용한 주요 오픈소스·공개 모델

| 구성요소 · 공식 링크 | 앱에서의 역할 |
|---|---|
| [GEM-X](https://github.com/NVlabs/GEM-X) | 최종 3D 자세·이동 경로 추정 및 선택적 공식 후처리 |
| [SOMA-X](https://github.com/NVlabs/SOMA-X) | 움직임을 표현하는 인체 모델과 뼈대 |
| [DAM4SAM](https://github.com/jovanavidenovic/DAM4SAM) / [SAM 2](https://github.com/facebookresearch/sam2) | 선택한 인물 추적 |
| [ViTPose](https://github.com/ViTAE-Transformer/ViTPose) | GEM-X에 입력할 2D 관절 위치·신뢰도 추출 |
| [SAM 3D Body](https://github.com/facebookresearch/sam-3d-body) | GEM-X에 입력할 자세 특징·초기 인체 위치 추정 |
| [PyTorch](https://github.com/pytorch/pytorch) / [Torchvision](https://github.com/pytorch/vision) | AI 모델 실행 및 인물 후보 검출 |
| [Blender](https://www.blender.org/) | SOMA 뼈대·메시·애니메이션의 FBX 내보내기 |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | YouTube 영상 다운로드 |
| [PySide6](https://www.qt.io/qt-for-python) | 데스크톱 화면과 사용자 조작 |
| [PyAV](https://github.com/PyAV-Org/PyAV) / [FFmpeg](https://ffmpeg.org/) / [OpenCV](https://opencv.org/) | 영상 읽기·프레임 처리 |

**ViTPose와 SAM 3D Body는 GEM-X의 입력을 준비하고, 최종 움직임은 GEM-X가 추정합니다.** 구성요소별 출처와 이용 조건은 [THIRD_PARTY.md](THIRD_PARTY.md)를 참고하세요.

## 저장 위치

- URL로 받은 영상: `output/desktop/<작업 ID>/download.mp4`
- 분석 결과·미리보기·작업 기록: `output/desktop/<작업 ID>/`
- FBX: 저장 창에서 지정한 위치
- 로컬 MP4: 원래 파일 경로를 참조

공식 보정의 자세한 동작은 [보정 안내](docs/gem-official-postprocess.ko.md)를 참고하세요.

## 프로젝트 구성

- `app.py`, `Open-Mocap.cmd`, `mocap/`: 현재 데스크톱 앱.
- `scripts/`: 모델 설치, FBX 변환, 현재 앱 검증.
- `.venv/`, `.deps/`, `checkpoints/`: 실행 환경·외부 코드·AI 모델.
- `output/`: 기존 영상·분석 결과·작업 기록. 배포 파일에서 제외합니다.
- `distribution/`: 최초 실행 런처, 버전·해시 고정 설치 목록, 배포 안내.
- `dist/`: 빌드한 배포 ZIP과 체크섬. GitHub Releases에 첨부합니다.

## 입력 영상과 결과물의 권리

이 도구는 영상의 권리를 확인하지 않습니다. 직접 촬영했거나 이용 허락을 받은 영상만 사용하세요.
안무·영상·실연·초상에 대한 권리는 FBX로 변환해도 사라지지 않습니다.
YouTube 입력은 YouTube 약관과 해당 영상의 권리를 지키는 범위에서 사용하세요.

## 라이선스

이 저장소의 코드는 [Apache License 2.0](LICENSE)입니다.
배포 ZIP에 포함되거나 설치 중 받는 외부 코드와 AI 모델은 각자의 라이선스를 따르며, 일부는 OSI 승인 오픈소스 라이선스가 아닙니다.
특히 SAM 3D Body(SAM License)와 DINOv3(DINOv3 License)는 군사·무기·제재 대상 용도 금지 등 추가 제한이 있습니다.
자세한 내용은 [THIRD_PARTY.md](THIRD_PARTY.md)를 참고하세요.
