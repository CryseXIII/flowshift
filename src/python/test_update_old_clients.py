"""Old FlowShift states against the release layout the current tooling publishes.

Viktor 28.11.: LAPTOP-K85O4NIN (USB install, ``0.7.1-dev.6``) failed every
update check on Stable. Whatever the cause there, one way such a PC can be
stranded for good is a release it can no longer read: a renamed asset, a new
manifest field, another checksum format. This test takes the updater code of
older states straight from the Git history (``git show``, nothing is checked
out) and runs, in a separate Python per state, exactly what an installed PC
of that state does on Stable:

1. ``update_client.discover_stable_release`` against a GitHub release built
   with the current ``scripts/release_build.py`` (manifest and SHA256SUMS
   bytes) and ``scripts/publish_github_release.py`` (release object, notes),
   with the asset redirect GitHub answers with;
2. ``update_download.download_installer`` of the Setup.exe;
3. ``update_handoff.handoff_update`` up to the runner's acknowledgement
   (PowerShell itself is replaced by a stub: it needs Windows).

The release build runs this module (``release_build.RELEASE_TEST_MODULES``),
so a release that old PCs cannot take fails before it is published.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import version  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# States that must keep updating over Stable. Commits, not tags: a test
# checkout may lack the tags. Add every state that is known to run on a PC.
OLD_CLIENTS = (
    ("0.7.1-dev.6", "05a33f3b69ec8b16e9caa40788cc360abcc65787"),  # LAPTOP-K85O4NIN (USB, 28.11.)
    ("0.7.1", "8ec6bb06a066849fd35686fbd98b18942e4d97d6"),
    ("0.7.4", "03bb557d2d23011f280803281f50f2b08f1d483c"),
    ("0.7.7", "62680207672c320c2fa1db5efb146fab690dcd59"),
)

# Runs inside the extracted old tree's Python (``-I``: nothing from this
# directory or the environment leaks in). Prints one JSON line.
_DRIVER = r'''
import base64, io, json, sys
from pathlib import Path
tree, payload_path, work = sys.argv[1], sys.argv[2], Path(sys.argv[3])
sys.path.insert(0, tree)
import version, update_client, update_download, update_handoff
data = json.loads(Path(payload_path).read_text(encoding="utf-8"))
bodies = {url: base64.b64decode(value) for url, value in data["bodies"].items()}
redirects = data["redirects"]
seen = []

def answer(url):
    seen.append(url)
    if url in redirects:
        return 302, {"Location": redirects[url]}, b""
    if url in bodies:
        return 200, {"Content-Type": "application/octet-stream"}, bodies[url]
    return 404, {}, b"not found"

class Api:
    def request(self, request):
        status, headers, body = answer(request.url)
        return update_client.HttpResponse(status=status, headers=headers, body=body)

class Download:
    def request(self, request):
        status, headers, body = answer(request.url)
        if status == 200:
            headers = dict(headers, **{"Content-Length": str(len(body))})
        return update_download.DownloadResponse(status, headers, io.BytesIO(body))

out = {"app_version": version.APP_VERSION}
result = update_client.discover_stable_release(current_version=version.APP_VERSION, transport=Api())
out["check"] = {"status": result.status, "error": result.error_code, "message": result.message}
if result.release is not None:
    out["check"]["version"] = result.release.version
    program_files = work / "Program Files"
    program_data = work / "ProgramData"
    install_dir = program_files / "FlowShift"
    install_dir.mkdir(parents=True)
    (install_dir / "update_flowshift.ps1").write_text("# runner stub\n", encoding="utf-8")
    try:
        asset = update_download.download_installer(
            result.release, program_data / "FlowShift", version.APP_VERSION, transport=Download())
        out["download"] = {"ok": True, "sha256": asset.sha256, "name": asset.basename}
    except update_download.DownloadError as exc:
        out["download"] = {"ok": False, "error": exc.code, "message": str(exc)}
        asset = None
    if asset is not None:
        plans = []
        def launcher(arguments, **kwargs):
            plan = json.loads(Path(arguments[arguments.index("-PlanPath") + 1]).read_text(encoding="utf-8"))
            plans.append(plan)
            ack = program_data / "FlowShift" / "updates" / "acks" / ("update_ack-" + plan["request_id"] + ".json")
            ack.parent.mkdir(parents=True, exist_ok=True)
            ack.write_text(json.dumps({"schema_version": update_handoff.SCHEMA_VERSION,
                                       "request_id": plan["request_id"], "status": "accepted",
                                       "runner_pid": 4242}), encoding="utf-8")
        try:
            update_handoff.handoff_update(
                result.release, asset, install_dir, launcher=launcher,
                elevation_check=lambda: True, lock_check=lambda _d: False,
                _program_files=str(program_files), _program_data=str(program_data),
                ack_timeout=5, poll_interval=0.01)
            plan = plans[-1]
            out["handoff"] = {"ok": True, "package_kind": plan["package_kind"],
                              "from": plan["from_version"], "to": plan["to_version"]}
        except update_handoff.UpdateHandoffError as exc:
            out["handoff"] = {"ok": False, "error": exc.code, "message": str(exc)}
out["requests"] = seen
print(json.dumps(out))
'''


def _git(*args):
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, check=False)


def _extract(commit, target):
    """Write src/python of ``commit`` into ``target`` (read-only Git, no checkout)."""
    listing = _git("ls-tree", "-r", "-z", "--name-only", commit, "src/python")
    if listing.returncode != 0:
        raise RuntimeError(listing.stderr.decode("utf-8", "replace"))
    for name in filter(None, listing.stdout.decode("utf-8").split("\0")):
        if not name.endswith(".py") or Path(name).name.startswith("test_"):
            continue
        shown = _git("show", f"{commit}:{name}")
        if shown.returncode != 0:
            raise RuntimeError(shown.stderr.decode("utf-8", "replace"))
        path = Path(target) / Path(name).relative_to("src/python")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(shown.stdout)
    value = _git("show", f"{commit}:VERSION")
    Path(target).parent.parent.joinpath("VERSION").write_bytes(value.stdout)
    return value.stdout.decode("utf-8").strip()


def published_release(target_version):
    """Release object, asset bodies and redirects as GitHub serves a current release."""
    release_build = _load_script("release_build")
    publish = _load_script("publish_github_release")
    installer = b"MZ" + hashlib.sha256(target_version.encode()).digest() * 512
    installer_sha = hashlib.sha256(installer).hexdigest()
    manifest = release_build.manifest_bytes(target_version, len(installer), installer_sha)
    checksums = release_build.checksums_bytes(installer_sha, hashlib.sha256(manifest).hexdigest())
    work = Path(tempfile.mkdtemp(prefix="flowshift-release-"))
    files = {}
    for name, body in ((release_build.INSTALLER_NAME, installer),
                       (release_build.MANIFEST_NAME, manifest),
                       (release_build.CHECKSUMS_NAME, checksums)):
        (work / name).write_bytes(body)
        files[name] = work / name
    payload, _fetch = publish.local_release_payload(target_version, files)
    payload["body"] = publish.release_notes([f"Release v{target_version}"], target_version)
    payload["published_at"] = "2026-11-28T15:28:19Z"
    bodies, redirects = {}, {}
    for asset in payload["assets"]:
        url = asset["browser_download_url"]
        # GitHub answers an asset URL with a redirect to its file host.
        cdn = ("https://release-assets.githubusercontent.com/github-production-release-asset/"
               + hashlib.sha256(url.encode()).hexdigest()[:16])
        redirects[url] = cdn
        bodies[cdn] = files[asset["name"]].read_bytes()
    api_url = f"https://api.github.com/repos/{publish.update_model.REPOSITORY}/releases/latest"
    bodies[api_url] = json.dumps(payload).encode("utf-8")
    for path in files.values():
        path.unlink()
    work.rmdir()
    return installer_sha, bodies, redirects


class OldClientsReadCurrentRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        core = version.parse_semver(version.APP_VERSION)
        # The next stable version after this tree: newer than every old client.
        cls.target = f"{core.major}.{core.minor}.{core.patch}"
        if version.parse_semver(cls.target) <= max(
                version.parse_semver(v) for v, _ in OLD_CLIENTS):
            cls.target = f"{core.major}.{core.minor}.{core.patch + 1}"
        cls.installer_sha, bodies, redirects = published_release(cls.target)
        cls.tmp = tempfile.TemporaryDirectory(prefix="flowshift-old-clients-")
        cls.payload = Path(cls.tmp.name) / "release.json"
        cls.payload.write_text(json.dumps({
            "bodies": {url: base64.b64encode(body).decode("ascii") for url, body in bodies.items()},
            "redirects": redirects,
        }), encoding="utf-8")
        cls.driver = Path(cls.tmp.name) / "driver" / "old_client_driver.py"
        cls.driver.parent.mkdir()
        cls.driver.write_text(_DRIVER, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _run_old(self, label, commit, payload=None, run_name=None):
        if _git("cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
            self.skipTest(f"commit of {label} is not in this checkout (shallow clone)")
        base = Path(self.tmp.name) / (run_name or label)
        tree = base / "src" / "python"
        tree.mkdir(parents=True)
        self.assertEqual(_extract(commit, tree), label)
        work = base / "work"
        work.mkdir()
        completed = subprocess.run(
            [sys.executable, "-I", str(self.driver), str(tree), str(payload or self.payload),
             str(work)],
            capture_output=True, text=True, timeout=120, cwd=str(work))
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
        return json.loads(completed.stdout.strip().splitlines()[-1])

    def test_every_old_state_checks_downloads_and_hands_off_the_current_release(self):
        for label, commit in OLD_CLIENTS:
            with self.subTest(client=label):
                result = self._run_old(label, commit)
                self.assertEqual(result["app_version"], label)
                self.assertEqual(result["check"], {
                    "status": "update_available", "error": None, "message": "",
                    "version": self.target}, f"{label} cannot read the release")
                self.assertEqual(result["download"], {
                    "ok": True, "sha256": self.installer_sha,
                    "name": f"FlowShift-Setup-{self.target}.exe"}, f"{label} cannot download it")
                self.assertEqual(result["handoff"], {
                    "ok": True, "package_kind": "installer", "from": label, "to": self.target},
                    f"{label} cannot hand it to its updater")
                # The old client went through the published asset names and
                # GitHub's redirect, not some fallback.
                self.assertIn(
                    f"https://github.com/CryseXIII/flowshift/releases/download/v{self.target}/"
                    "update-manifest.json", result["requests"])
                self.assertIn(
                    f"https://github.com/CryseXIII/flowshift/releases/download/v{self.target}/"
                    "FlowShift-Setup.exe", result["requests"])

    def test_a_renamed_asset_is_caught(self):
        """The guard itself: without update-manifest.json the old laptop state fails."""
        label, commit = OLD_CLIENTS[0]
        data = json.loads(self.payload.read_text(encoding="utf-8"))
        api_url = next(url for url in data["bodies"] if url.startswith("https://api.github.com/"))
        release = json.loads(base64.b64decode(data["bodies"][api_url]))
        for asset in release["assets"]:
            if asset["name"] == "update-manifest.json":
                asset["name"] = "manifest.json"
        data["bodies"][api_url] = base64.b64encode(json.dumps(release).encode()).decode("ascii")
        renamed = Path(self.tmp.name) / "release-renamed.json"
        renamed.write_text(json.dumps(data), encoding="utf-8")
        result = self._run_old(label, commit, payload=renamed, run_name="renamed")
        self.assertEqual(result["check"]["status"], "error")
        self.assertEqual(result["check"]["error"], "missing_asset")
        self.assertNotIn("download", result)


if __name__ == "__main__":
    unittest.main()
