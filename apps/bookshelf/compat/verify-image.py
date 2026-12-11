"""Verify that the compatibility image changes only the intended managed assembly."""

import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path


BASE = "ghcr.io/pennydreadful/bookshelf@sha256:fd6183d0eacf1cac6ce3a0c8ff2b0d5af9ddf2101141f6c86c928a136c9b2d95"
ASSEMBLY = "app/readarr/bin/Readarr.Core.dll"
GENERATED = {"etc/hostname", "etc/hosts", "etc/resolv.conf"}


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def inventory(image):
    container = docker("create", "--network", "none", image)
    try:
        process = subprocess.Popen(["docker", "export", container], stdout=subprocess.PIPE)
        try:
            files = {}
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                for member in archive:
                    name = member.name.removeprefix("./").rstrip("/")
                    if name in GENERATED:
                        continue
                    digest = None
                    if member.isfile():
                        stream = archive.extractfile(member)
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    files[name] = (
                        member.type.decode("ascii"), member.mode,
                        member.uid, member.gid, member.linkname, digest,
                    )
            if process.wait():
                raise RuntimeError("Docker filesystem export failed")
            return files
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    finally:
        docker("rm", "-v", container)


def main():
    image = sys.argv[1]
    original_config = json.loads(docker("image", "inspect", BASE))[0]["Config"]
    candidate_config = json.loads(docker("image", "inspect", image))[0]["Config"]
    original_config.pop("Labels", None)
    candidate_config.pop("Labels", None)
    if original_config != candidate_config:
        raise RuntimeError("Candidate changes runtime configuration")
    original = inventory(BASE)
    candidate = inventory(image)
    if original.keys() != candidate.keys():
        raise RuntimeError("Candidate adds or removes filesystem entries")
    changes = [name for name in original if original[name] != candidate[name]]
    if changes != [ASSEMBLY]:
        raise RuntimeError(f"Unexpected filesystem changes: {changes}")
    expected = hashlib.sha256(Path(__file__).with_name("Readarr.Core.dll").read_bytes()).hexdigest()
    if candidate[ASSEMBLY][-1] != expected:
        raise RuntimeError("Published assembly does not match the tested build")
    print(json.dumps({
        "factory": BASE,
        "verified_entries": len(original),
        "only_changed_file": ASSEMBLY,
        "assembly_sha256": expected,
        "runtime_configuration_preserved": True,
        "all_other_files_including_trust_stores_preserved": True,
    }, indent=2))


if __name__ == "__main__":
    main()
