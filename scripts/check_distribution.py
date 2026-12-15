"""Exercise interrupted downloads, untrusted archives, and shared update caches."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("mocap_distribution", ROOT / "distribution/prepare.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
DATA = bytes(range(251)) * 8192


class DownloadServer(BaseHTTPRequestHandler):
    mode = "normal"
    requests = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        cls = type(self)
        value = self.headers.get("Range", "")
        cls.requests.append(value)
        start = int(value[6:-1]) if value else 0
        body = DATA
        if cls.mode == "corrupt":
            body = bytes([DATA[0] ^ 1]) + DATA[1:]
        if cls.mode == "ignore-range":
            start = 0
        self.send_response(206 if value and cls.mode != "ignore-range" else 200)
        if value and cls.mode != "ignore-range":
            reported = start + 1 if cls.mode == "bad-range" else start
            self.send_header("Content-Range", f"bytes {reported}-{len(body)-1}/{len(body)}")
        self.send_header("Content-Length", str(len(body) - start))
        self.end_headers()
        if cls.mode == "interrupt-once" and len(cls.requests) == 1:
            self.wfile.write(body[:100000])
            self.wfile.flush()
            self.close_connection = True
        else:
            try:
                self.wfile.write(body[start:])
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass


class DistributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), DownloadServer)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mocap-distribution-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.destination = self.root / "model.bin"
        self.asset = {"url": f"http://127.0.0.1:{self.server.server_port}/model.bin",
                      "bytes": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}
        DownloadServer.requests = []
        DownloadServer.mode = "normal"

    def download(self):
        installer.download(self.asset, self.destination, attempts=2, retry_delay=0, progress=lambda message: None)

    def test_resume_partial_file(self):
        self.destination.with_suffix(".bin.part").write_bytes(DATA[:12345])
        self.download()
        self.assertEqual(DownloadServer.requests, ["bytes=12345-"])
        self.assertEqual(self.destination.read_bytes(), DATA)

    def test_network_interruption_then_resume(self):
        DownloadServer.mode = "interrupt-once"
        self.download()
        self.assertEqual(DownloadServer.requests, ["", "bytes=100000-"])
        self.assertEqual(self.destination.read_bytes(), DATA)

    def test_server_ignores_range(self):
        DownloadServer.mode = "ignore-range"
        self.destination.with_suffix(".bin.part").write_bytes(DATA[:12345])
        self.download()
        self.assertEqual(self.destination.read_bytes(), DATA)

    def test_invalid_range_is_not_published(self):
        DownloadServer.mode = "bad-range"
        self.destination.with_suffix(".bin.part").write_bytes(DATA[:12345])
        with self.assertRaises(RuntimeError):
            self.download()
        self.assertFalse(self.destination.exists())

    def test_corrupt_download_is_not_published(self):
        DownloadServer.mode = "corrupt"
        with self.assertRaises(RuntimeError):
            self.download()
        self.assertFalse(self.destination.exists())

    def test_valid_file_requires_no_network(self):
        self.destination.write_bytes(DATA)
        self.download()
        self.assertEqual(DownloadServer.requests, [])

    def test_corrupt_existing_file_is_repaired(self):
        self.destination.write_bytes(b"x" * len(DATA))
        self.download()
        self.assertEqual(self.destination.read_bytes(), DATA)

    def test_full_verified_partial_is_published_without_network(self):
        self.destination.with_suffix(".bin.part").write_bytes(DATA)
        self.download()
        self.assertEqual(DownloadServer.requests, [])
        self.assertEqual(self.destination.read_bytes(), DATA)

    def test_archive_traversal_checked_before_any_extraction(self):
        archive = self.root / "bad.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("good.txt", "good")
            package.writestr("../escape.txt", "bad")
        with self.assertRaises(ValueError):
            installer.extract_zip(archive, self.root / "unpacked")
        self.assertFalse((self.root / "escape.txt").exists())
        self.assertFalse((self.root / "unpacked/good.txt").exists())

    def test_update_and_moved_bundle_share_runtime_and_models(self):
        home = self.root / "cache"
        runtime, assets = home / "runtime", home / "assets"
        for folder in ("ui", "ai", "blender"):
            (runtime / folder).mkdir(parents=True)
        (assets / "gem-inputs").mkdir(parents=True)
        (assets / "checkpoints").mkdir()
        bundle = self.root / "download"
        bundle.mkdir()
        package_path = bundle / "app.zip"
        with zipfile.ZipFile(package_path, "w") as package:
            package.writestr("app.py", "# first version")
            package.writestr("release.json", json.dumps({"sources": {"app.py": hashlib.sha256(b"# first version").hexdigest()}}))
        manifest = {"app": {"path": "app.zip", "sha256": installer.digest(package_path),
                            "bytes": package_path.stat().st_size}}
        first = installer.ensure_app(home, bundle, manifest, runtime, assets)
        moved = self.root / "moved download"
        bundle.rename(moved)
        self.assertEqual(first, installer.ensure_app(home, moved, manifest, runtime, assets))
        with zipfile.ZipFile(moved / "app.zip", "w") as package:
            package.writestr("app.py", "# second version")
            package.writestr("release.json", json.dumps({"sources": {"app.py": hashlib.sha256(b"# second version").hexdigest()}}))
        manifest["app"].update(sha256=installer.digest(moved / "app.zip"), bytes=(moved / "app.zip").stat().st_size)
        second = installer.ensure_app(home, moved, manifest, runtime, assets)
        self.assertNotEqual(first, second)
        self.assertTrue((first / ".venv").samefile(second / ".venv"))
        self.assertTrue((first / "checkpoints").samefile(second / "checkpoints"))
        self.assertTrue((first / ".deps/GEM-X/inputs").samefile(second / ".deps/GEM-X/inputs"))
        self.assertEqual((first / "app.py").read_text(), "# first version")
        (second / "app.py").write_text("corrupted")
        installer.ensure_app(home, moved, manifest, runtime, assets)
        self.assertEqual((second / "app.py").read_text(), "# second version")

    def test_sam_license_consent_is_asked_once_per_license_text(self):
        bundle, home = self.root / "bundle", self.root / "home"
        license_path = bundle / "licenses" / "SAM-LICENSE.txt"
        license_path.parent.mkdir(parents=True)
        license_path.write_text("terms v1", encoding="utf-8")
        with mock.patch.dict(installer.os.environ, {"MOCAP_ACCEPT_SAM_LICENSE": ""}):
            with self.assertRaises(SystemExit):
                installer.accept_sam_license(bundle, home, ask=lambda prompt: "n")
            installer.accept_sam_license(bundle, home, ask=lambda prompt: "Y")
            installer.accept_sam_license(bundle, home, ask=lambda prompt: self.fail("asked again"))
            license_path.write_text("terms v2", encoding="utf-8")
            with self.assertRaises(SystemExit):
                installer.accept_sam_license(bundle, home, ask=lambda prompt: "n")
            installer.accept_sam_license(bundle, home, ask=lambda prompt: "ㅛ")
            license_path.write_text("terms v3", encoding="utf-8")
            installer.accept_sam_license(bundle, home, ask=lambda prompt: " yes ")
            license_path.write_text("terms v4", encoding="utf-8")
        with mock.patch.dict(installer.os.environ, {"MOCAP_ACCEPT_SAM_LICENSE": "1"}):
            installer.accept_sam_license(bundle, home, ask=lambda prompt: self.fail("prompted"))

    @unittest.skipUnless((ROOT / "dist/latest-build.json").is_file(), "build the release ZIP first")
    def test_distribution_excludes_models_and_research(self):
        report = installer.read_json(ROOT / "dist/latest-build.json")
        archive = Path(report["zip"])
        with zipfile.ZipFile(archive) as package:
            prefix = archive.stem + "/"
            manifest = json.loads(package.read(prefix + "bundle.json"))
            payload = self.root / "payload.zip"
            payload.write_bytes(package.read(prefix + manifest["app"]["path"]))
        self.assertTrue(installer.verified(payload, manifest["app"]))
        with zipfile.ZipFile(payload) as package:
            names = package.namelist()
        self.assertIn("mocap/desktop.py", names)
        self.assertIn(".deps/GEM-X/third_party/soma/soma/__init__.py", names)
        self.assertFalse(any(name.startswith(("archive/", "output/", ".git/", "checkpoints/"))
                             or "/inputs/" in name or "__pycache__" in name for name in names))


if __name__ == "__main__":
    unittest.main(verbosity=2)
