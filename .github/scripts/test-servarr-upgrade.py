"""Rehearse pinned Servarr upgrades offline, never using production data."""

from pathlib import Path
import subprocess
import time
import unittest
import uuid

import yaml


ROOT = Path(__file__).resolve().parents[2]


def controller(app):
    release = yaml.safe_load((ROOT / "apps" / app / "helmrelease.yaml").read_text())
    return release["spec"]["values"]["controllers"][app]


def image(container):
    ref = container["image"]
    return ref["repository"] + ":" + ref["tag"]


def docker(*args):
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE,
                          text=True, timeout=300).stdout.strip()


class ServarrUpgrade(unittest.TestCase):
    def rehearse(self, app, old, port, api, before, after):
        service = controller(app)
        self.assertEqual(service["strategy"], "Recreate")
        main = service["containers"]["app"]
        self.assertEqual(main["probes"]["readiness"]["spec"]["httpGet"], {"path": "/ping", "port": port})
        helper = image(controller("prowlarr")["initContainers"]["ca-filter"])
        volume = docker("volume", "create", "--name", "servarr-" + uuid.uuid4().hex)
        self.addCleanup(docker, "volume", "rm", volume)
        for ref, schema in ((old, before), (image(main), after)):
            with self.subTest(app=app, image=ref):
                self.assertRegex(ref, rf"^lscr\.io/linuxserver/{app}:[0-9.]+-ls\d+@sha256:[0-9a-f]{{64}}$")
                container = docker("run", "-d", "--network=none", "--platform=linux/amd64",
                                   "--cpus=1", "--memory=1g", "-e", "PUID=1000", "-e", "PGID=1000",
                                   "-v", volume + ":/config", ref)
                try:
                    deadline = time.monotonic() + 150
                    while time.monotonic() < deadline:
                        if subprocess.run(["docker", "exec", container, "curl", "-fs", "--max-time", "3",
                                           "-o", "/dev/null", f"http://127.0.0.1:{port}/ping"],
                                          timeout=10).returncode == 0:
                            break
                        time.sleep(2)
                    else:
                        self.fail(f"{app} failed to start")
                    version = ref.split(":")[1].split("-")[0]
                    status = docker("exec", container, "sh", "-ec", r"""
                        set -o pipefail
                        xmlstarlet sel -t -v /Config/ApiKey /config/config.xml |
                            awk 'NF { print "header = \"X-Api-Key: " $0 "\"" }' |
                            curl -fsS --max-time 10 --config - "$1/system/status" |
                            jq -er '[.version, .migrationVersion, .runtimeVersion] | @tsv'
                    """, "status", f"http://127.0.0.1:{port}/api/{api}")
                    self.assertEqual(status.split(), [version, str(schema), "8.0.27" if ref == old else "10.0.16"])
                    docker("stop", "--time=30", container)
                finally:
                    docker("rm", "-fv", container)
                docker("run", "--rm", "--network=none", "--read-only", "--user=1000:1000",
                       "--cap-drop=ALL", "-v", volume + ":/config", helper, "python3", "-B", "-c", """
import json, sqlite3, sys
db = sqlite3.connect("file:/config/" + sys.argv[1] + ".db?mode=rw", uri=True)
if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
    raise RuntimeError("SQLite integrity failure")
if sys.argv[2] == "seed":
    db.execute("INSERT INTO Tags (Label) VALUES ('upgrade-canary')")
    if sys.argv[1] == "radarr":
        media = {"audioLanguages": ["eng", "fra"], "subtitles": ["spa"], "audioChannels": 6}
        db.execute("INSERT INTO MovieFiles (MovieId, RelativePath, Quality, Size, DateAdded, Languages, "
                   "IndexerFlags, MediaInfo) VALUES (1, 'fixture.mkv', '{}', 1024, CURRENT_TIMESTAMP, '[]', 0, ?)",
                   (json.dumps(media),))
    db.commit()
elif sys.argv[1] == "radarr":
    info = json.loads(db.execute("SELECT MediaInfo FROM MovieFiles WHERE RelativePath='fixture.mkv'").fetchone()[0])
    if ([s["language"] for s in info["audioStreams"]] != ["eng", "fra"]
            or info["audioStreams"][0]["channels"] != 6
            or [s["language"] for s in info["subtitleStreams"]] != ["spa"]):
        raise RuntimeError("Movie stream metadata not preserved")
if db.execute("SELECT count(*) FROM Tags WHERE Label='upgrade-canary'").fetchone() != (1,):
    raise RuntimeError("Existing tag not preserved")
db.close()
""", app, "seed" if ref == old else "verify")

    def test_prowlarr(self):
        self.rehearse("prowlarr", "lscr.io/linuxserver/prowlarr:2.6.5.5623-ls165@sha256:"
                      "b3b00047ed20f6ce2b16780145cb6a0acb51c9e28ea6aa6f5dcd33c7034f1797",
                      9696, "v1", 44, 44)

    def test_radarr(self):
        self.rehearse("radarr", "lscr.io/linuxserver/radarr:6.4.4.10685-ls324@sha256:"
                      "41fdc1672209c2ef31c5260015ec8b96e3c75513e60a667eb052e1ff54b4cfa9",
                      7878, "v3", 242, 243)


if __name__ == "__main__":
    unittest.main(verbosity=2, failfast=True)
