"""Controller-only encrypted recovery preparation; never drains or reboots."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import time
import types


SCOPE = "827d37baf8b54f73a6ca2fdaf3045f06"
ROOT = Path("/var/lib/node-maintenance-controller") / SCOPE
PUBLIC = Path("/var/lib/node-maintenance-controller-public") / SCOPE
RECOVERY = Path("/mnt/homelab-recovery")
PREPARE = Path("/var/lib/node-maintenance-apparmor/4a8c46b3fc384a248efd054d37122998/repair.prepare.py")
PREPARE_SHA = "927f0ca3fece91f70908f59266dbdfa1bbf111e88389dc553448551eedfc2dd1"
HOST_SHA = "133e333cb2faee65a520c1805eb75135294002d9bd988c2d5175843f14b1c94d"
ETCD_VERSION = "v3.6.14"
ETCD_ARCHIVE_SHA = "ffe840ff9295808e88cce2794a18a5ac87f12a5203c8314d0bf6aa119b41bac5"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def protected(path, mode):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and meta.st_nlink == 1
            and stat.S_IMODE(meta.st_mode) == mode, "Protected recovery artifact changed")
    return meta


def module(path, expected, name):
    data = protected_bytes(path)
    require(hashlib.sha256(data).hexdigest() == expected, "Immutable recovery helper changed")
    value = types.ModuleType(name)
    value.__file__ = str(path)
    # Execute the descriptor-bound verified bytes, never reopen code by pathname.
    exec(compile(data, str(path), "exec"), value.__dict__)
    return value


def protected_bytes(path):
    for parent in path.absolute().parents:
        meta = parent.lstat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
                and not stat.S_IMODE(meta.st_mode) & 0o022,
                "Protected recovery source ancestor changed")
    before = protected(path, 0o444)
    require(before.st_size <= 4 * 1024 * 1024, "Oversized protected recovery source")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as incoming:
        require(same_inode(before, os.fstat(incoming.fileno())), "Protected recovery source inode changed")
        data = incoming.read(4 * 1024 * 1024 + 1)
        after = protected(path, 0o444)
        require(same_inode(before, after) and before.st_mtime_ns == after.st_mtime_ns
                and before.st_ctime_ns == after.st_ctime_ns and before.st_size == len(data),
                "Protected recovery source changed while reading")
    return data


def stream_digest(stream):
    value = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        value.update(block)
    return value.hexdigest()


def same_inode(first, second):
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def copy_cipher(source, destination, expected):
    require(source.suffix == destination.suffix == ".gpg", "Only verified ciphertext may go off-node")
    source_meta = protected(source, 0o600)
    require(digest(source) == expected, "Verified ciphertext changed before copying")
    parent = destination.parent.lstat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0
            and stat.S_IMODE(parent.st_mode) == 0o700, "Private ciphertext destination changed")
    directory_fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(same_inode(parent, os.fstat(directory_fd)), "Private ciphertext directory inode changed")
        with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as incoming:
            require(same_inode(source_meta, os.fstat(incoming.fileno()))
                    and same_inode(source_meta, protected(source, 0o600)), "Ciphertext source inode changed")
            fd = os.open(destination.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory_fd)
            with os.fdopen(fd, "wb") as outgoing:
                os.fchmod(outgoing.fileno(), 0o600)
                created = os.fstat(outgoing.fileno())
                shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
                outgoing.flush()
                os.fsync(outgoing.fileno())
                require(same_inode(created, protected(destination, 0o600)),
                        "Foreign ciphertext destination inode; never adopt")
        require(digest(destination) == expected == digest(source), "Off-node ciphertext verification failed")
        require(same_inode(source_meta, protected(source, 0o600))
                and same_inode(created, protected(destination, 0o600)), "Verified ciphertext inode changed")
        require(same_inode(parent, destination.parent.lstat()), "Private ciphertext directory inode changed")
        os.fsync(directory_fd)
        final_source = protected(source, 0o600)
        final_destination = protected(destination, 0o600)
        require(same_inode(source_meta, final_source) and same_inode(created, final_destination)
                and source_meta.st_mtime_ns == final_source.st_mtime_ns
                and source_meta.st_ctime_ns == final_source.st_ctime_ns,
                "Ciphertext copy metadata changed before publication")
        return {"source": final_source, "destination": final_destination}
    finally:
        os.close(directory_fd)


class Recovery:
    def __init__(self):
        require(os.geteuid() == 0 and socket.gethostname() == "rishik-controller"
                and Path(__file__) == ROOT / "recovery.py", "Only the new controller root recovery scope")
        root_meta = ROOT.lstat()
        require(stat.S_ISDIR(root_meta.st_mode) and root_meta.st_uid == 0
                and stat.S_IMODE(root_meta.st_mode) == 0o700, "Private recovery root changed before loading code")
        self.r = module(PREPARE, PREPARE_SHA, "accepted_controller_recovery_identity")
        self.h = module(ROOT / "host.py", HOST_SHA, "accepted_recovery_pure_helpers")
        self.contract = json.loads(protected_bytes(ROOT / "contract.json"))
        require(self.contract["scope_id"] == SCOPE
                and self.contract["source_hashes"]["recovery.py"] == digest(Path(__file__)),
                "Current recovery contract/source changed")
        bootstrap_path = ROOT / "bundle/.github/scripts/controller-maintenance-bootstrap.py"
        self.b = module(bootstrap_path, self.contract["source_hashes"][
            "bundle/.github/scripts/controller-maintenance-bootstrap.py"], "accepted_controller_source_guards")
        self.identity()

    def identity(self):
        self.r.identity()
        protected(Path(__file__), 0o444)
        meta = ROOT.lstat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
                and stat.S_IMODE(meta.st_mode) == 0o700, "Private controller recovery scope changed")
        require(self.r.sha(self.r.regular(self.r.TARGET, 0o644)) == self.r.SOURCE
                and self.r.sha(self.r.loaded()) == self.r.NEW,
                "Controller enforced persistent repair changed")
        require(self.h.recovery_directory(str(RECOVERY)) == RECOVERY, "Protected off-node recovery mount changed")
        self.b.validate_install(ROOT, self.b.sha(self.b.canonical(self.contract)), time.time(),
                                self.b.token_metadata())
        if os.path.lexists(ROOT / "gnupg"):
            meta = (ROOT / "gnupg").lstat()
            require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
                    and stat.S_IMODE(meta.st_mode) == 0o700, "Private GPG directory changed")
        for directory in (PUBLIC.parent, PUBLIC):
            meta = directory.lstat()
            require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
                    and stat.S_IMODE(meta.st_mode) == 0o755, "Public recovery metadata directory changed")

    def publish(self, name, details):
        current_token = self.b.token_metadata()
        self.b.validate_token_confirmation(self.contract, current_token, time.time())
        value = {"scope_id": SCOPE, "node": self.r.NODE, "boot_id": self.r.BOOT,
                 "native_uid": os.geteuid(), "captured_epoch": time.time(),
                 "source_sha256": digest(Path(__file__)), "prepare_helper_sha256": PREPARE_SHA,
                 "host_helper_sha256": HOST_SHA, "host_disruption_started": False,
                 "restore_exercise_performed": False,
                 "token_confirmation": self.contract["token_confirmation"],
                 "token_metadata": current_token,
                 "token_confirmation_provenance": "operator-reported-private-exact-source-match",
                 "agent_read_token_content": False, **details}
        data = (json.dumps(value, sort_keys=True) + "\n").encode()
        bindings = {}
        if name == "backup-verified.json":
            bindings = {
                "source_snapshot_stat": Path(details["snapshot_path"]),
                "local_ciphertext_stat": ROOT / "snapshot.gpg",
                "off_node_ciphertext_stat": Path(details["off_node_path"]),
            }
            for field, path in bindings.items():
                require(details[field] == self.b.file_binding(protected(path, 0o600)),
                        "Verified backup inode/metadata changed before publication")
        self.r.write_new(PUBLIC / name, data, 0o444)
        for field, path in bindings.items():
            require(details[field] == self.b.file_binding(protected(path, 0o600)),
                    "Verified backup inode/metadata changed through publication")
        print(json.dumps({"receipt": str(PUBLIC / name), "sha256": hashlib.sha256(data).hexdigest()}), flush=True)

    def prepare(self):
        require(not os.path.lexists(PUBLIC / "ready.json"), "Never overwrite recovery preparation")
        require(Path("/usr/bin/gpg").is_file(), "Private-terminal GPG dependency is unavailable")
        archive, tool = ROOT / "etcd.tar.gz", ROOT / "etcdutl"
        home = ROOT / "gnupg"
        require(not any(os.path.lexists(path) for path in
                        (ROOT / "prepare-intent.json", archive, tool, home)),
                "Never adopt/replay uncertain recovery preparation residue")
        self.r.write_new(ROOT / "prepare-intent.json", json.dumps({
            "scope_id": SCOPE, "archive_sha256": ETCD_ARCHIVE_SHA,
            "source_sha256": digest(Path(__file__)), "started_epoch": time.time(),
            "snapshot_created": False, "lifecycle_started": False}).encode(), 0o600)
        url = "https://github.com/etcd-io/etcd/releases/download/" + ETCD_VERSION
        url += "/etcd-" + ETCD_VERSION + "-linux-amd64.tar.gz"
        self.h.download(url, ETCD_ARCHIVE_SHA, archive)
        archive.chmod(0o400)
        protected(archive, 0o400)
        require(digest(archive) == ETCD_ARCHIVE_SHA, "Pinned etcd tool archive changed")
        self.h.extract_file(archive, "etcd-" + ETCD_VERSION + "-linux-amd64/etcdutl", tool)
        tool.chmod(0o555)
        protected(tool, 0o555)
        version = self.h.command([str(tool), "version"])
        require("etcdutl version: 3.6.14" in version.splitlines(), "Native backup-tool version mismatch")
        home.mkdir(mode=0o700)
        metadata = home.lstat()
        require(stat.S_ISDIR(metadata.st_mode) and metadata.st_uid == 0
                and stat.S_IMODE(metadata.st_mode) == 0o700, "Private GPG directory changed")
        self.identity()
        self.publish("ready.json", {"etcd_version": ETCD_VERSION, "archive_sha256": ETCD_ARCHIVE_SHA,
                                    "tool_sha256": digest(tool), "snapshot_created": False,
                                    "encrypted_backup_verified": False, "private_passphrase_required": True})

    def backup(self):
        require(os.isatty(0), "Private passphrase entry requires the existing visible controller terminal")
        ready = json.loads(self.r.regular(PUBLIC / "ready.json", 0o444))
        protected(ROOT / "etcdutl", 0o555)
        require(ready["scope_id"] == SCOPE and ready["source_sha256"] == digest(Path(__file__))
                and ready["node"] == self.r.NODE and ready["boot_id"] == self.r.BOOT
                and ready["native_uid"] == 0 and ready["prepare_helper_sha256"] == PREPARE_SHA
                and ready["host_helper_sha256"] == HOST_SHA
                and ready["tool_sha256"] == digest(ROOT / "etcdutl")
                and ready["snapshot_created"] is False, "Recovery preparation changed")
        require(not os.path.lexists(ROOT / "snapshot-intent.json")
                and not os.path.lexists(ROOT / "snapshot.gpg")
                and not os.path.lexists(PUBLIC / "backup-verified.json"), "Never replay an issued backup attempt")
        self.identity()
        prefix = "controller-protected-" + SCOPE
        started = time.time()
        self.r.write_new(ROOT / "snapshot-intent.json",
                         json.dumps({"scope_id": SCOPE, "prefix": prefix, "started_epoch": started}).encode(), 0o600)
        self.h.command(["/usr/local/bin/rke2", "etcd-snapshot", "save", "--name", prefix,
                        "--etcd-s3=false", "--etcd-snapshot-compress=false"])
        directory = Path("/var/lib/rancher/rke2/server/db/snapshots")
        candidates = list(directory.glob(prefix + "-*"))
        require(len(candidates) == 1, "Fresh snapshot identity is ambiguous; never adopt another snapshot")
        snapshot = candidates[0]
        snapshot_meta = protected(snapshot, 0o600)
        require(snapshot.stat().st_mtime >= started - 2, "Snapshot predates this issued attempt")
        checksum = self.h.validate_snapshot(snapshot)
        status = json.loads(self.h.command(["unshare", "--net", "--", str(ROOT / "etcdutl"),
                                           "snapshot", "status", str(snapshot), "--write-out=json"]))
        require(status.get("revision", 0) > 0 and status.get("totalKey", 0) > 0,
                "Native populated snapshot validation failed")
        environment = {**os.environ, "GPG_TTY": os.ttyname(0)}
        cipher = ROOT / "snapshot.gpg"
        print("Enter and confirm the backup passphrase privately in this terminal; keep it outside the cluster.",
              flush=True)
        fd = os.open(cipher, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o600)
            cipher_meta = os.fstat(output.fileno())
            encrypted = subprocess.run(["/usr/bin/gpg", "--homedir", str(ROOT / "gnupg"),
                                        "--pinentry-mode", "loopback", "--no-symkey-cache",
                                        "--symmetric", "--cipher-algo", "AES256", "--output", "-",
                                        str(snapshot)], env=environment, stdout=output)
            output.flush()
            os.fsync(output.fileno())
            require(same_inode(cipher_meta, protected(cipher, 0o600)),
                    "Foreign encrypted snapshot inode; retain residue and stop")
            cipher_meta = os.fstat(output.fileno())
        require(encrypted.returncode == 0, "Snapshot encryption failed; no off-node plaintext copy or reboot")
        protected(cipher, 0o600)
        require(same_inode(snapshot_meta, protected(snapshot, 0o600))
                and snapshot_meta.st_mtime_ns == snapshot.lstat().st_mtime_ns
                and snapshot_meta.st_ctime_ns == snapshot.lstat().st_ctime_ns,
                "Snapshot source inode/metadata changed during encryption")
        cipher_sha = digest(cipher)
        print("Re-enter the passphrase privately for streaming verification; no plaintext file is extracted.",
              flush=True)
        with subprocess.Popen(["/usr/bin/gpg", "--homedir", str(ROOT / "gnupg"),
                               "--pinentry-mode", "loopback", "--no-symkey-cache",
                               "--decrypt", str(cipher)], stdout=subprocess.PIPE, env=environment) as decrypt:
            decrypted_checksum = stream_digest(decrypt.stdout)
            decrypt.stdout.close()
            result = decrypt.wait()
        require(result == 0 and decrypted_checksum == checksum == self.h.validate_snapshot(snapshot),
                "Decryption/source comparison failed; retain artifacts and do not reboot")
        require(same_inode(snapshot_meta, protected(snapshot, 0o600))
                and same_inode(cipher_meta, protected(cipher, 0o600))
                and cipher_meta.st_mtime_ns == cipher.lstat().st_mtime_ns
                and cipher_meta.st_ctime_ns == cipher.lstat().st_ctime_ns
                and cipher_sha == digest(cipher),
                "Verified snapshot/ciphertext inode changed; never adopt")
        self.identity()
        destination_directory = RECOVERY / ("controller-" + SCOPE)
        destination_directory.mkdir(mode=0o700)
        metadata = destination_directory.lstat()
        require(stat.S_ISDIR(metadata.st_mode) and metadata.st_uid == 0
                and stat.S_IMODE(metadata.st_mode) == 0o700, "New recovery destination is not private")
        destination = destination_directory / "snapshot.gpg"
        copied = copy_cipher(cipher, destination, cipher_sha)
        require(self.b.file_binding(snapshot_meta) == self.b.file_binding(protected(snapshot, 0o600))
                and self.b.file_binding(cipher_meta) == self.b.file_binding(copied["source"])
                and same_inode(copied["destination"], protected(destination, 0o600)),
                "Held snapshot/ciphertext inode changed before publication")
        self.identity()
        self.publish("backup-verified.json", {"snapshot_created_epoch": started,
                                             "snapshot_path": str(snapshot), "snapshot_sha256": checksum,
                                             "native_revision": status["revision"], "native_keys": status["totalKey"],
                                             "ciphertext_sha256": cipher_sha, "ciphertext_size": cipher.stat().st_size,
                                             "off_node_path": str(destination), "off_node_verified": True,
                                             "source_snapshot_stat": self.b.file_binding(snapshot_meta),
                                             "local_ciphertext_stat": self.b.file_binding(copied["source"]),
                                             "off_node_ciphertext_stat": self.b.file_binding(copied["destination"]),
                                             "encrypted_backup_verified": True, "stream_decryption_compared": True,
                                             "off_node_plaintext_copied": False, "server_token_exported": False})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "backup"))
    args = parser.parse_args()
    getattr(Recovery(), args.operation)()
