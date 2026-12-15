"""Build the small Windows bootstrap ZIP from pinned app code and lock files."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
GEM_MODEL_REV = "5ccf5ca3746c3620aa4016114f069a5f6ae399cd"
SOMA_MODEL_REV = "6db1b4e8d737db240e680ca5358ae2897f2d9427"
SAM_MODEL_REV = "1f026b2cc9076fd460243dae553cff9b0dcd199d"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unlabeled(value):
    if isinstance(value, dict):
        return {key: unlabeled(item) for key, item in value.items() if key != "label"}
    return [unlabeled(item) for item in value] if isinstance(value, list) else value


def identity(value):
    # Labels are display text only: rewording one must not make users re-download 7.4GB of models.
    return hashlib.sha256(json.dumps(unlabeled(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]


def asset(path, relative, url, label):
    if not path.is_file():
        raise FileNotFoundError(path)
    return {"path": relative, "url": url, "sha256": digest(path), "bytes": path.stat().st_size, "label": label}


def model_assets():
    assets = []
    gem = ROOT / ".deps/GEM-X/inputs"
    for filename, target, label in (
        ("gem_soma.ckpt", "pretrained/gem_soma.ckpt", "GEM-X motion model"),
        ("vitpose.pth", "checkpoints/vitpose/vitpose.pth", "Joint position model"),
        ("scale_mean.pth", "soma_data/scale_mean.pth", "Body scale data"),
        ("scale_comps.pth", "soma_data/scale_comps.pth", "Body scale data"),
    ):
        assets.append(asset(gem / target, "gem-inputs/" + target,
                            f"https://huggingface.co/nvidia/GEM-X/resolve/{GEM_MODEL_REV}/{filename}", label))
    for filename in ("SOMA_neutral.npz", "correctives_model.pt", "MHR/SOMA_wrap_lod1.obj",
                     "MHR/base_body_lod1.obj", "MHR/base_body_lod6.obj", "MHR/mhr_model_lod6.pt",
                     "MHR/mhr_model_lod1.pt", "README.md"):
        assets.append(asset(gem / "soma_assets" / filename, "gem-inputs/soma_assets/" + filename,
                            f"https://huggingface.co/nvidia/SOMA-X/resolve/{SOMA_MODEL_REV}/{filename}",
                            "Body model: " + filename))
    for filename in ("model.ckpt", "model_config.yaml", "LICENSE"):
        target = "checkpoints/sam-3d-body-dinov3/" + filename
        assets.append(asset(gem / target, "gem-inputs/" + target,
                            f"https://huggingface.co/jetjodh/sam-3d-body-dinov3/resolve/{SAM_MODEL_REV}/{filename}",
                            "Pose feature model: " + filename))
    name = "fasterrcnn_resnet50_fpn_v2_coco-dd69338a.pth"
    assets.append(asset(ROOT / "checkpoints" / name, "checkpoints/" + name,
                        "https://download.pytorch.org/models/" + name, "Person detection model"))
    name = "sam2.1_hiera_large.pt"
    assets.append(asset(ROOT / "checkpoints/tracking" / name, "checkpoints/tracking/" + name,
                        "https://dl.fbaipublicfiles.com/segment_anything_2/092824/" + name, "Person tracking model"))
    # ponytail: this is the GEM-X HF repo's LICENSE file (Apache-2.0, the *code* license). The weights'
    # NVIDIA Open Model License notice ships as distribution/licenses/GEM-X-model-NOTICE.txt.
    # Left as-is: model_assets() feeds assets_id, and changing a path, URL or file makes every user re-download 7.4GB.
    notices = ROOT / "output/distribution-build/notices"
    notices.mkdir(parents=True, exist_ok=True)
    license_path = notices / "GEM-X-model-LICENSE"
    url = f"https://huggingface.co/nvidia/GEM-X/resolve/{GEM_MODEL_REV}/LICENSE"
    if not license_path.exists():
        with urlopen(url, timeout=30) as response:
            license_path.write_bytes(response.read())
    assets.append(asset(license_path, "gem-inputs/MODEL-LICENSE-GEM-X", url, "Model license terms"))
    return sorted(assets, key=lambda item: item["path"])


def source_files():
    files = {}
    def add(path, destination=None):
        if not path.is_file():
            raise FileNotFoundError(path)
        files[destination or path.relative_to(ROOT).as_posix()] = path
    def tree(relative):
        folder = ROOT / relative
        if not folder.is_dir():
            return
        for path in folder.rglob("*"):
            if path.is_file() and not path.is_symlink() and not any(
                p in ("__pycache__", ".git", ".cache") or p.endswith(".egg-info")
                for p in path.relative_to(folder).parts
            ):
                add(path)
    for name in ("app.py", "LICENSE", "requirements.txt", "requirements-gem.txt", "THIRD_PARTY.md",
                 "scripts/export_soma_fbx.py", "docs/gem-official-postprocess.ko.md"):
        add(ROOT / name)
    tree("mocap")
    for name in (".deps/GEM-X/gem", ".deps/GEM-X/configs",
                 ".deps/GEM-X/third_party/soma/soma",
                 ".deps/GEM-X/third_party/sam-3d-body/sam_3d_body",
                 ".deps/GEM-X/third_party/sam-3d-body/tools",
                 ".deps/DAM4SAM/sam2", ".deps/dinov3/dinov3"):
        tree(name)
    for folder in (".deps/GEM-X", ".deps/GEM-X/third_party/soma",
                   ".deps/GEM-X/third_party/sam-3d-body", ".deps/DAM4SAM", ".deps/dinov3"):
        for path in (ROOT / folder).iterdir():
            if path.is_file() and (path.name.lower().startswith(("license", "readme", "attribution", "model_card"))
                                   or path.name in ("hubconf.py", "dam4sam_config.yaml")):
                add(path)
    # Model provenance notices accompany the code even before the first download.
    for relative, destination in (
        (".deps/GEM-X/inputs/checkpoints/sam-3d-body-dinov3/LICENSE", "licenses/SAM-model-LICENSE"),
        (".deps/GEM-X/inputs/soma_assets/MHR/LICENSE.txt", "licenses/MHR-LICENSE.txt"),
    ):
        if (ROOT / relative).is_file():
            add(ROOT / relative, destination)
    return files


def zip_entry(package, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    package.writestr(info, data)


def build(version, output):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", version):
        raise ValueError("Use a semantic release version, for example 0.1.0")
    output.mkdir(parents=True, exist_ok=True)
    folder = output / f"Video2FBX-{version}-win-x64"
    shutil.rmtree(folder, ignore_errors=True)  # files renamed or removed in source must not keep shipping
    folder.mkdir()
    (folder / "launcher").mkdir(exist_ok=True)
    (folder / "locks").mkdir(exist_ok=True)
    (folder / "payload").mkdir(exist_ok=True)
    (folder / "licenses").mkdir(exist_ok=True)
    for notice in (ROOT / "distribution/licenses").glob("*.txt"):
        shutil.copyfile(notice, folder / "licenses" / notice.name)
    specs = {}
    for name, python, label, sentinels in (
        ("ui", "3.12.13", "UI and video input", ["PySide6/QtWidgets.pyd", "av/__init__.py", "yt_dlp/__init__.py"]),
        ("ai", "3.12.13", "AI analysis", ["torch/__init__.py", "torchvision/__init__.py", "warp/__init__.py"]),
        ("blender", "3.11.15", "FBX export", ["bpy/__init__.pyd", "scipy/__init__.py"]),
    ):
        lock = ROOT / "distribution/locks" / (name + ".txt")
        text = lock.read_text(encoding="utf-8")
        if "--hash=sha256:" not in text or "file:///" in text:
            raise ValueError(f"Lock file must contain public, hash-pinned packages: {lock}")
        shutil.copyfile(lock, folder / "locks" / lock.name)
        specs[name] = {"python": python, "label": label, "lock": "locks/" + lock.name,
                       "sha256": digest(lock), "sentinels": sentinels}
    assets = model_assets()
    runtime_id, assets_id = identity(specs), identity(assets)
    sources = source_files()
    release = {"version": version, "runtime_id": runtime_id, "assets_id": assets_id,
               "sources": {name: digest(path) for name, path in sorted(sources.items())}}
    payload = folder / "payload/app.zip"
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        for name, path in sorted(sources.items()):
            zip_entry(package, name, path.read_bytes())
        zip_entry(package, "release.json", json.dumps(release, ensure_ascii=False, indent=2).encode("utf-8"))
    manifest = {
        "schema": 1, "version": version, "bootstrap_python": "3.12.13",
        "uv": {"version": "0.11.3",
               "url": "https://github.com/astral-sh/uv/releases/download/0.11.3/uv-x86_64-pc-windows-msvc.zip",
               "sha256": "ae681c0aaec7cc96af184648cb88d73f8393ed60fa5880abdd6bdb910f9b227c", "bytes": 23128087},
        "node": {"version": "node-v22.23.3", "folder": "node-v22.23.3-win-x64",
                 "url": "https://nodejs.org/dist/v22.23.3/node-v22.23.3-win-x64.zip",
                 "sha256": "2b0ff57b049cda1bbcea2240eec20467018713c1efe1f7360c2681859b90ed71",
                 "bytes": 35574076, "label": "YouTube download support"},
        "runtimes": specs, "runtime_id": runtime_id, "assets": assets, "assets_id": assets_id,
        "app": {"path": "payload/app.zip", "sha256": digest(payload), "bytes": payload.stat().st_size},
    }
    (folder / "bundle.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    for name in ("Open-Mocap.cmd", "Start Video2FBX.cmd"):
        # ASCII body and CRLF work independently of the cmd.exe OEM codepage.
        (folder / name).write_bytes((ROOT / "distribution/Open-Mocap.cmd").read_text().replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))
    script = (ROOT / "distribution/Start-Mocap.ps1").read_text(encoding="utf-8-sig")
    (folder / "launcher/Start-Mocap.ps1").write_text(script, encoding="utf-8-sig")
    shutil.copyfile(ROOT / "distribution/prepare.py", folder / "launcher/prepare.py")
    shutil.copyfile(ROOT / "distribution/README-user.txt", folder / "README.txt")
    shutil.copyfile(ROOT / "THIRD_PARTY.md", folder / "THIRD_PARTY.md")
    archive = folder.parent / (folder.name + ".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                zip_entry(package, folder.name + "/" + path.relative_to(folder).as_posix(), path.read_bytes())
    checksum = digest(archive)
    archive.with_suffix(".zip.sha256").write_text(checksum + "  " + archive.name + "\n", encoding="ascii")
    report = {"zip": str(archive), "bytes": archive.stat().st_size, "sha256": checksum,
              "payload_source_files": len(sources), "models_download_bytes": sum(a["bytes"] for a in assets),
              "runtime_id": runtime_id, "assets_id": assets_id, "app_id": manifest["app"]["sha256"]}
    (output / "latest-build.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    build(args.version, args.output.resolve())
