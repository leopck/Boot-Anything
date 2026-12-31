"""Run with: python3 -m unittest tests.test_cloud

Everything runs against tests/cloud_stand_in.py, which answers like Microsoft's and Google's services.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bootanything import cloud, settings, wifi

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cloud_stand_in import StandIn  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PC_SCRIPT = ROOT / "linux" / "rootfs" / "bin" / "boot-anything-cloud"
SERVER_PASSWORD = "k7mpw3xd"
CLOUD_PASSWORD = "cloud-only-9x"
SIZES = {"vmlinuz": 700_000, "initrd": 1_500_000, "squashfs": 5_300_000}
SERVICES = ("onedrive", "google")
# Small enough to keep the tests quick, and still many chunks and pieces per file.
SMALL_CHUNK = 4 * 327_680
SMALL_PIECE = 2 << 20


def server_settings() -> settings.Settings:
    return settings.parse({"interface": "eth0", "router": "192.168.1.1", "password": SERVER_PASSWORD,
                           "systems": ["ubuntu", "memtest"], "ssh_keys": "",
                           "custom": [{"label": "Lab image", "kernel": "http://10.0.0.5/k", "initrd": "", "args": ""}]})


def wait_for(condition, timeout_s: float = 20) -> None:
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("waited in vain")
        time.sleep(0.05)


class StandInTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.systems = self.folder / "systems"
        for name, size in SIZES.items():
            path = self.systems / "ubuntu" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(hashlib.sha256(name.encode()).digest() * (size // 32) + b"x" * (size % 32))
        self.stand_in = StandIn().start()
        self.addCleanup(self.stand_in.stop)
        self.apps_file = self.stand_in.write_apps(self.folder / "cloud_apps.json")
        self.apps = cloud.load_apps(self.apps_file)
        for name, value in (("CHUNK_BYTES", SMALL_CHUNK), ("PIECE_BYTES", SMALL_PIECE)):
            patcher = mock.patch.object(cloud, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def sign_in(self, service: str) -> cloud.Tokens:
        http = cloud.Http(threading.Event())
        app = self.apps[cloud.Service(service)]
        code = cloud.request_device_code(http, app)
        self.stand_in.approve(code.user_code)
        time.sleep(code.interval_s)
        tokens = cloud.poll_device_code(http, app, code)
        assert isinstance(tokens, cloud.Tokens)
        return tokens

    def drive(self, service: str, cancelled: threading.Event | None = None) -> tuple[cloud.Drive, cloud.Http]:
        http = cloud.Http(cancelled or threading.Event())
        app = self.apps[cloud.Service(service)]
        account = cloud.Account(http, app, self.sign_in(service), lambda tokens: None)
        return (cloud.OneDrive(account) if service == "onedrive" else cloud.GoogleDrive(account)), http

    def plan(self, password: str = CLOUD_PASSWORD) -> tuple[cloud.Plan, dict[str, cloud.Digest]]:
        plan = cloud.plan_folder(server_settings(), {"ubuntu"}, self.systems, ["ubuntu"], password)
        digests = {}
        for source in plan.sources:
            data = source.path.read_bytes() if source.path else source.text
            digests[source.url] = cloud.digest_chunks(iter((data,)))
        return plan, digests

    def fill(self, service: str, drive: cloud.Drive | None = None, http: cloud.Http | None = None,
             uploads: dict[str, dict[str, str]] | None = None, password: str = CLOUD_PASSWORD) -> None:
        if drive is None:
            drive, http = self.drive(service)
        assert http is not None
        cloud.Folder(drive, http, {} if uploads is None else uploads, lambda: None, lambda progress: None).fill(*self.plan(password))

    def manifest(self, service: str) -> dict:
        return json.loads(self.stand_in.files(service)[cloud.MANIFEST_NAME])

    def chunk_bytes_sent(self) -> int:
        return sum(len(body) for method, path, _, body in self.stand_in.requests
                   if method == "PUT" and path.startswith("/upload-session/"))

    def assert_folder_matches_this_server(self, service: str) -> None:
        manifest = self.manifest(service)
        files = self.stand_in.files(service)
        for name, entry in manifest["files"].items():
            data = files[name]
            self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"], name)
            pieces = [hashlib.sha256(data[i:i + entry["piece_bytes"]]).hexdigest()
                      for i in range(0, len(data), entry["piece_bytes"])]
            self.assertEqual(pieces, entry["pieces"], name)
        squashfs = next(f for f in manifest["systems"][0]["files"] if f["path"] == wifi.ROOT_IMAGE)
        self.assertEqual(files[squashfs["url"]], (self.systems / "ubuntu" / "squashfs").read_bytes())


class DeviceSignInTest(StandInTest):
    def start(self, service: str) -> tuple[cloud.Http, cloud.App, cloud.DeviceCode]:
        http = cloud.Http(threading.Event())
        app = self.apps[cloud.Service(service)]
        return http, app, cloud.request_device_code(http, app)

    def test_waits_until_the_person_approves(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                http, app, code = self.start(service)
                self.assertEqual(cloud.poll_device_code(http, app, code), cloud.Waiting.PENDING)
                self.stand_in.approve(code.user_code)
                time.sleep(code.interval_s)
                tokens = cloud.poll_device_code(http, app, code)
                self.assertIsInstance(tokens, cloud.Tokens)
                self.assertNotIn(tokens.access_token, repr(tokens))

    def test_asking_too_often_is_told_to_slow_down(self) -> None:
        self.stand_in.interval_s = 1  # Two questions in a row are surely sooner than that.
        for service in SERVICES:
            with self.subTest(service):
                http, app, code = self.start(service)
                cloud.poll_device_code(http, app, code)
                self.assertEqual(cloud.poll_device_code(http, app, code), cloud.Waiting.SLOW_DOWN)

    def test_a_declined_sign_in_says_so(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                http, app, code = self.start(service)
                self.stand_in.approve(code.user_code, "deny")
                with self.assertRaisesRegex(cloud.CloudError, "declined"):
                    cloud.poll_device_code(http, app, code)

    def test_an_expired_code_asks_for_a_new_one(self) -> None:
        self.stand_in.code_lifetime_s = 0
        for service in SERVICES:
            with self.subTest(service):
                http, app, code = self.start(service)
                with self.assertRaisesRegex(cloud.CloudError, "expired.*new one"):
                    cloud.poll_device_code(http, app, code)

    def test_renews_tokens_and_keeps_googles_refresh_token(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                tokens = self.sign_in(service)
                renewed = cloud.refresh_tokens(cloud.Http(threading.Event()), self.apps[cloud.Service(service)], tokens)
                self.assertNotEqual(renewed.access_token, tokens.access_token)
                self.assertTrue(renewed.refresh_token)

    def test_a_revoked_sign_in_asks_to_sign_in_again(self) -> None:
        http, app = cloud.Http(threading.Event()), self.apps[cloud.Service.GOOGLE]
        tokens = self.sign_in("google")
        self.assertTrue(cloud.revoke_tokens(http, app, tokens))
        self.assertEqual(self.stand_in.revoked, [tokens.refresh_token])
        with self.assertRaisesRegex(cloud.SignedOutError, "Sign in again"):
            cloud.refresh_tokens(http, app, tokens)


class FolderTest(StandInTest):
    def test_the_manifest_starts_systems_as_wifi_json_does(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                self.fill(service)
                manifest = self.manifest(service)
                self.assertEqual((manifest["version"], manifest["kind"]), (1, "boot-anything-cloud"))
                served = json.loads(wifi.render_wifi_json(server_settings(), {"ubuntu"}, self.systems))["systems"][0]
                system = manifest["systems"][0]
                self.assertEqual([system["id"] for system in manifest["systems"]], ["ubuntu"])
                self.assertEqual(system["args"], served["args"])
                self.assertEqual([f["path"] for f in system["files"]], [f["path"] for f in served["files"]])
                for item in (system["kernel"], *system["initrds"], *(f for f in system["files"] if f["url"])):
                    self.assertIn(item["url"], manifest["files"])
                    self.assertEqual(item["bytes"], manifest["files"][item["url"]]["bytes"])
                self.assert_folder_matches_this_server(service)

    def test_the_cloud_gets_its_own_password_and_never_the_servers(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                self.fill(service)
                everything = b"".join(self.stand_in.files(service).values())
                self.assertIn(CLOUD_PASSWORD.encode(), everything)
                self.assertNotIn(SERVER_PASSWORD.encode(), everything)
                self.assertNotIn("Lab image", json.dumps(self.manifest(service)))

    def test_goes_on_after_a_broken_connection(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                self.stand_in.faults = ["drop"]
                self.fill(service)
                self.assertEqual(self.stand_in.faults, [])
                self.assert_folder_matches_this_server(service)

    def test_waits_as_asked_after_too_many_requests(self) -> None:
        # 429 with Retry-After: 1, and Google's 403 for too many requests, which has none and waits
        # 1 s as the first in a row. A 500 is waited for in test_never_logs_tokens_codes_or_upload_addresses.
        for service, faults in (("onedrive", ["429"]), ("google", ["403"])):
            with self.subTest(service):
                drive, http = self.drive(service)
                self.stand_in.faults = faults
                started = time.monotonic()
                self.fill(service, drive, http)
                self.assertGreaterEqual(time.monotonic() - started, len(faults))
                self.assertEqual(self.stand_in.faults, [])
                self.assert_folder_matches_this_server(service)

    def test_renews_a_token_that_expired_during_the_upload(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                drive, http = self.drive(service)
                self.stand_in.on_chunk = lambda received: received > 2 * SMALL_CHUNK and self.stand_in.expire_tokens()
                self.fill(service, drive, http)
                self.stand_in.on_chunk = None
                self.assert_folder_matches_this_server(service)

    def test_a_restart_goes_on_where_the_upload_stopped(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                self.stand_in.requests.clear()
                cancelled = threading.Event()
                drive, http = self.drive(service, cancelled)
                uploads: dict[str, dict[str, str]] = {}
                self.stand_in.on_chunk = lambda received: received >= 3 * SMALL_CHUNK and cancelled.set()
                with self.assertRaises(cloud.StoppedError):
                    self.fill(service, drive, http, uploads)
                self.stand_in.on_chunk = None
                self.assertEqual(sorted(len(entry.get("id", "")) > 0 for entry in uploads.values()), [False, True, True])
                self.fill(service, uploads=json.loads(json.dumps(uploads)))
                self.assertLess(self.chunk_bytes_sent(), sum(SIZES.values()) + 10_000, "each byte about once")
                self.assert_folder_matches_this_server(service)

    def test_an_expired_upload_session_starts_that_file_again(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                drive, http = self.drive(service)

                def forget_once(received: int) -> None:
                    if received >= 2 * SMALL_CHUNK:
                        self.stand_in.on_chunk = None
                        self.stand_in.forget_sessions()

                self.stand_in.on_chunk = forget_once
                self.fill(service, drive, http)
                self.stand_in.on_chunk = None
                self.assert_folder_matches_this_server(service)

    def test_uploads_only_what_changed_and_deletes_old_files(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                self.fill(service)
                first = self.stand_in.files(service)
                self.stand_in.requests.clear()
                self.fill(service)
                self.assertLess(self.chunk_bytes_sent(), 10_000, "only the manifest")
                self.stand_in.requests.clear()
                self.fill(service, password="another-one-7")
                self.assertLess(self.chunk_bytes_sent(), 10_000, "the manifest and user-data")
                now = self.stand_in.files(service)
                gone, added = set(first) - set(now), set(now) - set(first)
                self.assertEqual([name.rsplit("-", 1)[0] for name in gone], ["seed/user-data"])
                self.assertEqual([name.rsplit("-", 1)[0] for name in added], ["seed/user-data"])
                self.assert_folder_matches_this_server(service)

    def test_a_full_account_gets_nothing_and_says_how_much_is_needed(self) -> None:
        self.stand_in.quota_bytes = 3_000_000
        for service in SERVICES:
            with self.subTest(service):
                with self.assertRaisesRegex(cloud.CloudError, "has 3 MB free, and these systems need 7 MB"):
                    self.fill(service)
                self.assertEqual(self.stand_in.files(service), {})


class CloudTest(StandInTest):
    """The card on the website, with the thread that fills the folder."""

    def make(self) -> cloud.Cloud:
        self.data = self.folder / "data"
        self.data.mkdir(exist_ok=True)
        made = cloud.Cloud(self.data, self.systems, lambda: (server_settings(), {"ubuntu"}), self.apps_file)
        made.start()
        self.addCleanup(made.stop)
        return made

    def sign_in_and_upload(self, made: cloud.Cloud, service: str) -> None:
        made.sign_in(service)
        code = made.state()["sign_in"]["code"]
        self.stand_in.approve(code)
        wait_for(lambda: made.state()["service"] == service)
        made.choose(["ubuntu"], CLOUD_PASSWORD, SERVER_PASSWORD)
        wait_for(lambda: made.state()["upload"]["state"] == "done")

    def test_signs_in_fills_the_folder_and_signs_out(self) -> None:
        made = self.make()
        self.sign_in_and_upload(made, "google")
        state = made.state()
        self.assertEqual(state["account"], "Ann Example (ann@example.com)")
        self.assertTrue(state["is_uploaded"])
        for name in ("cloud.json", "cloud-token.json"):
            self.assertEqual(stat.S_IMODE((self.data / name).stat().st_mode), 0o600, name)
        refresh_token = json.loads((self.data / "cloud-token.json").read_text())["refresh_token"]
        made.sign_out()
        self.assertEqual(self.stand_in.revoked, [refresh_token])
        self.assertFalse((self.data / "cloud-token.json").exists())
        self.assertIsNone(made.state()["service"])

    def test_a_restarted_server_keeps_the_sign_in(self) -> None:
        made = self.make()
        self.sign_in_and_upload(made, "onedrive")
        made.stop()
        again = self.make()
        self.assertEqual(again.state()["service"], "onedrive")
        again.upload_again()
        wait_for(lambda: again.state()["upload"]["state"] == "done")

    def test_refuses_the_servers_own_password(self) -> None:
        with self.assertRaisesRegex(cloud.CloudError, "different password"):
            self.make().choose(["ubuntu"], SERVER_PASSWORD, SERVER_PASSWORD)

    def test_never_logs_tokens_codes_or_upload_addresses(self) -> None:
        lines: list[str] = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = lambda record: lines.append(logging.Formatter().format(record))  # type: ignore[method-assign]
        logger = logging.getLogger("bootanything")
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.DEBUG)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, old_level)
        self.stand_in.faults = ["drop", "500"]
        made = self.make()
        self.sign_in_and_upload(made, "onedrive")
        self.stand_in.expire_tokens()
        made.upload_again()
        wait_for(lambda: made.state()["upload"]["state"] == "done")
        text = "\n".join(lines)
        self.assertIn("uploaded", text)
        self.assertEqual(self.stand_in.faults, [])
        secrets = [*self.stand_in.access, *self.stand_in.refresh, *self.stand_in.sessions,
                   *(code for code in self.stand_in.codes)]
        secrets += [path.split("/upload-session/")[1] for _, path, _, _ in self.stand_in.requests if "/upload-session/" in path]
        self.assertTrue(secrets)
        for secret in secrets:
            self.assertNotIn(secret.split("?")[0], text)

    def test_says_plainly_when_the_apps_are_not_registered(self) -> None:
        empty = cloud.Cloud(self.folder, self.systems, lambda: (server_settings(), {"ubuntu"}))
        self.assertEqual([service["is_set_up"] for service in empty.state()["services"]], [False, False])
        with self.assertRaisesRegex(cloud.CloudError, "not set up"):
            empty.sign_in("google")


@unittest.skipUnless(shutil.which("curl") and shutil.which("jq"), "the PC's script needs curl and jq")
class PcScriptTest(StandInTest):
    """boot-anything-cloud as the PC runs it, with bdmenu, the network and the start replaced by
    small scripts that answer as a person would and keep what would have been started."""

    # Written once for all tests: macOS checks every new program the first time it runs, which
    # takes longer than a whole run of the script.
    STUBS = {
        # Keeps each page, answers from the list, and approves sign-in codes like a person with a phone.
        # Few programs, because it runs for every page.
        "bdmenu": """#!/bin/sh
[ "$1" = --text ] && exit 0
run=$BOOT_ANYTHING_RUN
read -r count < "$run/count" 2>/dev/null
count=$((count + 1))
echo "$count" > "$run/count"
cp "$1" "$run/pages/$count"
code="" qr="" nowait=""
while IFS='\t' read -r kind icon heading rest; do
  case "$kind" in message) code=$heading ;; qr) qr=yes ;; nowait) nowait=yes ;; esac
done < "$1"
if [ -n "$qr" ]; then
  curl -s -d user_code="$code" -d answer=allow "$STAND_IN_URL/approve" > /dev/null
fi
[ -z "$nowait" ] || exit 0
read -r answered < "$run/answered" 2>/dev/null
answered=$((answered + 1))
echo "$answered" > "$run/answered"
line=0
while read -r answer; do
  line=$((line + 1))
  [ "$line" -lt "$answered" ] || break
done < "$run/answers"
[ "$answer" = ESC ] && exit 2
echo "$answer"
""",
        "boot-anything-wifi": """#!/bin/sh
[ "$1" = start ] || exit 1
cp -R "$2" "$BOOT_ANYTHING_RUN/started"
exit 1
""",
    }

    @classmethod
    def setUpClass(cls) -> None:
        cls.tools = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.tools)
        for name, text in cls.STUBS.items():
            (cls.tools / name).write_text(text)
            (cls.tools / name).chmod(0o755)
        # The real one: the script takes its pages from it.
        shutil.copy(PC_SCRIPT.with_name("boot-anything-network"), cls.tools / "boot-anything-network")

    def run_pc(self, service: str, answers: list[str], timeout_s: float = 60) -> tuple[subprocess.CompletedProcess, Path]:
        run = self.folder / "run"
        (run / "pages").mkdir(parents=True, exist_ok=True)
        (run / "answers").write_text("".join(f"{answer}\n" for answer in answers))
        environment = {**os.environ, "PATH": f"{self.tools}:{os.environ['PATH']}", "BOOT_ANYTHING_RUN": str(run),
                       "BOOT_ANYTHING_CLOUD_APPS": str(self.apps_file), "STAND_IN_URL": self.stand_in.url}
        result = subprocess.run(["sh", str(PC_SCRIPT)], env=environment, capture_output=True, text=True, timeout=timeout_s)
        return result, run

    def test_signs_in_lists_downloads_checks_and_starts_the_system(self) -> None:
        for service in SERVICES:
            with self.subTest(service):
                self.fill(service)
                shutil.rmtree(self.folder / "run", ignore_errors=True)
                result, run = self.run_pc(service, [service, "ubuntu", "ESC", "ESC"])
                started = run / "started"
                self.assertTrue(started.is_dir(), result.stderr)
                folder = self.systems / "ubuntu"
                self.assertEqual((started / "kernel").read_bytes(), (folder / "vmlinuz").read_bytes())
                self.assertEqual((started / "initrd").read_bytes(), (folder / "initrd").read_bytes())
                self.assertEqual((started / "files" / wifi.ROOT_IMAGE.lstrip("/")).read_bytes(), (folder / "squashfs").read_bytes())
                self.assertIn(CLOUD_PASSWORD, (started / "files/bootanything/seed/user-data").read_text())
                served = json.loads(wifi.render_wifi_json(server_settings(), {"ubuntu"}, self.systems))["systems"][0]
                self.assertEqual((started / "cmdline").read_text().strip(), served["args"])
                for token in [*self.stand_in.access, *self.stand_in.refresh]:
                    self.assertNotIn(token, result.stderr)
                self.assertFalse(list(run.rglob("*token*")))
                if service == "google":
                    signed_in_by = {body for _, path, _, body in self.stand_in.requests if path == "/google/device/code"}
                    self.assertEqual(signed_in_by, {b"client_id=stand-in-google&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fdrive.file",
                                                    b"client_id=stand-in-google-pc&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fdrive.file"})

    def test_a_changed_file_in_the_cloud_is_not_started(self) -> None:
        self.fill("onedrive")
        manifest = self.manifest("onedrive")
        name = next(name for name in manifest["files"] if "squashfs" in name)
        with self.stand_in.lock:
            item = next(item for item in self.stand_in.items.values() if item.name == name)
            item.data = item.data[:-1] + b"!"
        result, run = self.run_pc("onedrive", ["onedrive", "ubuntu", "ESC", "ESC", "ESC"])
        self.assertFalse((run / "started").exists(), result.stderr)
        shown = "".join(page.read_text() for page in (run / "pages").iterdir())
        self.assertIn("does not match", shown)


if __name__ == "__main__":
    unittest.main()
