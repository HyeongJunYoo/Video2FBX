# Video2FBX

[English](README.md) | **한국어**

Video2FBX는 영상 속 사람의 움직임을 Unity, Blender 같은 3D 도구에서 쓰는 FBX 애니메이션으로 바꿔 주는 앱입니다. MP4 파일이나 YouTube 영상에서 사람을 고르고, 움직임을 확인한 뒤 저장하면 됩니다. 모든 작업은 내 PC에서 실행됩니다.

## 만든 이유

제게 필요한 애니메이션은 Mixamo나 에셋 스토어에서 찾기 힘든 흔치 않은 동작이었습니다. 직접 만들려면 숙련된 애니메이터가 있어야 하고, 모션 캡처 장비는 비쌉니다. 그래서 동작을 직접 촬영하고 그 영상을 애니메이션으로 바꾸는 도구를 만들었습니다.

## 시작하기

1. [Releases](../../releases)에서 `Video2FBX-<버전>-win-x64.zip`을 받아 압축을 풉니다.
2. **Start Video2FBX.cmd**를 더블클릭합니다.
3. 첫 실행에서 AI 모델과 앱 전용 Python을 약 7.4GB 내려받습니다. SAM 모델 라이선스 동의를 물으면 `Y`를 입력하고 Enter를 누릅니다. 다음부터는 바로 실행됩니다.

64비트 Windows, NVIDIA 그래픽카드, 약 20GB의 여유 공간이 필요합니다. Python 같은 프로그램은 따로 설치하지 않아도 됩니다.

업데이트할 때는 새 버전을 다른 폴더에 풀어 실행합니다. 받아 둔 모델과 지난 작업은 `%LOCALAPPDATA%\GEMXMocap`에 그대로 남습니다.

## 사용 방법

앱 화면은 영어로 표시됩니다.

1. **영상 열기**: MP4를 창에 끌어다 놓거나, **Open file**을 누르거나, YouTube 또는 MP4 직접 링크를 붙여 넣습니다.

   ![MP4를 창에 끌어다 놓기](docs/media/1-input.webp)

2. **쓸 구간 고르기**: 타임라인의 시작·끝 깃발을 끕니다. 재생하면 깃발 사이만 재생되어 구간을 확인할 수 있습니다. **Next**를 누릅니다. 깃발을 옮기지 않으면 영상 전체를 씁니다.

   ![시작·끝 깃발을 끌고 구간 재생](docs/media/2-range.webp)

3. **사람 고르기**: 사람을 클릭하고 **Analyze**를 누릅니다. 추적 확인 화면이 나오면 사람과 구간을 확인하고 진행합니다.

   ![왼쪽 사람 선택](docs/media/3-person.webp)

4. **분석 기다리기**: 그래픽카드로 분석하며 몇 분 걸립니다. 아래 영상은 빨리 감기입니다.

   ![분석 진행 (빨리 감기)](docs/media/4-analyze.webp)

5. **움직임 확인**: 재생을 누릅니다. 영상 위에 뼈대가 그려지고, 옆의 3D 보기에 FBX에 담길 움직임이 나옵니다. **Global**과 **Camera**를 눌러 두 가지 위치 기준을 비교할 수 있습니다(아래 참고).

   ![결과 재생과 Global/Camera 전환](docs/media/5-preview.webp)

6. **저장**: **Save FBX**(Ctrl+S)를 누르고 이름, 폴더, Global/Camera 선택을 확인한 뒤 **Save**를 누릅니다.

   ![FBX 저장](docs/media/6-save.webp)

7. **저장한 애니메이션 확인**: 다시 재생을 누릅니다. 이제 3D 보기에 저장한 몸체(3D 메시)가 움직입니다.

   ![저장한 애니메이션을 3D 메시로 재생](docs/media/7-mesh.webp)

**Global과 Camera**
- **Global**(기본값): 걸어가는 동작처럼 사람이 공간 안에서 이동합니다. 긴 영상에서는 위치가 조금씩 어긋날 수 있습니다.
- **Camera**: 카메라를 기준으로 움직임을 놓습니다. 카메라와의 거리가 흔들릴 수 있습니다.
- 이 선택은 3D 보기와 저장한 FBX에 적용됩니다. 영상 위 뼈대는 항상 카메라 기준입니다.

**잘 나오게 하려면**
- 분석하는 구간 내내 머리부터 발끝까지 전신이 보이게 찍습니다.
- 카메라를 고정하고, 다른 사람이 앞을 가리지 않게 합니다.
- 빠른 회전이나 팔다리가 가려지는 장면은 오류가 생기기 쉽습니다. 구간이 짧을수록 분석이 빠릅니다.
- **GEM-X refinement**(요술봉 버튼)는 기본으로 켜져 있습니다. 발·손 접촉을 기준으로 움직임을 다듬으며, 꺼서 비교할 수 있습니다.

## Unity에서 FBX 쓰기

1. FBX를 **Project** 창에 끌어다 놓습니다.
2. 선택한 뒤 **Inspector**의 **Rig** 탭에서 **Animation Type**을 **Humanoid**로 바꾸고 **Apply**를 누릅니다. 뼈 이름이 Mixamo 방식이라 Unity가 자동으로 연결합니다.
3. 이제 Humanoid 캐릭터라면 어디에나 이 애니메이션을 재생할 수 있습니다.

Blender에서는 **File > Import > FBX**로 불러옵니다.

## AI에게 도움 받기

아래 프롬프트를 ChatGPT, Claude 같은 AI 도우미에 붙여 넣고 대괄호 부분만 채우세요.

```text
나는 개발자가 아니야. 영상 속 사람의 움직임을 FBX 애니메이션으로 바꿔 주는 무료 Windows 앱
Video2FBX를 쓰고 싶어: https://github.com/HyeongJunYoo/Video2FBX
먼저 README를 읽어 줘. 그다음 한 단계씩 안내하고, 단계마다 내 답을 기다려 줘.

만들고 싶은 애니메이션: [예: "Unity 게임 캐릭터의 돌려차기"]
내 영상: [직접 찍은 영상인지, 아직 찍어야 하는지 / 길이 / 영상 속 인원]
내 PC: [알고 있다면 Windows 버전과 그래픽카드]
FBX를 쓸 곳: [Unity, Blender 등]

내 PC에서 돌아가는지 확인하고, 잘 분석될 영상을 찍거나 고르고, 앱을 실행해 FBX를 만들고,
내 캐릭터에 적용하는 것까지 도와줘. 문제가 생기면 해결책을 말하기 전에 정확한 오류 메시지나
스크린숏을 먼저 요청해 줘.
```

## 영상과 결과물의 권리

이 도구는 영상의 권리를 확인하지 않습니다. 직접 촬영했거나 이용 허락을 받은 영상만 사용하세요.
안무·영상·실연·초상에 대한 권리는 FBX로 변환해도 사라지지 않습니다.
YouTube 입력은 YouTube 약관과 해당 영상의 권리를 지키는 범위에서 사용하세요.

## 라이선스

이 저장소의 코드는 [Apache License 2.0](LICENSE)입니다.
설치 중 내려받는 AI 모델은 각자의 라이선스를 따르며, 일부는 오픈소스 라이선스가 아닙니다.
특히 SAM 3D Body(SAM License)와 DINOv3(DINOv3 License)는 군사·무기·제재 대상 용도 금지 등의 제한이 있습니다.
구성요소별 조건은 [THIRD_PARTY.md](THIRD_PARTY.md)를 참고하세요.

비공식 개인 프로젝트이며 NVIDIA, Meta, Autodesk와 관련이 없습니다. GEM-X, SAM, FBX 등은 각 소유자의 상표입니다.

데모 영상의 원본은 Pavel Danilyuk의 ["Men Doing Jumping Jacks at the Gym"](https://www.pexels.com/video/men-doing-jumping-jacks-at-the-gym-6326725/)(Pexels License)입니다.

<details>
<summary><b>개발자용</b></summary>

### 소스에서 실행

Windows, NVIDIA CUDA GPU, Git, [uv](https://docs.astral.sh/uv/)가 필요합니다. YouTube 입력에는 Node.js 22 이상 또는 Deno도 필요합니다. 프로젝트 폴더의 PowerShell에서 설치한 뒤 `Open-Mocap.cmd`를 더블클릭합니다.

```powershell
.\setup.ps1
```

소스 실행은 작업을 `output/desktop/`에 보관합니다. README 영상은 `scripts/record_readme_demo.py`로 녹화합니다. 배포 ZIP 빌드는 [배포 안내](docs/distribution.ko.md), 보정 동작은 [보정 안내](docs/gem-official-postprocess.ko.md)를 참고하세요.

### 동작 방식

| 구성요소 | 역할 |
|---|---|
| [DAM4SAM](https://github.com/jovanavidenovic/DAM4SAM) / [SAM 2](https://github.com/facebookresearch/sam2) | 선택한 인물 추적 |
| [ViTPose](https://github.com/ViTAE-Transformer/ViTPose) | GEM-X에 넣을 2D 관절 위치 |
| [SAM 3D Body](https://github.com/facebookresearch/sam-3d-body) | GEM-X에 넣을 자세 특징·초기 인체 위치 |
| [GEM-X](https://github.com/NVlabs/GEM-X) | 최종 3D 자세·이동 경로와 선택적 보정 |
| [SOMA-X](https://github.com/NVlabs/SOMA-X) | 움직임을 담는 인체 모델과 뼈대 |
| [Blender](https://www.blender.org/) | FBX 내보내기 |
| [PyTorch](https://github.com/pytorch/pytorch), [PySide6](https://www.qt.io/qt-for-python), [PyAV](https://github.com/PyAV-Org/PyAV), [FFmpeg](https://ffmpeg.org/), [OpenCV](https://opencv.org/), [yt-dlp](https://github.com/yt-dlp/yt-dlp) | 모델 실행, 화면, 영상 읽기, YouTube 다운로드 |

</details>
