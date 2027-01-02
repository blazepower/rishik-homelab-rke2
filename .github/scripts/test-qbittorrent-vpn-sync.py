"""Exercise the deployed startup and seedbox-sync shells with offline fixtures."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
CONTAINERS = yaml.safe_load((ROOT / "apps/qbittorrent/helmrelease.yaml").read_text())[
    "spec"]["values"]["controllers"]["qbittorrent"]["containers"]
PRELUDE = r"""
if command -v cygpath >/dev/null 2>&1; then
  TEST_DIR=$(cygpath -u "$TEST_DIR")
fi
TICKS=0
curl() {
  case "$*" in
    *api/v2/app/version) printf 'v5.3.2';;
    *v1/publicip/ip)
      if [ "$TICKS" -eq "$MISSING_AT" ]; then
        printf '{"message":"private-response-detail"}'
      elif [ "$TICKS" -eq "$CHANGE_AT" ]; then
        printf '{"public_ip":"198.51.100.12"}'
      else
        printf '{"public_ip":"198.51.100.11"}'
      fi
      ;;
    *https://t.myanonamouse.net/json/dynamicSeedbox.php)
      config=$(cat)
      [ "$config" = 'cookie = "mam_id=fixture-cookie"' ] || return 9
      printf '%s\n' "$TICKS" >> "$TEST_DIR/attempts"
      if [ "$TICKS" -lt "$RECOVER_AT" ]; then
        printf '%s\n%s' "$FIRST_BODY" "$FIRST_HTTP"
        return "$FIRST_EXIT"
      fi
      printf '{"Success":true}\n200'
      ;;
    *) printf 'Unexpected offline request\n' >&2; return 10;;
  esac
}
sleep() {
  [ "$1" = 300 ] || exit 11
  TICKS=$((TICKS + 1))
  if [ "$TICKS" -ge "$POLLS" ]; then exit 0; fi
}
"""


class SeedboxSyncTests(unittest.TestCase):
    def test_startup_waits_for_valid_lease_and_tunnel_before_native_init(self):
        script = CONTAINERS["app"]["args"][0].replace("exec /init", 'echo "init:$TORRENTING_PORT"; exit 0')
        fixture = r"""
        tick=0
        cat() {
          case "$tick" in
            0) return 1;;
            1) echo 0;;
            2) echo 65536;;
            3) echo 123bad;;
            4) echo 12345;;
            5) echo 42344;;
          esac
        }
        ip() {
          [ "$*" = "-4 addr show dev tun0" ] && [ "$tick" != 4 ] && echo 'inet 192.0.2.1/32'
        }
        sleep() { tick=$((tick + 1)); [ "$tick" -le 5 ] || exit 2; }
        """
        result = subprocess.run(
            [shutil.which("sh"), "-ec", fixture + "\n" + script],
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "init:42344")

    def run_sync(self, body, status, exit_code=0, *, polls=2, recover_at=1,
                 change_at=-1, missing_at=-1):
        script = CONTAINERS["vpn-sync"]["command"][-1]
        script = script.replace(
            "/tmp/gluetun/forwarded_port", '"$TEST_DIR/forwarded_port"')
        shell = shutil.which("sh")
        self.assertIsNotNone(shell, "A POSIX shell is required")
        with tempfile.TemporaryDirectory() as temporary:
            fixture = Path(temporary)
            (fixture / "forwarded_port").write_text("12345")
            result = subprocess.run(
                [shell, "-c", PRELUDE + "\n" + script],
                env={
                    **os.environ, "TEST_DIR": temporary, "MAM_ID": "fixture-cookie",
                    "FIRST_BODY": body, "FIRST_HTTP": str(status),
                    "FIRST_EXIT": str(exit_code),
                    "POLLS": str(polls), "RECOVER_AT": str(recover_at),
                    "CHANGE_AT": str(change_at), "MISSING_AT": str(missing_at),
                },
                text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            attempts = [int(tick) for tick in (fixture / "attempts").read_text().splitlines()]
        self.assertNotIn("fixture-cookie", result.stdout + result.stderr)
        self.assertNotIn("private-response-detail", result.stdout + result.stderr)
        self.assertNotIn("198.51.100.", result.stdout + result.stderr)
        return attempts, result.stdout

    def test_only_fixed_rejection_diagnostics_are_logged(self):
        for message, status, label in [
            ("Invalid session", 403, "invalid_session"),
            ("No Session Cookie", 401, "no_session_cookie"),
            ("Last change too recent", 429, "change_too_recent"),
            ("Last change too recent", 200, "change_too_recent"),
            ("Unrecognized rejection", 403, "access_denied"),
        ]:
            with self.subTest(status=status, label=label):
                body = ('{"Success":false,"msg":"' + message +
                        ': private-response-detail mam_id=fixture-cookie 198.51.100.99"}')
                attempts, output = self.run_sync(body, status)
                self.assertEqual(attempts, [0])
                self.assertIn(f"reason={label};", output)
                self.assertNotIn(message, output)
                self.assertNotIn("registered successfully", output)

    def test_rejection_retries_hourly_until_success_without_caching_failure(self):
        attempts, output = self.run_sync(
            '{"Success":true,"msg":"private-response-detail"}', 403,
            polls=26, recover_at=24, missing_at=5)
        self.assertEqual(attempts, [0, 12, 24])
        self.assertEqual(output.count("HTTP=403"), 2)
        self.assertIn("Dynamic Seedbox", output)
        self.assertIn("IP/ASN", output)
        self.assertEqual(output.count("MAM seedbox IP registered successfully"), 1)

    def test_new_exit_retries_on_detection_and_return_without_waiting(self):
        for status in (401, 403):
            with self.subTest(status=status):
                attempts, output = self.run_sync(
                    "private-response-detail", status, polls=4, recover_at=3, change_at=2)
                self.assertEqual(attempts, [0, 2, 3])
                self.assertEqual(output.count("MAM seedbox IP registered successfully"), 1)

    def test_transient_failure_is_retried_without_another_ip_change(self):
        for body, status, exit_code in [
            ("Invalid session: private-response-detail", 503, 0),
            ('{"Success":false,"msg":"private-response-detail"}', 200, 0),
            ('{"Success":true}', 302, 0),
            ('not-json', 200, 0),
            ('{"Success":true}', 200, 7),
            ('No Session Cookie: private-response-detail', 403, 28),
            ('', 'private-response-detail', 7),
        ]:
            with self.subTest(status=status, exit_code=exit_code):
                attempts, output = self.run_sync(body, status, exit_code)
                self.assertEqual(attempts, [0, 1])
                self.assertNotIn("reason=", output)
                self.assertEqual(output.count("ERROR: MAM seedbox registration failed"), 1)
                self.assertEqual(output.count("MAM seedbox IP registered successfully"), 1)

    def test_successful_registration_records_the_current_address(self):
        attempts, output = self.run_sync('{"Success": true}', 200)
        self.assertEqual(attempts, [0])
        self.assertEqual(output.count("MAM seedbox IP registered successfully"), 1)
        self.assertNotIn("ERROR:", output)


if __name__ == "__main__":
    unittest.main()
