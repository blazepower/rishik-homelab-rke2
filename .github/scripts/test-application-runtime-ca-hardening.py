"""Calibre-specific overlay tests; Linux additionally requires isolated Docker."""
from collections import Counter
import datetime
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import time
import unittest
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import yaml

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "apps/calibre-web"
RELEASE = yaml.safe_load((APP / "helmrelease.yaml").read_text())
VALUES = RELEASE["spec"]["values"]
CHART_VERSION = RELEASE["spec"]["chart"]["spec"]["version"]
spec = importlib.util.spec_from_file_location("calibre_certifi_guard", APP / "harden-certifi.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class CalibreWiringTests(unittest.TestCase):
    def test_policy_matches_canonical_keys_independent_of_line_endings(self):
        canonical = json.loads((ROOT / ".github/security/emudhra-2026.json").read_text())
        self.assertEqual(guard.policy(APP / "blocked-spkis.sha256"),
                         {item["sha256"].lower() for item in canonical["blocked_spkis"]})

    def test_same_pinned_image_and_original_vendor_startup_are_preserved(self):
        controller = VALUES["controllers"]["calibre-web"]
        image = controller["containers"]["app"]["image"]
        for group in ("initContainers", "containers"):
            for container in controller[group].values():
                self.assertEqual(container["image"], image)
        self.assertNotIn("command", controller["containers"]["app"])
        self.assertNotIn("args", controller["containers"]["app"])
        self.assertEqual(image["tag"],
                         "v5.0.0@sha256:96b653d693a644ef3d6daae5705b363df7db859ba0cc9c486467ee0c96262dec")
        self.assertEqual(controller["initContainers"]["harden-certifi"]["command"],
                         ["python3", "-B", "/ca-hardening/harden-certifi.py"])
        self.assertTrue(controller["initContainers"]["harden-certifi"]
                        ["securityContext"]["readOnlyRootFilesystem"])

    def test_entire_package_not_just_bundle_is_mounted_read_only(self):
        overlay = VALUES["persistence"]["certifi-overlay"]
        self.assertEqual(overlay["type"], "emptyDir")
        self.assertEqual(overlay["advancedMounts"]["calibre-web"]["app"], [{
            "path": guard.PACKAGE.as_posix(), "subPath": "certifi", "readOnly": True,
        }, {
            "path": "/etc/ssl/certs", "subPath": "system-certs", "readOnly": True,
        }, {
            "path": guard.PIP_PACKAGE.as_posix(), "subPath": "pip-certifi", "readOnly": True,
        }])
        self.assertEqual(overlay["advancedMounts"]["calibre-web"]["harden-certifi"],
                         [{"path": "/ca-output"}])
        for name in ("config", "library", "acquisition"):
            self.assertNotIn("globalMounts", VALUES["persistence"][name])
            self.assertNotIn("harden-certifi",
                             VALUES["persistence"][name]["advancedMounts"]["calibre-web"])

    def test_hashed_policy_config_changes_roll_the_template_reference(self):
        rendered = list(yaml.safe_load_all(subprocess.check_output(
            ["kubectl", "kustomize", str(APP)], text=True, timeout=60,
        )))
        release = next(doc for doc in rendered if doc["kind"] == "HelmRelease")
        config = next(doc for doc in rendered if doc["kind"] == "ConfigMap"
                      and doc["metadata"]["name"].startswith("calibre-web-ca-hardening-"))
        self.assertEqual(release["spec"]["values"]["persistence"]["ca-hardening"]["name"],
                         config["metadata"]["name"])
        self.assertEqual(set(config["data"]), {"harden-certifi.py", "blocked-spkis.sha256"})

    def test_exact_chart_preserves_bootstrap_order_and_isolates_guard_from_user_volumes(self):
        chart = os.environ.get("APPLICATION_CA_CHART", "oci://ghcr.io/bjw-s-labs/helm/app-template")
        rendered = subprocess.run(
            ["helm", "template", "calibre-web", chart, "--version", CHART_VERSION,
             "--namespace", "media", "--values", "-"],
            input=yaml.safe_dump(VALUES), text=True, capture_output=True, timeout=120,
        )
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        deployment = next(doc for doc in yaml.safe_load_all(rendered.stdout)
                          if doc and doc["kind"] == "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        nas_volumes = [volume for volume in pod["volumes"]
                       if volume.get("persistentVolumeClaim", {}).get("claimName") == "media-root"]
        self.assertEqual(nas_volumes, [{
            "name": "acquisition",
            "persistentVolumeClaim": {"claimName": "media-root", "readOnly": True},
        }])
        bootstrap = pod["initContainers"][0]
        stage = next(container for container in pod["containers"]
                     if container["name"] == "stage-books")
        for container, path, subpath in (
            (bootstrap, "/legacy-library", "books/calibre-library"),
            (stage, "/source/books", "books"),
        ):
            self.assertEqual(next(mount for mount in container["volumeMounts"]
                                  if mount["name"] == "acquisition"), {
                "name": "acquisition", "mountPath": path,
                "subPath": subpath, "readOnly": True,
            })
        self.assertEqual(pod["securityContext"]["fsGroup"], 1000)
        self.assertEqual(pod["securityContext"]["fsGroupChangePolicy"], "OnRootMismatch")
        self.assertEqual([container["name"] for container in pod["initContainers"]],
                         ["bootstrap-library", "configure-ingest", "harden-certifi"])
        initializer = pod["initContainers"][2]
        self.assertEqual({mount["name"] for mount in initializer["volumeMounts"]},
                         {"ca-hardening", "certifi-overlay"})
        app = pod["containers"][0]
        self.assertNotIn("command", app)
        self.assertNotIn("args", app)
        env = {item["name"]: item.get("value") for item in app["env"]}
        self.assertEqual(env["CWA_WEB_WORKERS"], "1")
        self.assertEqual(env["CWA_WATCH_MODE"], "poll")
        mounts = {mount["name"]: mount for mount in app["volumeMounts"]}
        self.assertEqual(env["CWA_LIBRARY_DIR"], mounts["library"]["mountPath"])
        self.assertEqual(env["CWA_INGEST_DIR"], mounts["ingest"]["mountPath"])
        self.assertEqual(mounts["ingest"]["subPath"], "queue")
        mount = next(mount for mount in app["volumeMounts"] if mount["name"] == "certifi-overlay")
        self.assertEqual(mount, {"mountPath": guard.PACKAGE.as_posix(), "name": "certifi-overlay",
                                 "readOnly": True, "subPath": "certifi"})


class CalibreFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.certs = []
        for _ in range(12):
            key = ec.generate_private_key(ec.SECP256R1())
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Public negative fixture")])
            cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                    .public_key(key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc))
                    .not_valid_after(datetime.datetime(2035, 1, 1, tzinfo=datetime.timezone.utc))
                    .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                    .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                    .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
                    .sign(key, hashes.SHA256()))
            cls.certs.append(cert.public_bytes(serialization.Encoding.PEM))
        cls.denied = {guard.certificates(cls.certs[0])[0][1]}

    def setUp(self):
        self.base = ROOT / ("fleet-application-ca-test-" + uuid.uuid4().hex)
        self.base.mkdir()
        self.addCleanup(shutil.rmtree, self.base)
        self.source = self.base / "package"
        self.source.mkdir()
        self.output = self.base / "output"
        self.output.mkdir()
        self.files = {"cacert.pem": b"".join(self.certs), "__init__.py": b"", "__main__.py": b"",
                      "core.py": b"", "py.typed": b""}
        for name, data in self.files.items():
            (self.source / name).write_bytes(data)
        self.expected = {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()}

    def test_exact_spki_removal_preserves_every_other_certificate_and_module(self):
        counts = guard.build_overlay(self.source, self.output, self.denied, self.expected)
        self.assertEqual(counts, {"before": 12, "after": 11, "removed": 1})
        output = self.output / "certifi"
        self.assertEqual(guard.PEM.findall((output / "cacert.pem").read_bytes()), [
            pem.rstrip() for pem in self.certs[1:]
        ])
        for name in ("__init__.py", "__main__.py", "core.py", "py.typed"):
            self.assertEqual((output / name).read_bytes(), self.files[name])
        native = ssl.create_default_context(cafile=str(output / "cacert.pem"))
        self.assertEqual(len(native.get_ca_certs()), 11)
        self.assertEqual(guard.build_overlay(self.source, self.output, self.denied, self.expected), counts)

    def test_policy_crlf_is_accepted_but_missing_partial_duplicate_or_bad_policy_is_not(self):
        path = self.base / "policy"
        lines = [next(iter(self.denied)).upper()] + [f"{n:064X}" for n in range(10)]
        path.write_bytes(("\r\n".join(lines) + "\r\n").encode())
        self.assertEqual(len(guard.policy(path)), 11)
        for text in ("", "bad\n", "\n".join(lines[:10]), "\n".join([lines[0]] * 11)):
            path.write_text(text)
            with self.assertRaises(ValueError):
                guard.policy(path)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            guard.policy(path)

    def test_malformed_empty_and_unexpected_package_inputs_fail_before_output(self):
        for content in (b"", b"-----BEGIN CERTIFICATE-----\nbad\n", b"-----END CERTIFICATE-----"):
            with self.assertRaises(ValueError):
                guard.sanitize(content, self.denied)
        (self.source / "core.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            guard.build_overlay(self.source, self.output, self.denied, self.expected)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_certificate_only_bundle_cannot_shrink_to_an_empty_trust_store(self):
        with self.assertRaises(ValueError):
            guard.sanitize(self.certs[0], self.denied)

    def test_system_bundle_and_hashed_fallback_remove_denied_key_without_hash_gaps(self):
        source = self.base / "system"
        source.mkdir()
        bundle = b"".join(self.certs)
        (source / "ca-certificates.crt").write_bytes(bundle)
        for index, content in enumerate(self.certs):
            (source / f"1234abcd.{index}").write_bytes(content)
        expected = hashlib.sha256(bundle).hexdigest()
        counts = guard.build_system_overlay(source, self.output, self.denied, expected)
        self.assertEqual(counts["removed"], 1)
        hardened = self.output / "system-certs"
        self.assertEqual((hardened / "1234abcd.0").read_bytes(), self.certs[1])
        self.assertTrue((hardened / "1234abcd.10").exists())
        self.assertFalse((hardened / "1234abcd.11").exists())
        for path in hardened.iterdir():
            self.assertTrue(all(spki not in self.denied for _, spki, _ in
                                guard.certificates(path.read_bytes())))

    def test_guard_process_exits_nonzero_before_startup_when_policy_is_missing(self):
        script = self.base / "harden-certifi.py"
        shutil.copyfile(APP / "harden-certifi.py", script)
        result = subprocess.run([sys.executable, "-B", str(script)], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 78)
        self.assertIn(b"refusing application startup", result.stderr)
        self.assertIn(b"FileNotFoundError", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_native_openssl_rejects_removed_root_and_keeps_unaffected_root(self):
        openssl = os.environ.get("APPLICATION_CA_OPENSSL") or shutil.which("openssl")
        if not openssl:
            self.skipTest("OpenSSL executable unavailable; native check also required in vendor Docker test")
        clean, _ = guard.sanitize(b"".join(self.certs), self.denied)
        (self.base / "clean.pem").write_bytes(clean)
        for index, expected in ((0, False), (1, True)):
            cert = self.base / "root.pem"
            cert.write_bytes(self.certs[index])
            result = subprocess.run([openssl, "verify", "-no-CApath", "-no-CAstore",
                                     "-CAfile", str(self.base / "clean.pem"), str(cert)],
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode == 0, expected, result.stderr.decode(errors="replace"))


@unittest.skipUnless(sys.platform.startswith("linux"), "Exact-image startup tests require isolated Linux/Docker")
class CalibreVendorDockerTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("docker"):
            self.fail("Linux Docker test requires Docker; do not treat this as runtime clearance")
        self.base = ROOT / ("fleet-application-ca-docker-test-" + uuid.uuid4().hex)
        self.base.mkdir()
        self.addCleanup(shutil.rmtree, self.base)
        self.names = []
        self.addCleanup(self.cleanup_containers)
        image = VALUES["controllers"]["calibre-web"]["containers"]["app"]["image"]
        self.image = image["repository"] + ":" + image["tag"]
        self.docker("pull", "--platform=linux/amd64", self.image, timeout=300)

    def cleanup_containers(self):
        for name in self.names:
            subprocess.run(["docker", "rm", "--force", "--volumes", name], capture_output=True, timeout=45)

    def docker(self, *args, timeout=60):
        result = subprocess.run(["docker", *args], capture_output=True, timeout=timeout)
        self.assertEqual(result.returncode, 0, "isolated Docker operation failed: " + " ".join(args[:2]))
        return result.stdout

    def create(self, options, command=(), image=None):
        name = "calibre-ca-test-" + uuid.uuid4().hex[:12]
        self.names.append(name)
        self.docker("create", "--name", name, "--platform=linux/amd64", "--network=none",
                    *options, image or self.image, *command)
        return name

    def copy_v4_fixture(self, path):
        # Read the public CA bundle or SQL schema; never boot the old image.
        image = ("docker.io/crocodilestick/calibre-web-automated:"
                 "v4.0.8@sha256:5e00373854247750cc3e4479b492ae09293ff5e06ed10177f226634d97888679")
        self.docker("pull", "--platform=linux/amd64", image, timeout=300)
        legacy = self.create([], image=image)
        self.docker("cp", f"{legacy}:{path}", str(self.base / path.name))

    def test_upgrade_preserves_accounts_and_canonical_ingest(self):
        self.copy_v4_fixture(Path("/app/calibre-web-automated/scripts/cwa_schema.sql"))
        init = self.create([
            "--entrypoint=python3", "--read-only", "--user=1000:1000", "--cap-drop=ALL",
            "--tmpfs=/tmp:mode=1777", "--volume", str(self.base) + ":/fixtures:ro",
            "--volume", str(APP / "configure-ingest.py") + ":/configure-ingest.py:ro",
        ], ["-B", "-c", r"""
from contextlib import closing
from pathlib import Path
import runpy, shutil, sqlite3
app = Path('/app/calibre-web-automated')
config, library, bridge = (Path('/tmp') / d for d in ('config', 'library', 'bridge'))
for path in (config, library, bridge):
    path.mkdir()
shutil.copyfile(app / 'empty_library/metadata.db', library / 'metadata.db')
original = (library / 'metadata.db').read_bytes()
with closing(sqlite3.connect(config / 'app.db')) as db:
    db.executescript('''
        CREATE TABLE user(id INTEGER PRIMARY KEY, auto_send_enabled INTEGER);
        INSERT INTO user VALUES (17, 1), (42, 0);
        CREATE TABLE settings(config_calibre_dir TEXT, config_calibre_split INTEGER, config_embed_metadata INTEGER);
        INSERT INTO settings VALUES ('/calibre-library', 0, 0);
    ''')
with closing(sqlite3.connect(config / 'cwa.db')) as db:
    db.executescript(Path('/fixtures/cwa_schema.sql').read_text())
    db.execute('INSERT INTO cwa_settings (kindle_epub_fixer_aggressive, ingest_timeout_minutes) VALUES (1, 23)')
    db.commit()
configure = runpy.run_path('/configure-ingest.py')['configure']
for _ in range(2):
    configure(config, library, bridge, app / 'scripts')
    with closing(sqlite3.connect(config / 'cwa.db')) as db:
        assert db.execute('''SELECT auto_convert, kindle_epub_fixer, auto_metadata_enforcement,
            auto_ingest_automerge, hold_new_books, cwa_update_notifications, ingest_timeout_minutes
            FROM cwa_settings''').fetchall() == [(0, 0, 0, 'new_record', 0, 0, 23)]
    with closing(sqlite3.connect(config / 'app.db')) as db:
        assert db.execute('SELECT * FROM user ORDER BY id').fetchall() == [(17, 0), (42, 0)]
        assert db.execute('SELECT * FROM settings').fetchall() == [('/calibre-library', 0, 0)]
    assert (library / 'metadata.db').read_bytes() == original
    assert (bridge / 'queue').is_dir() and (bridge / 'state').is_dir()
print('migration verified')
"""])
        self.assertIn(b"migration verified", self.docker("start", "--attach", init))

    def test_pinned_full_vendor_init_cannot_restore_certifi_and_native_rejects_bad_root(self):
        expected_startup = guard.VENDOR_STARTUP_HASHES
        self.assertEqual(json.loads(self.docker("image", "inspect", "--format={{json .Config.Entrypoint}}",
                                                self.image)), ["/usr/local/bin/cwa-entrypoint"])
        self.assertIsNone(json.loads(self.docker("image", "inspect", "--format={{json .Config.Cmd}}",
                                                self.image)))
        baseline_probe = (
            "import certifi,base64,json,hashlib,pathlib;"
            "print(json.dumps({'bundle':base64.b64encode(pathlib.Path(certifi.where()).read_bytes()).decode(),"
            "'startup':{p:hashlib.sha256(pathlib.Path('/'+p).read_bytes()).hexdigest() for p in "
            + repr(list(expected_startup)) + "}}))"
        )
        baseline = self.create(["--entrypoint=python3"], [
            "-B", "-c", baseline_probe,
        ])
        baseline_result = json.loads(self.docker("start", "--attach", baseline))
        self.assertEqual(baseline_result["startup"], expected_startup)
        original = base64.b64decode(baseline_result["bundle"])
        before = guard.certificates(original)
        denied = guard.policy(APP / "blocked-spkis.sha256")
        clean, counts = guard.sanitize(original, denied)
        self.assertEqual(counts, {"before": 113, "after": 113, "removed": 0})
        self.copy_v4_fixture(Path("/lsiopy/lib/python3.13/site-packages/certifi/cacert.pem"))
        legacy = guard.certificates((self.base / "cacert.pem").read_bytes())
        (self.base / "denied.pem").write_bytes(next(pem for pem, spki, _ in legacy if spki in denied))
        (self.base / "allowed.pem").write_bytes(next(pem for pem, spki, _ in before if spki not in denied))
        output = self.base / "output"
        output.mkdir(mode=0o777)
        output.chmod(0o777)
        initializer = self.create([
            "--entrypoint=/bin/sh", "--read-only", "--user=1000:1000", "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--volume", str(APP) + ":/ca-hardening:ro",
            "--volume", str(output) + ":/ca-output",
        ], ["-c", (
            "python3 -B /ca-hardening/harden-certifi.py; result=$?; "
            # Allow the host runner to remove files owned by the image's UID.
            "for dir in certifi pip-certifi system-certs; do "
            'if [ -d "/ca-output/$dir" ]; then chmod 0777 "/ca-output/$dir"; fi; done; '
            'exit "$result"'
        )])
        self.docker("start", "--attach", initializer)
        self.assertEqual((output / "certifi/cacert.pem").read_bytes(), clean)
        self.assertEqual(Counter(row[2] for row in guard.certificates(clean)),
                         Counter(der for _, spki, der in before if spki not in denied))
        app_env = VALUES["controllers"]["calibre-web"]["containers"]["app"]["env"]
        main = self.create([
            "--cap-drop=ALL", "--cap-add=CHOWN", "--cap-add=SETUID", "--cap-add=SETGID",
            "--cap-add=DAC_OVERRIDE",
            "--cap-add=FOWNER",
            "--memory=1g", "--env=PUID=1000", "--env=PGID=1000",
            *(f"--env={item['name']}={item['value']}" for item in app_env if "value" in item),
            "--volume", str(output / "certifi") + ":" + str(guard.PACKAGE) + ":ro",
            "--volume", str(output / "pip-certifi") + ":" + str(guard.PIP_PACKAGE) + ":ro",
            "--volume", str(output / "system-certs") + ":/etc/ssl/certs:ro",
            "--volume", str(self.base) + ":/public-fixtures:ro",
        ])
        self.docker("start", main)
        ready = False
        for _ in range(60):
            probe = subprocess.run(["docker", "exec", main, "python3", "-B", "-c",
                                    "import socket;socket.create_connection(('127.0.0.1',8083),1).close()"],
                                   capture_output=True, timeout=10)
            if probe.returncode == 0:
                ready = True
                break
            time.sleep(1)
        self.assertTrue(ready, "vendor supervisor did not reach Calibre service readiness")
        pip_bundle = self.docker("exec", main, "/usr/local/bin/python3", "-B", "-c",
                                 "from pip._vendor import certifi; "
                                 "assert certifi.__version__ == '2026.10.19'; print(certifi.where())")
        self.assertEqual(pip_bundle.decode().strip(), str(guard.PIP_PACKAGE / "cacert.pem"))
        probe = r"""
import certifi,requests,ssl,hashlib,errno,sys
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
blocked=BLOCKED
assert version('brotli')=='1.2.1' and version('pillow')=='13.0.0'
assert certifi.__version__=='2026.11.20'
assert find_spec('selenium') is None
# The audited amd64 kepubify binary was rebuilt with Go 1.27.5.
assert hashlib.sha256(Path('/usr/bin/kepubify').read_bytes()).hexdigest() == (
    '8809df77bfb1732de99f6e1a386d27f01806e8b871b4dca095a97c72631046d5')
assert certifi.where()=='/lsiopy/lib/python3.13/site-packages/certifi/cacert.pem'
assert requests.certs.where()==certifi.where()
contexts=[ssl.create_default_context()]
contexts += [ssl.create_default_context(cafile=path) for path in (certifi.where(),sys.argv[1])]
for ctx in contexts:
 for der in ctx.get_ca_certs(binary_form=True):
  c=x509.load_der_x509_certificate(der)
  assert hashlib.sha256(c.public_key().public_bytes(Encoding.DER,PublicFormat.SubjectPublicKeyInfo)).hexdigest() not in blocked
try:
 Path(certifi.where()).write_bytes(b'forbidden')
 raise AssertionError('read-only package was writable')
except OSError as error:
 assert error.errno==errno.EROFS, 'write failed for a reason other than read-only enforcement'
try:
 Path(certifi.__file__).parent.rename(Path(certifi.__file__).parent.with_name('certifi-moved'))
 raise AssertionError('mounted package could be replaced by pip')
except OSError as error:
 assert error.errno in (errno.EROFS,errno.EBUSY), 'rename did not prove mount replacement protection'
print('direct certifi/requests and pip native contexts clear; package replacement blocked')
""".replace("BLOCKED", repr(sorted(denied)))
        self.docker("exec", main, "python3", "-B", "-c", probe, pip_bundle.decode().strip())
        for fixture, allowed in (("denied.pem", False), ("allowed.pem", True)):
            result = subprocess.run([
                "docker", "exec", main, "openssl", "verify", "-no-CApath", "-no-CAstore",
                "-CAfile", str(guard.PACKAGE / "cacert.pem"), "/public-fixtures/" + fixture,
            ], capture_output=True, timeout=20)
            self.assertEqual(result.returncode == 0, allowed)
        native_default = subprocess.run([
            "docker", "exec", main, "openssl", "verify", "-no-CAstore", "/public-fixtures/denied.pem",
        ], capture_output=True, timeout=20)
        self.assertNotEqual(native_default.returncode, 0)
        self.docker("exec", main, "openssl", "verify", "-no-CApath", "-no-CAstore",
                    "-CAfile", "/public-fixtures/denied.pem", "/public-fixtures/denied.pem")

    def test_invalid_policy_init_fails_without_an_overlay_or_application_start(self):
        scripts = self.base / "scripts"
        scripts.mkdir()
        shutil.copyfile(APP / "harden-certifi.py", scripts / "harden-certifi.py")
        (scripts / "blocked-spkis.sha256").write_text("bad\n")
        output = self.base / "output"
        output.mkdir(mode=0o777)
        output.chmod(0o777)
        initializer = self.create([
            "--entrypoint=python3", "--read-only", "--cap-drop=ALL", "--user=1000:1000",
            "--volume", str(scripts) + ":/ca-hardening:ro", "--volume", str(output) + ":/ca-output",
        ], ["-B", "/ca-hardening/harden-certifi.py"])
        subprocess.run(["docker", "start", "--attach", initializer], capture_output=True, timeout=60)
        state = json.loads(self.docker("inspect", "--format={{json .State}}", initializer))
        self.assertEqual(state["ExitCode"], 78)
        self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
