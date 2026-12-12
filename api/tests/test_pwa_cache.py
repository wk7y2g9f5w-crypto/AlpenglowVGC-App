"""PWA deploys must land on iOS Safari (2026-12-11 stale-cache fix).

Two halves, both tested here against a temp web dir:
- api/main.py serves the shell + code no-cache, assets/canvaskit as-is,
  and the catch-all ignores the ?v=<hash> query when serving files.
- tools/stamp_pwa_cache_bust.py stamps content hashes into the
  bootstrap/main URLs so a phone that already heuristic-cached the
  plain URLs is sent to URLs it has never seen.
"""
import hashlib
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))

import main  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "stamp_pwa_cache_bust",
    API_DIR.parent / "tools" / "stamp_pwa_cache_bust.py")
stamp_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stamp_mod)

INDEX = ('<!DOCTYPE html><html><head><base href="/">'
         '<link rel="manifest" href="manifest.json"></head><body>'
         '<script src="flutter_bootstrap.js" async></script>'
         '</body></html>')
# Mirrors the real generated bootstrap: loader fallback first, then the
# buildConfig mainJsPath that must be the one stamped.
BOOTSTRAP = ('let a=e.mainJsPath??"main.dart.js",l=m(o,a);\n'
             '_flutter.buildConfig = {"engineRevision":"abc","builds":'
             '[{"compileTarget":"dart2js","renderer":"canvaskit",'
             '"mainJsPath":"main.dart.js"},{}]};\n')
MAIN_JS = "console.log('leaderboard fills the screen');\n"


def make_web_dir(root: Path) -> Path:
    (root / "index.html").write_text(INDEX)
    (root / "flutter_bootstrap.js").write_text(BOOTSTRAP)
    (root / "main.dart.js").write_text(MAIN_JS)
    (root / "flutter.js").write_text("// loader\n")
    (root / "flutter_service_worker.js").write_text("// unregister stub\n")
    (root / "manifest.json").write_text("{}")
    (root / "version.json").write_text("{}")
    (root / "canvaskit").mkdir()
    (root / "canvaskit" / "canvaskit.js").write_text("// engine\n")
    (root / "assets").mkdir()
    (root / "assets" / "manifest.json").write_text("{}")
    return root


class StampTest(unittest.TestCase):
    def setUp(self):
        self.dir = make_web_dir(Path(tempfile.mkdtemp()).resolve())

    def test_stamps_content_hashes_through_the_chain(self):
        main_hash, boot_hash = stamp_mod.stamp(self.dir)
        self.assertEqual(
            main_hash,
            hashlib.sha256(MAIN_JS.encode()).hexdigest()[:12])
        bootstrap = (self.dir / "flutter_bootstrap.js").read_text()
        self.assertIn(f'"mainJsPath":"main.dart.js?v={main_hash}"', bootstrap)
        # The loader's plain fallback is untouched.
        self.assertIn('mainJsPath??"main.dart.js"', bootstrap)
        # Bootstrap hash covers the stamped content, not the original.
        self.assertEqual(
            boot_hash,
            hashlib.sha256(bootstrap.encode()).hexdigest()[:12])
        self.assertIn(f'src="flutter_bootstrap.js?v={boot_hash}"',
                      (self.dir / "index.html").read_text())

    def test_idempotent_and_changes_with_content(self):
        first = stamp_mod.stamp(self.dir)
        snapshot = {p.name: p.read_text() for p in self.dir.iterdir()
                    if p.is_file()}
        self.assertEqual(stamp_mod.stamp(self.dir), first)
        self.assertEqual(snapshot, {p.name: p.read_text()
                                    for p in self.dir.iterdir() if p.is_file()})
        (self.dir / "main.dart.js").write_text(MAIN_JS + "// new deploy\n")
        second = stamp_mod.stamp(self.dir)
        self.assertNotEqual(second[0], first[0])
        self.assertNotEqual(second[1], first[1])  # chain: bootstrap too
        self.assertNotIn("?v=" + first[0],
                         (self.dir / "flutter_bootstrap.js").read_text())

    def test_missing_reference_fails_loudly(self):
        (self.dir / "flutter_bootstrap.js").write_text("// format changed\n")
        with self.assertRaises(SystemExit):
            stamp_mod.stamp(self.dir)


class StaticHeadersTest(unittest.TestCase):
    def setUp(self):
        self.dir = make_web_dir(Path(tempfile.mkdtemp()).resolve())
        stamp_mod.stamp(self.dir)
        self._old = main._STATIC_WEB_DIR
        main._STATIC_WEB_DIR = self.dir
        self.addCleanup(setattr, main, "_STATIC_WEB_DIR", self._old)
        self.client = TestClient(main.app)

    def test_shell_and_code_are_no_cache(self):
        for path in ("/", "/index.html", "/flutter_bootstrap.js",
                     "/flutter.js", "/main.dart.js",
                     "/flutter_service_worker.js", "/manifest.json",
                     "/version.json"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(r.headers.get("cache-control"),
                             "no-cache, must-revalidate", path)

    def test_stamped_urls_serve_the_file(self):
        # The exact URLs the stamped shell/bootstrap point a phone at.
        index = self.client.get("/").text
        boot_url = index.split('src="')[1].split('"')[0]
        self.assertRegex(boot_url, r"^flutter_bootstrap\.js\?v=[0-9a-f]{12}$")
        r = self.client.get("/" + boot_url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"),
                         "no-cache, must-revalidate")
        main_url = r.text.split('"mainJsPath":"')[1].split('"')[0]
        self.assertRegex(main_url, r"^main\.dart\.js\?v=[0-9a-f]{12}$")
        r = self.client.get("/" + main_url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text, MAIN_JS)
        self.assertEqual(r.headers.get("cache-control"),
                         "no-cache, must-revalidate")

    def test_assets_and_canvaskit_caching_unchanged(self):
        for path in ("/canvaskit/canvaskit.js", "/assets/manifest.json"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertNotIn("cache-control", r.headers, path)


if __name__ == "__main__":
    unittest.main()
