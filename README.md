# Video2FBX

**English** | [한국어](README.ko.md)

> An unofficial personal project, not affiliated with NVIDIA, Meta or Autodesk. GEM-X, SAM, FBX and other names are trademarks of their respective owners.

Video2FBX is a Python desktop app. Pick a person in an MP4 file or a YouTube video, and it analyzes their motion, lets you preview the skeleton, and **saves it as an FBX animation**. Analysis and export run locally on your PC. Unity is not required.

## Install and run

Download `Video2FBX-<version>-win-x64.zip` from [Releases](../../releases).
Extract the whole archive and double-click **Start Video2FBX.cmd**. The first run sets up the app's own Python, AI packages, models and Node.js automatically.
You do not need to install Python, Git or uv yourself.

Requirements: 64-bit Windows, a supported NVIDIA GPU and driver, an internet connection for the first run, and about 20 GB of free disk space.
The release keeps its runtime, models and job history in `%LOCALAPPDATA%\GEMXMocap`.
To update, extract the new ZIP into another folder and run it. The existing runtime, models and history are reused.
For usage, build and verification details, see the [distribution guide](docs/distribution.ko.md) (Korean).

### Running from source

Requires Windows, an NVIDIA CUDA GPU, Git and [uv](https://docs.astral.sh/uv/). The first setup needs an internet connection. YouTube input also needs Node.js 22 or later, or Deno.

Run the setup from PowerShell in the project folder:

```powershell
.\setup.ps1
```

Then **double-click `Open-Mocap.cmd`** to start the app.

GEM-X analysis and DAM4SAM person tracking share the Python and CUDA packages in `.deps/gem-python`.
Each stage runs in its own process, so GPU memory is released when the stage ends.

## Usage

1. **Input**: drop an MP4 onto the window, click **Open file**, or enter a public YouTube URL or a direct MP4 URL.

   ![Dropping an MP4 onto the window](docs/media/1-input.webp)

2. **Range**: drag the start and end flags on the timeline to set the part to analyze. Play stays between the flags so you can check the range. Press **Next** (without moving the flags, it uses the whole video).

   ![Dragging the start and end flags, then playing the range](docs/media/2-range.webp)

3. **Person**: click the person to analyze and press **Analyze**. If a tracking review appears, check the person and the range, then continue.

   ![Picking the person on the left](docs/media/3-person.webp)

4. **Analysis**: the analysis runs locally in six stages and takes a few minutes. The clip below is sped up.

   ![Analysis progress, sped up](docs/media/4-analyze.webp)

5. **Preview**: play the skeleton over the source video to check the motion. The 3D view beside the video shows the joints the FBX will carry; switch between **Global** and **Camera** to compare. Once saved, a space shows its SOMA mesh.

   ![Playing the result and switching between Global and Camera](docs/media/5-preview.webp)

6. **Refinement**: **GEM-X refinement** is on by default. It cleans up movement and joints based on foot and hand contacts, and you can turn it off to compare.
7. **Save**: press **Save FBX** (Ctrl+S), then set the name, folder and coordinate space.

   ![Saving the FBX](docs/media/6-save.webp)

The demo clips are recorded by `scripts/record_readme_demo.py` from ["Men Doing Jumping Jacks at the Gym"](https://www.pexels.com/video/men-doing-jumping-jacks-at-the-gym-6326725/) by Pavel Danilyuk (Pexels License).

The coordinate space is either **Global** (motion through space, the default) or **Camera** (motion relative to the camera). Global may drift on long clips. Camera may jitter in depth. The space applies to the FBX only; the preview over the video always shows the skeleton projected onto the camera.

Results are best when the whole body is clearly visible. Occlusion and fast turns can cause errors in pose and depth.

## Main open-source components and models

| Component · official link | Role in the app |
|---|---|
| [GEM-X](https://github.com/NVlabs/GEM-X) | Final 3D pose and trajectory, plus the optional official refinement |
| [SOMA-X](https://github.com/NVlabs/SOMA-X) | Body model and skeleton that carry the motion |
| [DAM4SAM](https://github.com/jovanavidenovic/DAM4SAM) / [SAM 2](https://github.com/facebookresearch/sam2) | Tracking the chosen person |
| [ViTPose](https://github.com/ViTAE-Transformer/ViTPose) | 2D joint positions and confidence for GEM-X |
| [SAM 3D Body](https://github.com/facebookresearch/sam-3d-body) | Pose features and initial body placement for GEM-X |
| [PyTorch](https://github.com/pytorch/pytorch) / [Torchvision](https://github.com/pytorch/vision) | Running the AI models and detecting person candidates |
| [Blender](https://www.blender.org/) | FBX export of the SOMA skeleton, mesh and animation |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Downloading YouTube videos |
| [PySide6](https://www.qt.io/qt-for-python) | Desktop UI |
| [PyAV](https://github.com/PyAV-Org/PyAV) / [FFmpeg](https://ffmpeg.org/) / [OpenCV](https://opencv.org/) | Reading video and processing frames |

**ViTPose and SAM 3D Body prepare the input for GEM-X. GEM-X estimates the final motion.** For the source and terms of each component, see [THIRD_PARTY.md](THIRD_PARTY.md).

## Where files are stored

- Videos downloaded from a URL: `output/desktop/<job ID>/download.mp4`
- Analysis results, previews and job history: `output/desktop/<job ID>/`
- FBX: the folder you choose in the save dialog
- Local MP4 files: referenced at their original path

For details on the official refinement, see the [refinement guide](docs/gem-official-postprocess.ko.md) (Korean).

## Project layout

- `app.py`, `Open-Mocap.cmd`, `mocap/`: the desktop app.
- `scripts/`: model setup, FBX conversion and app checks.
- `.venv/`, `.deps/`, `checkpoints/`: runtime, external code and AI models.
- `output/`: source videos, analysis results and job history. Excluded from the release.
- `distribution/`: first-run launcher, version- and hash-pinned install lists, and the user guide shipped in the ZIP.
- `dist/`: built release ZIP and checksum, attached to GitHub Releases.

## Rights to input videos and results

This tool does not check the rights to a video. Use only videos you filmed yourself or have permission to use.
Rights to choreography, footage, performances and likeness still apply after conversion to FBX.
Use YouTube input only within YouTube's Terms of Service and the rights of the video.

## License

The code in this repository is licensed under the [Apache License 2.0](LICENSE).
External code and AI models included in the release ZIP or downloaded during setup keep their own licenses, and some of these are not OSI-approved open-source licenses.
In particular, SAM 3D Body (SAM License) and DINOv3 (DINOv3 License) carry extra restrictions, such as bans on military, weapons and sanctioned uses.
See [THIRD_PARTY.md](THIRD_PARTY.md) for details.
