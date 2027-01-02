"""Bind the compatibility assembly and three Alpine updates to the factory image."""

import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path


BASE = "ghcr.io/pennydreadful/bookshelf@sha256:fd6183d0eacf1cac6ce3a0c8ff2b0d5af9ddf2101141f6c86c928a136c9b2d95"
ASSEMBLY = "app/readarr/bin/Readarr.Core.dll"
GENERATED = {"etc/hostname", "etc/hosts", "etc/resolv.conf"}
DATABASE = "lib/apk/db/installed"
PACKAGES = {"brotli-libs": "1.1.1-r0", "libcrypto3": "3.3.7-r2", "libssl3": "3.3.7-r2"}
# SHA-256 of the library payloads from the Alpine 3.21 main x86_64 APKs.
LIBRARIES = {
    "usr/lib/libbrotlicommon.so.1.1.1": "41a0bce011a30a87cf0cb4cb0982eee29f82513d2be189656fdfca2ac12b1266",
    "usr/lib/libbrotlidec.so.1.1.1": "cba9e39a29faac1f86cd1cee9216a92da2889e19cd9fd4e1178906eb67f15b14",
    "usr/lib/libbrotlienc.so.1.1.1": "f3ee4d0fc0cd6daa238b576bba1d010a34ae7daa44b2f1c9eb4f127efc53bc41",
    "usr/lib/engines-3/afalg.so": "365a61d3987d63eba971e9536d0c4fb112c638915a79f0a39ece89ba0d83e284",
    "usr/lib/engines-3/capi.so": "b52c985eceaaed9c2d7abb2c990697a16692d17c5d853eaab1d7a98e0c7440aa",
    "usr/lib/engines-3/loader_attic.so": "f6f027d76b0e71e736fff2047ce9cf046c0b9202e41235035bebd88a3b7602e8",
    "usr/lib/engines-3/padlock.so": "a69874047ff981656deb0bae60b39dde03f7e1a5cd0f589e418b7f6e7f12e6e7",
    "usr/lib/libcrypto.so.3": "8fcd92643f8ab0f9b697854ddb499fa386775fc878677c6bde73c53292affd5d",
    "usr/lib/ossl-modules/legacy.so": "499d2581ca59723523a9f1d499612268dd83b4436031743aaada16c380dfed7a",
    "usr/lib/libssl.so.3": "06f404e940a5baaf86df4ecec140947fc727bb08cafe0de9f9a503eb5aa9b3c3",
}


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def apk_scripts(stream):
    # apk rewrites this archive; compare the hooks, not tar order or timestamps.
    scripts = []
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            if not member.isfile():
                raise RuntimeError(f"Unexpected APK script entry: {member.name}")
            digest = hashlib.file_digest(archive.extractfile(member), "sha256").hexdigest()
            scripts.append((member.name, member.mode, member.uid, member.gid, digest))
    return sorted(scripts)


def inventory(image):
    container = docker("create", "--network", "none", image)
    try:
        process = subprocess.Popen(["docker", "export", container], stdout=subprocess.PIPE)
        try:
            files, packages = {}, {}
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                for member in archive:
                    name = member.name.removeprefix("./").rstrip("/")
                    if name in GENERATED:
                        continue
                    digest = None
                    if member.isfile():
                        stream = archive.extractfile(member)
                        if name == "lib/apk/db/scripts.tar":
                            digest = apk_scripts(stream)
                        elif name == DATABASE:
                            data = stream.read()
                            digest = hashlib.sha256(data).hexdigest()
                            for record in data.decode().strip().split("\n\n"):
                                fields = dict(line.split(":", 1) for line in record.splitlines())
                                packages[fields["P"]] = fields["V"]
                        else:
                            digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    files[name] = (
                        member.type.decode("ascii"), member.mode,
                        member.uid, member.gid, member.linkname, digest,
                    )
            if process.wait():
                raise RuntimeError("Docker filesystem export failed")
            return files, packages
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    finally:
        docker("rm", "-v", container)


def verify_files(original, candidate, assembly_digest):
    expected = original.copy()
    for name, digest in LIBRARIES.items():
        source = name
        if name.startswith("usr/lib/libbrotli"):
            source = name.removesuffix("1.1.1") + "1.1.0"
            del expected[source]
            link = name.removesuffix(".1.1")
            expected[link] = (*original[link][:4], Path(name).name, None)
        expected[name] = (*original[source][:-1], digest)
    expected[ASSEMBLY] = (*original[ASSEMBLY][:-1], assembly_digest)
    for name in (DATABASE, "etc/apk/world"):
        expected[name] = (*original[name][:-1], candidate[name][-1])
    changes = sorted(name for name in expected.keys() | candidate.keys()
                     if expected.get(name) != candidate.get(name))
    if changes:
        raise RuntimeError(f"Unexpected filesystem changes: {changes}")


def main():
    image = sys.argv[1]
    original_config = json.loads(docker("image", "inspect", BASE))[0]["Config"]
    candidate_config = json.loads(docker("image", "inspect", image))[0]["Config"]
    original_config.pop("Labels", None)
    candidate_config.pop("Labels", None)
    if original_config != candidate_config:
        raise RuntimeError("Candidate changes runtime configuration")
    original, factory_packages = inventory(BASE)
    candidate, packages = inventory(image)
    if not PACKAGES.keys() <= factory_packages.keys() or packages != factory_packages | PACKAGES:
        raise RuntimeError("Candidate does not match the exact Alpine package update")
    expected = hashlib.sha256(Path(__file__).with_name("Readarr.Core.dll").read_bytes()).hexdigest()
    if expected == original[ASSEMBLY][-1]:
        raise RuntimeError("Missing qBittorrent compatibility patch")
    verify_files(original, candidate, expected)
    print(json.dumps({
        "factory": BASE,
        "verified_entries": len(original),
        "replacement_assembly": ASSEMBLY,
        "assembly_sha256": expected,
        "runtime_packages": PACKAGES,
        "verified_library_payloads": len(LIBRARIES),
        "runtime_configuration_preserved": True,
        "all_other_files_including_trust_stores_preserved": True,
    }, indent=2))


if __name__ == "__main__":
    main()
