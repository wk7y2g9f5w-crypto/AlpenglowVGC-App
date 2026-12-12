#!/usr/bin/env python3
"""Stamp content hashes into the PWA shell so deploys land on iOS Safari.

Problem (2026-12-11): index.html was served no-cache, but the code it
points to — flutter_bootstrap.js and main.dart.js — went out with no
Cache-Control at all, so Safari heuristic-cached them and an installed
PWA kept running the old app across deploys and force-close/reopen.
Adding headers now (see api/main.py _NO_CACHE_NAMES) does not help a
phone that already holds the old files cached under the plain URLs:
Safari may not revalidate a heuristic-cache entry until it expires.

So the URLs themselves change with the content:

  index.html            src="flutter_bootstrap.js?v=<bootstrap hash>"
  flutter_bootstrap.js  "mainJsPath":"main.dart.js?v=<main hash>"

index.html is no-cache, so a reopen always sees the current bootstrap
URL; a changed hash is a URL the phone has never cached, so it must
fetch it — and that bootstrap in turn names the current main.dart.js
URL the same way. FastAPI's catch-all routes on the path only, so the
query string is ignored when serving the file. The deprecated Flutter
service worker is a self-unregistering stub with no precache, so there
is no precache manifest to keep in sync.

Hashes are of file contents (bootstrap is hashed after the main stamp
goes in), so identical rebuilds keep identical URLs and caches stay
warm. Idempotent: an existing ?v= stamp is replaced, not doubled.

Fails loudly if either reference is missing — a Flutter format change
must break the build here, not silently ship a stale-cache PWA again.

Usage: stamp_pwa_cache_bust.py <path-to-build-web-dir>
"""
import hashlib
import re
import sys
from pathlib import Path

# "mainJsPath":"main.dart.js" in the generated buildConfig, tolerating
# spacing and a stamp from a previous run. Deliberately NOT the loader's
# `mainJsPath??"main.dart.js"` fallback earlier in the same file.
_MAIN_JS_PATH = re.compile(
    r'("mainJsPath"\s*:\s*")main\.dart\.js(?:\?v=[0-9a-f]+)?(")')
# <script src="flutter_bootstrap.js" async> in index.html.
_BOOTSTRAP_SRC = re.compile(
    r'((?:src|href)\s*=\s*")flutter_bootstrap\.js(?:\?v=[0-9a-f]+)?(")')


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _stamp(path: Path, pattern: re.Pattern, filename: str, digest: str) -> None:
    text = path.read_text(encoding="utf-8")
    stamped, n = pattern.subn(
        lambda m: f"{m.group(1)}{filename}?v={digest}{m.group(2)}", text)
    if n != 1:
        raise SystemExit(
            f"ERROR: expected exactly one {filename} reference in "
            f"{path}, found {n} - Flutter output format may have changed; "
            "refusing to ship an unstamped PWA.")
    path.write_text(stamped, encoding="utf-8")


def stamp(web_dir: Path) -> tuple[str, str]:
    """Stamp web_dir in place; return (main hash, bootstrap hash)."""
    main_js = web_dir / "main.dart.js"
    bootstrap = web_dir / "flutter_bootstrap.js"
    index = web_dir / "index.html"
    for f in (main_js, bootstrap, index):
        if not f.is_file():
            raise SystemExit(f"ERROR: {f} not found - not a Flutter web build?")
    main_hash = _hash(main_js)
    _stamp(bootstrap, _MAIN_JS_PATH, "main.dart.js", main_hash)
    bootstrap_hash = _hash(bootstrap)  # after stamping, so it covers it
    _stamp(index, _BOOTSTRAP_SRC, "flutter_bootstrap.js", bootstrap_hash)
    return main_hash, bootstrap_hash


def main() -> int:
    web_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if web_dir is None or not web_dir.is_dir():
        print("usage: stamp_pwa_cache_bust.py <build-web-dir>", file=sys.stderr)
        return 2
    main_hash, bootstrap_hash = stamp(web_dir)
    print(f"cache-bust: main.dart.js?v={main_hash} "
          f"flutter_bootstrap.js?v={bootstrap_hash}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
