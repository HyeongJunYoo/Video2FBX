# 배포

전달할 파일: GitHub Releases의 `Video2FBX-<버전>-win-x64.zip` (빌드 결과는 `dist/` 아래).

받는 사람은 ZIP 전체를 압축 해제하고 `Start Video2FBX.cmd` 또는 `Open-Mocap.cmd`를 더블클릭합니다.
별도의 Python·Git·uv·Node.js 설치는 필요하지 않습니다.
첫 실행에는 인터넷이 필요하며, Python 실행 환경과 약 7.4GiB의 모델 파일, AI 패키지를 내려받습니다.
준비한 뒤 로컬 MP4는 인터넷 없이 분석할 수 있습니다. YouTube 입력에는 인터넷이 필요합니다.

Windows 64비트, 호환 NVIDIA GPU·드라이버, 최초 약 20GB 이상의 여유 공간이 필요합니다.
설치 시 드라이버와 CUDA 연산 및 모델에 필요한 bfloat16 지원을 확인합니다.
최소 VRAM을 모든 GPU·영상 조건에서 검증한 것은 아닙니다. 실제 전체 기능 검증 GPU는 RTX 4070 Ti SUPER 16GB입니다.

## 저장과 업데이트

기본 저장 위치는 `%LOCALAPPDATA%\GEMXMocap`입니다.

- `python/`, `runtimes/`, `tools/`: 앱에서만 쓰는 Python·패키지·실행 도구.
- `assets/`: SHA-256으로 검증한 모델. 앱 업데이트와 별도로 재사용합니다.
- `apps/`: 배포본별 앱 코드. 이전 버전과 새 버전이 서로 덮어쓰지 않습니다.
- `data/desktop/`: 작업 기록·분석 결과.
- `logs/`: 설치 진행과 오류 기록.

기존 Python 설치, 전역 PATH, Python 등록 정보를 변경하지 않도록 구성했습니다.
새 ZIP을 다른 폴더에 풀어 실행해도 같은 환경·모델·작업 기록을 사용합니다.
앱·실행 환경·모델에 각각 별도의 식별자를 사용해 앱 수정만으로 모델을 다시 받지 않습니다.

다른 드라이브를 쓰려면 첫 실행 전에 `MOCAP_HOME`을 앱 전용 폴더로 지정합니다.
ZIP 폴더 이동은 지원하지만, 이미 설치된 Python 캐시 전체를 다른 경로로 복사하는 방식은 권장하지 않습니다.

한글 경로에서는 NVIDIA Warp의 헤더 경로를 영문 junction으로 연결합니다.
GPU 컴파일 캐시는 native loader가 junction을 해제하기 때문에 별도의 물리적 영문 경로를 사용합니다.
필요할 때 `%PUBLIC%\GEMXMocapAliases`와 `%PUBLIC%\GEMXMocapCache` 아래에 사용자·실행 환경별 경로를 만듭니다.
컴파일 캐시의 쓰기 권한은 해당 사용자와 SYSTEM으로 제한합니다.

## 중단과 복구

중간에 창을 닫거나 다운로드가 끊겼다면 같은 실행 파일을 다시 열면 됩니다.
완료된 파일은 재사용하고, 중단된 모델 파일은 HTTP Range로 이어받습니다.
서버가 Range를 지원하지 않으면 처음부터 안전하게 다시 받습니다.
길이와 SHA-256이 일치한 파일만 정식 경로에 게시합니다.

설치 중에는 Windows mutex와 작업 프로세스의 파일 잠금을 함께 사용합니다.
준비 완료 표시는 필수 import 및 GPU 검사 후에만 기록합니다.
필수 파일이 빠진 실행 환경과 손상된 앱 코드의 복구도 처리합니다.

모델 전체를 다시 검사하려면 배포 폴더에서 다음 명령을 실행합니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File launcher/Start-Mocap.ps1 -PrepareOnly -VerifyAssets
```

자동 실행·검증에서는 `MOCAP_ACCEPT_SAM_LICENSE=1` 로 SAM License 동의 질문을 건너뜁니다.

## 빌드

현재 소스와 검증된 외부 코드·모델이 준비된 개발 환경에서:

```powershell
.venv/Scripts/python.exe scripts/build_distribution.py --version 0.3.0
```

결과는 `dist/`의 ZIP, `.zip.sha256`, `latest-build.json`입니다.
배포 ZIP에는 앱·필수 외부 코드·라이선스·설치 목록만 들어갑니다.
개발 환경, 모델 파일, 기존 영상·작업 기록, 과거 Unity 프로젝트와 비교 실험은 포함하지 않습니다.

설치 목록은 `distribution/locks/`의 버전·해시 고정 파일입니다.
AI 모델 URL은 고정된 모델 revision과 SHA-256을 사용합니다.
GEM과 SOMA는 소스 경로에서 불러오므로, upstream 전체 연구용 의존성을 추가 설치하지 않습니다.
설치 도구는 uv 0.11.3, Python은 3.12.13/3.11.15, YouTube 도구는 Node.js 22.23.3입니다.

## 검증

- Python·Git·uv가 없는 PATH와 별도의 빈 앱 저장 폴더에서 준비를 시작했습니다.
- Python·패키지·모델을 실제 공개 배포처에서 내려받았습니다.
- 한글과 공백이 있는 저장 경로에서 실제 인물 추적과 GEM 분석을 실행했습니다.
- 45프레임, 77관절 미리보기, Global/Camera FBX를 확인했습니다.
- 공식 보정과 보정된 FBX를 확인했습니다.
- 세 FBX를 Blender로 다시 읽어 78개 뼈대·프레임별 관절·메시를 원본 출력과 비교했습니다.
- 앱 재시작 후 작업 기록과 보정 선택 복원을 확인했습니다.
- 최종 ZIP을 한글·공백이 있는 다른 폴더에 풀고 네트워크 연결을 차단한 상태에서 실제 CMD 런처와 앱 창을 확인했습니다. 기존 환경 재사용 준비는 약 1.2초였습니다.
- 개발 PC의 기존 Warp 캐시를 사용하지 않는 상태에서도 GPU 커널을 새로 컴파일하고 45프레임 뼈대를 내보냈습니다.
- 중단 후 다운로드 재개, Range 무시·오류 응답, 해시 불일치, ZIP 경로 이탈, 업데이트 시 캐시 재사용을 자동 검사합니다.

UI·AI 환경의 `uv pip check`는 통과합니다. 설치된 공식 `bpy` 4.5.3 Windows wheel의 내부 WHEEL 태그가
`cp39-cp39-win_amd64`로 기록되어 Blender 환경의 메타데이터 검사에는 플랫폼 경고가 남습니다.
실제 실행 환경은 CPython 3.11.15 Windows 64비트이며, bpy import와 세 FBX의 저장·재임포트는 모두 통과했습니다.
태그를 임의로 바꿔 경고를 숨기지는 않았습니다.

검사 코드: `scripts/check_distribution.py`, `scripts/check_distribution_app.py`.
실제 실행 기록: `output/distribution-test/`.
최종 ZIP 체크섬과 검증 요약: `output/distribution-test/release-verification.json`.
이 검증은 현재 Windows PC에서 개발 환경을 배제한 테스트이며, 물리적으로 다른 PC에서의 테스트는 아직 하지 않았습니다.
