#!/usr/bin/env python3
"""Dedicated controller lifecycle. Source tests are not native authorization."""

import argparse
import copy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path, PurePosixPath
import platform
import re
import socket
import stat
import subprocess
import time


SCOPE = "87b8f32c4034445ca93c8bf3b97069cc"
NODE = "rishik-controller"
OLD_BOOT = "565fa086-99fe-45f7-9236-fc96a644625d"
KERNEL = "7.0.0-44-generic"
VERSION = "v1.35.10+rke2r1"
ROOT = Path("/var/lib/node-maintenance-controller") / SCOPE
PUBLIC = Path("/var/lib/node-maintenance-controller-public") / SCOPE
UNIT = "node-maintenance-controller-" + SCOPE + ".service"
UNIT_PATH = Path("/etc/systemd/system") / UNIT
CLIENT = "0f99f2af4152f85e7235888dc7fd646dacf1db9f274fc4fa18a6a1d2cd3084f7"
HOST_SHA = "133e333cb2faee65a520c1805eb75135294002d9bd988c2d5175843f14b1c94d"
RECOVERY_PREPARE_SHA = "927f0ca3fece91f70908f59266dbdfa1bbf111e88389dc553448551eedfc2dd1"
K = ["/var/lib/rancher/rke2/bin/kubectl", "--kubeconfig",
     "/etc/rancher/rke2/rke2.yaml", "--request-timeout=30s"]
TOKEN = Path("/var/lib/rancher/rke2/server/token")
ORIGINAL = Path("/var/lib/node-maintenance-worker1-cold/8d92fdbef1e84fc9ad74a6ec39dd076a")
RESTORATION = Path("/var/lib/node-maintenance-worker1-guarded-recovery/8d92fdbef1e84fc9ad74a6ec39dd076a")
PROBE = Path("/var/lib/node-maintenance-worker1-external-closure/8d92fdbef1e84fc9ad74a6ec39dd076a/probe.py")
PROBE_SHA = "c802fd8eb44c370023a6791eda25eb39ebde4815ad7975ab99e9a9e3566c62c1"
RESTORATION_SHA = "54f35f7c8b1dc04d08d1e5d35f758e20fcf539d75f19fdea3d60e95a6aa2f3e2"
IMAGE = ("docker.io/library/postgres:18-alpine@sha256:"
         "123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395")
PRIORITY_UID = "131bd160-7d63-4467-b0d0-9d6062d83902"
CLUSTER_UID = "b6ace272-fff0-4274-b200-0a020d0e36b9"
NODE_UIDS = {NODE: "dd1bf124-9146-4330-b7e5-86f15ee41792",
             "rishik-worker1": "dba9660e-b1f8-44a3-ae5f-833479f03064",
             "rishik-worker2": "5391e216-beb1-4e27-927e-916777703edb"}
PROFILE = "cri-containerd.apparmor.d"
HEADLESS = ("display-manager.service", "gdm3.service", "gdm.service", "cups.service",
            "cups.socket", "cups.path", "cups-browsed.service", "bluetooth.service",
            "avahi-daemon.service", "avahi-daemon.socket", "ModemManager.service")
WORKER_BOOTS = {"rishik-worker1": "e9a3b130-7a54-4845-be4d-ddffdeb02107",
                "rishik-worker2": "bb2d94a0-d285-485a-b304-89c79bb0ef17"}
BASE_MEMBERS = (
    ".github/scripts/node-maintenance.py", ".github/scripts/node-maintenance-cold.py",
    ".github/scripts/node-maintenance-host.py", ".github/scripts/node-maintenance-peer.py",
    "node-config/maintenance/policy.json", "apps/_shared/http-addon-owned/source.json",
    ".github/scripts/test-node-maintenance.py", ".github/scripts/test-node-maintenance-cold.py",
    ".github/scripts/node-maintenance-cancel-unstarted.py",
    ".github/scripts/test-node-maintenance-cancel-unstarted.py",
    ".github/scripts/node-maintenance-peer-terminal-cleanup.py",
    ".github/scripts/test-node-maintenance-peer-terminal-cleanup.py",
)
MEMBERS = BASE_MEMBERS + tuple(".github/scripts/" + name for name in (
    "controller-maintenance.py", "test-controller-maintenance.py",
    "controller-encrypted-recovery.py", "test-controller-encrypted-recovery.py",
    "controller-maintenance-bootstrap.py", "test-controller-maintenance-bootstrap.py"))
SOURCE_NAMES = {"controller.py", "recovery.py", "host.py"} | {"bundle/" + p for p in MEMBERS}
CONTRACT_FIELDS = {
    "schema", "scope_id", "node", "old_boot_id", "expected_kernel", "cluster_uid", "node_bindings",
    "plan", "plan_sha256", "source_hashes", "token_confirmation", "authorization",
    "native_acceptance", "historical_frozen_sha",
}
PLAN_FIELDS = {
    "created_epoch", "cluster_uid", "policy_sha256", "runner_sha256", "host_sha256",
    "action", "release", "worker2_only", "controller_only", "outage_budget", "nodes",
    "bindings", "kubectl", "quarantine", "blockers", "reviewed_csi_sockets",
    "reviewed_plex_downtime", "impact",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def hash_value(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def epoch(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def same_inode(a, b):
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def checked(path, mode, directory=False):
    meta = path.lstat()
    require((stat.S_ISDIR(meta.st_mode) if directory else stat.S_ISREG(meta.st_mode))
            and meta.st_uid == 0 and stat.S_IMODE(meta.st_mode) == mode
            and (directory or meta.st_nlink == 1), "Protected artifact ownership/type/mode changed")
    return meta


def read(path, mode=0o444):
    before = checked(path, mode)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        require(same_inode(before, os.fstat(stream.fileno())), "Protected read inode changed")
        data = stream.read(16 * 1024 * 1024 + 1)
        require(len(data) <= 16 * 1024 * 1024, "Protected metadata exceeds its bounded size")
        require(same_inode(before, checked(path, mode)), "Protected read path replaced")
        after = os.fstat(stream.fileno())
        require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "Protected read bytes changed")
    return data


def file_sha(path, mode):
    before = checked(path, mode)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        require(same_inode(before, os.fstat(stream.fileno())), "Digest source replaced")
        result = hashlib.file_digest(stream, "sha256").hexdigest()
        after = os.fstat(stream.fileno())
    require(same_inode(before, checked(path, mode))
            and (before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "Digest source changed")
    return result


def sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def exclusive(path, data, mode):
    parent = path.parent.lstat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0
            and not stat.S_IMODE(parent.st_mode) & 0o022, "Unprotected publication directory")
    directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(same_inode(parent, os.fstat(directory_fd))
                and same_inode(parent, path.parent.lstat()), "Publication directory replaced")
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     mode, dir_fd=directory_fd)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            created = os.fstat(stream.fileno())
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            require(same_inode(created, checked(path, mode)), "Exclusive publication replaced; never adopt")
        require(same_inode(parent, path.parent.lstat())
                and same_inode(parent, os.fstat(directory_fd)), "Publication directory changed")
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return {"dev": created.st_dev, "ino": created.st_ino, "sha256": sha(data)}


def module(path, expected, name):
    data = read(path)
    require(sha(data) == expected, "Immutable helper changed")
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    exec(compile(data, str(path), "exec"), value.__dict__)
    return value


def command(args, value=None, timeout=120):
    result = subprocess.run(args, input=None if value is None else canonical(value),
                            capture_output=True, timeout=timeout,
                            env={**os.environ, "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive",
                                 "NEEDRESTART_MODE": "l"})
    require(result.returncode == 0,
            args[0] + " failed (exit " + str(result.returncode) + "); retain intent and inspect")
    return result.stdout


def plex_readiness_review(policy, reviews):
    require(isinstance(reviews, list), "Plex readiness evidence must be a list")
    rule = policy.get("plex_downtime")
    if not rule:
        require(reviews == [], "Unconfigured Plex readiness evidence")
        return
    fields = {"namespace", "pod", "pod_uid", "controller", "controller_uid",
              "controller_generation", "revision", "template_sha256", "pod_spec_sha256",
              "node", "probe_url"}
    require(len(reviews) == 1 and isinstance(reviews[0], dict) and set(reviews[0]) == fields,
            "Exact observational Plex worker1 readiness evidence required; no waiver fields")
    row = reviews[0]
    require(row["namespace"] == "media" and row["pod"] == "plex-plex-media-server-0"
            and row["controller"] == "plex-plex-media-server" and row["node"] == "rishik-worker1"
            and row["probe_url"] == "https://plex.homelab/identity"
            and row["template_sha256"] == rule["template_sha256"]
            and row["pod_spec_sha256"] == rule["pod_spec_sha256"]
            and all(isinstance(row[k], str) and row[k] for k in ("pod_uid", "controller_uid", "revision"))
            and type(row["controller_generation"]) is int and row["controller_generation"] > 0,
            "Observational Plex identity/source/readiness binding changed")


def controller_plan(plan, policy, sources, now):
    require(set(plan) == PLAN_FIELDS, "Complete dedicated controller readiness plan required")
    require(plan["controller_only"] is True and plan["worker2_only"] is False
            and plan["action"] == "os" and plan["release"] is None,
            "Only controller OS/headless/reboot; never workers or RKE2 upgrades")
    controllers = [n for n in policy["nodes"] if n["name"] == NODE and n["role"] == "server"]
    require(len(controllers) == 1 and plan["nodes"] == controllers, "Controller target scope changed")
    require(policy["ubuntu_lts"] == "26.04" and policy["kernel"] == KERNEL
            and policy["kernel_package"] == "linux-generic"
            and policy["maintenance_timing"] == "operation"
            and plan["outage_budget"] == {"maximum_seconds": None, "recovery_reserve_seconds": 0},
            "OS/kernel or NULL timing contract changed")
    require(epoch(plan["created_epoch"]) and now >= plan["created_epoch"],
            "Future/invalid readiness plan clock")
    require(plan["runner_sha256"] == sources["bundle/.github/scripts/node-maintenance.py"]
            and plan["host_sha256"] == sources["host.py"] == HOST_SHA
            and plan["policy_sha256"] == sources["bundle/node-config/maintenance/policy.json"],
            "Approved plan source hashes changed")
    require(plan["blockers"] == [], "No unresolved controller maintenance blocker")
    # The ordinary planner emits this Ready worker1 observation globally. It is
    # evidence only here; never feed it into worker1's Pending/probe-skip path.
    plex_readiness_review(policy, plan["reviewed_plex_downtime"])
    require(set(plan["bindings"]) == {NODE, *WORKER_BOOTS}, "Full fleet baseline required")
    for name, row in plan["bindings"].items():
        require(row["boot_id"] == (OLD_BOOT if name == NODE else WORKER_BOOTS[name])
                and row["source_version"] == VERSION
                and row["kernel"] == ("7.0.0-38-generic" if name == NODE else KERNEL)
                and isinstance(row["pending_packages"], list)
                and all(isinstance(p, str) and p.startswith("Inst ") for p in row["pending_packages"]),
                "Fleet boot/kernel/RKE2/candidate binding changed")
    require(plan["kubectl"] == {"client": VERSION, "server": VERSION},
            "Native client/API version changed")


def contract_scope(value, policy, now):
    require(CONTRACT_FIELDS <= set(value) <= CONTRACT_FIELDS | {"token_metadata"},
            "Unsupported controller contract fields")
    require(value["schema"] == "controller-maintenance-v1" and value["scope_id"] == SCOPE
            and value["node"] == NODE and value["old_boot_id"] == OLD_BOOT
            and value["expected_kernel"] == KERNEL, "Foreign controller scope")
    sources = value["source_hashes"]
    require(set(sources) == SOURCE_NAMES and all(hash_value(h) for h in sources.values()),
            "Exact fixed source allowlist required; no whole repository or credentials")
    for alias, name in (("controller.py", "controller-maintenance.py"),
                        ("recovery.py", "controller-encrypted-recovery.py"),
                        ("host.py", "node-maintenance-host.py")):
        require(sources[alias] == sources["bundle/.github/scripts/" + name], "Installed alias drift")
    require(value["authorization"] == {"decision": "authorize_controller_only_path", "scope_id": SCOPE},
            "New controller-only authorization required")
    accepted = value["native_acceptance"]
    require(accepted["accepted"] is True and accepted["platform"] == "linux-root"
            and accepted["zero_skips"] is True and hash_value(accepted["receipt_sha256"])
            and accepted["source_hashes_sha256"] == sha(canonical(sources)),
            "Genuine complete native source acceptance is an external prerequisite")
    require(set(value["historical_frozen_sha"]) ==
            {"original_state_sha256", "restoration_state_sha256"}
            and all(hash_value(h) for h in value["historical_frozen_sha"].values()),
            "Historical failed/restoration journals must remain frozen")
    require(value["cluster_uid"] == value["plan"]["cluster_uid"] == CLUSTER_UID
            and isinstance(value["cluster_uid"], str) and value["cluster_uid"]
            and value["plan_sha256"] == sha(canonical(value["plan"])), "Complete plan binding changed")
    controller_plan(value["plan"], policy, sources, now)
    require(set(value["node_bindings"]) == {NODE, *WORKER_BOOTS}, "All three UID/boot bindings required")
    for name, row in value["node_bindings"].items():
        require({"uid", "boot_id", "source_version"} <= set(row) <=
                {"uid", "boot_id", "source_version", "kernel"} and row["uid"] == NODE_UIDS[name]
                and row["boot_id"] == value["plan"]["bindings"][name]["boot_id"]
                and row["source_version"] == VERSION, "Immutable node identity changed")
    token = value["token_confirmation"]
    require(set(token) == {"method", "confirmed", "source_stat", "confirmed_epoch"}
            and token["method"] == "operator-private-decrypt-exact-source-match"
            and token["confirmed"] is True and epoch(token["confirmed_epoch"])
            and token["confirmed_epoch"] <= now, "Private token confirmation required")
    require(set(token["source_stat"]) == {"dev", "ino", "size", "mtime_ns", "ctime_ns", "uid", "mode"}
            and all(type(n) is int for n in token["source_stat"].values())
            and token["source_stat"]["uid"] == 0 and token["source_stat"]["mode"] == 0o600
            and token["source_stat"]["size"] > 0, "Token binding must be STAT-only exact private metadata")
    if "token_metadata" in value:
        require(value["token_metadata"] == token["source_stat"], "Conflicting token metadata")


def node_scope(nodes, contract, boot, postboot):
    require({n["metadata"]["name"] for n in nodes} == set(contract["node_bindings"]),
            "Cluster membership drift")
    for node in nodes:
        name, binding = node["metadata"]["name"], contract["node_bindings"][node["metadata"]["name"]]
        info = node["status"]["nodeInfo"]
        require(node["metadata"]["uid"] == binding["uid"] and info["kubeletVersion"] == VERSION
                and info["containerRuntimeVersion"] == "containerd://2.2.10-k3s1"
                and info["bootID"] == (boot if name == NODE else binding["boot_id"])
                and info["kernelVersion"] == (KERNEL if postboot or name != NODE else "7.0.0-38-generic")
                and node["spec"].get("unschedulable", False) == (name == NODE),
                "Actual fleet UID/boot/kernel/version/cordon drift")
        require(any(c["type"] == "Ready" and c["status"] == "True" for c in node["status"]["conditions"])
                and all(c["status"] == "False" for c in node["status"]["conditions"]
                        if c["type"] in ("DiskPressure", "MemoryPressure", "PIDPressure")),
                "Fresh native node readiness/resource pressure gate failed")


def controller_pods(pods, daemonsets, node):
    active, completed, exempt = [], [], []
    sets = {(d["metadata"]["namespace"], d["metadata"]["name"]): d for d in daemonsets}
    for pod in pods:
        if pod["spec"].get("nodeName") != NODE:
            continue
        meta = pod["metadata"]
        require(meta.get("uid") and meta.get("resourceVersion") and not meta.get("deletionTimestamp"),
                "Controller Pod identity/deletion is ambiguous")
        if pod["status"].get("phase") in ("Succeeded", "Failed"):
            completed.append(meta["uid"])
            continue
        owners, annotations = meta.get("ownerReferences", []), meta.get("annotations", {})
        mirror = annotations.get("kubernetes.io/config.mirror")
        if mirror is not None:
            require(len(owners) == 1 and owners[0].get("apiVersion") == "v1"
                    and owners[0].get("kind") == "Node" and owners[0].get("name") == NODE
                    and owners[0].get("uid") == node["metadata"]["uid"]
                    and owners[0].get("controller") is True and meta["namespace"] == "kube-system"
                    and annotations.get("kubernetes.io/config.source") == "file"
                    and mirror and annotations.get("kubernetes.io/config.hash") == mirror,
                    "Unproven mirror ownership must not bypass eviction gates")
            exempt.append(meta["uid"])
        elif any(o.get("kind") == "DaemonSet" for o in owners):
            require(len(owners) == 1 and owners[0].get("controller") is True
                    and owners[0].get("apiVersion") == "apps/v1", "Unproven DaemonSet owner")
            owner = owners[0]
            ds = sets.get((meta["namespace"], owner.get("name")))
            require(ds is not None and owner.get("uid") == ds["metadata"]["uid"]
                    and not ds["metadata"].get("deletionTimestamp")
                    and all(meta.get("labels", {}).get(k) == v
                            for k, v in ds["spec"]["selector"].get("matchLabels", {}).items())
                    and not ds["spec"]["selector"].get("matchExpressions"),
                    "Fresh genuine DaemonSet ownership required")
            exempt.append(meta["uid"])
        else:
            active.append(pod)
    return active, sorted(completed), sorted(exempt)


SCRIPT = r"""set -eu
test "$(id -u)" = 0
gosu 70:70 /bin/sh -ec '
test "$(id -u)" = 70
profile=$(cat /proc/self/attr/current)
case "$profile" in "cri-containerd.apparmor.d (enforce)"|"cri-containerd.apparmor.d//&unconfined (enforce)") ;; *) exit 41 ;; esac
printf "%s\n" "NMCTL:UID70:PROFILE:$profile"
trap ":" USR1
kill -USR1 "$$$$"
if denial=$(dd if=/proc/kcore of=/dev/null bs=1 count=1 2>&1); then exit 42; fi
case "$denial" in *"Permission denied"*|*"Operation not permitted"*) ;; *) exit 43 ;; esac
printf "%s\n" "NMCTL:UID70:SELF-SIGNAL:PROTECTED-READ-DENIED"
'
"""


def manifest(boot):
    require(boot != OLD_BOOT and re.fullmatch("[a-f0-9-]{36}", boot), "Actual new boot required")
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": "nmc-ctl-aa-" + SCOPE, "namespace": "kube-system",
                     "labels": {"node-maintenance/controller-scope": SCOPE},
                     "annotations": {"node-maintenance/boot-id": boot}},
        "spec": {
            "nodeSelector": {"kubernetes.io/hostname": NODE}, "restartPolicy": "Never",
            "activeDeadlineSeconds": 90, "terminationGracePeriodSeconds": 10,
            "automountServiceAccountToken": False, "enableServiceLinks": False,
            "serviceAccountName": "default", "schedulerName": "default-scheduler",
            "priorityClassName": "application-low", "preemptionPolicy": "Never",
            "dnsPolicy": "ClusterFirst", "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
            "tolerations": [
                {"key": "node.kubernetes.io/unschedulable", "operator": "Exists", "effect": "NoSchedule"},
                {"key": "node.kubernetes.io/not-ready", "operator": "Exists", "effect": "NoExecute",
                 "tolerationSeconds": 300},
                {"key": "node.kubernetes.io/unreachable", "operator": "Exists", "effect": "NoExecute",
                 "tolerationSeconds": 300}],
            "containers": [{
                "name": "canary", "image": IMAGE, "imagePullPolicy": "IfNotPresent",
                "command": ["/bin/sh", "-ec", SCRIPT],
                "terminationMessagePath": "/dev/termination-log", "terminationMessagePolicy": "File",
                "resources": {"requests": {"cpu": "5m", "memory": "16Mi"},
                              "limits": {"cpu": "100m", "memory": "64Mi"}},
                "securityContext": {
                    "runAsUser": 0, "runAsGroup": 0, "privileged": False,
                    "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                    "capabilities": {"drop": ["ALL"], "add": ["SETUID", "SETGID"]},
                    "appArmorProfile": {"type": "RuntimeDefault"}}}]}}


def pod_scope(pod, boot, uid=None, admission=False):
    expected = manifest(boot)
    meta = pod["metadata"]
    require(pod["kind"] == "Pod" and all(meta.get(k) == expected["metadata"][k]
            for k in ("name", "namespace", "labels", "annotations"))
            and (admission or meta.get("uid")) and (uid is None or meta.get("uid") == uid)
            and not meta.get("ownerReferences") and not meta.get("deletionTimestamp"), "Foreign canary identity")
    spec = copy.deepcopy(pod["spec"])
    require(spec.pop("nodeName", "") in ("", NODE) and spec.pop("priority", None) == 100
            and spec.pop("serviceAccount", "default") == "default", "Canary scheduling/priority drift")
    for key in ("hostNetwork", "hostPID", "hostIPC"):
        require(spec.pop(key, False) is False, "Canary host namespace injection")
    for container in spec["containers"]:
        for key in ("stdin", "stdinOnce", "tty"):
            require(container.pop(key, False) is False, "Canary interactive injection")
    require(spec == expected["spec"], "Canary credentials/storage/resources/confinement/command drift")


def accepted_result(row):
    require(row["phase"] == "Succeeded" and row["exit_code"] == 0 and row["restart_count"] == 0
            and row["node"] == NODE and row["image_id"].endswith(IMAGE.split("@", 1)[1])
            and any(line in ("NMCTL:UID70:PROFILE:" + PROFILE + " (enforce)",
                            "NMCTL:UID70:PROFILE:" + PROFILE + "//&unconfined (enforce)")
                    for line in row["logs"].splitlines())
            and "NMCTL:UID70:SELF-SIGNAL:PROTECTED-READ-DENIED" in row["logs"].splitlines(),
            "Actual kernel44 RuntimeDefault UID70 signal/protected-read proof failed")


def unit_bytes(contract_sha):
    require(hash_value(contract_sha), "Unit requires exact immutable contract hash")
    return ("""[Unit]
Description=Guarded controller-only postboot acceptance
Wants=network-online.target
After=network-online.target rke2-server.service apparmor.service
[Service]
Type=oneshot
User=root
UMask=0077
WorkingDirectory=""" + str(ROOT) + """
ExecStart=/usr/bin/python3 -I -B """ + str(ROOT / "controller.py") +
            " postboot --directory " + str(ROOT) + " --contract-sha256 " + contract_sha + """
TimeoutStartSec=infinity
Restart=no
StandardOutput=journal
StandardError=journal
[Install]
WantedBy=multi-user.target
""").encode()


def recovery_identity(value, contract):
    require(value["scope_id"] == SCOPE and value["node"] == NODE and value["boot_id"] == OLD_BOOT
            and value["native_uid"] == 0 and value["source_sha256"] == contract["source_hashes"]["recovery.py"]
            and value["host_helper_sha256"] == HOST_SHA
            and value["prepare_helper_sha256"] == RECOVERY_PREPARE_SHA
            and value["restore_exercise_performed"] is False and value["host_disruption_started"] is False
            and value["token_confirmation"] == contract["token_confirmation"]
            and value["token_metadata"] == contract["token_confirmation"]["source_stat"]
            and value["token_confirmation_provenance"] == "operator-reported-private-exact-source-match"
            and value["agent_read_token_content"] is False, "Scoped recovery/token STAT provenance changed")


def recovery_receipt(value, contract, started, now):
    recovery_identity(value, contract)
    require(value["encrypted_backup_verified"] is True and value["off_node_verified"] is True
            and value["stream_decryption_compared"] is True and value["off_node_plaintext_copied"] is False
            and value["server_token_exported"] is False
            and epoch(value["snapshot_created_epoch"]) and started <= value["snapshot_created_epoch"] <= now
            and type(value["native_revision"]) is int and value["native_revision"] > 0
            and type(value["native_keys"]) is int and value["native_keys"] > 0
            and all(hash_value(value[k]) for k in ("snapshot_sha256", "ciphertext_sha256")),
            "Actual operation-created native snapshot/encryption/stream/offnode proof required")


class Lifecycle:
    def __init__(self, directory, contract_sha):
        require(Path(directory) == ROOT and Path(__file__) == ROOT / "controller.py"
                and os.geteuid() == 0 and socket.gethostname() == NODE and os.name == "posix",
                "Only installed native controller root lifecycle")
        self.root = ROOT
        for directory in (ROOT.parent, ROOT):
            checked(directory, 0o700, directory=True)
        self.root_inode = checked(ROOT, 0o700, directory=True)
        self.contract_sha = contract_sha
        require(hash_value(contract_sha)
                and sha(canonical(json.loads(read(ROOT / "contract.json")))) == contract_sha,
                "Immutable contract changed")
        self.contract = json.loads(read(ROOT / "contract.json"))
        self.policy = json.loads(read(ROOT / "bundle/node-config/maintenance/policy.json"))
        contract_scope(self.contract, self.policy, time.time())
        self.sources()
        self.h = module(ROOT / "host.py", HOST_SHA, "controller_pure_host_helpers")
        self.m = module(ROOT / "bundle/.github/scripts/node-maintenance.py",
                        self.contract["source_hashes"]["bundle/.github/scripts/node-maintenance.py"],
                        "controller_readonly_common_helpers")
        self.bootstrap = module(ROOT / "bundle/.github/scripts/controller-maintenance-bootstrap.py",
                                self.contract["source_hashes"]["bundle/.github/scripts/controller-maintenance-bootstrap.py"],
                                "controller_pure_boot_token_checks")
        self.bootstrap.validate_install(ROOT, contract_sha, time.time(),
                                        self.bootstrap.token_metadata(TOKEN))
        # Bind observation helpers to the in-place client, not the SSH dispatcher.
        self.m.kube = self.text_kube
        self.path = ROOT / "state.json"
        self.locked, self.disk_sha, self.state_inode = False, None, None

    def sources(self):
        for name, expected in self.contract["source_hashes"].items():
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts, "Foreign source path")
            for parent in (self.root / name).parents:
                if parent == self.root:
                    break
                checked(parent, 0o700, directory=True)
            require(sha(read(self.root / name)) == expected, "Installed canonical source changed")

    def text_kube(self, *args):
        return command([*K, *args], timeout=120).decode().strip()

    def kube(self, *args, value=None):
        return json.loads(command([*K, *args], value))

    def rows(self, resource, namespace=None):
        return self.kube("get", resource, *(("-n", namespace) if namespace else ("-A",)),
                         "-o", "json")["items"]

    def get(self, resource, name, namespace=None):
        return self.kube("get", resource, name, *(("-n", namespace) if namespace else ()), "-o", "json")

    def matching(self, resource, name, namespace):
        rows = self.kube("get", resource, "-n", namespace, "--field-selector=metadata.name=" + name,
                         "-o", "json")["items"]
        require(len(rows) <= 1, "Ambiguous API identity")
        return rows[0] if rows else None

    def save(self):
        require(self.locked, "State CAS requires lifecycle mutex")
        if hasattr(self, "root_inode"):
            require(same_inode(self.root_inode, checked(self.root, 0o700, directory=True)),
                    "Lifecycle root inode changed")
        now = time.time()
        require(now >= self.state["last_epoch"] >= self.state["started_epoch"], "Lifecycle clock rollback")
        if self.disk_sha is None:
            require(not os.path.lexists(self.path), "Foreign state; never adopt")
        else:
            require(same_inode(self.state_inode, checked(self.path, 0o600))
                    and sha(read(self.path, 0o600)) == self.disk_sha, "Concurrent/foreign state write")
        require(not os.path.lexists(self.root / "state.next.json"),
                "Uncertain prior CAS publication; preserve for explicit inspection")
        self.state["last_epoch"] = now
        self.state["revision"] += 1
        data = canonical(self.state) + b"\n"
        exclusive(self.root / "state.next.json", data, 0o600)
        if self.disk_sha is not None:
            require(same_inode(self.state_inode, checked(self.path, 0o600))
                    and sha(read(self.path, 0o600)) == self.disk_sha, "State CAS changed before promotion")
        else:
            require(not os.path.lexists(self.path), "Foreign state appeared before promotion")
        os.replace(self.root / "state.next.json", self.path)
        sync(self.root)
        self.disk_sha, self.state_inode = sha(data), checked(self.path, 0o600)

    def phase(self, phase, **details):
        self.state.update(phase=phase, **details)
        self.save()

    def mutex(self, operation):
        import fcntl

        path = self.root / "lifecycle.lock"
        if not os.path.lexists(path):
            exclusive(path, b"", 0o600)
        elif not os.path.lexists(self.path):
            require(False, "Uncertain initial mutex publication; never adopt/replay registration")
        before = checked(path, 0o600)
        with os.fdopen(os.open(path, os.O_RDWR | os.O_NOFOLLOW), "r+b") as stream:
            require(same_inode(before, os.fstat(stream.fileno())), "Lifecycle mutex changed")
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(same_inode(before, checked(path, 0o600)), "Lifecycle mutex replaced while locking")
            self.locked = True
            verified = False
            try:
                if os.path.lexists(self.path):
                    raw = read(self.path, 0o600)
                    self.state = json.loads(raw)
                    self.disk_sha, self.state_inode = sha(raw), checked(self.path, 0o600)
                    require(self.state["contract_sha256"] == self.contract_sha
                            and self.state["source_sha256"] == self.contract["source_hashes"]["controller.py"]
                            and self.state["scope_id"] == SCOPE and self.state["deadline_epoch"] is None
                            and self.state["completed"] == (self.state["phase"] == "completed"),
                            "Foreign/inconsistent lifecycle journal; never adopt")
                    require(self.state["mutex_inode"] == {"dev": before.st_dev, "ino": before.st_ino},
                            "Replaced lifecycle mutex; refuse split ownership")
                    require(time.time() >= self.state["last_epoch"], "Lifecycle clock rollback")
                    verified = True
                else:
                    require(operation == "register", "Registration must precede lifecycle operations")
                    now = time.time()
                    self.state = {"scope_id": SCOPE, "contract_sha256": self.contract_sha,
                                  "source_sha256": self.contract["source_hashes"]["controller.py"],
                                  "phase": "registration-intent", "revision": 0, "started_epoch": now,
                                  "last_epoch": now, "deadline_epoch": None, "completed": False}
                    self.state["mutex_inode"] = {"dev": before.st_dev, "ino": before.st_ino}
                    self.save()
                    verified = True
                return getattr(self, operation.replace("-", "_"))()
            except (RuntimeError, OSError, subprocess.SubprocessError, KeyError, ValueError) as error:
                if verified and self.disk_sha is not None:
                    self.state["failure"] = {"operation": operation, "type": type(error).__name__,
                                             "captured_epoch": time.time(), "phase": self.state["phase"]}
                    self.save()
                raise
            finally:
                self.locked = False

    def identity(self, postboot=False):
        self.sources()
        self.bootstrap.validate_install(self.root, self.contract_sha, time.time(),
                                        self.bootstrap.token_metadata(TOKEN))
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        require(platform.machine() == "x86_64"
                and platform.release() == (KERNEL if postboot else "7.0.0-38-generic")
                and ((boot != OLD_BOOT and re.fullmatch("[a-f0-9-]{36}", boot)) if postboot else boot == OLD_BOOT),
                "Actual controller physical boot/kernel mismatch; no oldboot replay")
        release = dict(line.split("=", 1) for line in read(Path("/usr/lib/os-release"), 0o644).decode().splitlines()
                       if "=" in line)
        require(release.get("ID", "").strip('"') == "ubuntu"
                and release.get("VERSION_ID", "").strip('"') == "26.04", "Native Ubuntu release changed")
        if postboot:
            require(self.state.get("new_boot_id", boot) == boot, "Different second boot; never rebind")
        require(file_sha(Path(K[0]).resolve(strict=True), 0o755) == CLIENT, "Native client changed")
        versions = self.kube("version", "-o", "json")
        require({key: versions[key]["gitVersion"] for key in ("clientVersion", "serverVersion")} ==
                {"clientVersion": VERSION, "serverVersion": VERSION}, "API/client version drift")
        require(self.get("namespace", "kube-system")["metadata"]["uid"] == self.contract["cluster_uid"],
                "Different Kubernetes cluster")
        node_scope(self.rows("nodes"), self.contract, boot, postboot)
        require(self.get("helmrelease", "kured", "monitoring")["spec"].get("suspend") is True,
                "Kured must remain suspended")
        current = self.bootstrap.token_metadata(TOKEN)
        self.bootstrap.validate_token_confirmation(self.contract, current, time.time())
        binding = self.h.apparmor_binding()
        binary = Path(binding["containerd_path"]).resolve(strict=True)
        require(str(binary) == binding["containerd_resolved_path"]
                and file_sha(binary, 0o755) == binding["containerd_sha256"]
                and command([str(binary), "--version"]).decode().strip() ==
                "containerd github.com/k3s-io/containerd v2.2.10-k3s1 " + binding["containerd_revision"],
                "Pinned native containerd binding changed")
        require(file_sha(Path("/etc/apparmor.d") / PROFILE, 0o644) == binding["profile_sha256"]
                and self.h._enforced_profile_raw_digest(
                    Path("/sys/kernel/security/apparmor/policy/profiles"),
                    Path("/sys/kernel/security/apparmor/profiles").read_text()) ==
                binding["profile_raw_sha256"], "Persistently enforced controller profile changed")
        native = self.unit_status("apparmor.service")
        require(native["LoadState"] == "loaded" and native["ActiveState"] == "active"
                and native["UnitFileState"] == "enabled", "AppArmor boot service changed")
        native = self.unit_status("rke2-server.service")
        require(native["LoadState"] == "loaded" and native["ActiveState"] == "active"
                and native["MainPID"].isdigit() and int(native["MainPID"]) > 1
                and native["ControlPID"] == "0", "Actual RKE2 server is not stably active")
        if not postboot and self.state.get("rke2_pid"):
            require(native["MainPID"] == self.state["rke2_pid"],
                    "Unexpected pre-reboot RKE2 restart; no replay or implicit service exception")
        return boot

    def historical_health(self):
        frozen = self.contract["historical_frozen_sha"]
        require(file_sha(ORIGINAL / "state.json", 0o600) == frozen["original_state_sha256"]
                and file_sha(RESTORATION / "restoration-state.json", 0o600) ==
                frozen["restoration_state_sha256"], "Historical journal changed; never rewrite it")
        restored = json.loads(read(RESTORATION / "restoration-state.json", 0o600))
        require(restored["completed"] is True and restored["maintenance_success"] is False
                and restored["phase"] == "external-failed-run-recovered" and restored["owned_lock_absent"] is True
                and restored["restoration_source_sha256"] == RESTORATION_SHA,
                "Genuine separate original restoration is not terminal")
        probe = module(PROBE, PROBE_SHA, "controller_historical_readonly_probe")
        old, coordinator, original = probe.load_original()
        require(original["completed"] is False and original["host_complete"] is False
                and old.source_bindings() == coordinator.plan["source_bindings"],
                "Original failed boundary/source changed")
        restoration = module(RESTORATION / "restoration.py", RESTORATION_SHA,
                             "controller_historical_readonly_retirement")
        restoration.old_units_idle(old)
        for unit, data in restoration.unit_bytes().items():
            require(read(Path("/etc/systemd/system") / unit, 0o644) == data,
                    "Historical restoration unit changed")
            native = old.h.worker_unit_status(unit)
            require(native["ActiveState"] in ("inactive", "failed") and native["Job"] == "0",
                    "Historical restoration is still active")
            if unit.endswith(".service"):
                require(native["MainPID"] == native["ControlPID"] == "0",
                        "Historical restoration children remain")
                old.h.worker_cgroup_empty(unit, native)
        for name in (restoration.PREFIX + ".timer", restoration.OLD_PREFIX + "-guard.timer"):
            require(self.unit_status(name)["UnitFileState"] == "disabled",
                    "Historical recovery retry remains enabled")
        require(len(coordinator.plan["controllers"]) == 37 and len(coordinator.plan["temporary_pdbs"]) == 10,
                "Full historical 37-controller/10-budget scope required")
        # These are pure observers, not the old CLI, grants, host audit or full_health dispatcher.
        old.cold_storage(coordinator.plan, coordinator.policy, coordinator.api)
        old.native_gate(coordinator.plan, coordinator.policy, coordinator.api, returned=True)
        coordinator.original_state()
        coordinator.ha_restored()
        for row in coordinator.plan["temporary_pdbs"]:
            coordinator.replicas_ready(row["workload"])
        for row in coordinator.plan["migration"]["controllers"]:
            coordinator.replicas_ready(row)
        for row in coordinator.plan["migration"]["claims"]:
            pvc = coordinator.api.get("persistentvolumeclaims", row["namespace"], row["name"])
            pv = coordinator.api.get("persistentvolumes", name=row["pv"])
            require(pvc["metadata"]["uid"] == row["uid"] and sha(canonical(pvc["spec"])) == row["spec_sha256"]
                    and pv["metadata"]["uid"] == row["pv_uid"]
                    and sha(canonical(pv["spec"])) == row["pv_spec_sha256"], "Historical claim/PV drift")
        for url in coordinator.plan["application_probes"]:
            with old.m.urllib.request.urlopen(url, timeout=15) as response:
                require(response.status == 200, "Strict historical native HTTPS probe failed")
        return {"frozen": frozen, "controllers": 37, "budgets": 10}

    def native_workers(self):
        ns = self.policy["storage_namespace"]
        for resource in ("engines.longhorn.io", "replicas.longhorn.io"):
            require(not any(row["spec"].get("nodeID") == NODE
                            or row["status"].get("currentNodeID") == NODE
                            for row in self.rows(resource, ns)),
                    "Controller storage placement changed; no engine/replica restart exception")
        result = {}
        for resource in ("daemonsets", "helmreleases", "instancemanagers.longhorn.io",
                         "poddisruptionbudgets", "nodes.longhorn.io"):
            rows = self.rows(resource, ns)
            result[resource] = sorted(
                ({"name": row["metadata"]["name"], "uid": row["metadata"]["uid"],
                  "spec_sha256": sha(canonical(row["spec"]))} for row in rows), key=lambda row: row["name"])
        pods = self.rows("pods", ns)
        result["pods"] = sorted(
            ({"name": p["metadata"]["name"], "uid": p["metadata"]["uid"],
              "node": p["spec"].get("nodeName"), "spec_sha256": self.m.pending_spec_hash(p),
              "images": [s["imageID"] for s in p["status"].get("containerStatuses", [])],
              "restarts": [s["restartCount"] for s in p["status"].get("containerStatuses", [])]}
             for p in pods if p["metadata"].get("labels", {}).get("app") == "longhorn-manager"
             or any(o.get("kind") == "InstanceManager" for o in p["metadata"].get("ownerReferences", []))),
            key=lambda row: row["name"])
        require(result["pods"] and all(p["node"] in WORKER_BOOTS for p in result["pods"]),
                "No controller-hosted manager exception is authorized")
        return result

    def lock_value(self):
        return {"apiVersion": "v1", "kind": "ConfigMap",
                "metadata": {"name": "operator-node-maintenance", "namespace": "kube-system",
                             "labels": {"node-maintenance/controller-scope": SCOPE}},
                "data": {"scope_id": SCOPE, "contract_sha256": self.contract_sha,
                         "node": NODE, "deadline_epoch": "null"}}

    def cluster_lock(self, absent=False):
        value = self.matching("configmaps", "operator-node-maintenance", "kube-system")
        if absent:
            require(value is None, "Competing node maintenance lock present")
            return
        require(value is not None and value["metadata"]["uid"] == self.state.get("lock_uid")
                and value["data"] == self.lock_value()["data"]
                and value["metadata"].get("labels") == self.lock_value()["metadata"]["labels"]
                and not value["metadata"].get("deletionTimestamp"),
                "Missing/replaced/foreign maintenance lock")
        return value

    def health(self, postboot=False, absent_lock=False):
        boot = self.identity(postboot)
        self.cluster_lock(absent_lock)
        approved = self.contract["plan"]["reviewed_plex_downtime"]
        observed = self.m.reviewed_plex_downtime(self.policy, self.rows("pods"))
        plex_readiness_review(self.policy, observed)
        require(observed == approved, "Plex Ready worker1 observation/Pod UID changed; no downtime authority")
        historical = self.historical_health()
        storage_policy = self.m.profile_policy(self.policy, "worker1")
        counts = self.m.health({**storage_policy, "_quarantine": self.contract["plan"]["quarantine"]})
        native = self.native_workers()
        if "native_workers" in self.state:
            require(native == self.state["native_workers"],
                    "Dedicated controller scope preserves BOTH worker native UID/spec/image/restart/PDB bindings")
        if postboot:
            active, completed, _ = self.drain_inventory()
            require(not active
                    and set(self.state["drain"]["preserved_completed_uids"]).issubset(completed),
                    "Postboot controller evictables/forensic preservation changed")
        return {"boot_id": boot, "historical": historical, "storage": counts, "native_workers": native}

    def unit_status(self, name):
        keys = ("LoadState", "ActiveState", "SubState", "UnitFileState", "MainPID", "ControlPID",
                "Job", "FragmentPath", "DropInPaths", "ControlGroup", "NeedDaemonReload")
        result = subprocess.run(["/usr/bin/systemctl", "show", name,
                                 *(a for k in keys for a in ("-p", k))],
                                capture_output=True, timeout=60)
        value = dict(line.split("=", 1) for line in result.stdout.decode().splitlines() if "=" in line)
        require(result.returncode == 0 or result.returncode == 1 and value.get("LoadState") == "not-found",
                "Native systemd observation failed; no fabricated unit status")
        require(set(keys) <= set(value), "Incomplete native systemd status")
        return value

    def unit_identity(self):
        require(read(UNIT_PATH, 0o644) == unit_bytes(self.contract_sha), "Owned boot unit source changed")
        publication = self.state["unit_publication"]
        meta = checked(UNIT_PATH, 0o644)
        require((meta.st_dev, meta.st_ino) == (publication["dev"], publication["ino"]),
                "Owned boot unit replaced; never adopt")
        value = self.unit_status(UNIT)
        require(value["LoadState"] == "loaded" and value["FragmentPath"] == str(UNIT_PATH)
                and value["DropInPaths"] == "" and value["NeedDaemonReload"] == "no",
                "Unit has foreign fragment/dropins or stale manager binding")
        return value

    def register(self):
        require(self.state["phase"] == "registration-intent" and not self.state.get("registration_started"),
                "Never replay partial registration")
        result = self.health(absent_lock=True)
        self.host_readiness()
        self.bootstrap.owned_directory(UNIT_PATH.parent, 0o755)
        require(not os.path.lexists(UNIT_PATH), "Existing boot unit must not be adopted")
        self.phase("registration-intent", registration_started=True,
                   native_workers=result["native_workers"], initial_health=result,
                   rke2_pid=self.unit_status("rke2-server.service")["MainPID"],
                   initial_boot_selection=self.boot_selection())
        self.state["unit_publication"] = exclusive(UNIT_PATH, unit_bytes(self.contract_sha), 0o644)
        self.save()
        command(["/usr/bin/systemctl", "daemon-reload"])
        native = self.unit_identity()
        require(native["ActiveState"] == "inactive" and native["UnitFileState"] == "disabled"
                and native["Job"] == "0" and native["MainPID"] == native["ControlPID"] == "0",
                "Registration publishes only an inert, disabled boot unit")
        self.cluster_lock(absent=True)
        lock = self.kube("create", "--dry-run=server", "-f", "-", "-o", "json", value=self.lock_value())
        require(lock["data"] == self.lock_value()["data"], "Maintenance lock admission altered scope")
        self.phase("lock-create-intent")
        lock = self.kube("create", "-f", "-", "-o", "json", value=self.lock_value())
        require(lock["metadata"].get("uid"), "Uncertain lock create; never adopt a later UID")
        self.state["lock_uid"] = lock["metadata"]["uid"]
        self.save()
        self.cluster_lock()
        self.phase("registered")

    def verify_prepare(self):
        require(self.state["phase"] == "registered", "Verify preparation only once before snapshot intent")
        self.health()
        ready = json.loads(read(PUBLIC / "ready.json"))
        recovery_identity(ready, self.contract)
        require(ready["scope_id"] == SCOPE and ready["node"] == NODE and ready["boot_id"] == OLD_BOOT
                and ready["native_uid"] == 0
                and ready["source_sha256"] == self.contract["source_hashes"]["recovery.py"]
                and ready["host_helper_sha256"] == HOST_SHA and ready["snapshot_created"] is False
                and ready["encrypted_backup_verified"] is False
                and ready["tool_sha256"] == file_sha(self.root / "etcdutl", 0o555)
                and ready["captured_epoch"] >= self.state["started_epoch"],
                "Fresh native scoped encrypted recovery preparation required")
        self.phase("prepared", ready_sha256=sha(read(PUBLIC / "ready.json")))

    def backup(self):
        require(self.state["phase"] == "prepared" and os.isatty(0), "Private native TTY backup only once")
        self.health()
        require(sha(read(PUBLIC / "ready.json")) == self.state["ready_sha256"], "Recovery ready receipt changed")
        self.phase("backup-intent", backup_started_epoch=time.time())
        result = subprocess.run(["/usr/bin/python3", "-I", "-B", str(self.root / "recovery.py"), "backup"],
                                env={**os.environ, "LC_ALL": "C"})
        require(result.returncode == 0, "Private encrypted recovery failed; never replay or reboot")
        proof = self.backup_proof()
        self.phase("backup-verified", backup_sha256=sha(read(PUBLIC / "backup-verified.json")),
                   recovery_proof=proof)

    def backup_proof(self):
        raw = read(PUBLIC / "backup-verified.json")
        if self.state.get("backup_sha256"):
            require(sha(raw) == self.state["backup_sha256"], "Verified recovery receipt changed")
        value = json.loads(raw)
        recovery_receipt(value, self.contract, self.state["backup_started_epoch"], time.time())
        snapshot = Path(value["snapshot_path"])
        require(snapshot.parent == Path("/var/lib/rancher/rke2/server/db/snapshots")
                and snapshot.name.startswith("controller-protected-" + SCOPE + "-")
                and file_sha(snapshot, 0o600) == value["snapshot_sha256"], "Native source snapshot changed")
        ready = json.loads(read(PUBLIC / "ready.json"))
        require(sha(read(PUBLIC / "ready.json")) == self.state["ready_sha256"]
                and file_sha(self.root / "etcdutl", 0o555) == ready["tool_sha256"],
                "Native snapshot validator changed")
        status = json.loads(command(["unshare", "--net", "--", str(self.root / "etcdutl"),
                                     "snapshot", "status", str(snapshot), "--write-out=json"]))
        require(status.get("revision") == value["native_revision"]
                and status.get("totalKey") == value["native_keys"]
                and self.h.validate_snapshot(snapshot) == value["snapshot_sha256"],
                "Native verified snapshot status/footer changed")
        local = self.root / "snapshot.gpg"
        offnode = Path("/mnt/homelab-recovery") / ("controller-" + SCOPE) / "snapshot.gpg"
        require(value["off_node_path"] == str(offnode) and value["ciphertext_size"] == local.stat().st_size > 0
                and self.h.recovery_directory("/mnt/homelab-recovery") == offnode.parent.parent,
                "Private offnode encrypted recovery mount/path changed")
        checked(offnode.parent, 0o700, directory=True)
        require(file_sha(local, 0o600) == file_sha(offnode, 0o600) == value["ciphertext_sha256"],
                "Verified exclusive local/offnode ciphertext changed")
        for path, field in ((snapshot, "source_snapshot_stat"), (local, "local_ciphertext_stat"),
                            (offnode, "off_node_ciphertext_stat")):
            require(self.bootstrap.file_binding(checked(path, 0o600)) == value[field],
                    "Verified snapshot/ciphertext inode/stat binding changed; never adopt identical replacement")
        return value

    def drain_inventory(self):
        pods = self.rows("pods")
        return controller_pods(pods, self.rows("daemonsets"), self.get("node", NODE))

    def eviction_gate(self, pod):
        meta, spec = pod["metadata"], pod["spec"]
        owners = meta.get("ownerReferences", [])
        require(spec.get("nodeName") == NODE and meta.get("uid") and meta.get("resourceVersion")
                and not meta.get("deletionTimestamp") and pod["status"].get("phase") not in ("Succeeded", "Failed")
                and len(owners) == 1 and owners[0].get("controller") is True,
                "Only a fresh genuine managed active Pod may be ordinarily evicted")
        resources = {"ReplicaSet": "replicasets", "StatefulSet": "statefulsets",
                     "Job": "jobs", "ReplicationController": "replicationcontrollers"}
        owner = owners[0]
        require(owner.get("kind") in resources, "Unreviewed eviction owner")
        require(owner.get("apiVersion") == {"ReplicaSet": "apps/v1", "StatefulSet": "apps/v1",
                                          "Job": "batch/v1", "ReplicationController": "v1"}[owner["kind"]],
                "Eviction owner API changed")
        current = self.get(resources[owner["kind"]], owner["name"], meta["namespace"])
        require(current["metadata"]["uid"] == owner["uid"] and not current["metadata"].get("deletionTimestamp"),
                "Eviction owner replaced")
        selector = current["spec"].get("selector")
        require(selector is not None and (
            all(meta.get("labels", {}).get(k) == v for k, v in selector.items())
            if owner["kind"] == "ReplicationController" else
            self.m.matches(selector, meta.get("labels", {}))), "Eviction Pod does not match its genuine owner")
        if owner["kind"] == "ReplicaSet" and current["metadata"].get("ownerReferences"):
            parent = current["metadata"]["ownerReferences"]
            require(len(parent) == 1 and parent[0].get("kind") == "Deployment"
                    and parent[0].get("apiVersion") == "apps/v1" and parent[0].get("controller") is True,
                    "Unproven ReplicaSet parent")
            deployment = self.get("deployments", parent[0]["name"], meta["namespace"])
            require(deployment["metadata"]["uid"] == parent[0]["uid"]
                    and not deployment["metadata"].get("deletionTimestamp")
                    and self.m.matches(deployment["spec"]["selector"], meta.get("labels", {})),
                    "Eviction Deployment owner drift")
        require(not any(v.get("emptyDir") is not None or v.get("hostPath") is not None
                        for v in spec.get("volumes", [])), "No emptyDir/host-local data-loss authority")
        for volume in spec.get("volumes", []):
            claim = volume.get("persistentVolumeClaim", {}).get("claimName")
            if claim:
                pvc = self.get("persistentvolumeclaims", claim, meta["namespace"])
                require(pvc["status"].get("phase") == "Bound" and pvc["spec"].get("volumeName"),
                        "Unbound eviction PVC")
                pv = self.get("persistentvolumes", pvc["spec"]["volumeName"])
                require(not any(pv["spec"].get(k) for k in ("nodeAffinity", "local", "hostPath")),
                        "Locality-constrained eviction PV")
        candidates = [n for n in self.rows("nodes") if n["metadata"]["name"] in WORKER_BOOTS]
        require(any(not self.m.scheduling_blockers(NODE, n, self.rows("pods"))
                    for n in candidates), "No guarded worker scheduling/capacity destination")
        for pdb in self.rows("poddisruptionbudgets", meta["namespace"]):
            if self.m.matches(pdb["spec"].get("selector"), meta.get("labels", {})):
                require(pdb["status"].get("observedGeneration", 0) >= pdb["metadata"].get("generation", 1)
                        and pdb["status"].get("disruptionsAllowed", 0) > 0,
                        "Native PDB blocks ordinary eviction; never force/relax it")
        return {"apiVersion": "policy/v1", "kind": "Eviction",
                "metadata": {"name": meta["name"], "namespace": meta["namespace"]},
                "deleteOptions": {"preconditions": {"uid": meta["uid"], "resourceVersion": meta["resourceVersion"]}}}

    def drain(self):
        active, completed, exempt = self.drain_inventory()
        self.phase("drain-checking", drain={"preserved_completed_uids": completed, "exempt_uids": exempt,
                                           "no_op": not active, "evictions": []})
        for original in active:
            self.health()
            current = self.get("pod", original["metadata"]["name"], original["metadata"]["namespace"])
            require(current["metadata"]["uid"] == original["metadata"]["uid"], "Eviction Pod replaced")
            request = self.eviction_gate(current)
            url = ("/api/v1/namespaces/" + current["metadata"]["namespace"] +
                   "/pods/" + current["metadata"]["name"] + "/eviction")
            command([*K, "create", "--raw=" + url + "?dryRun=All", "-f", "-"], request)
            self.health()
            fresh = self.get("pod", current["metadata"]["name"], current["metadata"]["namespace"])
            require(fresh["metadata"]["uid"] == current["metadata"]["uid"], "Eviction Pod UID changed after admission")
            request = self.eviction_gate(fresh)
            logs = {}
            for container in fresh["spec"].get("containers", []):
                logs[container["name"]] = sha(command([*K, "logs", fresh["metadata"]["name"],
                    "-n", fresh["metadata"]["namespace"], "-c", container["name"],
                    "--tail=40", "--limit-bytes=4096"]))
            events = self.rows("events", fresh["metadata"]["namespace"])
            entry = {"uid": fresh["metadata"]["uid"], "request": request, "phase": "eviction-intent",
                     "evidence": {"log_sha256": logs, "pod_spec_sha256": sha(canonical(fresh["spec"])),
                                  "phase": fresh["status"].get("phase"),
                                  "mounts": [
                                      {"container": c["name"], "name": v["name"], "mount_path": v["mountPath"],
                                       "read_only": v.get("readOnly", False)}
                                      for c in fresh["spec"].get("containers", [])
                                      for v in c.get("volumeMounts", [])],
                                  "termination": [
                                      {"name": s["name"],
                                       "current": {k: v for k, v in s.get("state", {}).get("terminated", {}).items()
                                                   if k in ("exitCode", "reason", "startedAt", "finishedAt", "signal")},
                                       "previous": {k: v for k, v in s.get("lastState", {}).get("terminated", {}).items()
                                                    if k in ("exitCode", "reason", "startedAt", "finishedAt", "signal")}}
                                      for s in fresh["status"].get("containerStatuses", [])],
                                  "event_reasons": [e.get("reason") for e in events
                                                    if e.get("involvedObject", {}).get("uid") == fresh["metadata"]["uid"]]}}
            self.state["drain"]["evictions"].append(entry)
            self.save()
            command([*K, "create", "--raw=" + url, "-f", "-"], request)
            end = time.monotonic() + 900
            while True:
                pending = self.matching("pods", fresh["metadata"]["name"], fresh["metadata"]["namespace"])
                if pending is None:
                    break
                require(pending["metadata"]["uid"] == entry["uid"], "Foreign replacement during ordinary drain")
                require(time.monotonic() < end, "Ordinary eviction not complete; never force")
                time.sleep(2)
            entry["phase"] = "absent"
            self.save()
            self.wait_ready_pods()
        remaining, preserved, _ = self.drain_inventory()
        require(not remaining and set(completed).issubset(preserved),
                "Active controller evictables remain or forensic completed Pods disappeared")
        self.health()
        self.phase("drained")

    def wait_ready_pods(self):
        end = time.monotonic() + 900
        while True:
            self.identity()
            self.cluster_lock()
            pods = self.rows("pods")
            if all(p["status"].get("phase") in ("Succeeded", "Failed") or self.m.pod_ready(p) for p in pods):
                self.health()
                return
            require(time.monotonic() < end, "Ordinary eviction recovery did not become Ready; never force")
            time.sleep(5)

    def boot_selection(self):
        defaults = Path("/etc/default/grub").read_text()
        grub = Path("/boot/grub/grub.cfg").read_text()
        env = command(["/usr/bin/grub-editenv", "/boot/grub/grubenv", "list"]).decode()
        selection = self.bootstrap.boot_selection(defaults, grub, env, KERNEL)
        for name in ("vmlinuz-", "initrd.img-"):
            checked(Path("/boot") / (name + KERNEL), 0o600)
        require(self.h.installed("linux-generic"), "Supported pinned kernel metapackage missing")
        return selection

    def packages(self):
        require(self.state["phase"] == "drained", "Package work cannot replay an issued host intent")
        self.health()
        before = self.host_readiness()
        require(command(["/usr/bin/dpkg", "--audit"]).strip() == b""
                and command(["/usr/bin/apt-mark", "showhold"]).strip() == b"", "dpkg/held package gate")
        self.phase("apt-refresh-intent", host_before=before)
        command(["/usr/bin/apt-get", "update", "--error-on=any"], timeout=None)
        refreshed = self.h.audit()
        simulation = command(["/usr/bin/apt-get", "-s", "--no-remove", "--with-new-pkgs", "upgrade"]).decode()
        require(not any(line.startswith("Remv ") for line in simulation.splitlines())
                and refreshed["pending_packages"] == self.contract["plan"]["bindings"][NODE]["pending_packages"],
                "APT refresh changed approved candidates/removals; stop, never silently reapprove")
        self.health()
        self.backup_proof()
        self.phase("apt-upgrade-intent", refreshed_candidates=refreshed["pending_packages"])
        command(["/usr/bin/apt-get", "-y", "--no-remove", "--with-new-pkgs",
                 "-o", "Dpkg::Options::=--force-confold", "upgrade"], timeout=None)
        require(command(["/usr/bin/dpkg", "--audit"]).strip() == b"", "Post-package dpkg audit failed")
        self.identity()
        selection = self.boot_selection()
        self.phase("packages-complete", boot_selection=selection, packages_completed_epoch=time.time())

    def host_readiness(self):
        before = self.h.audit()
        require(before["name"] == NODE and before["os"] == "ubuntu" and before["os_version"] == "26.04"
                and before["architecture"] == "x86_64" and before["boot_id"] == OLD_BOOT
                and before["root_free_bytes"] >= 4 * 1024**3
                and before["boot_free_bytes"] >= 512 * 1024**2
                and before["memory_available_bytes"] >= 1536 * 1024**2
                and before["sunreclaim_bytes"] < 1024**3 and before["kernel_metapackage_installed"],
                "Fresh controller host identity/disk/memory/slab gate failed")
        return before

    def headless(self):
        require(self.state["phase"] == "packages-complete", "No headless replay after uncertain host mutation")
        self.health()
        self.phase("headless-intent", headless_units=[])
        command(["/usr/bin/systemctl", "set-default", "multi-user.target"])
        for unit in HEADLESS:
            native = self.unit_status(unit)
            if native["LoadState"] == "not-found":
                self.state["headless_units"].append({"unit": unit, "phase": "not-found"})
                self.save()
                continue
            entry = {"unit": unit, "phase": "mask-intent"}
            self.state["headless_units"].append(entry)
            self.save()
            command(["/usr/bin/systemctl", "mask", "--now", unit])
            entry["phase"] = "masked"
            self.save()
        self.headless_audit()
        self.phase("headless-complete")

    def headless_audit(self):
        require(command(["/usr/bin/systemctl", "get-default"]).decode().strip() == "multi-user.target",
                "Actual headless boot target failed")
        for name in HEADLESS:
            value = self.unit_status(name)
            require(value["LoadState"] == "not-found" or
                    value["UnitFileState"] == "masked" and value["ActiveState"] == "inactive"
                    and value["Job"] == "0", "Authorized headless unit is not inert/masked")

    def execute(self):
        require(self.state["phase"] == "backup-verified", "Execute only the exact completed new recovery attempt")
        self.health()
        self.backup_proof()
        self.drain()
        self.packages()
        self.headless()
        self.health()
        self.headless_audit()
        self.backup_proof()
        selection = self.boot_selection()
        active, completed, _ = self.drain_inventory()
        require(not active and set(self.state["drain"]["preserved_completed_uids"]).issubset(completed),
                "Controller no-op/ordinary drain changed before reboot")
        native = self.unit_identity()
        require(native["ActiveState"] == "inactive" and native["UnitFileState"] == "disabled"
                and native["Job"] == "0", "Boot guard was activated before authorized reboot")
        self.phase("boot-guard-enable-intent", final_boot_selection=selection)
        command(["/usr/bin/systemctl", "enable", UNIT])
        require(self.unit_identity()["UnitFileState"] == "enabled", "Native boot guard enable failed")
        self.health()
        self.backup_proof()
        self.headless_audit()
        self.boot_selection()
        self.phase("reboot-intent", reboot_authorized_epoch=time.time(), host_packages_complete=True)
        command(["/usr/bin/systemctl", "reboot"], timeout=60)
        # An accepted reboot request is not a newboot or a completed maintenance receipt.

    def canary(self, boot):
        require("canary" not in self.state, "Never replay or adopt an issued canary attempt")
        expected = manifest(boot)
        name = expected["metadata"]["name"]
        require(self.matching("pods", name, "kube-system") is None, "Foreign preexisting canary")
        priority = self.get("priorityclass", "application-low")
        require(priority["metadata"]["uid"] == PRIORITY_UID and priority["value"] == 100
                and priority["preemptionPolicy"] == "Never" and not priority.get("globalDefault", False),
                "Pinned nonpreempting PriorityClass changed")
        admitted = self.kube("create", "--dry-run=server", "-f", "-", "-o", "json", value=expected)
        pod_scope(admitted, boot, admission=True)
        self.health(postboot=True)
        entry = self.state["canary"] = {"phase": "create-intent", "name": name, "boot_id": boot,
                                       "manifest_sha256": sha(canonical(expected))}
        self.save()
        value = self.kube("create", "-f", "-", "-o", "json", value=expected)
        require(value["metadata"].get("uid"), "Uncertain canary creation; no UID adoption")
        entry.update(uid=value["metadata"]["uid"], phase="created")
        self.save()
        pod_scope(value, boot, entry["uid"])
        end = time.monotonic() + 180
        while value.get("status", {}).get("phase") not in ("Succeeded", "Failed"):
            require(time.monotonic() < end, "Bounded canary observation failed; retain own intent")
            time.sleep(2)
            value = self.matching("pods", name, "kube-system")
            require(value is not None, "Canary disappeared before capture")
            pod_scope(value, boot, entry["uid"])
        self.capture_canary(value)
        self.cleanup()
        accepted_result(entry["result"])

    def capture_canary(self, value):
        entry = self.state["canary"]
        pod_scope(value, entry["boot_id"], entry["uid"])
        statuses = value["status"].get("containerStatuses", [])
        require(len(statuses) == 1 and statuses[0]["name"] == "canary", "Unexpected canary status")
        status = statuses[0]
        termination = status["state"].get("terminated", {})
        logs = command([*K, "logs", entry["name"], "-n", "kube-system", "-c", "canary",
                        "--tail=30", "--limit-bytes=4096"]).decode()
        events = self.kube("get", "events", "-n", "kube-system",
                          "--field-selector=involvedObject.uid=" + entry["uid"], "-o", "json")["items"]
        entry.update(phase="observed", result={
            "phase": value["status"]["phase"], "node": value["spec"].get("nodeName"),
            "exit_code": termination.get("exitCode"), "restart_count": status["restartCount"],
            "image_id": status["imageID"], "logs": logs, "termination": termination,
            "events": [{k: e.get(k) for k in ("type", "reason", "message", "lastTimestamp")} for e in events],
            "verified_epoch": time.time()})
        self.save()

    def cleanup(self):
        entry = self.state.get("canary")
        require(entry and entry.get("uid"), "Uncertain create has no owned UID; never adopt/delete it")
        self.identity(postboot=True)
        self.cluster_lock()
        value = self.matching("pods", entry["name"], "kube-system")
        if value is None:
            require(entry["phase"] in ("delete-intent", "deleted") and entry.get("result"),
                    "Canary disappeared without captured evidence/owned delete intent")
        else:
            pod_scope(value, entry["boot_id"], entry["uid"])
            if not entry.get("result"):
                require(value["status"].get("phase") in ("Succeeded", "Failed"),
                        "Do not delete a still-running/unobserved canary")
                self.capture_canary(value)
            options = {"apiVersion": "v1", "kind": "DeleteOptions", "gracePeriodSeconds": 10,
                       "preconditions": {"uid": entry["uid"], "resourceVersion": value["metadata"]["resourceVersion"]}}
            entry.update(phase="delete-intent", delete_options=options)
            self.save()
            self.kube("delete", "--raw=/api/v1/namespaces/kube-system/pods/" + entry["name"],
                      "-f", "-", value=options)
            end = time.monotonic() + 60
            while True:
                current = self.matching("pods", entry["name"], "kube-system")
                if current is None:
                    break
                require(current["metadata"]["uid"] == entry["uid"], "Foreign replacement during canary cleanup")
                require(time.monotonic() < end, "Ordinary canary cleanup not complete; never force")
                time.sleep(2)
        entry.update(phase="deleted", absent=True, deleted_epoch=time.time())
        self.save()

    def postboot(self):
        require(self.state["phase"] in ("reboot-intent", "postboot-checking", "postboot-health",
                                       "boot-guard-disable-intent", "lock-delete-intent"),
                "No postboot acceptance before a bound host/reboot intent")
        require(self.state.get("host_packages_complete") is True, "Native host work never completed")
        self.wait_postboot_api()
        boot = self.identity(postboot=True)
        self.headless_audit()
        require(not Path("/run/reboot-required").exists(), "New boot still requires a reboot")
        if self.state["phase"] == "boot-guard-disable-intent":
            require(self.unit_identity()["UnitFileState"] == "disabled",
                    "Uncertain boot-unit disable is not replayed")
            require(self.state["canary"]["absent"], "Canary cleanup regressed")
            accepted_result(self.state["canary"]["result"])
            self.health(postboot=True)
            self.phase("lock-delete-intent")
        if self.state["phase"] != "lock-delete-intent":
            self.phase("postboot-checking", new_boot_id=boot)
            self.health(postboot=True)
            if "canary" not in self.state:
                self.canary(boot)
            else:
                require(self.state["canary"].get("uid"), "Uncertain canary create cannot be adopted")
                self.cleanup()
                accepted_result(self.state["canary"]["result"])
            require(self.state["canary"].get("absent") is True, "Canary cleanup must precede completion")
            self.phase("postboot-health")
            samples = []
            for _ in range(3):
                samples.append(self.health(postboot=True))
                time.sleep(10)
            self.state["postboot_health"] = samples
            self.save()
            native = self.unit_identity()
            own_running = native["MainPID"] == str(os.getpid()) and native["ControlPID"] == "0"
            require(own_running or native["ActiveState"] in ("inactive", "failed")
                    and native["MainPID"] == native["ControlPID"] == "0" and native["Job"] == "0",
                    "Foreign/competing boot guard process; do not stop it")
            self.phase("boot-guard-disable-intent")
            command(["/usr/bin/systemctl", "disable", UNIT])
            require(self.unit_identity()["UnitFileState"] == "disabled", "Boot retry remains enabled")
            self.phase("lock-delete-intent")
        lock = self.matching("configmaps", "operator-node-maintenance", "kube-system")
        if lock is not None:
            lock = self.cluster_lock()
            self.health(postboot=True)
            options = {"apiVersion": "v1", "kind": "DeleteOptions",
                       "preconditions": {"uid": lock["metadata"]["uid"],
                                         "resourceVersion": lock["metadata"]["resourceVersion"]}}
            self.state["lock_delete_options"] = options
            self.save()
            self.kube("delete", "--raw=/api/v1/namespaces/kube-system/configmaps/operator-node-maintenance",
                      "-f", "-", value=options)
        else:
            require(self.state.get("lock_delete_options"), "Lock disappeared without owned cleanup intent")
        result = self.health(postboot=True, absent_lock=True)
        require(self.state["canary"]["absent"] and self.state["canary"]["phase"] == "deleted"
                and self.unit_identity()["UnitFileState"] == "disabled", "Cleanup regressed before completion")
        accepted_result(self.state["canary"]["result"])
        self.phase("completed", completed=True, completed_epoch=time.time(), final_health=result,
                   owned_cluster_lock_absent=True, unit_inactivity_audited=False,
                   maintenance_success=True, restore_exercise_performed=False)

    def wait_postboot_api(self):
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        require(boot != OLD_BOOT and re.fullmatch("[a-f0-9-]{36}", boot)
                and platform.release() == KERNEL and self.state.get("new_boot_id", boot) == boot,
                "Only the actual first new kernel44 boot may wait for API startup")
        self.sources()
        self.state["new_boot_id"] = boot
        self.save()
        end = time.monotonic() + 900
        while True:
            result = subprocess.run([*K, "get", "nodes", "-o", "json"],
                                    capture_output=True, timeout=40)
            if result.returncode == 0:
                nodes = json.loads(result.stdout)["items"]
                require({n["metadata"]["name"] for n in nodes} == set(self.contract["node_bindings"]),
                        "Startup cluster membership changed")
                ready = True
                for node in nodes:
                    name, info = node["metadata"]["name"], node["status"]["nodeInfo"]
                    binding = self.contract["node_bindings"][name]
                    require(node["metadata"]["uid"] == binding["uid"] and info["kubeletVersion"] == VERSION
                            and node["spec"].get("unschedulable", False) == (name == NODE),
                            "Startup node UID/version/cordon drift")
                    if name == NODE:
                        require(info["bootID"] in (OLD_BOOT, boot)
                                and info["kernelVersion"] in ("7.0.0-38-generic", KERNEL),
                                "Unrelated controller boot/kernel observed")
                        ready &= info["bootID"] == boot and info["kernelVersion"] == KERNEL
                    else:
                        require(info["bootID"] == binding["boot_id"] and info["kernelVersion"] == KERNEL,
                                "A worker changed during controller reboot")
                    ready &= any(c["type"] == "Ready" and c["status"] == "True"
                                 for c in node["status"]["conditions"])
                if ready:
                    probe = subprocess.run([*K, "get", "--raw=/readyz"], capture_output=True, timeout=40)
                    if probe.returncode == 0 and probe.stdout.strip() == b"ok":
                        return
            require(time.monotonic() < end, "Bounded native API/newboot readiness wait failed; retain protection")
            time.sleep(5)

    def verify_retired(self):
        require(self.state["phase"] == "completed" and self.state["completed"] is True,
                "Final owned-unit audit only after genuine completion")
        self.health(postboot=True, absent_lock=True)
        require(self.matching("pods", manifest(self.state["new_boot_id"])["metadata"]["name"], "kube-system") is None,
                "Canary name reappeared; do not delete/adopt it")
        if not os.path.lexists(UNIT_PATH):
            require(self.state.get("unit_retirement_intent") and self.state.get("unit_inactivity_audited")
                    and self.unit_status(UNIT)["LoadState"] == "not-found",
                    "Unit disappeared without owned audited retirement")
            self.state["unit_retired"] = True
            self.state["unit_retired_epoch"] = time.time()
            self.save()
            return
        native = self.unit_identity()
        require(native["ActiveState"] in ("inactive", "failed") and native["UnitFileState"] == "disabled"
                and native["Job"] == "0" and native["MainPID"] == native["ControlPID"] == "0",
                "Owned boot unit is not genuinely quiescent")
        group = native["ControlGroup"]
        if group:
            require(group.startswith("/") and ".." not in PurePosixPath(group).parts, "Foreign cgroup path")
            path = Path("/sys/fs/cgroup") / group.lstrip("/")
            if path.exists():
                require(not any(p.read_text().strip() for p in path.rglob("cgroup.procs")),
                        "Owned boot unit still has cgroup children")
        self.state["unit_inactivity_audited"] = True
        self.state["unit_retirement_intent"] = True
        self.save()
        require(read(UNIT_PATH, 0o644) == unit_bytes(self.contract_sha), "Unit changed during retirement")
        meta = checked(UNIT_PATH, 0o644)
        require((meta.st_dev, meta.st_ino) ==
                (self.state["unit_publication"]["dev"], self.state["unit_publication"]["ino"]),
                "Unit replaced during retirement")
        UNIT_PATH.unlink()
        sync(UNIT_PATH.parent)
        command(["/usr/bin/systemctl", "daemon-reload"])
        require(not os.path.lexists(UNIT_PATH) and self.unit_status(UNIT)["LoadState"] == "not-found",
                "Owned unit retirement incomplete")
        self.state["unit_retired"] = True
        self.state["unit_retired_epoch"] = time.time()
        self.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("register", "verify-prepare", "backup", "execute",
                                             "postboot", "cleanup", "verify-retired"))
    parser.add_argument("--directory", required=True)
    parser.add_argument("--contract-sha256", required=True)
    args = parser.parse_args()
    lifecycle = Lifecycle(args.directory, args.contract_sha256)
    lifecycle.mutex(args.operation)


if __name__ == "__main__":
    main()
