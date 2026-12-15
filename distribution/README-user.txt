Video2FBX
An unofficial personal project, not affiliated with NVIDIA, Meta, or Autodesk. GEM-X, SAM, FBX, and other names are trademarks of their respective owners.

1. Extract the entire ZIP into any folder.
2. Double-click "Start Video2FBX.cmd" or "Open-Mocap.cmd".
3. The first run downloads a Python runtime and the AI models.
   The app opens when setup is done. Later runs reuse the downloaded files.
   First setup asks you to accept the SAM 3D Body model license (licenses\SAM-LICENSE.txt).

If you closed the window or lost your internet connection during setup, run the same file again.
Finished downloads are reused, and interrupted model downloads resume.
You don't need to install Python, Git, uv, or Node.js yourself.

Requirements:
- 64-bit Windows
- NVIDIA GPU with a compatible driver
- An internet connection and about 20 GB of free space for first setup
- Extra space for analysis results, depending on video length

Local MP4 analysis works offline after setup.
YouTube input needs an internet connection.

App data and models are stored in:
%LOCALAPPDATA%\GEMXMocap
  data\desktop : job history and analysis results
  logs         : setup and error logs
  assets       : AI models
  runtimes     : app runtimes

To update, extract the new ZIP into a separate folder and run it.
It reuses matching runtimes and models, and keeps your existing job history.
Moving the extracted ZIP folder doesn't change the app data location.

To use a different drive, set the MOCAP_HOME environment variable to a
dedicated app folder before running. Moving the existing data folder by hand
can break Python paths, so let setup run again in the new location.

If first setup fails, check the latest setup log in the logs folder.
App startup errors are written to data\desktop\app-error.log.
For model and open-source credits, see THIRD_PARTY.md and the licenses of the installed components.
