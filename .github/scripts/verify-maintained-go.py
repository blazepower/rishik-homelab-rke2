"""Build and exercise the actual same-version derivative, never production."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "apps" / "_shared" / "maintained-go"


def run(*args, check=True):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if check and result.returncode:
        raise RuntimeError(f"{args[:4]} failed ({result.returncode}):\n{result.stdout[-64000:]}")
    return result


def docker(*args, **kwargs):
    return run("docker", *args, **kwargs)


def http(container, path, payload=None):
    code = (
        "import urllib.request,json; "
        f"u=urllib.request.Request('http://127.0.0.1:9999{path}',"
        f"data={repr(json.dumps(payload).encode()) if payload is not None else 'None'},"
        "headers={'Content-Type':'application/json'}); "
        "print(urllib.request.urlopen(u,timeout=5).read().decode())"
    )
    return docker("exec", container, "python3", "-c", code).stdout


def wait_http(container):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            return http(container, "/")
        except RuntimeError:
            if docker("inspect", "-f", "{{.State.Running}}", container).stdout.strip() != "true":
                break
            time.sleep(2)
    raise RuntimeError("Native startup failed:\n" + docker("logs", container).stdout[-12000:])


def select_amd64_digest(manifest, published_digest):
    assert manifest["schemaVersion"] == 2, "Unexpected published manifest schema"
    if "manifests" not in manifest:
        assert manifest["mediaType"] in (
            "application/vnd.oci.image.manifest.v1+json",
            "application/vnd.docker.distribution.manifest.v2+json",
        ), "Unexpected published manifest type"
        return published_digest
    candidates = [
        child["digest"] for child in manifest["manifests"]
        if child.get("platform", {}).get("os") == "linux"
        and child.get("platform", {}).get("architecture") == "amd64"
    ]
    assert len(candidates) == 1, "Published index must identify exactly one linux/amd64 image"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", candidates[0]), "Invalid platform manifest digest"
    return candidates[0]


def runtime_identity(image):
    identity = {key: image[key] for key in ("Architecture", "Os", "Created", "Config", "RootFS")}
    assert identity["Architecture"] == "amd64" and identity["Os"] == "linux"
    assert isinstance(identity["Config"], dict) and identity["Config"]
    assert identity["RootFS"]["Type"] == "layers" and identity["RootFS"]["Layers"]
    assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", layer) for layer in identity["RootFS"]["Layers"])
    return identity


def validate_security_proof(app, source, info, patch):
    security = app["security"]
    assert source["security"] == security, "Undeclared security overlay"
    assert hashlib.sha256(patch).hexdigest() == security["patch"]["sha256"]
    assert source["module_sha256"] == security["patch"]["module_sha256"]
    assert source["advisory_binary_sha256"] == source["binary_sha256"]
    for name, version in security["modules"].items():
        assert re.search(r"^\s+dep\s+" + re.escape(name) + r"\s+" + re.escape(version) + r"(?:\s|$)",
                         info, re.MULTILINE), (name, "Actual ELF dependency differs")
    for mode in ("source", "binary"):
        scan = source["advisory_scans"][mode]
        assert scan["config"]["scanner_version"] == security["govulncheck"]
        assert scan["config"]["scanner_name"] == "govulncheck"
        assert scan["config"]["db"] == "https://vuln.go.dev" and scan["config"]["db_last_modified"]
        assert scan["config"]["scan_mode"] == mode and scan["config"]["scan_level"] == "symbol"
        assert scan["symbol_or_package_wide_findings"] == 0


def proof_binary(image, app, scratch, builder, compiler):
    container = docker("create", image).stdout.strip()
    try:
        docker("cp", container + ":" + app["binary"], str(scratch / "application.elf"))
        docker("cp", container + ":/usr/share/maintained-go/source.json", str(scratch / "source.json"))
        info = docker(
            "run", "--rm", "--network", "none", "--mount",
            f"type=bind,src={scratch},dst=/proof,readonly", builder,
            "go", "version", "-m", "/proof/application.elf",
        ).stdout
        assert re.search(r"application\.elf: " + re.escape(compiler) + r"\b", info), info
        source = json.loads((scratch / "source.json").read_text())
        assert source["revision"] == app["revision"]
        assert source["binary_sha256"] == hashlib.sha256((scratch / "application.elf").read_bytes()).hexdigest()
        assert "CGO_ENABLED=" + ("1" if source["app"] == "stash" else "0") in info
        if source["app"] == "stash":
            assert "vcs.revision=" + app["revision"] in info
            assert "-buildmode=pie" in info
            assert "-tags=sqlite_stat4,sqlite_math_functions,sqlite_omit_load_extension,osusergo,netgo" in info
        if app.get("security"):
            docker("cp", container + ":/usr/share/maintained-go/security.patch", str(scratch / "security-proof.patch"))
            validate_security_proof(app, source, info, (scratch / "security-proof.patch").read_bytes())
        return {"sha256": source["binary_sha256"], "actual_elf_buildinfo": info, "source": source}
    finally:
        docker("rm", container)
        (scratch / "application.elf").unlink(missing_ok=True)


def export_image(image_id, binary_sha256, identity, path):
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", image_id), "Expected an accepted local image ID"
    assert re.fullmatch(r"[0-9a-f]{64}", binary_sha256), "Expected an accepted ELF hash"
    assert not path.exists(), "Retain the existing image archive instead of overwriting it"
    docker("image", "save", "--output", str(path), image_id)
    with tarfile.open(path, "r:") as archive:
        manifest = json.load(archive.extractfile("manifest.json"))
        assert len(manifest) == 1, "Expected exactly the accepted image"
        config_bytes = archive.extractfile(manifest[0]["Config"]).read()
        config = json.loads(config_bytes)
        archived_identity = runtime_identity({
            "Architecture": config["architecture"], "Os": config["os"],
            "Created": config["created"], "Config": config["config"],
            "RootFS": {"Type": config["rootfs"]["type"], "Layers": config["rootfs"]["diff_ids"]},
        })
        assert archived_identity == identity, "Saved runtime identity differs from the accepted image"
        assert len(manifest[0]["Layers"]) == len(identity["RootFS"]["Layers"]), "Saved layers missing"
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"file": path.name, "format": "docker-archive", "sha256": digest,
            "bytes": path.stat().st_size, "image_id": image_id,
            "binary_sha256": binary_sha256,
            "config_sha256": hashlib.sha256(config_bytes).hexdigest(),
            "state": "saved_and_identity_verified"}


def apk_inventory(image, scratch, name):
    container = docker("create", image).stdout.strip()
    path = scratch / (name + "-installed.apkdb")
    try:
        docker("cp", container + ":/lib/apk/db/installed", str(path))
        packages = {}
        for block in path.read_text().split("\n\n"):
            fields = dict(line.split(":", 1) for line in block.splitlines() if ":" in line)
            if "P" in fields:
                assert fields["P"] not in packages, "Duplicate installed APK"
                packages[fields["P"]] = {"version": fields["V"], "architecture": fields["A"]}
        assert packages, "Installed APK inventory missing"
        return packages
    finally:
        docker("rm", container)


def native_openvpn(image, expected_version):
    version = docker("run", "--rm", "--network", "none", "--cap-drop", "ALL",
                     "--entrypoint", "/usr/sbin/openvpn", image, "--version").stdout.strip()
    assert re.match(r"OpenVPN " + re.escape(expected_version) + r"\s", version), version
    return {"version": version.splitlines()[0],
            "scope": "Actual packaged executable, network-none and no capabilities; not VPN connectivity acceptance."}


def native_gluetun(image, app):
    health = docker("run", "--rm", "--network", "none", image, "healthcheck", check=False)
    assert health.returncode != 0 and "http://127.0.0.1:9999" in health.stdout and "connection refused" in health.stdout, health.stdout
    startup = docker("run", "--rm", "--network", "none", "--cap-drop", "ALL",
                     "-e", "VPN_SERVICE_PROVIDER=invalid-synthetic-provider", image, check=False)
    assert startup.returncode != 0
    assert app["version"] in startup.stdout and app["commit_label"] in startup.stdout, startup.stdout
    assert "error" in startup.stdout.lower(), startup.stdout
    return {"native_startup_exit": startup.returncode, "native_startup": startup.stdout,
            "healthcheck_exit": health.returncode, "healthcheck": health.stdout,
            "scope": "Network-none, no capabilities, no VPN credentials. Native startup stops at missing default route; native healthcheck reports connection refused. Not VPN connectivity or provider-validation clearance."}


def native_stash(image, app, expected_version, scratch, baseline=False):
    version = docker("run", "--rm", "--network", "none", image, "stash", "--version").stdout.strip()
    assert version == expected_version and app["version"] in version, (version, expected_version)
    config = scratch / ("vendor-synthetic" if baseline else "synthetic")
    config.mkdir(exist_ok=True)
    (config / "config.yml").write_text(
        "host: 127.0.0.1\nport: 9999\ndatabase: /proof/stash-go.sqlite\n"
        "generated: /proof/generated\nmetadata: /proof/metadata\ncache: /proof/cache\n"
        "stash: []\n"
    )
    name = "maintained-stash-baseline" if baseline else "maintained-stash-proof"
    docker("run", "-d", "--name", name, "--network", "none",
           "--mount", f"type=bind,src={config},dst=/proof",
           "-e", "STASH_CONFIG_FILE=/proof/config.yml", image)
    try:
        ui = wait_http(name)
        assert "<html" in ui.lower() and "<script" in ui.lower(), ui[:300]
        asset_paths = re.findall(r'(?:src|href)="([^"]+\.(?:js|css))"', ui)
        assert asset_paths, "Original UI assets missing"
        assets = {}
        with zipfile.ZipFile(scratch / "stash-ui.zip") as archive:
            for asset in asset_paths:
                path = asset.lstrip("./")
                code = (
                    "import urllib.request,hashlib,gzip; "
                    f"r=urllib.request.urlopen('http://127.0.0.1:9999/{path}'); b=r.read(); "
                    "b=gzip.decompress(b) if r.headers.get('Content-Encoding')=='gzip' else b; "
                    "print(hashlib.sha256(b).hexdigest())"
                )
                actual = docker("exec", name, "python3", "-c", code).stdout.strip()
                expected = (archive.read(path) if path in archive.namelist()
                            else gzip.decompress(archive.read(path + ".gz")))
                assert actual == hashlib.sha256(expected).hexdigest(), path
                assets[path] = actual
        created = json.loads(http(name, "/graphql", {"query": 'mutation { tagCreate(input:{name:"synthetic compiler proof"}) { id name } }'}))
        assert not created.get("errors"), created
        tag = created["data"]["tagCreate"]
        found = json.loads(http(name, "/graphql", {"query": f'query {{ findTag(id:"{tag["id"]}") {{ id name }} }}'}))
        assert found["data"]["findTag"] == tag, found
        # Restart only this disposable container to prove the synthetic DB persists.
        docker("restart", name)
        wait_http(name)
        persisted = json.loads(http(name, "/graphql", {"query": f'query {{ findTag(id:"{tag["id"]}") {{ id name }} }}'}))
        assert persisted["data"]["findTag"] == tag, persisted
        ffmpeg = docker("exec", name, "ffmpeg", "-version").stdout.splitlines()[0]
        logs = docker("logs", name).stdout
        assert "v0.31.1" in logs
        return {"version": version, "ui_sha256": hashlib.sha256(ui.encode()).hexdigest(),
                "locked_ui_assets": assets, "synthetic_tag": tag,
                "synthetic_db_reopen": True, "ffmpeg": ffmpeg,
                "scope": "Actual native UI, locked vendor assets, synthetic SQLite write/read/reopen, no production data or external network."}
    finally:
        docker("rm", "-f", name)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True, choices=["gluetun", "stash"])
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    lock = json.loads((BUILD / "sources.json").read_text())
    app = lock["applications"][args.app]
    assert ("compiler" in app) == ("builder" in app), "Compiler/builder overrides must be paired"
    compiler = app.get("compiler", lock["compiler"])
    builder = app.get("builder", lock["builder"])
    scratch = ROOT / ".maintained-go" / args.app
    scratch.mkdir(parents=True, exist_ok=False)
    report = {"app": args.app, "head": run("git", "rev-parse", "HEAD").stdout.strip(),
              "workflow_head": os.environ.get("GITHUB_SHA"),
              "vendor": app["vendor"], "source_revision": app["revision"],
              "compiler": compiler, "builder": builder,
              "generator": lock["generator"], "published": False,
              "publication_stage": "native_or_build_incomplete"}
    output = ROOT / ("maintained-go-" + args.app + "-evidence.json")
    tag = "ghcr.io/blazepower/maintained-" + args.app + ":" + report["head"]
    try:
        docker("pull", app["vendor"])
        original = json.loads(docker("image", "inspect", app["vendor"]).stdout)[0]
        run("git", "clone", "--quiet", "--no-checkout", app["repository"], str(scratch / "upstream"))
        run("git", "-C", str(scratch / "upstream"), "checkout", "--quiet", app["revision"])
        settings = {**app, "app": args.app, "compiler": compiler, "builder": builder,
                    "generator": lock["generator"]}
        expected_version = None
        if args.app == "stash":
            expected_version = docker("run", "--rm", "--network", "none", app["vendor"], "stash", "--version").stdout.strip()
            match = re.search(r"v0\.31\.1 \(([^)]+)\) - (Official|Unofficial) Build - (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", expected_version)
            assert match, expected_version
            settings.update(githash=match[1], official_build=str(match[2] == "Official").lower(), build_date=match[3])
            with urllib.request.urlopen(app["ui_url"], timeout=120) as response:
                (scratch / "stash-ui.zip").write_bytes(response.read())
            assert hashlib.sha256((scratch / "stash-ui.zip").read_bytes()).hexdigest() == app["ui_sha256"]
            dest = scratch / "upstream" / "ui" / "v2.5" / "build"
            dest.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(scratch / "stash-ui.zip") as archive:
                for member in archive.infolist():
                    assert not member.filename.startswith("/") and ".." not in Path(member.filename).parts
                archive.extractall(dest)
        (scratch / "settings.json").write_text(json.dumps(settings))
        shutil.copyfile(BUILD / "build.py", scratch / "build.py")
        shutil.copyfile(BUILD / "generate.py", scratch / "generate.py")
        security = app.get("security")
        packages = security["runtime_packages"] if security else {}
        if security:
            filename = security["patch"]["file"]
            assert Path(filename).name == filename
            shutil.copyfile(BUILD / filename, scratch / "security.patch")
        else:
            (scratch / "security.patch").write_bytes(b"")
        for name, version in packages.items():
            assert re.fullmatch(r"[a-z0-9][a-z0-9+_.-]*", name)
            assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+_.~:-]*", version)
        docker("build", "--platform", "linux/amd64", "--progress", "plain",
               "--build-arg", "BUILDER=" + builder, "--build-arg", "VENDOR=" + app["vendor"],
               "--build-arg", "GENERATOR=" + lock["generator"],
               "--build-arg", "RUNTIME_PACKAGES=" + " ".join(name + "=" + version for name, version in packages.items()),
               "--build-arg", "BINARY=" + app["binary"], "-f", str(BUILD / "Dockerfile"),
               "-t", tag, str(scratch))
        actual = json.loads(docker("image", "inspect", tag).stdout)[0]
        for key in ("Entrypoint", "Cmd", "User", "WorkingDir", "Env", "ExposedPorts", "Healthcheck"):
            assert actual["Config"].get(key) == original["Config"].get(key), key
        inherited = original["RootFS"]["Layers"]
        assert actual["RootFS"]["Layers"][:len(inherited)] == inherited, "Vendor auxiliary filesystem was replaced"
        report["image_id"] = actual["Id"]
        report["accepted_runtime_identity"] = runtime_identity(actual)
        report["vendor_layers_preserved"] = len(inherited)
        report["binary"] = proof_binary(tag, app, scratch, builder, compiler)
        if packages:
            before = apk_inventory(app["vendor"], scratch, "vendor")
            after = apk_inventory(tag, scratch, "actual")
            assert before.keys() == after.keys(), "Undeclared runtime package addition/removal"
            for name in before:
                expected = {**before[name], "version": packages[name]} if name in packages else before[name]
                assert after[name] == expected, (name, "Undeclared runtime package change")
            assert set(packages) <= after.keys(), "Declared runtime package absent"
            report["runtime_package_overlay"] = {
                name: {"before": before[name], "after": after[name]} for name in packages
            }
            if "openvpn" in packages:
                report["openvpn_native"] = native_openvpn(tag, packages["openvpn"].split("-r", 1)[0])
        if args.app == "stash":
            report["vendor_native"] = native_stash(app["vendor"], app, expected_version, scratch, baseline=True)
            report["native"] = native_stash(tag, app, expected_version, scratch)
            for key in ("version", "ui_sha256", "locked_ui_assets", "ffmpeg"):
                assert report["native"][key] == report["vendor_native"][key], key
        else:
            report["vendor_native"] = native_gluetun(app["vendor"], app)
            report["native"] = native_gluetun(tag, app)
            for key in ("native_startup_exit", "healthcheck_exit"):
                assert report["native"][key] == report["vendor_native"][key], key
            archive = ROOT / "maintained-go-gluetun-image.tar"
            report["publication_stage"] = "native_accepted_archive_pending"
            report["image_archive"] = {"file": archive.name, "state": "save_pending",
                                       "image_id": report["image_id"],
                                       "binary_sha256": report["binary"]["sha256"]}
            report["image_archive"].update(export_image(
                report["image_id"], report["binary"]["sha256"],
                report["accepted_runtime_identity"], archive,
            ))
        if args.publish:
            report["publication_stage"] = "native_accepted_push_pending"
            result = docker("push", tag).stdout
            digest = re.search(r"digest: (sha256:[0-9a-f]{64})", result)
            assert digest, result
            published = tag.split(":")[0] + "@" + digest[1]
            manifest = json.loads(docker("buildx", "imagetools", "inspect", "--raw", published).stdout)
            amd64 = select_amd64_digest(manifest, digest[1])
            immutable = tag.split(":")[0] + "@" + amd64
            report.update(publication_stage="pushed_pull_verification_pending",
                          pushed_image=published, selected_runtime_image=immutable)
            docker("pull", immutable)
            pulled = json.loads(docker("image", "inspect", immutable).stdout)[0]
            report["pulled_image_id"] = pulled["Id"]
            report["pulled_runtime_identity"] = runtime_identity(pulled)
            assert report["pulled_runtime_identity"] == report["accepted_runtime_identity"], \
                "Published runtime config/platform/creation/filesystem differs from the accepted local artifact"
            registry_proof = proof_binary(immutable, app, scratch, builder, compiler)
            assert registry_proof["sha256"] == report["binary"]["sha256"]
            report.update(published=True, image=immutable, published_image=published, amd64_digest=amd64,
                          publication_stage="accepted")
        else:
            report["publication_stage"] = "native_accepted_publication_not_requested"
        report["limitations"] = "Compiler/public source, declared security overlays where present, and bounded native behavior only; advisory DB timestamp and remaining module-only matches are retained. Not universal TLS, runtime exploitability, whole-rootfs or forensic clearance. Existing GitOps CA guards remain required."
        output.write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
    finally:
        output.write_text(json.dumps(report, indent=2))
        shutil.rmtree(scratch)


if __name__ == "__main__":
    main()
