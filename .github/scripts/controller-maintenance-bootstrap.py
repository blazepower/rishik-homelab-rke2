"""Allowlisted controller source packaging and inert, exclusive root installation.

Package/manifest are local source operations. Install/validate require a separately
accepted, root-protected Linux stage and the original controller boot. Verified
lifecycle source supplies shared v6 contract guards and read-only preflight;
neither operation provisions units, performs backup, or reboots.
Interrupted installations retain their intent and residue and are never replayed.

Protocol: package --repository REPO --output PACKAGE.tar produces a reproducible
19-member bundle plus its source manifest; manifest prints fresh hashes only.
The operator supplies the complete immutable contract and independent current
Linux-root acceptance. launcher prints an isolated Python argv that checks stage
ownership, inode, boot and digest BEFORE compiling the staged bootstrap. Append
install --package ... --package-sha256 ... --contract ... --contract-sha256 ...
--bootstrap-sha256 ... --source-root ... to that argv. The source root is the
separate protected staged alias/bundle tree, not the live scope. Install creates private source directories
and an empty public recovery-metadata scope, not units or lifecycle grants.
The v6 contract additionally binds both immutable six-cleanup witnesses; it retains
the exact completed Kindle retirement and both earlier immutable dormant-engine
boolean witnesses and unchanged failed predecessor. Native install runs the same
constructor-free read-only storage/host preflight as lifecycle registration
before creating source files.
"""

import argparse
import ast
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import socket
import stat
import sys
import tarfile
import time
import types


SCOPE = "c7e151209a4748e88ade6b557265eeed"
NODE = "rishik-controller"
ROOT = Path("/var/lib/node-maintenance-controller") / SCOPE
PUBLIC = Path("/var/lib/node-maintenance-controller-public") / SCOPE
OLD_BOOT = "565fa086-99fe-45f7-9236-fc96a644625d"
KERNEL = "7.0.0-44-generic"
VERSION = "v1.35.10+rke2r1"
HOST_SHA = "133e333cb2faee65a520c1805eb75135294002d9bd988c2d5175843f14b1c94d"
BOOTS = {NODE: OLD_BOOT, "rishik-worker1": "e9a3b130-7a54-4845-be4d-ddffdeb02107",
         "rishik-worker2": "bb2d94a0-d285-485a-b304-89c79bb0ef17"}
CLUSTER_UID = "b6ace272-fff0-4274-b200-0a020d0e36b9"
NODE_UIDS = {NODE: "dd1bf124-9146-4330-b7e5-86f15ee41792",
             "rishik-worker1": "dba9660e-b1f8-44a3-ae5f-833479f03064",
             "rishik-worker2": "5391e216-beb1-4e27-927e-916777703edb"}
WORKER_FILES = (
    ".github/scripts/node-maintenance.py",
    ".github/scripts/node-maintenance-cold.py",
    ".github/scripts/node-maintenance-host.py",
    ".github/scripts/node-maintenance-peer.py",
    "node-config/maintenance/policy.json",
    "apps/_shared/http-addon-owned/source.json",
    ".github/scripts/test-node-maintenance.py",
    ".github/scripts/test-node-maintenance-cold.py",
    ".github/scripts/node-maintenance-cancel-unstarted.py",
    ".github/scripts/test-node-maintenance-cancel-unstarted.py",
    ".github/scripts/node-maintenance-peer-terminal-cleanup.py",
    ".github/scripts/test-node-maintenance-peer-terminal-cleanup.py",
)
SOURCE_FILES = WORKER_FILES + (
    ".github/scripts/controller-maintenance.py",
    ".github/scripts/test-controller-maintenance.py",
    ".github/scripts/controller-encrypted-recovery.py",
    ".github/scripts/test-controller-encrypted-recovery.py",
    ".github/scripts/controller-maintenance-bootstrap.py",
    ".github/scripts/test-controller-maintenance-bootstrap.py",
    "node-config/rke2/90-disable-ingress-nginx.yaml",
)
ALIASES = {"controller.py": ".github/scripts/controller-maintenance.py",
           "recovery.py": ".github/scripts/controller-encrypted-recovery.py",
           "host.py": ".github/scripts/node-maintenance-host.py"}
MANIFEST_NAME = "source-manifest.json"
MAX_FILE = 4 * 1024 * 1024
MAX_PACKAGE = 16 * 1024 * 1024
PLAN_FIELDS = {
    "created_epoch", "cluster_uid", "policy_sha256", "runner_sha256", "host_sha256",
    "action", "release", "worker2_only", "controller_only", "outage_budget",
    "nodes", "bindings", "kubectl", "quarantine", "blockers", "reviewed_csi_sockets",
    "reviewed_plex_downtime", "impact",
}
CONTRACT_FIELDS = {
    "schema", "scope_id", "node", "old_boot_id", "expected_kernel", "cluster_uid",
    "node_bindings", "plan", "plan_sha256", "source_hashes", "token_confirmation",
    "authorization", "native_acceptance", "historical_frozen_sha",
    "storage_continuity", "predecessor",
}
STAT_FIELDS = {"dev", "ino", "size", "mtime_ns", "ctime_ns", "uid", "mode"}
STAGE_LOADER = r"""
import hashlib, os, pathlib, platform, socket, stat, sys
def check(condition, message):
    if not condition:
        raise RuntimeError(message)
check(os.name == "posix" and platform.system() == "Linux" and os.geteuid() == 0
      and socket.gethostname() == "rishik-controller", "Exact native root controller required")
check(pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip()
      == "565fa086-99fe-45f7-9236-fc96a644625d"
      and platform.release() == "7.0.0-38-generic", "Original controller boot/kernel changed")
path = pathlib.Path(sys.argv[1])
expected = sys.argv[2]
check(path.is_absolute() and len(expected) == 64 and all(c in "0123456789abcdef" for c in expected),
      "Invalid protected bootstrap binding")
for parent in path.parents:
    meta = parent.lstat()
    check(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not stat.S_IMODE(meta.st_mode) & 0o022,
          "Unprotected/symlink bootstrap ancestor")
check(stat.S_IMODE(path.parent.lstat().st_mode) == 0o700, "Private bootstrap stage required")
before = path.lstat()
check(stat.S_ISREG(before.st_mode) and before.st_uid == 0 and before.st_nlink == 1
      and stat.S_IMODE(before.st_mode) == 0o444 and before.st_size <= 4 * 1024 * 1024,
      "Protected bootstrap source changed")
def binding(meta):
    return (meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns, meta.st_mode, meta.st_uid)
with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source:
    check(binding(before) == binding(os.fstat(source.fileno())), "Bootstrap inode changed")
    data = source.read(4 * 1024 * 1024 + 1)
    check(binding(before) == binding(os.fstat(source.fileno())) == binding(path.lstat())
          and hashlib.sha256(data).hexdigest() == expected, "Bootstrap bytes/inode binding changed")
sys.dont_write_bytecode = True
sys.argv = [str(path)] + sys.argv[3:]
exec(compile(data, str(path), "exec"), {"__name__": "__main__", "__file__": str(path)})
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def hex_sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def json_value(data):
    return json.loads(data, object_pairs_hook=object_pairs,
                      parse_constant=lambda _: require(False, "Non-finite JSON value"))


def safe_name(name):
    require(isinstance(name, str) and "\\" not in name and "\x00" not in name
            and not name.startswith("/") and ":" not in name,
            "Unsafe source path")
    parts = name.split("/")
    require(all(part not in ("", ".", "..") for part in parts)
            and str(PurePosixPath(name)) == name, "Unsafe source path")
    return name


def refuse_credentials(value):
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = key.lower().replace("-", "_")
            require(lowered not in {
                "password", "passphrase", "private_key", "client_key_data",
                "client_certificate_data", "certificate_authority_data", "kubeconfig",
                "encrypteddata", "stringdata", "secret", "secrets", "token",
                "server_token", "bearer_token", "credentials", "environment",
                "credential", "client_secret", "access_token", "auth_token",
                "secret_key", "api_key", "data", "env", "envfrom",
            }, "Credential/private-input payload is forbidden")
            require(not (key == "kind" and item in ("Secret", "SealedSecret")),
                    "Secret/SealedSecret payload is forbidden")
            refuse_credentials(item)
    elif isinstance(value, list):
        for item in value:
            refuse_credentials(item)
    elif isinstance(value, str):
        require(not re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                              r"(?:https?://)[^/\s:@]+:[^/\s@]+@|"
                              r"\bBearer\s+[A-Za-z0-9._~+/=-]+", value),
                "Credential/private-input payload is forbidden")
    else:
        require(value is None or isinstance(value, (int, float, bool)), "Unsupported JSON payload")


def source_bytes(name, data):
    require(name in SOURCE_FILES, "Unsupported source payload")
    require(len(data) <= MAX_FILE and b"\x00" not in data, "Unsupported source bytes")
    try:
        text = data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise RuntimeError("Unsupported source encoding") from None
    require("\r" not in text, "Noncanonical source line ending")
    require(not re.search(r"(?m)^[ \t]*-----BEGIN [A-Z ]*PRIVATE KEY-----", text),
            "Private-key payload is forbidden")
    if name.endswith(".json"):
        refuse_credentials(json_value(text))
    elif name == "node-config/rke2/90-disable-ingress-nginx.yaml":
        settings = "\n".join(line for line in text.splitlines()
                             if line.strip() and not line.lstrip().startswith("#"))
        require(settings == "disable+:\n  - rke2-ingress-nginx",
                "Only the reviewed additive NGINX-disable fragment is supported")
    else:
        try:
            tree = ast.parse(text, filename=name)
        except SyntaxError:
            raise RuntimeError("Unsupported Python source syntax") from None
        for statement in ast.walk(tree):
            if isinstance(statement, ast.Constant) and isinstance(statement.value, (str, bytes)):
                literal = statement.value.decode("utf-8", errors="replace") if isinstance(
                    statement.value, bytes) else statement.value
                require(not (re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", literal)
                             and re.search(r"-----END [A-Z ]*PRIVATE KEY-----", literal)),
                        "Private-key literal in source is forbidden")
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                if isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, (str, bytes)):
                    require(not statement.value.value or not any(
                        isinstance(target, ast.Name) and target.id.lower() in {
                            "password", "passphrase", "token", "server_token", "bearer_token",
                            "private_key", "client_secret", "api_key", "kubeconfig",
                        } for target in targets), "Credential literal in source is forbidden")
    return text.encode()


def same_inode(first, second):
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def file_binding(meta):
    return {"dev": meta.st_dev, "ino": meta.st_ino, "size": meta.st_size,
            "mtime_ns": meta.st_mtime_ns, "ctime_ns": meta.st_ctime_ns,
            "uid": meta.st_uid, "mode": stat.S_IMODE(meta.st_mode)}


def safe_ancestors(path):
    for parent in reversed(path.absolute().parents):
        meta = parent.lstat()
        require(stat.S_ISDIR(meta.st_mode), "Symlink/non-directory source ancestor")


def read_regular(path, modes=None, limit=MAX_FILE):
    path = Path(path)
    safe_ancestors(path)
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
            "Symlink/hardlink/nonregular source refused")
    if modes is not None:
        require(before.st_uid == 0 and stat.S_IMODE(before.st_mode) in modes,
                "Protected stage/source ownership or mode changed")
    require(before.st_size <= limit, "Source payload exceeds limit")
    def descriptor_binding(meta):
        binding = file_binding(meta)
        # Python 3.12's Windows path stat exposes creation time in st_ctime,
        # while CRT fstat exposes modification time. Native protected reads
        # retain the full nanosecond binding; local packaging checks path ctime
        # before/after and descriptor inode/size/mtime independently.
        if os.name == "nt" and modes is None:
            binding.pop("ctime_ns")
        return binding

    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as incoming:
        require(descriptor_binding(before) == descriptor_binding(os.fstat(incoming.fileno())),
                "Source inode changed before reading")
        data = incoming.read(limit + 1)
        require(len(data) <= limit and descriptor_binding(before)
                == descriptor_binding(os.fstat(incoming.fileno()))
                and file_binding(before) == file_binding(path.lstat()), "Source changed while reading")
    return data, before


def worker_allowlist(data):
    members = {}
    for line in data.decode("utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([a-f0-9]{64})  (.+)", line)
        require(match is not None, "Malformed baseline worker source manifest")
        name = safe_name(match[2])
        require(name not in members, "Duplicate baseline source member")
        members[name] = match[1]
    require(set(members) == set(WORKER_FILES), "Baseline source allowlist changed")
    require(members[".github/scripts/node-maintenance-host.py"] == HOST_SHA,
            "Immutable host source pin changed")
    return members


def installed_hashes(files):
    hashes = {"bundle/" + name: sha(files[name]) for name in SOURCE_FILES}
    hashes.update({alias: sha(files[name]) for alias, name in ALIASES.items()})
    return hashes


def source_manifest(files):
    require(set(files) == set(SOURCE_FILES), "Source payload set is not the fixed allowlist")
    require(sha(files[".github/scripts/node-maintenance-host.py"]) == HOST_SHA,
            "Immutable host source changed")
    for name, data in files.items():
        require(data == source_bytes(name, data), "Noncanonical packaged source")
    return {"schema": "controller-source-manifest-v1", "scope_id": SCOPE,
            "encoding": "utf-8-lf", "source_hashes": {name: sha(files[name]) for name in SOURCE_FILES},
            "installed_hashes": installed_hashes(files)}


def collect_sources(repository):
    repository = Path(repository)
    safe_ancestors(repository)
    require(stat.S_ISDIR(repository.lstat().st_mode), "Repository must not be a symlink")
    worker_allowlist(read_regular(repository / "node-config/maintenance/worker1-source.sha256")[0])
    # Read only these files. No repository archive, app walk, or manifest globs.
    files = {name: source_bytes(name, read_regular(repository / name)[0]) for name in SOURCE_FILES}
    return files, source_manifest(files)


def package_bytes(files):
    manifest = source_manifest(files)
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        payload = {MANIFEST_NAME: canonical(manifest) + b"\n", **files}
        for name in sorted(payload):
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.mtime = len(payload[name]), 0o444, 0
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            archive.addfile(member, io.BytesIO(payload[name]))
    require(output.tell() <= MAX_PACKAGE, "Source package exceeds limit")
    return output.getvalue()


def write_local_package(path, data):
    safe_ancestors(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "wb") as output:
        created = os.fstat(output.fileno())
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
        require(same_inode(created, path.lstat()), "Foreign local source package inode; never adopt")
    actual, meta = read_regular(path, limit=MAX_PACKAGE)
    require(same_inode(created, meta) and actual == data, "Local source package changed before publication")


def unpack_sources(data, expected):
    require(hex_sha(expected) and sha(data) == expected and len(data) <= MAX_PACKAGE,
            "Protected source package digest mismatch")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            name = safe_name(member.name)
            require(name in SOURCE_FILES or name == MANIFEST_NAME, "Unsupported archive payload")
            require(name not in files and member.isfile() and not member.pax_headers
                    and member.mode == 0o444 and member.uid == member.gid == member.mtime == 0
                    and member.size <= MAX_FILE, "Unsafe/duplicate archive member")
            with archive.extractfile(member) as incoming:
                files[name] = incoming.read(MAX_FILE + 1)
            require(len(files[name]) == member.size, "Truncated archive member")
    require(set(files) == set(SOURCE_FILES) | {MANIFEST_NAME}, "Incomplete source package")
    manifest = json_value(files.pop(MANIFEST_NAME))
    require(manifest == source_manifest(files), "Source manifest binding changed")
    # Also reject alternate headers, padding, hidden trailing payload, or archives
    # with a second stream; only our reproducible source-only format is accepted.
    require(data == package_bytes(files), "Noncanonical or trailing archive payload")
    return files, manifest


def token_metadata(path=Path("/var/lib/rancher/rke2/server/token")):
    """STAT ONLY: never open, read, hash, or export server-token content."""
    path = Path(path)
    safe_ancestors(path)
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and meta.st_nlink == 1
            and stat.S_IMODE(meta.st_mode) == 0o600 and meta.st_size > 0,
            "Current token metadata is not protected")
    return file_binding(meta)


def validate_token_confirmation(contract, current, now):
    proof = contract["token_confirmation"]
    require(isinstance(proof, dict)
            and set(proof) == {"method", "confirmed", "source_stat", "confirmed_epoch"}
            and proof["method"] == "operator-private-decrypt-exact-source-match"
            and proof["confirmed"] is True, "Private operator token-match confirmation required")
    meta = proof["source_stat"]
    require(isinstance(meta, dict) and set(meta) == STAT_FIELDS
            and all(type(value) is int and value >= 0 for value in meta.values())
            and meta["uid"] == 0 and meta["mode"] == 0o600 and meta["size"] > 0
            and meta["ino"] > 0, "Invalid token stat-only binding")
    epoch = proof["confirmed_epoch"]
    require(type(epoch) in (int, float) and epoch >= max(meta["mtime_ns"], meta["ctime_ns"]) / 1e9
            and epoch <= now, "Token confirmation timestamp is stale/future")
    require(meta == current and contract.get("token_metadata", meta) == meta,
            "Current token metadata changed; private re-verification required")
    return proof


def lifecycle_guards(contract, files):
    name = ".github/scripts/controller-maintenance.py"
    data = files[name]
    require(data == source_bytes(name, data)
            and sha(data) == contract["source_hashes"]["controller.py"]
            == contract["source_hashes"]["bundle/" + name],
            "Current lifecycle contract-guard source binding changed")
    module = types.ModuleType("controller_bootstrap_verified_lifecycle_guards")
    module.__file__ = name
    exec(compile(data, name, "exec"), module.__dict__)
    module.validate_storage_contract(contract["storage_continuity"])
    module.validate_predecessor_contract(contract["predecessor"])
    return module


def validate_contract(contract, files, now, current_token=None):
    require(isinstance(contract, dict) and CONTRACT_FIELDS <= set(contract)
            and set(contract) <= CONTRACT_FIELDS | {"token_metadata"},
            "Unsupported controller contract field set")
    refuse_credentials(contract)
    require(contract["schema"] == "controller-maintenance-v6"
            and contract["scope_id"] == SCOPE and contract["node"] == NODE
            and contract["old_boot_id"] == OLD_BOOT and contract["expected_kernel"] == KERNEL,
            "Foreign controller scope/boot/kernel")
    require(contract["authorization"] == {
        "decision": "authorize_exact_witnessed_six_engine_continuity_if_needed",
        "retirement_decision": "delete_kindle_data_and_backups", "scope_id": SCOPE},
        "Exact dormant engine states and completed Kindle retirement controller authorization required")
    hashes = installed_hashes(files)
    require(contract["source_hashes"] == hashes, "Installed source/contract binding mismatch")
    acceptance = contract["native_acceptance"]
    require(isinstance(acceptance, dict)
            and set(acceptance) == {"source_hashes_sha256", "accepted", "platform", "zero_skips", "receipt_sha256"}
            and acceptance["source_hashes_sha256"] == sha(canonical(hashes))
            and acceptance["accepted"] is True and acceptance["platform"] == "linux-root"
            and acceptance["zero_skips"] is True and hex_sha(acceptance["receipt_sha256"]),
            "Separate current Linux-root zero-skip source acceptance required")
    frozen = contract["historical_frozen_sha"]
    require(isinstance(frozen, dict)
            and set(frozen) == {"original_state_sha256", "restoration_state_sha256"}
            and all(hex_sha(value) for value in frozen.values()), "Historical frozen bindings required")
    bindings = contract["node_bindings"]
    require(isinstance(bindings, dict) and set(bindings) == set(BOOTS), "All three node bindings required")
    for name, boot in BOOTS.items():
        row = bindings[name]
        require(isinstance(row, dict) and {"uid", "boot_id", "source_version"} <= set(row)
                and set(row) <= {"uid", "boot_id", "source_version", "kernel"}
                and row["uid"] == NODE_UIDS[name]
                and row["boot_id"] == boot and row["source_version"] == VERSION,
                "Node UID/boot/RKE2 binding changed")
        if "kernel" in row:
            require(row["kernel"] == ("7.0.0-38-generic" if name == NODE else KERNEL),
                    "Bound node kernel changed")
    plan = contract["plan"]
    require(isinstance(plan, dict) and set(plan) == PLAN_FIELDS
            and sha(canonical(plan)) == contract["plan_sha256"], "Complete controller plan binding changed")
    require(contract["cluster_uid"] == CLUSTER_UID
            and plan["cluster_uid"] == contract["cluster_uid"], "Cluster UID binding required")
    require(plan["action"] == "os" and plan["release"] is None and plan["controller_only"] is True
            and plan["worker2_only"] is False and plan["blockers"] == [],
            "Only an unblocked held controller-only OS plan is supported")
    policy = json_value(files["node-config/maintenance/policy.json"])
    require(policy["ubuntu_lts"] == "26.04" and policy["kernel"] == KERNEL
            and policy["maintenance_timing"] == "operation"
            and plan["outage_budget"] == {"maximum_seconds": None, "recovery_reserve_seconds": 0},
            "Controller Ubuntu/kernel policy changed")
    require(isinstance(plan["kubectl"], dict) and set(plan["kubectl"]) == {"client", "server"}
            and plan["kubectl"]["server"] == VERSION
            and isinstance(plan["kubectl"]["client"], str)
            and re.fullmatch(r"v1\.(34|35|36)\.\d+(?:[-+][a-zA-Z0-9.+-]+)?",
                             plan["kubectl"]["client"]),
            "Current supported client/server plan versions required")
    require(isinstance(plan["quarantine"], dict) and isinstance(plan["reviewed_csi_sockets"], list)
            and isinstance(plan["reviewed_plex_downtime"], list) and isinstance(plan["impact"], str),
            "Unsupported complete plan evidence shape")
    require(plan["nodes"] == [next(row for row in policy["nodes"] if row["name"] == NODE)]
            and plan["nodes"][0]["role"] == "server", "Worker maintenance target is forbidden")
    require(plan["policy_sha256"] == sha(files["node-config/maintenance/policy.json"])
            and plan["runner_sha256"] == sha(files[".github/scripts/node-maintenance.py"])
            and plan["host_sha256"] == HOST_SHA, "Plan source hashes changed")
    require(isinstance(plan["bindings"], dict) and set(plan["bindings"]) == set(BOOTS),
            "Complete plan host bindings required")
    for name, row in plan["bindings"].items():
        require(isinstance(row, dict)
                and set(row) == {"boot_id", "kernel", "source_version", "pending_packages"}
                and row["boot_id"] == BOOTS[name] and row["source_version"] == VERSION
                and row["kernel"] == ("7.0.0-38-generic" if name == NODE else KERNEL)
                and isinstance(row["pending_packages"], list)
                and all(isinstance(item, str) and item.startswith("Inst ") for item in row["pending_packages"]),
                "Complete current host plan binding changed")
    require(type(plan["created_epoch"]) in (int, float) and 0 < plan["created_epoch"] <= now,
            "Plan creation timestamp is invalid/future")
    validate_token_confirmation(contract, current_token if current_token is not None
                                else contract["token_confirmation"]["source_stat"], now)
    lifecycle_guards(contract, files)
    return contract


def owned_directory(path, mode):
    safe_ancestors(path)
    for ancestor in path.absolute().parents:
        meta = ancestor.lstat()
        require(meta.st_uid == 0 and not stat.S_IMODE(meta.st_mode) & 0o022,
                "Private directory has an unprotected ancestor")
    meta = path.lstat()
    require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and stat.S_IMODE(meta.st_mode) == mode,
            "Protected directory ownership/mode changed")
    return meta


def private_directory(path):
    return owned_directory(path, 0o700)


def open_directory(path):
    meta = private_directory(path)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    if not (same_inode(meta, os.fstat(fd)) and same_inode(meta, path.lstat())):
        os.close(fd)
        raise RuntimeError("Private directory inode changed")
    return fd, meta


def assert_directory(path, fd, meta):
    require(same_inode(meta, os.fstat(fd)) and same_inode(meta, private_directory(path)),
            "Foreign private directory inode; never adopt")


def write_new_at(directory, directory_fd, directory_meta, name, data, mode=0o444):
    require("/" not in name and "\\" not in name and name not in ("", ".", ".."),
            "Unsafe installed basename")
    assert_directory(directory, directory_fd, directory_meta)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory_fd)
    with os.fdopen(fd, "wb") as output:
        created = os.fstat(output.fileno())
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
        os.fchmod(output.fileno(), mode)
        os.fsync(output.fileno())
        require(same_inode(created, (directory / name).lstat()),
                "Foreign installed file inode; never adopt")
    assert_directory(directory, directory_fd, directory_meta)
    os.fsync(directory_fd)
    content, meta = read_regular(directory / name, {mode})
    require(same_inode(created, meta) and content == data, "Installed file changed during verification")
    return file_binding(meta)


def create_public_scope(public):
    parent = public.parent
    safe_ancestors(parent)
    if not os.path.lexists(parent):
        os.mkdir(parent, 0o700)
        created_fd, created_meta = open_directory(parent)
        try:
            assert_directory(parent, created_fd, created_meta)
            os.fchmod(created_fd, 0o755)
            os.fsync(created_fd)
        finally:
            os.close(created_fd)
        fd = os.open(parent.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    parent_meta = owned_directory(parent, 0o755)
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(same_inode(parent_meta, os.fstat(fd)), "Public metadata parent inode changed")
        os.mkdir(public.name, 0o700, dir_fd=fd)
        os.fsync(fd)
        child_fd, meta = open_directory(public)
        try:
            require(same_inode(meta, os.fstat(child_fd))
                    and same_inode(parent_meta, parent.lstat()), "Public metadata inode changed")
            os.fchmod(child_fd, 0o755)
            os.fsync(child_fd)
            require(same_inode(meta, owned_directory(public, 0o755)), "Foreign public metadata inode")
        finally:
            os.close(child_fd)
        return {"parent_inode": {"dev": parent_meta.st_dev, "ino": parent_meta.st_ino},
                "scope_inode": {"dev": meta.st_dev, "ino": meta.st_ino}}
    finally:
        os.close(fd)


def install_files(root, files, contract, package_sha, public=None):
    """Native isolated-FS protocol entry; CLI enforces actual host/stage first."""
    require(os.name == "posix" and os.geteuid() == 0, "Native Linux root installation required")
    source_manifest(files)
    validate_contract(contract, files, time.time(), token_metadata() if root == ROOT else None)
    require(hex_sha(package_sha) and contract["source_hashes"] == installed_hashes(files),
            "Installation source binding changed")
    parent = root.parent
    safe_ancestors(parent)
    if not os.path.lexists(parent):
        os.mkdir(parent, 0o700)
        fd = os.open(parent.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    parent_fd, parent_meta = open_directory(parent)
    root_fd = None
    descriptors = {}
    try:
        assert_directory(parent, parent_fd, parent_meta)
        # Even identical, completed installations are never adopted or replayed.
        os.mkdir(root.name, 0o700, dir_fd=parent_fd)
        os.fsync(parent_fd)
        root_fd, root_meta = open_directory(root)
        intent = {"schema": "controller-source-install-intent-v1", "scope_id": SCOPE,
                  "package_sha256": package_sha, "contract_sha256": sha(canonical(contract)),
                  "root_inode": {"dev": root_meta.st_dev, "ino": root_meta.st_ino},
                  "source_only": True, "lifecycle_started": False}
        intent_binding = write_new_at(root, root_fd, root_meta, "source-install-intent.json",
                                      canonical(intent) + b"\n")
        public_binding = create_public_scope(public) if public is not None else None
        installed = {}
        directories = {"": {"dev": root_meta.st_dev, "ino": root_meta.st_ino}}
        payload = {alias: files[name] for alias, name in ALIASES.items()}
        payload.update({"bundle/" + name: files[name] for name in SOURCE_FILES})
        payload["contract.json"] = canonical(contract) + b"\n"
        payload[MANIFEST_NAME] = canonical(source_manifest(files)) + b"\n"
        descriptors[""] = (root_fd, root_meta)
        for relative, data in sorted(payload.items()):
            parts = safe_name(relative).split("/")
            prefix = ""
            for part in parts[:-1]:
                next_prefix = "/".join(filter(None, (prefix, part)))
                if next_prefix not in descriptors:
                    containing_fd, containing_meta = descriptors[prefix]
                    assert_directory(root / prefix, containing_fd, containing_meta)
                    os.mkdir(part, 0o700, dir_fd=containing_fd)
                    os.fsync(containing_fd)
                    descriptors[next_prefix] = open_directory(root / next_prefix)
                    meta = descriptors[next_prefix][1]
                    directories[next_prefix] = {"dev": meta.st_dev, "ino": meta.st_ino}
                prefix = next_prefix
            directory_fd, directory_meta = descriptors[prefix]
            installed[relative] = write_new_at(root / prefix, directory_fd, directory_meta, parts[-1], data)
        for relative, binding in installed.items():
            require(file_binding((root / relative).lstat()) == binding,
                    "Installed source replaced before completion")
        for relative, (fd, meta) in descriptors.items():
            assert_directory(root / relative, fd, meta)
        assert_directory(parent, parent_fd, parent_meta)
        receipt = {**intent, "schema": "controller-source-install-receipt-v1", "complete": True,
                   "files": installed, "directories": directories, "intent_stat": intent_binding,
                   "public_directory": public_binding}
        write_new_at(root, root_fd, root_meta, "source-install-receipt.json", canonical(receipt) + b"\n")
        return receipt
    finally:
        for prefix, (fd, _) in descriptors.items():
            if prefix:
                os.close(fd)
        if root_fd is not None:
            os.close(root_fd)
        os.close(parent_fd)


def validate_install(root, contract_sha, now, current_token=None, public=None):
    if current_token is None:
        require(root == ROOT, "Isolated source validation requires explicit fixture metadata")
        current_token = token_metadata()
    private_directory(root.parent)
    meta = private_directory(root)
    receipt = json_value(read_regular(root / "source-install-receipt.json", {0o444})[0])
    require(receipt["schema"] == "controller-source-install-receipt-v1"
            and receipt["complete"] is True and receipt["source_only"] is True
            and receipt["lifecycle_started"] is False
            and receipt["root_inode"] == {"dev": meta.st_dev, "ino": meta.st_ino},
            "Foreign/incomplete installation; retained residue requires review")
    public = PUBLIC if root == ROOT else public
    if public is not None:
        parent_meta = owned_directory(public.parent, 0o755)
        public_meta = owned_directory(public, 0o755)
        require(receipt["public_directory"] == {
            "parent_inode": {"dev": parent_meta.st_dev, "ino": parent_meta.st_ino},
            "scope_inode": {"dev": public_meta.st_dev, "ino": public_meta.st_ino}},
            "Foreign public recovery metadata directory")
    else:
        require(receipt["public_directory"] is None, "Unexpected public installation binding")
    intent_data, intent_meta = read_regular(root / "source-install-intent.json", {0o444})
    intent = json_value(intent_data)
    require(file_binding(intent_meta) == receipt["intent_stat"]
            and intent == {**{key: receipt[key] for key in (
                "scope_id", "package_sha256", "contract_sha256", "root_inode",
                "source_only", "lifecycle_started")}, "schema": "controller-source-install-intent-v1"},
            "Installation intent changed")
    expected_files = {"bundle/" + name for name in SOURCE_FILES} | set(ALIASES) | {"contract.json", MANIFEST_NAME}
    require(set(receipt["files"]) == expected_files, "Installed receipt file set changed")
    expected_directories = {""} | {str(parent) for relative in expected_files
                                  for parent in PurePosixPath(relative).parents if str(parent) != "."}
    require(set(receipt["directories"]) == expected_directories, "Installed directory receipt set changed")
    for relative, binding in receipt["directories"].items():
        meta = private_directory(root / relative)
        require(binding == {"dev": meta.st_dev, "ino": meta.st_ino}, "Foreign installed directory inode")
        if relative.startswith("bundle"):
            expected_children = {PurePosixPath(name).parts[len(PurePosixPath(relative).parts)]
                                 for name in expected_files if name.startswith(relative + "/")}
            require({path.name for path in (root / relative).iterdir()} == expected_children,
                    "Unsupported extra source bundle payload")
    contents = {}
    for relative, binding in receipt["files"].items():
        data, meta = read_regular(root / safe_name(relative), {0o444})
        require(file_binding(meta) == binding, "Foreign installed file inode/metadata; never adopt")
        contents[relative] = data
    files = {name: contents["bundle/" + name] for name in SOURCE_FILES}
    manifest = source_manifest(files)
    require(json_value(contents[MANIFEST_NAME]) == manifest, "Installed source manifest changed")
    for alias, source in ALIASES.items():
        require(contents[alias] == files[source], "Installed source alias changed")
    contract = json_value(contents["contract.json"])
    require(hex_sha(contract_sha) and sha(canonical(contract)) == contract_sha == receipt["contract_sha256"],
            "Immutable contract digest changed")
    validate_contract(contract, files, now, current_token)
    require(sha(package_bytes(files)) == receipt["package_sha256"], "Installed package binding changed")
    return {"scope_id": SCOPE, "source_only": True, "complete": True,
            "contract_sha256": contract_sha, "package_sha256": receipt["package_sha256"],
            "native_lifecycle_acceptance_claimed": False, "lifecycle_started": False}


def native_identity():
    require(os.name == "posix" and platform.system() == "Linux" and os.geteuid() == 0
            and socket.gethostname() == NODE and platform.machine() == "x86_64",
            "Exact native root controller required")
    require(Path("/proc/sys/kernel/random/boot_id").read_text().strip() == OLD_BOOT
            and platform.release() == "7.0.0-38-generic", "Original controller boot/kernel changed")
    release = {}
    for line in read_regular(Path("/usr/lib/os-release"), {0o644})[0].decode().splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            if key not in ("ID", "VERSION_ID"):
                continue
            require(key not in release, "Duplicate OS release field")
            fields = shlex.split(value)
            require(len(fields) == 1, "Unsupported OS release field")
            release[key] = fields[0]
    require(release.get("ID") == "ubuntu" and release.get("VERSION_ID") == "26.04",
            "Controller Ubuntu release changed")
    return token_metadata()


def protected_stage(path):
    private_directory(path.parent)
    return read_regular(path, {0o400, 0o444}, MAX_PACKAGE)[0]


def stage_launcher(path, expected):
    require(hex_sha(expected), "Invalid accepted bootstrap digest")
    require(PurePosixPath(str(path)).is_absolute(), "Staged Linux bootstrap path must be absolute")
    safe_name(str(path)[1:])
    return ["/usr/bin/python3", "-I", "-B", "-c", STAGE_LOADER, str(path), expected]


def boot_selection(defaults, grub, grubenv, expected=KERNEL):
    """Conservative parser, not a shell evaluator; never returns command lines."""
    require(expected == KERNEL, "Unapproved boot kernel")
    assignments = []
    for raw in defaults.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and re.match(r"GRUB_DEFAULT\s*=", line):
            assignments.append(shlex.split(line, comments=True))
    require(assignments == [["GRUB_DEFAULT=0"]], "Only explicit numeric first-entry GRUB default accepted")
    environment = {}
    for raw in grubenv.rstrip("\x00").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=[^\r\n]*", line), "Unsupported grubenv state")
        key, value = line.split("=", 1)
        require(key not in environment, "Duplicate grubenv state")
        environment[key] = value
    require(not any(environment.get(key) for key in ("next_entry", "saved_entry", "prev_saved_entry")),
            "Saved/one-shot GRUB override is not accepted")
    lines = [line.strip() for line in grub.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    defaults_found = [line for line in lines if re.match(r"set\s+default=", line)]
    require(defaults_found in (['set default="0"'],
                              ['set default="${next_entry}"', 'set default="0"']),
            "Generated GRUB default is not the reviewed first-entry fallback")
    if len(defaults_found) == 2:
        require('if [ "${next_entry}" ] ; then' in lines and "else" in lines
                and "set next_entry=" in lines and "save_env next_entry" in lines,
                "Unreviewed next-entry GRUB branching")
    depth = 0
    selected = []
    started = False
    finished = False
    for line in lines:
        # Strip quoted literals before structural brace counting. ${...} is not a block.
        structural = re.sub(r"'[^']*'|\"[^\"]*\"|\$\{[^}]*\}", "", line)
        require(started or depth != 0 or not re.match(
            r"(linux(?:efi)?|initrd(?:efi)?|chainloader|configfile|boot)\b", line),
            "Unreviewed boot command before first GRUB entry")
        if not started and re.match(r"(menuentry|submenu)\s", line):
            require(depth == 0 and line.startswith("menuentry ") and structural.rstrip().endswith("{"),
                    "First top-level GRUB entry is not a kernel menuentry")
            started = True
        elif started and not finished:
            selected.append(line)
        depth += structural.count("{") - structural.count("}")
        require(depth >= 0, "Unsupported GRUB block structure")
        if started and depth == 0:
            finished = True
            break
    require(started and finished, "No complete first top-level GRUB entry")
    require(not any(re.match(r"(chainloader|configfile|source|submenu|menuentry)\b", line) for line in selected),
            "First GRUB entry is a custom/chainloaded configuration")
    conditional_depth = 0
    for line in selected:
        if re.match(r"(if|for|while|until|case)\b", line):
            conditional_depth += 1
        if re.match(r"(linux(?:efi)?|initrd(?:efi)?)\b", line):
            require(conditional_depth == 0, "Conditional kernel/initrd selection is not accepted")
        if re.match(r"(fi|done|esac)\b", line) or re.search(r";\s*(fi|done|esac)\s*$", line):
            conditional_depth -= 1
        require(conditional_depth >= 0, "Unreviewed GRUB conditional structure")
    require(conditional_depth == 0, "Incomplete GRUB conditional structure")
    linux = [shlex.split(line) for line in selected if re.match(r"linux(?:efi)?\s", line)]
    initrd = [shlex.split(line) for line in selected if re.match(r"initrd(?:efi)?\s", line)]
    require(len(linux) == len(initrd) == 1 and len(linux[0]) >= 2 and len(initrd[0]) == 2
            and linux[0][1] == "/boot/vmlinuz-" + expected
            and initrd[0][1] == "/boot/initrd.img-" + expected,
            "First GRUB entry does not select the pinned kernel/initrd")
    arguments = linux[0][2:]
    require(all("$" not in item and "`" not in item and ";" not in item for item in arguments),
            "Dynamic/unreviewed kernel arguments")
    require(not any(re.match(r"(apparmor|selinux|enforcing|audit)=(0|off|false|disabled)$", item, re.I)
                    or item in ("nokaslr", "nosmep", "nosmap", "noexec", "nospectre_v1", "nospectre_v2")
                    or item.startswith(("security=", "lsm=", "mitigations=off", "init=", "rdinit="))
                    for item in arguments), "Confinement-disabling boot arguments")
    return {"schema": "controller-boot-selection-v1", "kernel": expected,
            "menu_index": 0, "kernel_path": linux[0][1], "initrd_path": initrd[0][1],
            "selection_only": True, "new_boot_verified": False}


def inspect_boot_selection():
    native_identity()
    defaults = read_regular(Path("/etc/default/grub"), {0o600, 0o644})[0].decode()
    grub = read_regular(Path("/boot/grub/grub.cfg"), {0o600, 0o444})[0].decode()
    grubenv = read_regular(Path("/boot/grub/grubenv"), {0o600, 0o644})[0].decode()
    result = boot_selection(defaults, grub, grubenv)
    # File identity and size only, not kernel bytes or arguments/configuration.
    for key in ("kernel_path", "initrd_path"):
        path = Path(result[key])
        safe_ancestors(path)
        meta = path.lstat()
        require(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and meta.st_nlink == 1
                and stat.S_IMODE(meta.st_mode) == 0o600 and meta.st_size > 0,
                "Selected boot image is not a protected installed regular file")
        result[key + "_stat"] = file_binding(meta)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("manifest", "package"):
        command = commands.add_parser(operation)
        command.add_argument("--repository", type=Path, required=True)
        if operation == "package":
            command.add_argument("--output", type=Path, required=True)
    install = commands.add_parser("install")
    install.add_argument("--package", type=Path, required=True)
    install.add_argument("--package-sha256", required=True)
    install.add_argument("--contract", type=Path, required=True)
    install.add_argument("--contract-sha256", required=True)
    install.add_argument("--bootstrap-sha256", required=True)
    install.add_argument("--source-root", type=Path, required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--contract-sha256", required=True)
    launcher = commands.add_parser("launcher")
    launcher.add_argument("--bootstrap", required=True)
    launcher.add_argument("--bootstrap-sha256", required=True)
    commands.add_parser("inspect-boot-selection")
    args = parser.parse_args()
    if args.operation in ("manifest", "package"):
        files, manifest = collect_sources(args.repository)
        if args.operation == "manifest":
            result = manifest
        else:
            data = package_bytes(files)
            write_local_package(args.output, data)
            result = {"package": str(args.output), "package_sha256": sha(data),
                      "source_manifest": manifest, "source_only": True}
    elif args.operation == "launcher":
        result = {"argv": stage_launcher(args.bootstrap, args.bootstrap_sha256),
                  "source_only": True, "executed": False}
    elif args.operation == "install":
        current = native_identity()
        private_directory(Path(__file__).parent)
        own_bytes = read_regular(Path(__file__), {0o444})[0]
        require(hex_sha(args.bootstrap_sha256) and sha(own_bytes) == args.bootstrap_sha256,
                "Externally accepted staged bootstrap changed")
        files, manifest = unpack_sources(protected_stage(args.package), args.package_sha256)
        require(manifest["source_hashes"][".github/scripts/controller-maintenance-bootstrap.py"]
                == args.bootstrap_sha256, "Staged bootstrap is not the accepted packaged source")
        contract = json_value(protected_stage(args.contract))
        require(hex_sha(args.contract_sha256) and sha(canonical(contract)) == args.contract_sha256,
                "Staged contract digest changed")
        validate_contract(contract, files, time.time(), current)
        lifecycle_guards(contract, files).readonly_preflight(contract, files, source_root=args.source_root)
        try:
            install_files(ROOT, files, contract, args.package_sha256, PUBLIC)
            result = validate_install(ROOT, args.contract_sha256, time.time(), token_metadata())
        except (RuntimeError, OSError):
            print(canonical({"scope_id": SCOPE, "source_only": True, "attempt_accepted": False,
                             "scope_residue_present": os.path.lexists(ROOT),
                             "public_residue_present": os.path.lexists(PUBLIC),
                             "residue_removed": False, "existing_artifacts_adopted": False,
                             "lifecycle_started": False}).decode(), file=sys.stderr, flush=True)
            raise
    elif args.operation == "validate":
        current = native_identity()
        result = validate_install(ROOT, args.contract_sha256, time.time(), current)
    else:
        result = inspect_boot_selection()
    print(canonical(result).decode(), flush=True)


if __name__ == "__main__":
    main()
