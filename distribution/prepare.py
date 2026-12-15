"""First-run preparation. Only Python's standard library is needed."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import zipfile


def say(message):
    print(message, flush=True)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


@contextmanager
def setup_lock(home):
    # Keep ownership with the worker even if its PowerShell parent is closed.
    import msvcrt
    with (Path(home) / "setup.lock").open("a+b") as handle:
        if handle.seek(0, 2) == 0:
            handle.write(b"\0")
            handle.flush()
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                say("Another window is preparing the app. Waiting for it to finish.")
                time.sleep(3)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def safe_path(root, relative):
    name = PurePosixPath(relative.replace("\\", "/"))
    if name.is_absolute() or not name.parts or any(p in ("..", ".") or ":" in p for p in name.parts):
        raise ValueError(f"Invalid package path: {relative}")
    result = Path(root).joinpath(*name.parts)
    if not result.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError(f"Package path leaves its destination: {relative}")
    return result


def verified(path, asset):
    return path.is_file() and path.stat().st_size == asset["bytes"] and digest(path) == asset["sha256"]


def download(asset, destination, *, attempts=4, retry_delay=2, progress=say):
    """Resume only a matching byte range; publish only after size/hash validation."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if verified(destination, asset):
        return
    partial = destination.with_name(destination.name + ".part")
    expected = asset["bytes"]
    if not isinstance(expected, int) or expected < 0 or not re.fullmatch(r"[a-f0-9]{64}", asset["sha256"]):
        raise ValueError("Invalid download manifest")
    last_error = None
    for attempt in range(attempts):
        try:
            offset = partial.stat().st_size if partial.exists() else 0
            if offset == expected and verified(partial, asset):
                partial.replace(destination)
                return
            if offset >= expected:
                partial.write_bytes(b"")
                offset = 0
            headers = {"User-Agent": "Video2FBX-Setup/1", "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            try:
                response = urlopen(Request(asset["url"], headers=headers), timeout=60)
            except HTTPError as error:
                if error.code == 416 and offset:
                    partial.write_bytes(b"")
                raise
            with response:
                if response.status == 206:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or int(match[1]) != offset or int(match[3]) != expected:
                        raise ValueError("Server returned an unexpected byte range")
                    mode = "ab" if offset else "wb"
                elif response.status == 200:
                    offset, mode = 0, "wb"
                else:
                    raise ValueError(f"Unexpected HTTP status: {response.status}")
                last_report = 0.
                with partial.open(mode) as output:
                    while chunk := response.read(1024 * 1024):
                        if offset + len(chunk) > expected:
                            raise ValueError("Download exceeds the published file size")
                        output.write(chunk)
                        offset += len(chunk)
                        if time.monotonic() - last_report > 2:
                            progress(f"  {asset.get('label', destination.name)}: {offset / max(expected, 1):.0%}"
                                     f" ({offset / 2**20:.0f}/{expected / 2**20:.0f} MB)")
                            last_report = time.monotonic()
            if partial.stat().st_size != expected:
                raise OSError("Download interrupted before the published file size")
            if digest(partial) != asset["sha256"]:
                partial.write_bytes(b"")
                raise ValueError("Downloaded file checksum does not match the release")
            partial.replace(destination)
            return
        except (OSError, ValueError, URLError) as error:
            last_error = error
            if attempt + 1 < attempts:
                progress(f"  Retrying the connection ({attempt + 2}/{attempts}).")
                time.sleep(retry_delay * (attempt + 1))
    raise RuntimeError(f"{asset.get('label', destination.name)}: download failed. Run again to resume. {last_error}")


def extract_zip(archive, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as package:
        # Validate every member before writing any of them.
        for info in package.infolist():
            safe_path(destination, info.filename)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("Linked entries are not accepted in release archives")
        for info in package.infolist():
            target = safe_path(destination, info.filename)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)


def junction(link, target):
    """Create a directory junction without a shell or administrator privileges."""
    link, target = Path(link), Path(target).resolve()
    if not target.is_dir():
        raise FileNotFoundError(target)
    if link.exists() or link.is_symlink() or os.path.lexists(link):
        if link.is_dir() and link.samefile(target):
            return
        raise RuntimeError(f"An app path conflicts with another file: {link}")
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        link.symlink_to(target, target_is_directory=True)
        return
    # CPython's junction API uses reparse points, with no mklink command quoting.
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def check_machine():
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or sys.maxsize < 2**32:
        raise RuntimeError("Run this on a 64-bit Windows PC.")
    system = Path(os.environ["SystemRoot"]) / "System32"
    nvidia = shutil.which("nvidia-smi") or str(system / "nvidia-smi.exe")
    if not Path(nvidia).is_file():
        alternative = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"
        nvidia = str(alternative)
    try:
        result = subprocess.run([nvidia, "--query-gpu=name,driver_version,memory.total",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                timeout=25, check=True, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("Couldn't detect an NVIDIA GPU and driver. Check that the NVIDIA driver is installed.") from error
    say("GPU: " + result.stdout.strip())


def run(command, *, env, cwd=None, capture=False):
    result = subprocess.run([str(x) for x in command], env=env, cwd=cwd, check=False,
                            stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.PIPE if capture else None, text=True, encoding="utf-8",
                            errors="replace")
    if result.returncode:
        details = (result.stderr or result.stdout or "").strip() if capture else ""
        raise RuntimeError(f"Couldn't finish preparing the runtime (exit code {result.returncode}). {details}")
    return result.stdout.strip() if capture else None


def ensure_python(uv, version, env):
    run([uv, "python", "install", version, "--no-progress", "--no-bin", "--no-registry"], env=env)
    executable = Path(env["UV_PYTHON_INSTALL_DIR"]) / f"cpython-{version}-windows-x86_64-none/python.exe"
    if not executable.is_file():
        raise FileNotFoundError(executable)
    return executable


def stamp(path):
    data = path.stat()
    return {"bytes": data.st_size, "mtime_ns": data.st_mtime_ns}


def ensure_assets(home, manifest, *, force=False):
    root = home / "assets" / manifest["assets_id"]
    previous = read_json(root / "ready.json")
    records = {}
    say("[3/5] Checking AI models.")
    for asset in manifest["assets"]:
        destination = safe_path(root, asset["path"])
        record = previous.get("files", {}).get(asset["path"], {})
        if (not force and destination.is_file() and record.get("sha256") == asset["sha256"]
                and record.get("stamp") == stamp(destination)):
            records[asset["path"]] = record
            continue
        download(asset, destination)
        records[asset["path"]] = {"sha256": asset["sha256"], "stamp": stamp(destination)}
    write_json(root / "ready.json", {"id": manifest["assets_id"], "files": records})
    return root


def ensure_node(home, manifest):
    asset = manifest["node"]
    root = home / "tools" / asset["version"]
    executable = root / asset["folder"] / "node.exe"
    if not executable.is_file() or read_json(root / "ready.json").get("sha256") != asset["sha256"]:
        download(asset, home / "downloads" / (asset["folder"] + ".zip"))
        extract_zip(home / "downloads" / (asset["folder"] + ".zip"), root)
        if not executable.is_file():
            raise FileNotFoundError(executable)
        write_json(root / "ready.json", {"sha256": asset["sha256"]})
    return executable


def ensure_runtimes(home, bundle, manifest, uv, env):
    root = home / "runtimes" / manifest["runtime_id"]
    specs = manifest["runtimes"]
    ready = read_json(root / "ready.json")
    complete = ready.get("id") == manifest["runtime_id"]
    for name in specs:
        complete = complete and (root / name / "Scripts/python.exe").is_file()
        config = root / name / "pyvenv.cfg"
        base = next((line.split("=", 1)[1].strip() for line in
                     config.read_text(encoding="utf-8").splitlines() if line.startswith("home =")), "") if config.is_file() else ""
        complete = complete and bool(base) and (Path(base) / "python.exe").is_file()
        complete = complete and Path(base).resolve().is_relative_to((home / "python").resolve())
        for filename in specs[name]["sentinels"]:
            complete = complete and (root / name / "Lib/site-packages" / filename).is_file()
    if complete:
        say("[2/5] Using the prepared runtime.")
        return root
    say("[2/5] Preparing the app runtime. The first run takes a while.")
    root.mkdir(parents=True, exist_ok=True)
    repair = ready.get("id") == manifest["runtime_id"]
    write_json(root / "ready.json", {"state": "preparing"})
    pythons = {}
    for name, spec in specs.items():
        lock = safe_path(bundle, spec["lock"])
        if digest(lock) != spec["sha256"]:
            raise RuntimeError("Release files are damaged. Download the ZIP again and extract it.")
        version = spec["python"]
        if version not in pythons:
            pythons[version] = ensure_python(uv, version, env)
        say(f"  Preparing {spec['label']}")
        run([uv, "venv", "--python", pythons[version], "--allow-existing", root / name], env=env)
        run([uv, "pip", "sync", "--python", root / name / "Scripts/python.exe",
             "--require-hashes", "--no-progress", *(["--reinstall"] if repair else []), lock], env=env)
    # Do not accept a marker left by a partial or incompatible installation.
    run([root / "ui/Scripts/python.exe", "-c", "import PySide6.QtWidgets,av,numpy,yt_dlp"], env=env)
    run([root / "blender/Scripts/python.exe", "-c", "import bpy,numpy,scipy; print('FBX runtime ready')"], env=env)
    run([root / "ai/Scripts/python.exe", "-c",
         "import torch,torchvision,cv2,av,hydra,warp; "
         "assert torch.cuda.is_available(), 'Check the NVIDIA driver and CUDA compatibility.'; "
         "assert torch.cuda.is_bf16_supported(), 'This GPU lacks operations the analysis model needs.'; "
         "assert torch.ones(8, device='cuda').sum().item() == 8; "
         "print('AI runtime ready:', torch.cuda.get_device_name(0))"], env=env)
    write_json(root / "ready.json", {"id": manifest["runtime_id"]})
    return root


def kernel_cache(home, runtime):
    """Warp's native loader needs a physical ASCII cache, not a junction."""
    cache = home / "cache/warp" / runtime.name
    if not str(cache).isascii():
        base = Path(os.environ.get("PUBLIC", "C:/Users/Public")) / "GEMXMocapCache"
        identity = hashlib.sha256(str(runtime).encode("utf-8")).hexdigest()[:24]
        cache = base / identity
        if not str(cache).isascii() or cache.resolve() != cache.absolute():
            raise RuntimeError("Couldn't create an ASCII-only folder for the GPU cache.")
        cache.mkdir(parents=True, exist_ok=True)
        # This directory contains compiled GPU code. Restrict its writable ACL
        # to the current account and SYSTEM rather than inheriting Public's ACL.
        system = Path(os.environ["SystemRoot"]) / "System32"
        result = subprocess.run([str(system / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
                                capture_output=True, text=True, errors="replace", check=True,
                                creationflags=0x08000000)
        import csv
        sid = next(csv.reader(result.stdout.strip().splitlines()))[-1]
        if not re.fullmatch(r"S-\d+(?:-\d+)+", sid):
            raise RuntimeError("Couldn't identify the current user account.")
        subprocess.run([str(system / "icacls.exe"), str(cache), "/inheritance:r", "/grant:r",
                        f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"],
                       capture_output=True, check=True, creationflags=0x08000000)
    else:
        cache.mkdir(parents=True, exist_ok=True)
    return cache


def application_env(home, app, runtime, node):
    env = dict(os.environ)
    env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               OPENBLAS_NUM_THREADS="1", MOCAP_DATA_DIR=str(home / "data"))
    env.pop("PYTHONHOME", None)
    env["PYTHONPATH"] = os.pathsep.join(str(p) for p in (
        app, app / ".deps/GEM-X", app / ".deps/GEM-X/third_party/soma",
        app / ".deps/GEM-X/third_party/sam-3d-body"))
    env["PATH"] = str(node.parent) + os.pathsep + env.get("PATH", "")
    env["WARP_CACHE_PATH"] = str(kernel_cache(home, runtime))
    warp = runtime / "ai/Lib/site-packages/warp"
    if str(warp).isascii():
        env["MOCAP_WARP_HOME"] = str(warp)
    else:
        # NVRTC cannot read Unicode headers. Keep the model/data cache private,
        # and expose only an ASCII alias to this user's versioned Warp package.
        alias_root = Path(os.environ.get("PUBLIC", "C:/Users/Public")) / "GEMXMocapAliases"
        identity = hashlib.sha256(str(runtime).encode("utf-8")).hexdigest()[:24]
        alias = alias_root / identity
        if not str(alias).isascii():
            raise RuntimeError("Couldn't create an ASCII-only path for the GPU runtime. Move the app data folder to an ASCII-only path.")
        junction(alias, warp)
        env["MOCAP_WARP_HOME"] = str(alias)
    return env


def ensure_app(home, bundle, manifest, runtime, assets):
    root = home / "apps" / manifest["app"]["sha256"]
    ready = read_json(root / "ready.json")
    complete = ready.get("sha256") == manifest["app"]["sha256"] and bool(ready.get("sources"))
    if complete:
        complete = all(safe_path(root, name).is_file() and digest(safe_path(root, name)) == expected
                       for name, expected in ready["sources"].items())
    if not complete:
        archive = safe_path(bundle, manifest["app"]["path"])
        if not verified(archive, manifest["app"]):
            raise RuntimeError("App files are damaged. Download the ZIP again and extract it.")
        extract_zip(archive, root)
    for relative, target in (
        (".venv", runtime / "ui"), (".deps/gem-python", runtime / "ai"),
        (".deps/blender-python", runtime / "blender"),
        (".deps/GEM-X/inputs", assets / "gem-inputs"), ("checkpoints", assets / "checkpoints"),
    ):
        junction(root / relative, target)
    sources = read_json(root / "release.json").get("sources")
    if not sources:
        raise RuntimeError("Couldn't read the app file list. Download the ZIP again.")
    write_json(root / "ready.json", {"sha256": manifest["app"]["sha256"], "sources": sources})
    return root


def accept_sam_license(bundle, home, *, ask=input):
    """Ask once per license text before the SAM 3D Body checkpoint is downloaded."""
    license_path = bundle / "licenses" / "SAM-LICENSE.txt"
    receipt = home / "state" / "sam-license-accepted.sha256"
    expected = digest(license_path)
    if receipt.is_file() and receipt.read_text(encoding="ascii").strip() == expected:
        return
    if os.environ.get("MOCAP_ACCEPT_SAM_LICENSE") != "1":
        say("")
        say("The SAM 3D Body model is licensed under Meta's SAM License.")
        say("- Commercial use is allowed. Military, weapons, nuclear, and espionage uses, and use by sanctioned parties, are prohibited.")
        say("- You may not reverse-engineer the model, and you must acknowledge its use when you publish research.")
        say(f"Full text: {license_path}")
        try:
            answer = ask("Type Y to accept: ")
        except EOFError:
            answer = ""
        # "ㅛ" is the Y key typed with a Korean IME.
        if answer.strip().lower() not in ("y", "yes", "ㅛ"):
            raise SystemExit("SAM License not accepted, so setup stopped. "
                             "Run again to accept it, or set MOCAP_ACCEPT_SAM_LICENSE=1.")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(expected, encoding="ascii")


def prepare(bundle, home, uv, *, force_assets=False):
    manifest = read_json(bundle / "bundle.json")
    if manifest.get("schema") != 1:
        raise RuntimeError("Couldn't read the release settings. Download the ZIP again and extract it.")
    for key in ("runtime_id", "assets_id"):
        if not re.fullmatch(r"[a-f0-9]{24}", manifest.get(key, "")):
            raise ValueError("Invalid cache identity")
    if not re.fullmatch(r"[a-f0-9]{64}", manifest.get("app", {}).get("sha256", "")):
        raise ValueError("Invalid app identity")
    say("[1/5] Checking the PC and free disk space.")
    check_machine()
    # Only missing assets contribute to the initial space requirement.
    missing = sum(a["bytes"] for a in manifest["assets"]
                  if not safe_path(home / "assets" / manifest["assets_id"], a["path"]).is_file())
    runtime_ready = (home / "runtimes" / manifest["runtime_id"] / "ready.json").is_file()
    required = missing + (2 if runtime_ready else 12) * 2**30
    if shutil.disk_usage(home).free < required:
        raise RuntimeError(f"The app data drive needs about {required / 2**30:.1f} GB of free space.")
    env = dict(os.environ)
    env.update(UV_PYTHON_INSTALL_DIR=str(home / "python"), UV_CACHE_DIR=str(home / "uv-cache"),
               UV_PYTHON_PREFERENCE="only-managed", UV_NO_PROGRESS="1",
               UV_NO_CONFIG="1", UV_INDEX_STRATEGY="unsafe-best-match",
               PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               OPENBLAS_NUM_THREADS="1")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    runtime = ensure_runtimes(home, bundle, manifest, uv, env)
    assets = ensure_assets(home, manifest, force=force_assets)
    say("[4/5] Preparing video download support and the app.")
    node = ensure_node(home, manifest)
    app = ensure_app(home, bundle, manifest, runtime, assets)
    launch_env = application_env(home, app, runtime, node)
    launch = {"app": str(app), "runtime": str(runtime), "node": str(node),
              "python": str(runtime / "ui/Scripts/python.exe"),
              "pythonw": str(runtime / "ui/Scripts/pythonw.exe"),
              "data": str(home / "data"), "warp_home": launch_env["MOCAP_WARP_HOME"],
              "kernel_cache": launch_env["WARP_CACHE_PATH"],
              "app_id": manifest["app"]["sha256"], "version": manifest["version"]}
    write_json(home / "state" / (manifest["app"]["sha256"] + ".json"), launch)
    say("[5/5] Setup complete.")
    return launch, launch_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--uv", required=True, type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--verify-assets", action="store_true")
    args = parser.parse_args()
    args.home.mkdir(parents=True, exist_ok=True)
    with setup_lock(args.home):
        accept_sam_license(args.bundle.resolve(), args.home.resolve())
        launch, env = prepare(args.bundle.resolve(), args.home.resolve(), args.uv.resolve(),
                              force_assets=args.verify_assets)
    if args.prepare_only:
        say(json.dumps(launch, ensure_ascii=False))
    else:
        subprocess.Popen([launch["pythonw"], "-X", "utf8", str(Path(launch["app"]) / "app.py")],
                         cwd=launch["app"], env=env, creationflags=0x08000000)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("\nSetup stopped. The next run picks up where it left off.")
        sys.exit(130)
    except Exception as error:
        import traceback
        traceback.print_exc()
        say(f"\nSetup failed: {error}")
        sys.exit(1)
