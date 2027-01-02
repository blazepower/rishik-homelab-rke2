"""Exercise the deployed seedbox-sync shell with synthetic, offline responses."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
PRELUDE = r"""
if command -v cygpath >/dev/null 2>&1; then
  TEST_DIR=$(cygpath -u "$TEST_DIR")
fi
TICKS=0
curl() {
  case "$*" in
    *api/v2/app/version) printf 'v5.3.2';;
    *api/v2/app/setPreferences) printf '%s\n' "$3" >> "$TEST_DIR/preferences";;
    *v1/publicip/ip) printf '{"public_ip":"198.51.100.11"}';;
    *https://t.myanonamouse.net/json/dynamicSeedbox.php)
      config=$(cat)
      [ "$config" = 'cookie = "mam_id=fixture-cookie"' ] || return 9
      [ -f "$TEST_DIR/attempts" ] && n=$(cat "$TEST_DIR/attempts") || n=0
      n=$((n + 1))
      printf '%s' "$n" > "$TEST_DIR/attempts"
      if [ "$n" = 1 ]; then
        printf '%s\n%s' "$FIRST_BODY" "$FIRST_HTTP"
        return "$FIRST_EXIT"
      fi
      printf '{"Success":true}\n200'
      ;;
    *) printf 'Unexpected offline request\n' >&2; return 10;;
  esac
}
sleep() {
  TICKS=$((TICKS + 1))
  if [ "$TICKS" -ge 2 ]; then exit 0; fi
}
"""


class SeedboxSyncTests(unittest.TestCase):
    def run_sync(self, body, status, exit_code=0):
        release = yaml.safe_load(
            (ROOT / "apps" / "qbittorrent" / "helmrelease.yaml").read_text())
        script = release["spec"]["values"]["controllers"]["qbittorrent"][
            "containers"]["vpn-sync"]["command"][-1]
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
                },
                text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((fixture / "preferences").read_text().splitlines(), [
                'json={"listen_port":12345,"current_network_interface":"tun0","current_interface_name":"tun0"}',
            ])
            attempts = int((fixture / "attempts").read_text())
        self.assertNotIn("fixture-cookie", result.stdout + result.stderr)
        self.assertNotIn("private-response-detail", result.stdout + result.stderr)
        return attempts, result.stdout

    def test_failed_registration_is_retried_without_another_ip_change(self):
        for body, status, exit_code in [
            ('{"Success":false,"msg":"private-response-detail"}', 403, 0),
            ('{"Success":false,"msg":"private-response-detail"}', 200, 0),
            ('{"Success":true}', 403, 0),
            ('{"Success":true}', 302, 0),
            ('not-json', 200, 0),
            ('{"Success":true}', 200, 7),
        ]:
            with self.subTest(status=status, exit_code=exit_code):
                attempts, output = self.run_sync(body, status, exit_code)
                self.assertEqual(attempts, 2)
                self.assertEqual(output.count("ERROR: MAM seedbox registration failed"), 1)
                self.assertEqual(output.count("MAM seedbox IP registered successfully"), 1)

    def test_successful_registration_records_the_current_address(self):
        attempts, output = self.run_sync('{"Success": true}', 200)
        self.assertEqual(attempts, 1)
        self.assertEqual(output.count("MAM seedbox IP registered successfully"), 1)
        self.assertNotIn("ERROR:", output)


if __name__ == "__main__":
    unittest.main()
