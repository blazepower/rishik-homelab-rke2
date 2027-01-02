"""Build a local amd64 Seerr image archive without running npm or publishing."""

import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import urllib.request


RECIPE = json.loads(Path(__file__).with_name("image.json").read_text())
REPOSITORY, DIGEST = RECIPE["declared_imageID"].split("@")
VERSION = "7.1.2"
INTEGRITY = "8BPK2r+sKWC8sDinRwLwrFMq2lXTBBwzYYEB9LiCznfMurOi4FOvQflq3XOLGG+HPdMSVpe+k/s96+AtDEOgPg=="
TARGETS = {
    "usr/local/lib/node_modules/npm/node_modules/cross-spawn": 0,
    "app/node_modules/.pnpm/cross-spawn@7.0.6/node_modules/cross-spawn": 1000,
}


def write_layer(archive, destination):
    if hashlib.sha512(archive).digest() != base64.b64decode(INTEGRITY):
        raise ValueError("cross-spawn npm tarball integrity mismatch")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as source, \
            tarfile.open(destination, "w", format=tarfile.USTAR_FORMAT) as layer:
        metadata = json.load(source.extractfile("package/package.json"))
        if (metadata["name"], metadata["version"]) != ("cross-spawn", VERSION):
            raise ValueError("Unexpected cross-spawn release")
        # Merge files in place: preserve pnpm consumer symlinks and npm's nested which@2.
        for member in source:
            if not member.isfile() or not member.name.startswith("package/") or ".." in member.name.split("/"):
                raise ValueError(f"Unexpected npm archive entry: {member.name}")
            for target, owner in TARGETS.items():
                entry = tarfile.TarInfo(target + "/" + member.name.removeprefix("package/"))
                entry.uid = entry.gid = owner
                entry.size = member.size
                layer.addfile(entry, source.extractfile(member))


def build(output):
    with tempfile.TemporaryDirectory() as scratch:
        layer = Path(scratch) / "cross-spawn.tar"
        url = f"https://registry.npmjs.org/cross-spawn/-/cross-spawn-{VERSION}.tgz"
        with urllib.request.urlopen(url, timeout=30) as response:
            write_layer(response.read(), layer)
        subprocess.run([
            "crane", "mutate", RECIPE["factory_amd64"], "--append", str(layer),
            "--label", "org.opencontainers.image.source=https://github.com/blazepower/rishik-homelab-rke2",
            "--label", "org.opencontainers.image.version=" + RECIPE["tag"],
            "--tag", REPOSITORY + ":" + RECIPE["tag"], "--output", str(output),
        ], check=True)
    subprocess.run(["crane", "validate", "--tarball", str(output)], check=True)
    digest = subprocess.check_output(["crane", "digest", "--tarball", str(output)], text=True).strip()
    if digest != DIGEST:
        raise ValueError(f"Unexpected Seerr image digest: {digest}")
    print(RECIPE["declared_imageID"])


if __name__ == "__main__":
    build(Path(sys.argv[1]))
