# Video2FBX

**English** | [한국어](README.ko.md)

Video2FBX turns a person's movement in a video into an FBX animation you can use in Unity, Blender and other 3D tools. Pick a person in an MP4 file or a YouTube video, check the motion, and save it. Everything runs on your own PC.

## Why I made this

The animations I needed were unusual ones that you can't find in Mixamo or asset stores. Making them by hand takes a skilled animator, and motion-capture gear is expensive. So I built a tool that lets you film the movement yourself and turn that video into an animation.

## Get started

1. Download `Video2FBX-<version>-win-x64.zip` from [Releases](../../releases) and unzip it.
2. Double-click **Start Video2FBX.cmd**.
3. The first run downloads about 7.4 GB of AI models and the app's own Python. When it asks you to accept the SAM model license, type `Y` and press Enter. Later runs start quickly.

You need 64-bit Windows, an NVIDIA graphics card and about 20 GB of free disk space. You don't need to install Python or anything else.

To update, unzip the new version into a new folder and run it. The downloaded models and your past jobs are kept in `%LOCALAPPDATA%\GEMXMocap`.

## How to use

1. **Open a video.** Drop an MP4 onto the window, click **Open file**, or paste a YouTube link.

   ![Dropping an MP4 onto the window](docs/media/1-input.webp)

2. **Choose the part to use.** Drag the start and end flags on the timeline. Play stays between the flags, so you can check the part. Press **Next**. If you don't move the flags, the whole video is used.

   ![Dragging the start and end flags, then playing the part](docs/media/2-range.webp)

3. **Choose the person.** Click the person and press **Analyze**.

   ![Picking the person on the left](docs/media/3-person.webp)

4. **Wait for the analysis.** It runs on your graphics card and takes a few minutes. This clip is sped up.

   ![Analysis progress, sped up](docs/media/4-analyze.webp)

5. **Check the motion.** Press play. The skeleton is drawn over the video, and the 3D view beside it shows the motion the FBX will carry. Click **Global** or **Camera** to compare the two ways of placing the motion (see below).

   ![Playing the result and switching between Global and Camera](docs/media/5-preview.webp)

6. **Save.** Press **Save FBX**, check the name and folder, and press **Save**.

   ![Saving the FBX](docs/media/6-save.webp)

7. **Check the saved animation.** Press play again. The 3D view now shows the saved body moving.

   ![The saved animation playing as a 3D body](docs/media/7-mesh.webp)

**Global or Camera?**
- **Global** (default): the person moves through the scene, for example walking forward. On long clips the position can drift a little.
- **Camera**: the motion is placed relative to the camera. The distance from the camera can jitter.

**For good results**
- Show the whole body, from head to feet, for the whole part you analyze.
- Keep the camera steady. Avoid other people walking in front of the person.
- Fast spins and hidden arms or legs cause errors. Shorter parts analyze faster.
- **GEM-X refinement** (the wand button) is on by default. It uses foot and hand contacts to clean up the motion. Turn it off to compare.

## Use the FBX in Unity

1. Drag the FBX into the **Project** window.
2. Select it. In the **Inspector**, open **Rig**, set **Animation Type** to **Humanoid**, and press **Apply**. The bones use Mixamo-style names, so Unity maps them automatically.
3. The animation can now play on any Humanoid character.

In Blender, use **File > Import > FBX**.

## Ask an AI for help

Copy this prompt into ChatGPT, Claude or another AI assistant. Fill in the parts in brackets.

```text
I'm not a developer. Help me use Video2FBX, a free Windows app that turns a person's movement
in a video into an FBX animation: https://github.com/HyeongJunYoo/Video2FBX
Read its README first. Then guide me one step at a time, and wait for my answer after each step.

The animation I want: [for example, "a spinning kick for my Unity game character"]
My video: [my own clip, or "I still need to film one"; its length; how many people are in it]
My PC: [Windows version and graphics card, if I know them]
Where the FBX will go: [Unity, Blender or another tool]

Help me check that my PC can run it, film or pick a video that will work well, run the app,
make the FBX, and use it on my character. If something fails, ask me for the exact error
message or a screenshot before you suggest a fix.
```

## Rights to videos and results

This tool does not check the rights to a video. Use only videos you filmed yourself or have permission to use.
Rights to choreography, footage, performances and likeness still apply after conversion to FBX.
Use YouTube input only within YouTube's Terms of Service and the rights of the video.

## License

The code in this repository is licensed under the [Apache License 2.0](LICENSE).
The AI models downloaded during setup keep their own licenses, and some are not open-source licenses.
In particular, SAM 3D Body (SAM License) and DINOv3 (DINOv3 License) ban military, weapons and sanctioned uses, among other restrictions.
See [THIRD_PARTY.md](THIRD_PARTY.md) for every component and its terms.

This is an unofficial personal project, not affiliated with NVIDIA, Meta or Autodesk. GEM-X, SAM, FBX and other names are trademarks of their respective owners.

The demo clips show ["Men Doing Jumping Jacks at the Gym"](https://www.pexels.com/video/men-doing-jumping-jacks-at-the-gym-6326725/) by Pavel Danilyuk (Pexels License).

<details>
<summary><b>For developers</b></summary>

### Running from source

Requires Windows, an NVIDIA CUDA GPU, Git and [uv](https://docs.astral.sh/uv/). YouTube input also needs Node.js 22 or later, or Deno. Run the setup from PowerShell in the project folder, then double-click `Open-Mocap.cmd`.

```powershell
.\setup.ps1
```

Source runs keep jobs in `output/desktop/`. The README clips are recorded by `scripts/record_readme_demo.py`. Building the release ZIP is described in the [distribution guide](docs/distribution.ko.md) (Korean), and the refinement in the [refinement guide](docs/gem-official-postprocess.ko.md) (Korean).

### How it works

| Component | Role |
|---|---|
| [DAM4SAM](https://github.com/jovanavidenovic/DAM4SAM) / [SAM 2](https://github.com/facebookresearch/sam2) | Tracks the chosen person |
| [ViTPose](https://github.com/ViTAE-Transformer/ViTPose) | 2D joint positions for GEM-X |
| [SAM 3D Body](https://github.com/facebookresearch/sam-3d-body) | Pose features and initial body placement for GEM-X |
| [GEM-X](https://github.com/NVlabs/GEM-X) | Final 3D pose and trajectory, plus the optional refinement |
| [SOMA-X](https://github.com/NVlabs/SOMA-X) | Body model and skeleton that carry the motion |
| [Blender](https://www.blender.org/) | FBX export |
| [PyTorch](https://github.com/pytorch/pytorch), [PySide6](https://www.qt.io/qt-for-python), [PyAV](https://github.com/PyAV-Org/PyAV), [FFmpeg](https://ffmpeg.org/), [OpenCV](https://opencv.org/), [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Models, UI, video reading and YouTube download |

</details>
