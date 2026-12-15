"""Run real tracking/GEM/postprocess/FBX exclusively from a prepared release."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def child(args, launch):
    app_root = Path(launch["app"])
    sys.path.insert(0, str(app_root))
    import numpy as np
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from mocap import desktop
    from mocap.history import content_hash, read_json, write_json
    from ui_test_helpers import accept_person_selection

    assert Path(desktop.__file__).resolve().is_relative_to(app_root)
    assert desktop.JOBS_ROOT == Path(launch["data"]) / "desktop"
    assert desktop.GEM_PYTHON.samefile(Path(launch["runtime"]) / "ai/Scripts/python.exe")
    assert desktop.TRACKING_PYTHON == desktop.GEM_PYTHON
    assert not shutil_which("git") and not shutil_which("uv") and not shutil_which("python")
    node = subprocess.check_output([launch["node"], "--version"], text=True).strip()
    assert node == "v22.23.3", node
    application = QApplication([])
    output = ROOT / "output/distribution-test/validation"
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="case-", dir=output))
    video = (ROOT / "samples/prototype.mp4").resolve()
    original_hash = content_hash(video)
    window = desktop.MocapWindow(folder / "library", restore_selection=False)
    window.show()
    exports = []

    def wait(predicate, seconds=360):
        end = time.monotonic() + seconds
        while not predicate():
            QApplication.processEvents()
            QTest.qWait(20)
            if time.monotonic() > end:
                raise TimeoutError(window.result_text.text() or "Packaged app timed out")

    def export(space, corrected):
        destination = folder / (space + ("-corrected" if corrected else "") + ".fbx")
        window.start_export(destination, space)
        wait(lambda: window.process is None)
        assert destination.is_file(), window.result_text.text()
        report = read_json(window.export_stage / destination.with_suffix(".export.json").name)
        assert report["frames"] == 45 and report["bones"] == 78 and report["postprocess"] == corrected
        subprocess.run([str(app_root / ".deps/blender-python/Scripts/python.exe"),
                        str(ROOT / "scripts/check_soma_fbx.py"),
                        str(window.export_stage / destination.name)], check=True)
        exports.append({"path": str(destination), "space": space, "postprocess": corrected})

    try:
        print("PACKAGED_APP: video input and source range", flush=True)
        window.start_analysis(video)
        wait(lambda: window.process is None)
        assert window.pages.currentWidget() is window.range_page, window.result_text.text()
        job = window.job
        player = window.range_player
        for index, marker in ((15, player.mark_start), (59, player.mark_end)):
            player.seek(index)
            wait(lambda: player.preview.index == index and not player.preview.image.isNull())
            marker()
        window._confirm_source_range()
        accept_person_selection(window, seconds=180)
        print("PACKAGED_APP: real person tracking and GEM inference", flush=True)
        wait(lambda: window.process is None)
        assert window.ready, window.result_text.text()
        metadata = read_json(job / "inference.json")
        assert metadata["requested_range"] == [15, 60] and metadata["frames"] == 45
        assert metadata["postprocess"] is False
        with np.load(job / "preview.npz") as preview:
            assert preview["pred_keypoints_2d"].shape[1:] == (77, 2)
        with np.load(job / "person-tracking.npz") as tracking:
            assert tracking["source_indices"].tolist() == list(range(15, 60))
        wait(lambda: not window.preview.image.isNull())
        window.grab().save(str(folder / "packaged-preview.png"))
        print("PACKAGED_APP: Global and Camera native FBX", flush=True)
        assert window.preview_postprocess  # official correction is on by default
        window.postprocess_toggle.setChecked(False)
        wait(lambda: window.process is None and window.ready)
        export("global", False)
        export("camera", False)
        print("PACKAGED_APP: official correction and corrected FBX", flush=True)
        window.postprocess_toggle.setChecked(True)
        wait(lambda: window.process is None)
        assert window.ready and window.preview_postprocess, window.result_text.text()
        export("global", True)
        window.close()
        window = desktop.MocapWindow(folder / "library")
        window.show()
        wait(lambda: window.job == job and window.ready)
        assert window.preview_postprocess
        assert content_hash(video) == original_hash
        report = {"passed": True, "app": str(app_root), "runtime": launch["runtime"],
                  "job": str(job), "exports": exports, "node": node,
                  "checks": ["fresh downloaded Python and packages", "no global Python/Git/uv on PATH",
                             "release app and source dependencies only", "Unicode cache directory",
                             "manual frame range and real DAM tracking", "GEM 77-joint preview",
                             "Global/Camera FBX independent reimport", "official correction and FBX",
                             "saved history and correction restored", "original video unchanged"]}
        write_json(folder / "verification.json", report)
        write_json(output / "verification.json", report)
        print("PACKAGED_APP_PASS " + json.dumps(report, ensure_ascii=False), flush=True)
    finally:
        if window.process is not None:
            window.cancel()
            wait(lambda: window.process is None and window.stopper is None)
        window.close()


def shutil_which(name):
    import shutil
    return shutil.which(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--child", action="store_true")
    args = parser.parse_args()
    manifest = json.loads((args.bundle / "bundle.json").read_text(encoding="utf-8"))
    launch = json.loads((args.home / "state" / (manifest["app"]["sha256"] + ".json")).read_text(encoding="utf-8"))
    if args.child:
        return child(args, launch)
    spec = importlib.util.spec_from_file_location("distribution_setup", ROOT / "distribution/prepare.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    env = installer.application_env(args.home.resolve(), Path(launch["app"]), Path(launch["runtime"]), Path(launch["node"]))
    env.update(QT_QPA_PLATFORM="offscreen", HF_HUB_OFFLINE="1", WANDB_MODE="disabled",
               HF_HOME=str(args.home / "cache/huggingface"), TORCH_HOME=str(args.home / "cache/torch"),
               HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9")
    env["PATH"] = str(Path(launch["node"]).parent) + os.pathsep + str(Path(os.environ["SystemRoot"]) / "System32")
    result = subprocess.run([launch["python"], "-X", "utf8", "-u", str(Path(__file__).resolve()),
                             "--home", str(args.home.resolve()), "--bundle", str(args.bundle.resolve()), "--child"],
                            env=env, cwd=launch["app"])
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
