#!/usr/bin/env python3
"""Dedicated controller lifecycle. Source tests are not native authorization."""

import argparse
import copy
from contextlib import contextmanager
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
import sys
import time
from types import MethodType, SimpleNamespace


SCOPE = "c7e151209a4748e88ade6b557265eeed"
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
RKE2_CONFIG_ROOT = Path("/etc/rancher/rke2")
RKE2_CONFIG_DIR = RKE2_CONFIG_ROOT / "config.yaml.d"
PROC = Path("/proc")
RKE2_EXECUTABLE = Path("/usr/local/bin/rke2")
RKE2_EXECUTABLE_SHA = "298f240cee5678faacd6acfaabd000a1b8c60a2af388393e0e3bd21f25e46958"
RKE2_SERVICE_FRAGMENT = Path("/usr/local/lib/systemd/system/rke2-server.service")
RKE2_SERVICE_FRAGMENT_SHA = "30cb868bfbc40d69b3c3b7553493c50c17538f3a550c89ff2300d13bb66a61b1"
GRUB_CONFIG = Path("/boot/grub/grub.cfg")
RKE2_ENVIRONMENT_FILES = tuple(Path(name) for name in (
    "/etc/default/rke2-server", "/etc/sysconfig/rke2-server",
    "/usr/local/lib/systemd/system/rke2-server.env"))
SYSTEMD_ROOTS = tuple(Path(name) for name in
                     ("/etc/systemd", "/run/systemd", "/usr/local/lib/systemd", "/usr/lib/systemd"))
SYSTEMD_UNIT_ROOTS = tuple(Path(name) for name in (
    "/etc/systemd/system.control", "/run/systemd/system.control", "/run/systemd/transient",
    "/run/systemd/generator.early", "/etc/systemd/system", "/etc/systemd/system.attached",
    "/run/systemd/system", "/run/systemd/system.attached", "/run/systemd/generator",
    "/usr/local/lib/systemd/system", "/usr/lib/systemd/system", "/run/systemd/generator.late"))
NGINX = "rke2-ingress-nginx"
NGINX_MEMBER = "node-config/rke2/90-disable-ingress-nginx.yaml"
NGINX_TARGET = RKE2_CONFIG_DIR / "90-disable-ingress-nginx.yaml"
EXISTING_CONFIG = {"90-helm-job-tolerations.yaml": 0o600, "99-max-pods.yaml": 0o644}
ORIGINAL = Path("/var/lib/node-maintenance-worker1-cold/8d92fdbef1e84fc9ad74a6ec39dd076a")
RESTORATION = Path("/var/lib/node-maintenance-worker1-guarded-recovery/8d92fdbef1e84fc9ad74a6ec39dd076a")
PROBE = Path("/var/lib/node-maintenance-worker1-external-closure/8d92fdbef1e84fc9ad74a6ec39dd076a/probe.py")
PROBE_SHA = "c802fd8eb44c370023a6791eda25eb39ebde4815ad7975ab99e9a9e3566c62c1"
RESTORATION_SHA = "54f35f7c8b1dc04d08d1e5d35f758e20fcf539d75f19fdea3d60e95a6aa2f3e2"
PREDECESSOR_SCOPE = "827d37baf8b54f73a6ca2fdaf3045f06"
PREDECESSOR = ROOT.parent / PREDECESSOR_SCOPE
PREDECESSOR_SOURCE = "2b03c3d4758319b07307a18e5a54d9e8387daaf29e03ec8f57d6b777e60e3e85"
HISTORICAL_APPROVAL = "03d927b8e8c5d247ac177252024cb1bdf33daccb33d8c0ae12f0f9edc3463213"
HISTORICAL_SOURCES = {
    ".github/scripts/node-maintenance-cold.py": "02ff21cd5daf03eabf8438ab4cd766cb90c9a97329e4e4df5559e5e7952283a2",
    ".github/scripts/node-maintenance.py": "42a2402052d1de0d836915ee68400063c98c4fc90fb69e95d86c4f9bdf5a772b",
    ".github/scripts/node-maintenance-host.py": HOST_SHA,
    "node-config/maintenance/policy.json": "96b2c833c555060ba377b33035bf29482a2cf99522c6dd4f7b53463341579c3c",
}
STORAGE_PROOFS = {
    "inventory_delta": "99d69e7891460d36ebe6c2c6a6a5cb25c5603fb0fda2fde305b4a645c563f4ce",
    "single_field": "67d4039d981fba6a5435db557380c68ec2ab4706c493b60b4ec5ce89018466a6",
    "dormant_context": "c9b3b020ede2e0218ca01ccf1abe4b8fd4bc3a4dae41266678be8f6af3e4cac7",
    "field_ownership": "fd281bf315f79a37c01b04cf324a74b8345e6b005e4d2af0d7a40ea4a245c25d",
}
LONGHORN_CONTROLLER_BLOB = "86362bd07c5163b1871bf9ffd5fad1f66bf54831"
RETIRED_VOLUME = "pvc-1dc711b9-a2ab-4028-9040-6aa54a560edd"
RETIREMENT = Path("/var/lib/node-maintenance-kindle-retirement/retirement-v3-r1")
RETIREMENT_BINDING = {
    "schema": "controller-exact-kindle-retirement-v1",
    "directory": "/var/lib/node-maintenance-kindle-retirement/retirement-v3-r1",
    "source_sha256": "6edb406b7f6523644fbd62a5fdd106fa7c60d57b1d8d03c59139046145d1368a",
    "intent_sha256": "e3d1364573c85fd77b0ae1c457b9c70224b8e9570d1dae6e186b2536c655b334",
    "intent_canonical_sha256": "3cc312f40af63d75c7a414ac1aff50bc0927d5950111c2dffd28b06f7a1f0671",
    "proof_sha256": "34a6ef18ffb1f9a9bde8e69c111d17f79db2a8280b027d3ecd0c8870c7eb92c6",
    "journal_sha256": "9affd417bbd4343fd38c4f7f665bba97ad93bcb7bbbb509a2fc2b2a1cc3d65fa",
}
ENGINE_EXCEPTIONS = {
    "pvc-9658c4cb-d6cd-4ac4-b3da-403c1e4ec5e1": (
        "755b17be-840a-48d1-ba70-cbe7140a8f8e", "6ff64383-503d-4e73-b562-b912ada90edd"),
    "pvc-678953ad-a9e8-4b63-8e67-ef5010f2249d": (
        "602ba973-9b08-4f30-af05-1f3e263a6bd4", "6d27580b-a98b-43d7-9ba0-6c02d7f14f6e"),
}
DORMANT_ENGINES = {
    "pvc-c1a6bba8-26a1-429d-8525-1ad53d754dd7": (
        "4ea7f654-4bb2-4588-9b9e-7cbad998cf17", "12616af6-5eb5-439b-98a8-47dc0b0e13a7"),
    "pvc-c200e7ff-e182-45e6-9523-c2fac869df7c": (
        "67997536-3b42-45bf-9ed6-d471ba2e496c", "c083cf71-46b8-40fc-bd9e-730eda76a639"),
    **ENGINE_EXCEPTIONS,
}
POST_RETENTION_ENGINE_PAIRS = [
    {"volume_name": name, "volume_uid": volume_uid, "engine_name": name + "-e-0",
     "engine_uid": engine_uid, "historical_disable_frontend": False, "current_disable_frontend": True,
     "historical_spec_sha256": historical_hash, "current_spec_sha256": current_hash}
    for name, (volume_uid, engine_uid), historical_hash, current_hash in (
        ("pvc-9658c4cb-d6cd-4ac4-b3da-403c1e4ec5e1",
         ENGINE_EXCEPTIONS["pvc-9658c4cb-d6cd-4ac4-b3da-403c1e4ec5e1"],
         "2d478dd88c9103cdd14e336b6f6eda9f10cc4544f7cd20d97e5a1099bb925401",
         "48d9d3278ec447fc6c3bdb9daf5a93ec380d00899159c3bcee3204cafb501ffd"),
        ("pvc-678953ad-a9e8-4b63-8e67-ef5010f2249d",
         ENGINE_EXCEPTIONS["pvc-678953ad-a9e8-4b63-8e67-ef5010f2249d"],
         "4760e7fa5d4e736a140b5288533873e319928b61a9ba478e89b56359273640c5",
         "bd27dacd730e234ca8a2dce9546be88b5e08feb5b4a2674febf1a50da6d8b632"),
    )
]
POST_RETENTION_ORIGINAL_HASHES = {
    "pvc-c1a6bba8-26a1-429d-8525-1ad53d754dd7":
        "d03f4fca5adf9e384379a40a0e95c022b610d2708b70e020a4c23504307fefdd",
    "pvc-c200e7ff-e182-45e6-9523-c2fac869df7c":
        "6e247e42dbeb28334b40973442a87f23db41f0515472fbbbadc9b299160f491e",
}
POST_RETENTION_WITNESS = Path(
    "/var/lib/node-maintenance-retention-dec01-public/controller-preflight-r3-exact-engine-witness.json")
POST_RETENTION_BINDING = {
    "schema": "controller-post-cleanup-exact-engine-witness-v1",
    "path": "/var/lib/node-maintenance-retention-dec01-public/controller-preflight-r3-exact-engine-witness.json",
    "sha256": "e03c8f4835a3409553bce6429e873c0e038ebbdc82399fbe0be5a53d9e12f434",
    "source_sha256": "c7486319fe75e23149dce4957df9db016cd43cf30f69a7fa701bb00e9efcb2c1",
    "native_uid": 0,
    "native_epoch": 1796109574.5654085,
}
DORMANT_ENGINE_PAIRS = [
    {"volume_name": name, "volume_uid": DORMANT_ENGINES[name][0], "engine_name": name + "-e-0",
     "engine_uid": DORMANT_ENGINES[name][1], "historical_disable_frontend": historical_flag,
     "historical_spec_sha256": true_hash if historical_flag else false_hash,
     "false_spec_sha256": false_hash, "true_spec_sha256": true_hash}
    for name, historical_flag, false_hash, true_hash in (
        ("pvc-c1a6bba8-26a1-429d-8525-1ad53d754dd7", True,
         "4e7bb1e201e3581be6e5f5342db29b8011c572491f39931fb0df708535390bf4",
         POST_RETENTION_ORIGINAL_HASHES["pvc-c1a6bba8-26a1-429d-8525-1ad53d754dd7"]),
        ("pvc-c200e7ff-e182-45e6-9523-c2fac869df7c", True,
         "71c01f85c8ef7618ce31a0905aea95879fdb2479c999fd79d7e340197010bc7d",
         POST_RETENTION_ORIGINAL_HASHES["pvc-c200e7ff-e182-45e6-9523-c2fac869df7c"]),
        *((row["volume_name"], False, row["historical_spec_sha256"], row["current_spec_sha256"])
          for row in POST_RETENTION_ENGINE_PAIRS),
    )
]
INSTALL_REFUSAL_WITNESS = Path(
    "/var/lib/node-maintenance-controller-preflight/"
    "6a1cd12cb2024c068f2a24f062d79268-install-refusal-r1-diagnostic.json")
INSTALL_REFUSAL_BINDING = {
    "schema": "controller-install-refusal-storage-diagnostic-v1",
    "path": "/var/lib/node-maintenance-controller-preflight/"
            "6a1cd12cb2024c068f2a24f062d79268-install-refusal-r1-diagnostic.json",
    "sha256": "bc3add8f05d3ed84ea6ff2088ea1bfd59b10835cf7721cb897a7652cc54aee0d",
    "observer_source_sha256": "f2a6f505fcd52252ad1ae76252614d80cd88b0cc6d1d77cfef9593e85f24d656",
    "native_uid": 0,
    "native_epoch": 1796186243.8017948,
    "boot_id": OLD_BOOT,
}
SIX_DORMANT_ENGINES = {
    **DORMANT_ENGINES,
    "pvc-b56f0329-67e2-4d37-a1c1-78486160f4e9": (
        "980d6fda-a925-4227-903a-6693a75fb9a1", "638c2cc9-0071-4fcc-9b3e-7c8da32587e1"),
    "pvc-c3948220-2682-43e6-a3ff-4d5c9a349851": (
        "1051d1ad-39b7-472b-9ba9-c64a4e7ba898", "cbaa2849-41de-4ef2-a10b-ca7a5407f638"),
}
SIX_DORMANT_ENGINE_PAIRS = [
    *DORMANT_ENGINE_PAIRS,
    *({"volume_name": name, "volume_uid": SIX_DORMANT_ENGINES[name][0], "engine_name": name + "-e-0",
       "engine_uid": SIX_DORMANT_ENGINES[name][1], "historical_disable_frontend": False,
       "historical_spec_sha256": false_hash, "false_spec_sha256": false_hash, "true_spec_sha256": true_hash}
      for name, false_hash, true_hash in (
          ("pvc-b56f0329-67e2-4d37-a1c1-78486160f4e9",
           "b69a22f1ed79d1cf93b8398726956a453bd987d1f70192e1baa5b76845b81dce",
           "d46de401651ef015ef638b2588a01d993361c841d837a78a9b6fe17d68f96260"),
          ("pvc-c3948220-2682-43e6-a3ff-4d5c9a349851",
           "09bd1a5536ffd68b2914483a2151f908e3a77dd2919dafa58c32965f2df30073",
           "5fc952c2167c2ee0b3a886549f4a9c3f48cc5e0aa81ae2d71b98730e18062e40"),
      )),
]
SIX_RETENTION_BEFORE_WITNESS = Path(
    "/var/lib/node-maintenance-preservation/six-detached-retention-before-witness-dec02-r1.json")
SIX_RETENTION_AFTER_WITNESS = Path(
    "/var/lib/node-maintenance-preservation/six-detached-retention-after-witness-dec02-r1.json")
SIX_RETENTION_BINDING = {
    "before": {
        "schema": "six-detached-retention-before-witness-v1",
        "path": "/var/lib/node-maintenance-preservation/six-detached-retention-before-witness-dec02-r1.json",
        "sha256": "2dd1e2112e49c871acc3c9ea55bc3fcace3dec953d6a5dc3e039cf7d438c8bae",
        "source_sha256": "630cb7eaf32a34de0e65bb47bf4d3770bae6774ce28172cb2b7d29fc4aef4ebe",
        "native_uid": 0, "native_epoch": 1796191729.3076205,
    },
    "after": {
        "schema": "six-detached-retention-after-witness-v1",
        "path": "/var/lib/node-maintenance-preservation/six-detached-retention-after-witness-dec02-r1.json",
        "sha256": "0a8728b4c3b0e070f7bdd411b7f47fbea7d1000e2e42592f17621d69bb0fc93c",
        "source_sha256": "01ead4150a598ca48776923592219a6a89f51fc05e063befb32217559ee76e5f",
        "actor_sha256": "1322a2fb38589670b65837c08ab6a8181b03a9ec93acc6bfe64a64c3c685da1c",
        "before_sha256": "2dd1e2112e49c871acc3c9ea55bc3fcace3dec953d6a5dc3e039cf7d438c8bae",
        "native_uid": 0, "native_epoch": 1796195659.885104,
    },
}
STORAGE_RESOURCES = ("volumes.longhorn.io", "engines.longhorn.io", "replicas.longhorn.io",
                     "volumeattachments.longhorn.io")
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
    "controller-maintenance-bootstrap.py", "test-controller-maintenance-bootstrap.py")) + (NGINX_MEMBER,)
SOURCE_NAMES = {"controller.py", "recovery.py", "host.py"} | {"bundle/" + p for p in MEMBERS}
CONTRACT_FIELDS = {
    "schema", "scope_id", "node", "old_boot_id", "expected_kernel", "cluster_uid", "node_bindings",
    "plan", "plan_sha256", "source_hashes", "token_confirmation", "authorization",
    "native_acceptance", "historical_frozen_sha", "storage_continuity", "predecessor",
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
    with os.fdopen(fd, "rb", buffering=0) as stream:
        require(same_inode(before, os.fstat(stream.fileno())), "Protected read inode changed")
        data = bytearray()
        while True:
            block = stream.read(min(4096, 16 * 1024 * 1024 + 1 - len(data)))
            if not block:
                break
            data.extend(block)
            require(len(data) <= 16 * 1024 * 1024, "Protected metadata exceeds its bounded size")
        require(same_inode(before, checked(path, mode)), "Protected read path replaced")
        after = os.fstat(stream.fileno())
        require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "Protected read bytes changed")
    return bytes(data)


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


def config_yaml(data):
    try:
        import yaml
    except ImportError:
        raise RuntimeError("Native PyYAML is required for strict RKE2 precedence inspection") from None

    class UniqueLoader(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        value = {}
        for key, child in node.value:
            require(key.tag == "tag:yaml.org,2002:str" and key.value not in value
                    and key.value != "<<", "Ambiguous RKE2 configuration mapping")
            require(key.value.rstrip("+") not in ("token", "agent-token"),
                    "Credential configuration is outside this metadata-only reader")
            value[key.value] = loader.construct_object(child, deep=True)
        return value

    UniqueLoader.add_constructor("tag:yaml.org,2002:map", mapping)
    try:
        require(not any(isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.TagToken))
                        for token in yaml.scan(data)), "Aliased/tagged RKE2 configuration is not accepted")
        value = yaml.load(data, Loader=UniqueLoader)
    except (yaml.YAMLError, ValueError, TypeError):
        raise RuntimeError("Invalid RKE2 YAML; configuration contents withheld") from None
    require(isinstance(value, dict), "RKE2 configuration must be a mapping")
    return value


def config_directory(path):
    meta = path.lstat()
    require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0
            and stat.S_IMODE(meta.st_mode) in (0o700, 0o750, 0o755),
            "RKE2 configuration directory ownership/type/mode changed")
    return {"dev": meta.st_dev, "ino": meta.st_ino, "mode": stat.S_IMODE(meta.st_mode)}


def config_record(path, mode):
    before = checked(path, mode)
    data = read(path, mode)
    value = config_yaml(data)
    after = checked(path, mode)
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    require(all(getattr(before, key) == getattr(after, key) for key in fields),
            "RKE2 configuration changed during inspection")
    return ({"dev": before.st_dev, "ino": before.st_ino, "size": before.st_size,
             "mtime_ns": before.st_mtime_ns, "ctime_ns": before.st_ctime_ns,
             "mode": mode, "sha256": sha(data)}, value)


def environment_names(stream):
    names, key, in_key, count = set(), bytearray(), True, 0
    while byte := stream.read(1):
        count += 1
        require(count <= 1024 * 1024, "Native environment metadata exceeds its bound")
        if in_key:
            if byte == b"\0" and not key:
                continue
            if byte == b"=":
                name = bytes(key)
                require(re.fullmatch(rb"[A-Za-z_][A-Za-z0-9_]*", name),
                        "Malformed native environment key")
                require(name not in (b"RKE2_CONFIG_FILE", b"RKE2_DISABLE"),
                        "RKE2 config/disable environment override; values withheld")
                require(not re.search(rb"TOKEN|SECRET|PASSWORD|CREDENTIAL", name.upper()),
                        "Credential environment is outside this metadata-only reader")
                names.add(name)
                key.clear()
                in_key = False
            else:
                require(byte != b"\0" and len(key) < 256, "Incomplete native environment key")
                key.extend(byte)
        elif byte == b"\0":
            in_key = True
    require(in_key and not key, "Incomplete native environment metadata")
    return names


def process_environment_names(path):
    before = checked(path, 0o400)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        require(same_inode(before, os.fstat(stream.fileno())), "Native environment path changed")
        result = environment_names(stream)
        require(same_inode(before, checked(path, 0o400)), "Native environment process replaced")
    return result


def protected_metadata(meta):
    return {"dev": meta.st_dev, "ino": meta.st_ino, "uid": meta.st_uid,
            "mode": stat.S_IMODE(meta.st_mode), "size": meta.st_size,
            "mtime_ns": meta.st_mtime_ns, "ctime_ns": meta.st_ctime_ns}


def environment_key(name):
    require(re.fullmatch(rb"[A-Za-z_][A-Za-z_0-9]{0,255}", name) is not None,
            "Unsupported environment key framing")
    require(name not in (b"RKE2_CONFIG_FILE", b"RKE2_DISABLE")
            and not re.search(rb"TOKEN|SECRET|PASSWORD|CREDENTIAL", name.upper()),
            "Environment override/credential name refused; values withheld")
    return name.decode("ascii")


def assignment_names(stream, manager=False):
    names, key = set(), bytearray()
    state, total = "key", 0
    while True:
        byte = stream.read(1)
        if not byte:
            break
        total += 1
        require(total <= 1024 * 1024, "Environment source exceeds its bounded size")
        if byte == b"\n":
            require(state != "key" or not key.strip(), "Incomplete environment assignment")
            key.clear()
            state = "key"
        elif state == "comment":
            continue
        elif state == "value":
            require(byte not in (b"\0", b"\\", b"'", b'"', b"\r")
                    and (byte == b"\t" or byte[0] >= 32),
                    "Unsupported environment value framing; values withheld")
        elif not key.strip() and byte in (b"#", b";"):
            state = "comment"
        elif manager and not key.strip() and byte == b"[":
            state = "comment"
        elif byte == b"=":
            name = bytes(key).strip() if manager else bytes(key)
            if manager:
                require(name != b"DefaultEnvironment", "Manager DefaultEnvironment is unsupported")
                require(re.fullmatch(rb"[A-Za-z][A-Za-z0-9]{0,255}", name) is not None,
                        "Unsupported manager configuration framing")
            else:
                decoded = environment_key(name)
                require(decoded not in names, "Duplicate environment assignment is unsupported")
                names.add(decoded)
            key.clear()
            state = "value"
        else:
            require(byte != b"\0" and len(key) < 256, "Incomplete environment assignment")
            key.extend(byte)
    require(state != "key" or not key.strip(), "Incomplete environment assignment")
    return sorted(names)


def assignment_file(path, manager=False):
    if not os.path.lexists(path):
        return None
    before = checked(path, 0o644)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        require(protected_metadata(before) == protected_metadata(os.fstat(stream.fileno())),
                "Environment source replaced")
        names = assignment_names(stream, manager)
        require(protected_metadata(before) == protected_metadata(os.fstat(stream.fileno())),
                "Environment source changed")
    require(protected_metadata(before) == protected_metadata(checked(path, 0o644)),
            "Environment source replaced")
    return {**protected_metadata(before), "assignments": len(names),
            "key_lengths": sorted(len(name) for name in names),
            "override_and_credential_names_absent": True}


def typed_service_property(name, signature):
    def unique(pairs):
        require(len(pairs) == len({key for key, _ in pairs}), "Duplicate typed systemd property")
        return dict(pairs)

    payload = command([
        "/usr/bin/busctl", "--system", "--json=short", "get-property",
        "org.freedesktop.systemd1", "/org/freedesktop/systemd1/unit/rke2_2dserver_2eservice",
        "org.freedesktop.systemd1.Service", name])
    require(len(payload) <= 1024 * 1024, "Typed systemd metadata exceeds its bounded size")
    value = json.loads(payload, object_pairs_hook=unique)
    require(isinstance(value, dict) and set(value) == {"type", "data"}
            and value["type"] == signature, "Unsupported typed systemd property")
    return value["data"]


def json_environment_names(stream):
    total = 0

    def byte():
        nonlocal total
        value = stream.read(1)
        total += len(value)
        require(total <= 1024 * 1024, "Manager environment exceeds its bounded size")
        return value

    def nonspace():
        value = byte()
        while value in (b" ", b"\n", b"\t", b"\r"):
            value = byte()
        return value

    def literal(expected):
        require(nonspace() == expected[:1], "Unsupported manager environment JSON framing")
        for wanted in expected[1:]:
            require(byte() == bytes([wanted]), "Unsupported manager environment JSON framing")

    for token in (b"{", b'"type"', b":", b'"as"', b",", b'"data"', b":", b"["):
        literal(token)
    names = set()
    token = nonspace()
    if token != b"]":
        while True:
            require(token == b'"', "Unsupported manager environment JSON framing")
            key = bytearray()
            value = byte()
            while value != b"=":
                require(value and value not in (b'"', b"\\") and len(key) < 256,
                        "Unsupported manager environment key framing")
                key.extend(value)
                value = byte()
            names.add(environment_key(bytes(key)))
            while True:
                value = byte()
                require(value and value[0] >= 32, "Incomplete manager environment value framing")
                if value == b'"':
                    break
                if value == b"\\":
                    escaped = byte()
                    require(escaped in (b'"', b"\\", b"/", b"b", b"f", b"n", b"r", b"t", b"u"),
                            "Unsupported manager environment escape")
                    if escaped == b"u":
                        for _ in range(4):
                            require(byte() in tuple(bytes([c]) for c in b"0123456789abcdefABCDEF"),
                                    "Unsupported manager environment escape")
            token = nonspace()
            if token == b"]":
                break
            require(token == b",", "Unsupported manager environment JSON framing")
            token = nonspace()
    literal(b"}")
    require(nonspace() == b"", "Unexpected manager environment JSON content")
    return names


def manager_environment_names():
    process = subprocess.Popen([
        "/usr/bin/busctl", "--system", "--timeout=30", "--json=short", "get-property",
        "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
        "org.freedesktop.systemd1.Manager", "Environment"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        names = json_environment_names(process.stdout)
        require(process.wait(timeout=30) == 0, "Native manager environment observation failed")
        return names
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)


def service_start_status():
    keys = ("ExecMainPID", "ExecMainStartTimestampMonotonic", "InvocationID")
    args = ["/usr/bin/systemctl", "show", "rke2-server.service"]
    for key in keys:
        args.extend(("-p", key))
    records = command(args).decode().split("\n")
    if records[-1] == "":
        records.pop()
    require(len(records) == len(keys) and all(record.count("=") == 1 for record in records),
            "Incomplete native service start identity")
    value = dict(record.split("=", 1) for record in records)
    require(set(value) == set(keys) and all(re.fullmatch(r"[1-9][0-9]*", value[key])
                                          for key in keys[:-1])
            and re.fullmatch(r"[a-f0-9]{32}", value["InvocationID"]),
            "Unsupported native service start identity")
    require(value["InvocationID"] != "0" * 32, "Missing native invocation identity")
    realtime = command([
        "/usr/bin/busctl", "--system", "get-property", "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1/unit/rke2_2dserver_2eservice",
        "org.freedesktop.systemd1.Service", "ExecMainStartTimestamp"]).decode().split()
    require(len(realtime) == 2 and realtime[0] == "t"
            and re.fullmatch(r"[1-9][0-9]*", realtime[1]),
            "Unsupported native service start timestamp")
    value["ExecMainStartTimestamp"] = realtime[1]
    return value


def future_startup_sources():
    require(all(not os.path.lexists(root / "rke2-server.service")
                for root in SYSTEMD_UNIT_ROOTS if root / "rke2-server.service" != RKE2_SERVICE_FRAGMENT),
            "Unknown on-disk RKE2 unit precedence")
    for root in SYSTEMD_UNIT_ROOTS:
        if os.path.lexists(root):
            config_directory(root)
        for name in ("rke2-server.service.d", "rke2-.service.d", "service.d"):
            path = root / name
            if os.path.lexists(path):
                config_directory(path)
                require(not list(path.iterdir()), "Unsupported on-disk RKE2 drop-in precedence")
    fragment = checked(RKE2_SERVICE_FRAGMENT, 0o644)
    require(file_sha(RKE2_SERVICE_FRAGMENT, 0o644) == RKE2_SERVICE_FRAGMENT_SHA,
            "Native RKE2 service source changed")
    environment = {str(path): assignment_file(path) for path in RKE2_ENVIRONMENT_FILES}
    manager = {}
    for root in SYSTEMD_ROOTS:
        path = root / "system.conf"
        manager[str(path)] = assignment_file(path, manager=True)
        directory = root / "system.conf.d"
        entries = []
        if os.path.lexists(directory):
            config_directory(directory)
            entries = sorted(directory.iterdir())
            require(all(re.fullmatch(r"[A-Za-z0-9_.-]+\.conf", entry.name) for entry in entries),
                    "Unknown manager configuration entry")
        manager[str(directory)] = {entry.name: assignment_file(entry, manager=True) for entry in entries}
    manager_environment_names()
    mode = stat.S_IMODE(GRUB_CONFIG.lstat().st_mode)
    require(mode in (0o600, 0o644), "Unsupported protected GRUB configuration mode")
    grub = read(GRUB_CONFIG, mode).decode()
    kernel = re.search(r"^\s*linux(?:efi)?\s+([^\n]+)", grub, re.MULTILINE)
    require(kernel and not re.search(r"(?:^|\s)(?:rd\.)?systemd\.setenv=", kernel.group(1)),
            "Unsupported next-boot kernel environment override")
    return {"fragment": {**protected_metadata(fragment), "sha256": RKE2_SERVICE_FRAGMENT_SHA},
            "environment_files": environment, "manager_configuration": manager,
            "manager_override_names_absent": True, "kernel_environment_override_absent": True}


def default_start_definition():
    records = typed_service_property("ExecStart", "a(sasbttttuii)")
    require(isinstance(records, list) and len(records) == 1 and isinstance(records[0], list)
            and len(records[0]) == 10, "Unsupported native ExecStart shape")
    record = records[0]
    require(record[0] == str(RKE2_EXECUTABLE)
            and record[1] == [str(RKE2_EXECUTABLE), "server"] and record[2] is False
            and all(type(value) is int and value >= 0 for value in record[3:]),
            "Next startup is not the exact default RKE2 command; values withheld")
    require(typed_service_property("EnvironmentFiles", "a(sb)") ==
            [[str(path), True] for path in RKE2_ENVIRONMENT_FILES],
            "Unsupported next-start environment-file routing")
    for name in ("Environment", "PassEnvironment", "UnsetEnvironment"):
        require(typed_service_property(name, "as") == [],
                "Unsupported next-start environment source; values withheld")
    return {"default_exec_start_pair": True, "ignore_errors": False,
            "environment_file_routing": "three-known-optional-files",
            "inline_pass_unset_environment_empty": True}


def process_start_ticks(pid):
    value = read(PROC / pid / "stat").decode()
    end = value.rfind(")")
    require(end > 0 and value[:value.find("(")].strip() == pid,
            "Incomplete native process start identity")
    fields = value[end + 1:].split()
    require(len(fields) >= 20 and re.fullmatch(r"[1-9][0-9]*", fields[19]),
            "Incomplete native process start identity")
    return int(fields[19])


def observed_process_identity(pid, start):
    require(start["ExecMainPID"] == pid, "Native service/process PID identity differs")
    ticks = process_start_ticks(pid)
    hz = os.sysconf("SC_CLK_TCK")
    require(type(hz) is int and hz > 0, "Unsupported native process clock resolution")
    expected = int(start["ExecMainStartTimestampMonotonic"]) * hz // 1000000
    require(expected - 1 <= ticks <= expected,
            "Native service/process start identity differs")
    binary = checked(RKE2_EXECUTABLE, 0o755)
    link = PROC / pid / "exe"
    require(stat.S_ISLNK(link.lstat().st_mode) and link.lstat().st_uid == 0
            and os.readlink(link) == str(RKE2_EXECUTABLE)
            and protected_metadata(os.stat(link)) == protected_metadata(binary),
            "Actual native executable differs from planned startup")
    require(file_sha(RKE2_EXECUTABLE, 0o755) == RKE2_EXECUTABLE_SHA,
            "Pinned native RKE2 executable changed")
    require(max(binary.st_mtime_ns, binary.st_ctime_ns) <=
            int(start["ExecMainStartTimestamp"]) * 1000,
            "Native executable changed after invocation")
    boot = read(PROC / "sys/kernel/random/boot_id").decode().strip()
    require(re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", boot),
            "Incomplete native boot identity")
    return {"pid": pid, "invocation_id": start["InvocationID"], "start_ticks": ticks,
            "start_realtime_us": int(start["ExecMainStartTimestamp"]),
            "start_monotonic_us": int(start["ExecMainStartTimestampMonotonic"]),
            "executable": {**protected_metadata(binary), "sha256": RKE2_EXECUTABLE_SHA},
            "boot_id": boot}


def module(path, expected, name, mode=0o444):
    data = read(path, mode)
    require(sha(data) == expected, "Immutable helper changed")
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    bytecode = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        exec(compile(data, str(path), "exec"), value.__dict__)
    finally:
        sys.dont_write_bytecode = bytecode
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


def named_storage(rows):
    require(isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get("name"), str)
                                         and row["name"] for row in rows), "Malformed storage rows")
    result = {row["name"]: row for row in rows}
    require(len(result) == len(rows), "Duplicate storage identity")
    return result


def validate_storage_contract(value):
    require(set(value) == {"schema", "historical_plan_sha256", "historical_storage_sha256",
                           "proof_sha256", "native_controller_blob", "fresh_storage", "engine_pairs",
                           "retirement", "post_retention_witness", "install_refusal_witness",
                           "six_retention_witnesses"}
            and value["schema"] == "controller-storage-continuity-v6"
            and value["historical_plan_sha256"] == HISTORICAL_APPROVAL
            and hash_value(value["historical_storage_sha256"])
            and value["proof_sha256"] == STORAGE_PROOFS
            and value["native_controller_blob"] == LONGHORN_CONTROLLER_BLOB,
            "Unapproved storage continuity/proof binding")
    require(value["retirement"] == RETIREMENT_BINDING, "Exact immutable Kindle retirement proof/intent required")
    require(canonical(value["post_retention_witness"]) == canonical(POST_RETENTION_BINDING),
            "Exact immutable post-retention transition witness required")
    require(canonical(value["install_refusal_witness"]) == canonical(INSTALL_REFUSAL_BINDING),
            "Exact immutable install-refusal witness required")
    require(canonical(value["six_retention_witnesses"]) == canonical(SIX_RETENTION_BINDING),
            "Exact immutable six-retention before/after witnesses required")
    volumes = named_storage(value["fresh_storage"])
    require(len(volumes) == 36 and RETIRED_VOLUME not in volumes and list(volumes) == sorted(volumes),
            "Exact ordered 36-volume post-Kindle storage binding")
    for row in volumes.values():
        require(set(row) == {"name", "uid", "spec_sha256", "attachment_uid", "attachment_spec_sha256",
                             "replicas", "engines"}
                and all(isinstance(row[key], str) and row[key] for key in ("uid", "attachment_uid"))
                and all(hash_value(row[key]) for key in ("spec_sha256", "attachment_spec_sha256")),
                "Incomplete fresh volume binding")
        for kind, fields in (("replicas", {"name", "uid", "node", "data_directory", "spec_sha256"}),
                             ("engines", {"name", "uid", "spec_sha256"})):
            children = named_storage(row[kind])
            require(children and list(children) == sorted(children), "Missing/unordered storage children")
            for child in children.values():
                require(set(child) == fields and hash_value(child["spec_sha256"])
                        and all(isinstance(child[key], str) and child[key]
                                for key in fields - {"spec_sha256"}), "Incomplete fresh child binding")
    pairs = value["engine_pairs"]
    require(isinstance(pairs, list) and len(pairs) == 6
            and {row.get("volume_name") for row in pairs} == set(SIX_DORMANT_ENGINES),
            "Exactly the six witnessed dormant engines required")
    for pair in pairs:
        require(set(pair) == {"volume_name", "volume_uid", "engine_name", "engine_uid",
                              "historical_spec_sha256", "historical_disable_frontend",
                              "false_spec_sha256", "true_spec_sha256"},
                "Unsupported engine continuity field")
        name = pair["volume_name"]
        volume_uid, engine_uid = SIX_DORMANT_ENGINES[name]
        require(pair["volume_uid"] == volume_uid and pair["engine_uid"] == engine_uid
                and pair["engine_name"] == name + "-e-0"
                and type(pair["historical_disable_frontend"]) is bool
                and all(hash_value(pair[key]) for key in (
                    "historical_spec_sha256", "false_spec_sha256", "true_spec_sha256"))
                and canonical(pair) == canonical(next(
                    row for row in SIX_DORMANT_ENGINE_PAIRS if row["volume_name"] == name)),
                "Unapproved engine identity/boolean pair")
        row = volumes.get(name)
        require(row is not None and row["uid"] == volume_uid
                and len(row["engines"]) == 1
                and row["engines"][0]["name"] == pair["engine_name"]
                and row["engines"][0]["uid"] == engine_uid
                and row["engines"][0]["spec_sha256"] in (pair["false_spec_sha256"], pair["true_spec_sha256"]),
                "Fresh snapshot does not contain the exact approved engine")
    return value


def validate_transition_witness(value):
    """Pinned transition facts, not a current physical probe or full-preflight acceptance."""
    require(isinstance(value, dict) and set(value) == {
        "schema", "source_sha256", "native_uid", "native_epoch", "historical_count", "current_count",
        "only_retired_volume_absent", "engine_observations", "nodes", "strict_https",
        "all_four_volumes_have_no_active_all_namespace_consumers_or_csi_attachment",
        "every_other_storage_binding_matches_historical", "full_preflight_accepted",
        "new_controller_source_installed", "original_records_rewritten", "read_only", "storage_mutated"}
        and all(value.get(key) == POST_RETENTION_BINDING[key]
                for key in ("schema", "source_sha256", "native_epoch"))
        and type(value["native_uid"]) is int and value["native_uid"] == 0
        and type(value["historical_count"]) is int and value["historical_count"] == 37
        and type(value["current_count"]) is int and value["current_count"] == 36
        and value["only_retired_volume_absent"] == RETIRED_VOLUME
        and all(value[key] is True for key in (
            "read_only", "every_other_storage_binding_matches_historical",
            "all_four_volumes_have_no_active_all_namespace_consumers_or_csi_attachment"))
        and all(value[key] is False for key in (
            "full_preflight_accepted", "new_controller_source_installed",
            "original_records_rewritten", "storage_mutated")),
        "Malformed immutable post-retention transition witness")
    expected = []
    pairs = {row["volume_name"]: row for row in POST_RETENTION_ENGINE_PAIRS}
    for name, (volume_uid, engine_uid) in DORMANT_ENGINES.items():
        pair = pairs.get(name)
        expected.append({
            "volume": name, "volume_uid": volume_uid, "engine_uid": engine_uid,
            "actual_disable_frontend": True,
            "historical_disable_frontend": False if pair else True,
            "actual_spec_sha256": pair["current_spec_sha256"] if pair else POST_RETENTION_ORIGINAL_HASHES[name],
            "historical_spec_sha256": pair["historical_spec_sha256"] if pair else POST_RETENTION_ORIGINAL_HASHES[name],
            "only_possible_engine_spec_delta": "disableFrontend" if pair else None,
            "detached_ticket_free_original_two_stopped_copies": True,
        })
    observations = value["engine_observations"]
    require(isinstance(observations, list) and canonical(observations) == canonical(expected)
            and value["nodes"] == [
                {"name": name, "boot_id": OLD_BOOT if name == NODE else WORKER_BOOTS[name],
                 "kernel": "7.0.0-38-generic" if name == NODE else KERNEL, "unschedulable": name == NODE}
                for name in (NODE, *WORKER_BOOTS)]
            and value["strict_https"] == {
                "https://plex.homelab/identity": 200, "https://sure.homelab/": 200, "https://vault.homelab/": 200},
            "Immutable post-retention engine/native witness changed")
    return value


def transition_evidence(binding):
    require(canonical(binding) == canonical(POST_RETENTION_BINDING),
            "Exact immutable post-retention transition witness required")
    for path in POST_RETENTION_WITNESS.parents:
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not stat.S_IMODE(info.st_mode) & 0o022,
                "Unprotected post-retention witness ancestor")
    raw = read(POST_RETENTION_WITNESS, 0o444)
    require(sha(raw) == binding["sha256"], "Immutable post-retention witness bytes changed")
    return validate_transition_witness(json.loads(raw))


def validate_install_refusal_witness(value):
    """Authenticate the original failed-install facts, not a current probe or grant."""
    require(isinstance(value, dict) and set(value) == {
        "backup_job", "boot_id", "contract_mutated", "current_count", "engine_observations",
        "fresh_snapshot_started", "full_preflight_accepted", "historical_count", "host_disruption_started",
        "install_accepted", "install_refusal", "live_scope_public_unit_absent", "native_epoch", "native_uid",
        "no_active_all_namespace_consumers_or_csi_attachment", "observer_source_sha256",
        "only_retired_kindle_absent", "other_storage_binding_drift", "read_only_api", "schema", "storage_mutated"}
        and all(value.get(key) == INSTALL_REFUSAL_BINDING[key]
                for key in ("schema", "observer_source_sha256", "native_epoch", "boot_id"))
        and type(value["native_uid"]) is int and value["native_uid"] == 0
        and type(value["historical_count"]) is int and value["historical_count"] == 37
        and type(value["current_count"]) is int and value["current_count"] == 36
        and all(value[key] is True for key in (
            "live_scope_public_unit_absent", "no_active_all_namespace_consumers_or_csi_attachment",
            "only_retired_kindle_absent", "read_only_api"))
        and all(value[key] is False for key in (
            "contract_mutated", "fresh_snapshot_started", "full_preflight_accepted",
            "host_disruption_started", "install_accepted", "storage_mutated"))
        and value["other_storage_binding_drift"] == []
        and value["install_refusal"] == "Exact post-retention engine disableFrontend=true required",
        "Malformed immutable install-refusal witness")
    expected = [
        {"volume": row["volume_name"], "volume_uid": row["volume_uid"], "engine_uid": row["engine_uid"],
         "accepted_true_spec_sha256": row["true_spec_sha256"],
         "current_false_spec_sha256": row["false_spec_sha256"],
         "only_delta_from_accepted_engine_spec": "disableFrontend:true->false",
         "dormant_detached_ticket_endpoint_free_original_two_stopped_copies": True}
        for row in sorted(DORMANT_ENGINE_PAIRS, key=lambda row: row["volume_name"])]
    require(canonical(value["engine_observations"]) == canonical(expected)
            and canonical(value["backup_job"]) == canonical({
                "completion": "2026-12-02T03:10:07Z", "created": "2026-12-02T03:00:00Z",
                "name": "backup-daily-29936340", "succeeded": 1,
                "uid": "2c65e45b-a9ce-4f8e-93c5-9e4387b236b4"}),
            "Immutable install-refusal engine/native provenance changed")
    return value


def install_refusal_evidence(binding):
    require(canonical(binding) == canonical(INSTALL_REFUSAL_BINDING),
            "Exact immutable install-refusal witness required")
    for path in INSTALL_REFUSAL_WITNESS.parents:
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not stat.S_IMODE(info.st_mode) & 0o022,
                "Unprotected install-refusal witness ancestor")
    raw = read(INSTALL_REFUSAL_WITNESS, 0o444)
    require(sha(raw) == binding["sha256"], "Immutable install-refusal witness bytes changed")
    return validate_install_refusal_witness(json.loads(raw))


def validate_six_retention_witnesses(before, after):
    """Historical cleanup facts only; never current physical or full-preflight authority."""
    for phase, value in (("before", before), ("after", after)):
        binding = SIX_RETENTION_BINDING[phase]
        require(isinstance(value, dict)
                and all(value.get(key) == binding[key] for key in ("schema", "source_sha256", "native_epoch"))
                and type(value.get("native_uid")) is int and value["native_uid"] == 0
                and value.get("mutation_performed") is False,
                "Malformed immutable six-retention native witness")
        rows = value.get("engine_witnesses")
        require(isinstance(rows, list) and len(rows) == 6
                and {row.get("volume") for row in rows} == set(SIX_DORMANT_ENGINES),
                "Exact six-retention engine witnesses required")
        for row in rows:
            pair = next(pair for pair in SIX_DORMANT_ENGINE_PAIRS if pair["volume_name"] == row["volume"])
            flag = phase == "after"
            require(row.get("volume_uid") == pair["volume_uid"] and row.get("engine") == pair["engine_name"]
                    and row.get("engine_uid") == pair["engine_uid"]
                    and row.get("current_disableFrontend") is flag
                    and row.get("false_spec_sha256") == pair["false_spec_sha256"]
                    and row.get("true_spec_sha256") == pair["true_spec_sha256"]
                    and row.get("historical_projection_sha256") == pair[("true" if flag else "false") + "_spec_sha256"],
                    "Immutable six-retention engine identity/projected hash changed")
            raw = row.get("raw_engine_spec")
            require(isinstance(raw, dict) and raw.get("disableFrontend") is flag,
                    "Explicit immutable six-retention engine boolean required")
            spec = {key: item for key, item in raw.items()
                    if key not in ("nodeID", "desireState", "replicaAddressMap", "upgradedReplicaAddressMap")}
            require(all(sha(canonical({**spec, "disableFrontend": state_flag})) == pair[state + "_spec_sha256"]
                        for state, state_flag in (("false", False), ("true", True)))
                    and (not flag or row.get("before_disableFrontend") is False
                         and row.get("raw_engine_spec_sha256") == sha(canonical(raw))),
                    "Immutable six-retention raw/projected specs changed")
    require(before.get("preliminary_only") is True and before.get("physical_acceptance") is False
            and before.get("prior_pure_io_validator", {}).get("accepted") is True
            and after.get("before_sha256") == SIX_RETENTION_BINDING["before"]["sha256"]
            and after.get("actor_sha256") == SIX_RETENTION_BINDING["after"]["actor_sha256"]
            and after.get("cleanup_scope_accepted") is True and after.get("full_controller_preflight") is False
            and after.get("physical_freshness_applies_only_at_this_capture") is True
            and after.get("excluded_finance_exact_before_match") is True
            and canonical(after.get("excluded_finance")) == canonical(before.get("excluded_finance"))
            and after.get("strict_https") == {
                "https://plex.homelab/identity": 200, "https://sure.homelab/": 200, "https://vault.homelab/": 200},
            "Immutable six-retention completion/provenance changed")
    storage = after.get("current_storage", {})
    require(len(storage) == 36 and RETIRED_VOLUME not in storage
            and set(storage) == {row["name"] for row in storage.values()}
            and all(storage[row["volume_name"]]["uid"] == row["volume_uid"]
                    and storage[row["volume_name"]]["engines"] == [{
                        "name": row["engine_name"], "uid": row["engine_uid"], "spec_sha256": row["true_spec_sha256"]}]
                    for row in SIX_DORMANT_ENGINE_PAIRS),
            "Immutable six-retention complete storage binding changed")
    keys = ("paperless-data", "paperless-media", "paperless-export",
            "paperless-consume", "cooklang-config", "sure-recovery")
    journals, native = after.get("journals"), after.get("latest_native_check", {})
    require(isinstance(journals, list) and [row.get("key") for row in journals] == list(keys)
            and all(epoch(row.get("completed_epoch")) and hash_value(row.get("sha256")) for row in journals)
            and all(left["completed_epoch"] < right["completed_epoch"] for left, right in zip(journals, journals[1:]))
            and native.get("schema") == "six-detached-check-r3-v1"
            and type(native.get("native_uid")) is int and native["native_uid"] == 0
            and native.get("read_only") is True and native.get("cluster_uid") == CLUSTER_UID
            and native.get("source_sha256") == after["actor_sha256"]
            and hash_value(before.get("full_binding_sha256"))
            and native.get("full_bindings_sha256") == before["full_binding_sha256"]
            and set(native.get("rows", {})) == set(keys)
            and all(row.get("target_present") is False
                    and row.get("reclaim") == ("Delete" if key == "cooklang-config" else "Retain")
                    for key, row in native["rows"].items()),
            "Immutable six-retention journal/native claim policy changed")
    physical = after.get("physical_inputs", {})
    require(set(physical) == {"check", "worker1", "worker2"}
            and epoch(native.get("started_epoch")) and epoch(native.get("captured_epoch"))
            and all(epoch(row.get("started_epoch")) and epoch(row.get("captured_epoch"))
                    and hash_value(row.get("sha256"))
                    and journals[-1]["completed_epoch"] < row["started_epoch"] <= row["captured_epoch"]
                    <= native["started_epoch"] for row in physical.values())
            and native["started_epoch"] <= native["captured_epoch"] <= after["native_epoch"],
            "Immutable six-retention physical capture did not follow all six completions")
    return before, after


def six_retention_evidence(binding):
    require(canonical(binding) == canonical(SIX_RETENTION_BINDING),
            "Exact immutable six-retention before/after witnesses required")
    values = []
    for phase, path in (("before", SIX_RETENTION_BEFORE_WITNESS), ("after", SIX_RETENTION_AFTER_WITNESS)):
        for ancestor in path.parents:
            info = ancestor.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not stat.S_IMODE(info.st_mode) & 0o022,
                    "Unprotected six-retention witness ancestor")
        raw = read(path, 0o444)
        require(sha(raw) == binding[phase]["sha256"], "Immutable six-retention witness bytes changed")
        values.append(json.loads(raw))
    return validate_six_retention_witnesses(*values)


def validate_predecessor_contract(value):
    require(set(value) == {"scope_id", "source_sha256", "contract_sha256", "state_sha256",
                           "state_canonical_sha256", "mutex_inode", "state_stat", "root_inode"}
            and value["scope_id"] == PREDECESSOR_SCOPE and value["source_sha256"] == PREDECESSOR_SOURCE
            and all(hash_value(value[key]) for key in
                    ("contract_sha256", "state_sha256", "state_canonical_sha256")),
            "Exact inert predecessor binding required")
    for key in ("mutex_inode", "root_inode"):
        require(set(value[key]) == {"dev", "ino"} and
                all(type(n) is int and n >= 0 for n in value[key].values())
                and value[key]["ino"] > 0, "Invalid predecessor inode")
    meta = value["state_stat"]
    require(set(meta) == {"dev", "ino", "uid", "mode", "size", "mtime_ns", "ctime_ns"}
            and all(type(n) is int and n >= 0 for n in meta.values())
            and meta["uid"] == 0 and meta["mode"] == 0o600 and meta["ino"] > 0 and meta["size"] > 0,
            "Invalid protected predecessor state metadata")
    return value


def predecessor_observation(raw, mutex, state_meta, root_meta):
    """Pure metadata projection; callers obtain a new binding without executing old code."""
    state = json.loads(raw)
    require(set(state) == {"scope_id", "contract_sha256", "source_sha256", "phase", "revision",
                           "started_epoch", "last_epoch", "deadline_epoch", "completed",
                           "mutex_inode", "failure"}
            and state["phase"] == "registration-intent" and state["completed"] is False
            and state["deadline_epoch"] is None and type(state["revision"]) is int and state["revision"] > 0
            and epoch(state["started_epoch"]) and epoch(state["last_epoch"])
            and state["last_epoch"] >= state["started_epoch"]
            and state["mutex_inode"] == {"dev": mutex.st_dev, "ino": mutex.st_ino},
            "Predecessor is not the unchanged failed preregistration boundary")
    failure = state["failure"]
    require(set(failure) == {"operation", "type", "captured_epoch", "phase"}
            and failure["operation"] == "register" and failure["type"] == "RuntimeError"
            and failure["phase"] == "registration-intent"
            and epoch(failure["captured_epoch"])
            and state["started_epoch"] <= failure["captured_epoch"] <= state["last_epoch"],
            "Predecessor failure boundary changed")
    result = {"scope_id": state["scope_id"], "source_sha256": state["source_sha256"],
              "contract_sha256": state["contract_sha256"], "state_sha256": sha(raw),
              "state_canonical_sha256": sha(canonical(state)), "mutex_inode": state["mutex_inode"],
              "state_stat": protected_metadata(state_meta),
              "root_inode": {"dev": root_meta.st_dev, "ino": root_meta.st_ino}}
    return validate_predecessor_contract(result)


def observe_predecessor():
    root = checked(PREDECESSOR, 0o700, directory=True)
    checked(PREDECESSOR.parent, 0o700, directory=True)
    mutex = checked(PREDECESSOR / "lifecycle.lock", 0o600)
    state_path = PREDECESSOR / "state.json"
    before = checked(state_path, 0o600)
    raw = read(state_path, 0o600)
    require(protected_metadata(before) == protected_metadata(checked(state_path, 0o600))
            and same_inode(root, checked(PREDECESSOR, 0o700, directory=True))
            and same_inode(mutex, checked(PREDECESSOR / "lifecycle.lock", 0o600))
            and not os.path.lexists(PREDECESSOR / "state.next.json")
            and file_sha(PREDECESSOR / "controller.py", 0o444) == PREDECESSOR_SOURCE,
            "Predecessor changed/uncertain publication")
    result = predecessor_observation(raw, mutex, before, root)
    require(sha(canonical(json.loads(read(PREDECESSOR / "contract.json")))) == result["contract_sha256"],
            "Predecessor immutable contract changed")
    return result


def predecessor_idle(observer):
    unit = "node-maintenance-controller-" + PREDECESSOR_SCOPE + ".service"
    require(not os.path.lexists(UNIT_PATH.parent / unit), "Predecessor unit publication exists")
    native = observer.unit_status(unit)
    require(native["LoadState"] == "not-found" and native["ActiveState"] == "inactive"
            and native["Job"] == "0" and native["MainPID"] == native["ControlPID"] == "0",
            "Predecessor unit/process/job exists")


@contextmanager
def predecessor_fence(binding, observer, publishing=False):
    import fcntl

    validate_predecessor_contract(binding)
    require(observe_predecessor() == binding, "Predecessor drift before fence")
    predecessor_idle(observer)
    observer.cluster_lock(absent=True)
    path = PREDECESSOR / "lifecycle.lock"
    # Never create or rewrite the predecessor mutex or journal.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb", buffering=0) as stream:
        require({"dev": os.fstat(stream.fileno()).st_dev, "ino": os.fstat(stream.fileno()).st_ino}
                == binding["mutex_inode"], "Predecessor mutex replaced before fence")
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(observe_predecessor() == binding, "Predecessor drift while acquiring fence")
        predecessor_idle(observer)
        observer.cluster_lock(absent=True)
        yield
        require(observe_predecessor() == binding, "Predecessor changed inside fence")
        predecessor_idle(observer)
        observer.cluster_lock(absent=not publishing)


def retirement_evidence(binding):
    """Authenticate completed historical facts, never relabel old worker receipts as fresh."""
    require(binding == RETIREMENT_BINDING, "Exact immutable Kindle retirement proof/intent required")
    for path in (RETIREMENT, *RETIREMENT.parents):
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not stat.S_IMODE(info.st_mode) & 0o022,
                "Unprotected retirement evidence ancestor")
    raw_intent = read(RETIREMENT / "intent.json", 0o600)
    raw_proof = read(RETIREMENT / "final-proof.json", 0o600)
    require(sha(raw_intent) == binding["intent_sha256"] and sha(raw_proof) == binding["proof_sha256"]
            and file_sha(RETIREMENT / "journal.jsonl", 0o600) == binding["journal_sha256"]
            and sha(read(RETIREMENT / "actor.py")) == binding["source_sha256"],
            "Immutable retirement proof/intent/journal/source changed")
    intent, proof = json.loads(raw_intent), json.loads(raw_proof)
    require(sha(json.dumps(intent, sort_keys=True).encode()) == binding["intent_canonical_sha256"]
            and intent["schema"] == "kindle-retirement-intent-v3"
            and intent["authorization"] == "delete_kindle_data_and_backups"
            and intent["source_sha256"] == proof["source_sha256"] == binding["source_sha256"]
            and proof["schema"] == "kindle-retirement-complete-v3"
            and proof["intent_sha256"] == binding["intent_canonical_sha256"]
            and proof["journal_sha256"] == binding["journal_sha256"]
            and proof["volume"] == RETIRED_VOLUME and len(intent["actions"]) == 19
            and len(intent["inventory"]["backups"]) == 14
            and all(proof[key] is True for key in
                    ("native_storage_objects_absent", "backend_volume_absent", "native_orphans_absent"))
            and proof["actor_requested_shared_NAS_or_other_volume_deletion"] is False,
            "Retirement evidence does not prove the authorized finite deletion")
    before = {row["node"]: row for row in intent["worker_proofs"]}
    after = {row["node"]: row for row in proof["physical_absence"]}
    require(len(intent["worker_proofs"]) == len(proof["physical_absence"]) == 2
            and before.keys() == after.keys() == WORKER_BOOTS.keys(),
            "Both original worker retirement proofs required")
    for node, previous in before.items():
        actual = after[node]
        require(actual["schema"] == "kindle-replica-directory-absent-v1" and actual["uid"] == 0
                and actual["boot_id"] == previous["boot_id"] == WORKER_BOOTS[node]
                and actual["source_sha256"] == binding["source_sha256"]
                and actual["intent_sha256"] == binding["intent_canonical_sha256"]
                and actual["path"] == previous["path"] and actual["replica_uid"] == previous["replica_uid"]
                and actual["original_device"] == previous["device"]
                and actual["original_inode"] == previous["inode"]
                and actual["exists"] is False and actual["matching_volume_directory_names"] == []
                and actual["data_read"] is False and actual["data_changed"] is False
                and 0 <= proof["native_epoch"] - actual["native_epoch"] <= 180,
                "Historical worker absence is not bound to accepted retirement completion")
    return intent, proof


def retirement_backend(intent):
    """Only the pinned actor's read-only Native observer, never Actor, state or CLI."""
    path = RETIREMENT / "actor.py"
    data = read(path)
    require(sha(data) == RETIREMENT_BINDING["source_sha256"], "Retirement backend observer source changed")
    observer = compiled_source(data, path, "controller_retirement_backend_readonly")
    native = observer.Native()
    require(native.get("volumes.longhorn.io", "storage", RETIRED_VOLUME) is None,
            "Retired Kindle volume reappeared before backend observation")
    result = native.backend(intent["backend"])
    require(native.get("volumes.longhorn.io", "storage", RETIRED_VOLUME) is None,
            "Retired Kindle volume reappeared during backend observation")
    require(sha(read(path)) == RETIREMENT_BINDING["source_sha256"],
            "Retirement backend observer changed during native observation")
    return result


def retired_storage_binding(row, intent):
    inv = intent["inventory"]
    require(row["name"] == inv["volume"]["name"] == RETIRED_VOLUME
            and row["uid"] == inv["volume"]["uid"] == "242d7d7e-569d-4b5c-8557-c275ebfdd61e"
            and inv["volume"]["size"] == "104857600"
            and row["attachment_uid"] == inv["attachment"]["uid"]
            and [(r["name"], r["uid"]) for r in row["engines"]] ==
            sorted((r["name"], r["uid"]) for r in inv["engines"])
            and len(row["engines"]) == 1 and len(row["replicas"]) == 2
            and [(r["name"], r["uid"], r["node"], r["data_directory"]) for r in row["replicas"]] ==
            sorted((r["name"], r["uid"], r["nodeID"], r["dataDirectoryName"]) for r in inv["replicas"]),
            "Historical Kindle identity/replica-directory does not match immutable retirement intent")


def retirement_absence(intent, api, current):
    """Fresh API/backend absence; no historical receipt is used as a current physical probe."""
    inv = intent["inventory"]
    groups = {"volumes.longhorn.io": [inv["volume"]],
              "volumeattachments.longhorn.io": [inv["attachment"]],
              **{kind.lower() + ".longhorn.io": inv[kind] for kind in
                 ("engines", "replicas", "snapshots", "backups", "backupVolumes")}}
    for resource, previous in groups.items():
        names, uids = ({row[key] for row in previous} for key in ("name", "uid"))
        for obj in api.items(resource):
            meta, spec, status = obj["metadata"], obj.get("spec", {}), obj.get("status", {})
            require(meta["name"] not in names and meta["uid"] not in uids
                    and spec.get("volumeName") != RETIRED_VOLUME and spec.get("volume") != RETIRED_VOLUME
                    and status.get("volumeName") != RETIRED_VOLUME
                    and spec.get("backupVolumeName") not in {r["name"] for r in inv["backupVolumes"]}
                    and status.get("backupVolumeName") not in {r["name"] for r in inv["backupVolumes"]},
                    "Retired Kindle storage/backup identity reappeared")
    pvs, claims, pods = (api.items(resource) for resource in
                         ("persistentvolumes", "persistentvolumeclaims", "pods"))
    require(not any(pv["metadata"]["name"] == inv["pv"]["name"]
                    or pv["metadata"]["uid"] == inv["pv"]["uid"]
                    or pv["spec"].get("claimRef", {}).get("uid") == inv["pvc"]["uid"]
                    or pv["spec"].get("csi", {}).get("volumeHandle") == RETIRED_VOLUME for pv in pvs),
            "Retired Kindle PV/CSI identity reappeared")
    require(not any((pvc["metadata"]["namespace"], pvc["metadata"]["name"]) ==
                    (inv["pvc"]["namespace"], inv["pvc"]["name"])
                    or pvc["metadata"]["uid"] == inv["pvc"]["uid"]
                    or pvc["spec"].get("volumeName") == RETIRED_VOLUME for pvc in claims),
            "Retired Kindle PVC identity reappeared")
    require(not any(pod["status"].get("phase") not in ("Succeeded", "Failed") and
                    any((pod["metadata"]["namespace"] == inv["pvc"]["namespace"]
                         and mount.get("persistentVolumeClaim", {}).get("claimName") == inv["pvc"]["name"])
                        or mount.get("csi", {}).get("volumeHandle") == RETIRED_VOLUME
                        or mount.get("persistentVolume", {}).get("volumeName") == RETIRED_VOLUME
                        for mount in pod["spec"].get("volumes", [])) for pod in pods),
            "Retired Kindle has an active all-namespace consumer")
    require(not any(obj["spec"].get("source", {}).get("persistentVolumeName") == RETIRED_VOLUME
                    for obj in api.items("volumeattachments.storage.k8s.io")),
            "Retired Kindle CSI attachment reappeared")
    require(not any(RETIRED_VOLUME in str(value)
                    for obj in api.items("orphans.longhorn.io")
                    for value in obj.get("spec", {}).get("parameters", {}).values()),
            "Retired Kindle native orphan reappeared")
    backend = retirement_backend(intent)
    require(backend["source_sha256"] == RETIREMENT_BINDING["source_sha256"]
            and backend["native_uid"] == 0 and epoch(backend["native_epoch"])
            and 0 <= time.time() - backend["native_epoch"] <= 180
            and backend["volume"] == RETIRED_VOLUME and backend["volume_present"] is False
            and backend["backup_names"] == [] and backend["orphan_names"] == []
            and backend["volume_names"] == sorted(current),
            "Fresh native backend absence/full remaining-volume inventory required")


def retired_claim_binding(row, intent, migration=False):
    inv = intent["inventory"]
    name_key, uid_key = ("name", "uid") if migration else ("pvc", "pvc_uid")
    if (row["namespace"], row[name_key]) != (inv["pvc"]["namespace"], inv["pvc"]["name"]):
        return False
    require(row[uid_key] == inv["pvc"]["uid"] and row["pv"] == inv["pv"]["name"]
            and row["pv_uid"] == inv["pv"]["uid"], "Retired claim differs from exact original Kindle binding")
    return True


def storage_continuity(value, plan, policy, old, api):
    """Validate genuine inventory; neither the historical plan nor API objects are rewritten."""
    validate_storage_contract(value)
    transition_evidence(value["post_retention_witness"])
    install_refusal_evidence(value["install_refusal_witness"])
    six_retention_evidence(value["six_retention_witnesses"])
    require(policy.get("_cold_profile") == "worker1" and policy["storage_namespace"] == "storage"
            and old.WORKER == "rishik-worker1" and old.PEER == "rishik-worker2",
            "Exact historical worker1 storage observer required; no policy/default fallback")
    require(sha(canonical(plan)) == value["historical_plan_sha256"]
            and sha(canonical(plan["storage"])) == value["historical_storage_sha256"],
            "Original complete approval/storage digest changed")
    ns = policy["storage_namespace"]
    inventory = {resource: api.items(resource, ns) for resource in STORAGE_RESOURCES}
    maps = {}
    for resource, rows in inventory.items():
        require(all(row["metadata"].get("namespace") == ns
                    and not row["metadata"].get("deletionTimestamp") for row in rows),
                "Foreign/deleting storage object")
        maps[resource] = {row["metadata"]["name"]: row for row in rows}
        require(len(maps[resource]) == len(rows), "Duplicate native storage object")
    readonly = SimpleNamespace(
        items=lambda resource, namespace: inventory[resource] if namespace == ns else
        require(False, "Foreign storage inventory namespace"),
        get=lambda resource, namespace, name: maps[resource][name] if namespace == ns else
        require(False, "Foreign storage inventory namespace"))
    observed = old.storage_snapshot(policy, readonly)
    original, fresh, current = (named_storage(rows) for rows in
                                (plan["storage"], value["fresh_storage"], observed))
    require(len(original) == 37 and RETIRED_VOLUME in original
            and set(original) - {RETIRED_VOLUME} == fresh.keys() == current.keys()
            and RETIRED_VOLUME not in policy.get("quarantined_volumes", []),
            "Only the exact historical37/current36 Kindle retirement is authorized")
    intent, _ = retirement_evidence(value["retirement"])
    retired_storage_binding(original[RETIRED_VOLUME], intent)
    retirement_absence(intent, api, current)
    for kind, resource in (("engines", "engines.longhorn.io"), ("replicas", "replicas.longhorn.io")):
        expected = [child["name"] for name, row in original.items() if name != RETIRED_VOLUME
                    for child in row[kind]]
        require(len(expected) == len(set(expected)) and set(expected) == set(maps[resource]),
                "Extra/missing/orphan storage child")
    require(set(maps["volumeattachments.longhorn.io"]) == set(current), "Attachment membership changed")
    pairs = {row["volume_name"]: row for row in value["engine_pairs"]}
    for name, historical in original.items():
        if name == RETIRED_VOLUME:
            continue
        approved, actual = fresh[name], current[name]
        for key in historical:
            if key != "engines" or name not in pairs:
                require(historical[key] == approved[key] == actual[key],
                        "Unapproved volume/replica/engine/data-directory binding drift")
        if name not in SIX_DORMANT_ENGINES:
            continue
        volume_uid, engine_uid = SIX_DORMANT_ENGINES[name]
        engine_name = name + "-e-0"
        require(historical["uid"] == volume_uid
                and len(historical["engines"]) == len(actual["engines"]) == 1
                and historical["engines"][0]["name"] == actual["engines"][0]["name"] == engine_name
                and historical["engines"][0]["uid"] == actual["engines"][0]["uid"] == engine_uid,
                "Historical dormant engine identity changed")
        engine = maps["engines.longhorn.io"][engine_name]
        spec = {key: item for key, item in engine["spec"].items()
                if key not in ("nodeID", "desireState", "replicaAddressMap", "upgradedReplicaAddressMap")}
        flag = spec.get("disableFrontend")
        require(type(flag) is bool, "Explicit boolean dormant engine disableFrontend required")
        pair = pairs[name]
        require(historical["engines"][0]["spec_sha256"] == pair["historical_spec_sha256"],
                "Historical engine pair does not match approval")
        for state, state_flag in (("false", False), ("true", True)):
            # Digest witnesses only; never API objects or a replacement historical plan.
            witness = {**spec, "disableFrontend": state_flag}
            require(sha(canonical(witness)) == pair[state + "_spec_sha256"],
                    "Engine change is not exclusively the witnessed boolean states")
        require(actual["engines"] == [{
            "name": engine_name, "uid": engine_uid,
            "spec_sha256": pair[("true" if flag else "false") + "_spec_sha256"]}],
            "Actual engine flag/hash is outside witnessed dormant states")
        volume = maps["volumes.longhorn.io"][name]
        attachment = maps["volumeattachments.longhorn.io"][name]
        copies = [row for row in inventory["replicas.longhorn.io"] if row["spec"]["volumeName"] == name]
        require(volume["spec"].get("disableFrontend") is False
                and volume["status"].get("state") == "detached" and not volume["spec"].get("nodeID")
                and not volume["status"].get("currentNodeID")
                and not volume["status"].get("endpoint")
                and engine["spec"].get("desireState") == engine["status"].get("currentState") == "stopped"
                and not engine["spec"].get("nodeID") and not engine["status"].get("currentNodeID")
                and not engine["status"].get("endpoint") and not engine["status"].get("currentEndpoint")
                and not engine["status"].get("starting") and not engine["status"].get("rebuilding")
                and not attachment["spec"].get("attachmentTickets"),
                "Approved engine must remain dormant, detached, endpoint/ticket-free")
        require(len(copies) == 2 and {row["spec"].get("nodeID") for row in copies} == set(WORKER_BOOTS)
                and all(row["spec"].get("active") is True and row["spec"].get("healthyAt")
                        and not row["spec"].get("failedAt")
                        and row["spec"].get("desireState") == row["status"].get("currentState") == "stopped"
                        and not row["status"].get("starting") and not row["status"].get("rebuilding")
                        for row in copies), "Approved dormant engine needs two healthy stopped worker copies")
    claims, pvs, pods = api.items("persistentvolumeclaims"), api.items("persistentvolumes"), api.items("pods")
    targets = {row["metadata"]["name"] for row in pvs
               if row["spec"].get("csi", {}).get("driver") == "driver.longhorn.io"
               and row["spec"]["csi"].get("volumeHandle") in SIX_DORMANT_ENGINES}
    consumers = {(row["metadata"]["namespace"], row["metadata"]["name"]) for row in claims
                 if row["spec"].get("volumeName") in targets}
    require(not any(pod["status"].get("phase") not in ("Succeeded", "Failed") and
                    any((pod["metadata"]["namespace"], mount.get("persistentVolumeClaim", {}).get("claimName"))
                        in consumers or mount.get("csi", {}).get("volumeHandle") in SIX_DORMANT_ENGINES
                        or mount.get("persistentVolume", {}).get("volumeName") in targets
                        for mount in pod["spec"].get("volumes", [])) for pod in pods),
            "Approved dormant volume has an active all-namespace consumer")
    require(not any(row["spec"].get("source", {}).get("persistentVolumeName") in targets
                    for row in api.items("volumeattachments.storage.k8s.io")),
            "Approved dormant volume has a CSI attachment")
    # Source-reviewed remainder of immutable cold_storage, without skipping any guard.
    if policy.get("_cold_profile") == "worker1":
        require(old.storage_node_bindings(policy, api) == plan["storage_nodes"],
                "Historical physical disk/scheduling/reservation policy drift")
        old.snapshot_attachment_gate(policy, api)
    for row in plan["claims"]:
        if retired_claim_binding(row, intent):
            continue
        pvc = api.get("persistentvolumeclaims", row["namespace"], row["pvc"])
        pv = api.get("persistentvolumes", name=row["pv"])
        require(pvc["metadata"]["uid"] == row["pvc_uid"] and pv["metadata"]["uid"] == row["pv_uid"]
                and sha(canonical(pvc["spec"])) == row["pvc_spec_sha256"]
                and sha(canonical(pv["spec"])) == row["pv_spec_sha256"], "Claim/PV/encryption-reference drift")
    volumes, engines, replicas = (inventory[resource] for resource in STORAGE_RESOURCES[:3])
    protected = old.m.quarantine_state({**policy, "_quarantine": plan["quarantine"]}, volumes, engines, replicas)
    return old.m.storage_check([v for v in volumes if v["metadata"]["name"] not in protected],
                               engines, replicas, {old.WORKER, old.PEER})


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
    require(value["schema"] == "controller-maintenance-v6" and value["scope_id"] == SCOPE
            and value["node"] == NODE and value["old_boot_id"] == OLD_BOOT
            and value["expected_kernel"] == KERNEL, "Foreign controller scope")
    sources = value["source_hashes"]
    require(set(sources) == SOURCE_NAMES and all(hash_value(h) for h in sources.values()),
            "Exact fixed source allowlist required; no whole repository or credentials")
    for alias, name in (("controller.py", "controller-maintenance.py"),
                        ("recovery.py", "controller-encrypted-recovery.py"),
                        ("host.py", "node-maintenance-host.py")):
        require(sources[alias] == sources["bundle/.github/scripts/" + name], "Installed alias drift")
    require(value["authorization"] == {"decision": "authorize_exact_witnessed_six_engine_continuity_if_needed", "scope_id": SCOPE,
                                       "retirement_decision": "delete_kindle_data_and_backups"},
            "New controller-only authorization required")
    validate_storage_contract(value["storage_continuity"])
    validate_predecessor_contract(value["predecessor"])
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


def readonly_text_kube(*args):
    allowed = {
        "namespace", "namespaces", "node", "nodes", "pod", "pods", "replicasets",
        "deployment", "deployments", "statefulset", "statefulsets", "priorityclasses",
        "daemonsets", "cronjobs", "jobs", "persistentvolumeclaims", "persistentvolumes",
        "poddisruptionbudgets", "helmrelease", "helmreleases", "configmaps",
        "horizontalpodautoscalers", "scaledobjects.keda.sh", "httpscaledobjects.http.keda.sh",
        "interceptorroutes.http.keda.sh", "helmreleases.helm.toolkit.fluxcd.io",
        "kustomizations.kustomize.toolkit.fluxcd.io", "prometheuses.monitoring.coreos.com",
        "alertmanagers.monitoring.coreos.com", "helmcharts.helm.cattle.io",
        "settings.longhorn.io", "instancemanagers.longhorn.io", "nodes.longhorn.io",
        "snapshots.longhorn.io", "backups.longhorn.io", "backupvolumes.longhorn.io",
        "orphans.longhorn.io", "volumeattachments.storage.k8s.io", *STORAGE_RESOURCES,
    }
    healthcheck = ("-n", "media", "exec", "deploy/qbittorrent", "-c", "gluetun", "--",
                   "/gluetun-entrypoint", "healthcheck")
    require((len(args) >= 2 and args[0] == "get" and
             (args[1] in allowed or args == ("get", "--raw=/readyz")))
            or args == ("version", "-o", "json") or args == healthcheck,
            "Read-only observer refuses a writer, credential or unreviewed resource")
    return command([*K, *args], timeout=120).decode().strip()


def historical_source(relative):
    """Issued host133 cold_register writes every historical bundle member as root0600."""
    require(relative in BASE_MEMBERS, "Foreign original observer source")
    path = ORIGINAL / relative
    for ancestor in (path.parent, *path.parent.parents):
        meta = ancestor.lstat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not stat.S_IMODE(meta.st_mode) & 0o022,
                "Unprotected original observer ancestor")
    return read(path, 0o600)


def historical_readonly():
    """No load_runtime, Coordinator, Journal, clock, dispatcher or writer is constructed."""
    for relative, expected in HISTORICAL_SOURCES.items():
        require(sha(historical_source(relative)) == expected, "Pinned original observer source changed")
    plan = json.loads(read(ORIGINAL / "plan.json", 0o600))
    require(sha(canonical(plan)) == HISTORICAL_APPROVAL, "Original complete approval changed")
    for relative, expected in plan["source_bindings"].items():
        require(relative in BASE_MEMBERS and sha(historical_source(relative)) == expected,
                "Original complete source binding changed")
    old = module(ORIGINAL / ".github/scripts/node-maintenance-cold.py",
                 HISTORICAL_SOURCES[".github/scripts/node-maintenance-cold.py"],
                 "controller_constructor_free_original", mode=0o600)
    old.select_profile("worker1")
    old.m.kube = readonly_text_kube
    policy = old.m.profile_policy(json.loads(historical_source("node-config/maintenance/policy.json")), "worker1")
    require(old.source_bindings() == plan["source_bindings"]
            and sha(historical_source("node-config/maintenance/policy.json")) == plan["policy_sha256"],
            "Original observer source/policy binding changed")
    api = SimpleNamespace(get=old.m.get, items=old.m.items)
    require(plan["controller_client"]["sha256"] == CLIENT
            and file_sha(Path(K[0]).resolve(strict=True), 0o755) == CLIENT,
            "Historical read-only native client binding changed")
    require(api.get("namespace", name="kube-system")["metadata"]["uid"]
            == plan["cluster_uid"] == CLUSTER_UID, "Historical read-only cluster identity changed")
    coordinator = SimpleNamespace(plan=plan, policy=policy, api=api)
    for name in ("original_state", "original_controllers", "autoscaling_restored", "ha_restored",
                 "replicas_ready", "controllers_stopped"):
        setattr(coordinator, name, MethodType(getattr(old.Coordinator, name), coordinator))
    original = json.loads(read(ORIGINAL / "state.json", 0o600))
    return old, coordinator, original


def observe_storage_continuity():
    """Build fresh approval input, not authorization, from authenticated unmodified observations."""
    old, coordinator, _ = historical_readonly()
    plan, policy, api = coordinator.plan, coordinator.policy, coordinator.api
    fresh = old.storage_snapshot(policy, api)
    historical, current = named_storage(plan["storage"]), named_storage(fresh)
    pairs = []
    for pair in SIX_DORMANT_ENGINE_PAIRS:
        name = pair["volume_name"]
        engine = api.get("engines.longhorn.io", policy["storage_namespace"], pair["engine_name"])
        flag = engine["spec"].get("disableFrontend")
        require(type(flag) is bool, "Explicit native dormant engine boolean required for fresh approval input")
        require(historical[name]["engines"] == [{
                    "name": pair["engine_name"], "uid": pair["engine_uid"],
                    "spec_sha256": pair["historical_spec_sha256"]}]
                and current[name]["engines"] == [{
                    "name": pair["engine_name"], "uid": pair["engine_uid"],
                    "spec_sha256": pair[("true" if flag else "false") + "_spec_sha256"]}],
                "Native historical/fresh engine does not match immutable dormant witnesses")
        pairs.append(dict(pair))
    result = {"schema": "controller-storage-continuity-v6", "historical_plan_sha256": HISTORICAL_APPROVAL,
              "historical_storage_sha256": sha(canonical(plan["storage"])),
              "proof_sha256": dict(STORAGE_PROOFS), "native_controller_blob": LONGHORN_CONTROLLER_BLOB,
              "fresh_storage": fresh, "engine_pairs": pairs, "retirement": dict(RETIREMENT_BINDING),
              "post_retention_witness": dict(POST_RETENTION_BINDING),
              "install_refusal_witness": dict(INSTALL_REFUSAL_BINDING),
              "six_retention_witnesses": copy.deepcopy(SIX_RETENTION_BINDING)}
    storage_continuity(result, plan, policy, old, api)
    return result


def compiled_source(data, filename, name):
    result = SimpleNamespace(__name__=name, __file__=str(filename))
    bytecode = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        exec(compile(data, str(filename), "exec"), result.__dict__)
    finally:
        sys.dont_write_bytecode = bytecode
    return result


def preflight_source_tree(source_root, sources):
    require(source_root.is_absolute() and ".." not in source_root.parts
            and source_root != ROOT and ROOT not in source_root.parents,
            "Preflight requires a separate absolute staged source tree, never the live scope")
    for parent in (source_root, *source_root.parents):
        meta = parent.lstat()
        require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not stat.S_IMODE(meta.st_mode) & 0o022,
                "Unprotected preflight source ancestor")
    before = checked(source_root, 0o700, directory=True)
    Lifecycle.sources(SimpleNamespace(root=source_root, contract={"source_hashes": sources}))
    records = {name: protected_metadata(checked(source_root / name, 0o444)) for name in sources}
    require(protected_metadata(before) == protected_metadata(checked(source_root, 0o700, directory=True)),
            "Preflight staged source root changed")
    return {"": protected_metadata(before), **records}


def readonly_preflight(contract, files, *, source_root=None):
    """Native preinstall full-health gate using only explicitly bound observer methods."""
    require(os.name == "posix" and os.geteuid() == 0 and socket.gethostname() == NODE,
            "Native controller root read-only preflight required")
    require(set(files) == set(MEMBERS) and all(isinstance(data, bytes) for data in files.values()),
            "Exact canonical source bundle required")
    sources = {"bundle/" + name: sha(data) for name, data in files.items()}
    for alias, name in (("controller.py", "controller-maintenance.py"),
                        ("recovery.py", "controller-encrypted-recovery.py"),
                        ("host.py", "node-maintenance-host.py")):
        sources[alias] = sources["bundle/.github/scripts/" + name]
    require(sources == contract["source_hashes"], "Preflight source bundle differs from contract")
    policy = json.loads(files["node-config/maintenance/policy.json"])
    contract_scope(contract, policy, time.time())
    source_root = Path(__file__).parent if source_root is None else Path(source_root)
    source_binding = preflight_source_tree(source_root, sources)
    context = SimpleNamespace(root=source_root, contract=contract, policy=policy, state={},
                              contract_sha=sha(canonical(contract)))

    def verified_sources():
        require(sources == contract["source_hashes"], "Preflight source binding changed")
        require(preflight_source_tree(source_root, sources) == source_binding,
                "Preflight staged source inode/metadata changed")

    for attribute, name in (("h", "node-maintenance-host.py"), ("m", "node-maintenance.py"),
                            ("bootstrap", "controller-maintenance-bootstrap.py")):
        setattr(context, attribute, compiled_source(files[".github/scripts/" + name],
                source_root / "bundle/.github/scripts" / name, "controller_preflight_" + attribute))
    require(context.m.HOST == source_root / "bundle/.github/scripts/node-maintenance-host.py"
            and context.m.HOST_BYTES == files[".github/scripts/node-maintenance-host.py"],
            "Preflight main sibling host differs from authenticated staged bytes")
    verified_sources()
    context.m.kube = readonly_text_kube
    context.sources = verified_sources
    context.validate_source_install = lambda: context.bootstrap.validate_token_confirmation(
        contract, context.bootstrap.token_metadata(TOKEN), time.time())
    for name in ("rows", "get", "matching", "identity", "cluster_lock", "historical_health", "native_workers",
                 "unit_status", "health", "host_readiness", "boot_selection", "nginx_config_inventory",
                 "nginx_execution_binding"):
        setattr(context, name, MethodType(getattr(Lifecycle, name), context))
    context.text_kube = readonly_text_kube
    context.kube = lambda *args, **kwargs: json.loads(readonly_text_kube(*args)) if not kwargs else \
        require(False, "Read-only preflight cannot submit API payloads")
    with predecessor_fence(contract["predecessor"], context):
        result = context.health(absent_lock=True)
        context.host_readiness()
        context.boot_selection()
        context.nginx_config_inventory()
        context.nginx_execution_binding()
    verified_sources()
    return {"schema": "controller-readonly-preflight-v6", "scope_id": SCOPE,
            "contract_sha256": context.contract_sha, "read_only": True, "health": result,
            "lifecycle_constructed": False, "runtime_loaded": False, "attempt_accepted": False}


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

    def validate_source_install(self):
        self.bootstrap.validate_install(self.root, self.contract_sha, time.time(),
                                        self.bootstrap.token_metadata(TOKEN))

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
        self.validate_source_install()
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
        old, coordinator, original = historical_readonly()
        require(original["completed"] is False and original["host_complete"] is False
                and old.source_bindings() == coordinator.plan["source_bindings"],
                "Original failed boundary/source changed")
        restoration = module(RESTORATION / "restoration.py", RESTORATION_SHA,
                             "controller_historical_readonly_retirement")
        restoration.old_units_idle(SimpleNamespace(h=SimpleNamespace(
            worker_unit_status=old.h.worker_unit_status, worker_cgroup_empty=old.h.worker_cgroup_empty)))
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
        storage_continuity(self.contract["storage_continuity"], coordinator.plan, coordinator.policy,
                           old, coordinator.api)
        old.native_gate(coordinator.plan, coordinator.policy, coordinator.api, returned=True)
        coordinator.original_state()
        coordinator.ha_restored()
        for row in coordinator.plan["temporary_pdbs"]:
            coordinator.replicas_ready(row["workload"])
        for row in coordinator.plan["migration"]["controllers"]:
            coordinator.replicas_ready(row)
        retirement, _ = retirement_evidence(self.contract["storage_continuity"]["retirement"])
        for row in coordinator.plan["migration"]["claims"]:
            if retired_claim_binding(row, retirement, migration=True):
                continue
            pvc = coordinator.api.get("persistentvolumeclaims", row["namespace"], row["name"])
            pv = coordinator.api.get("persistentvolumes", name=row["pv"])
            require(pvc["metadata"]["uid"] == row["uid"] and sha(canonical(pvc["spec"])) == row["spec_sha256"]
                    and pv["metadata"]["uid"] == row["pv_uid"]
                    and sha(canonical(pv["spec"])) == row["pv_spec_sha256"], "Historical claim/PV drift")
        for url in coordinator.plan["application_probes"]:
            with old.m.urllib.request.urlopen(url, timeout=15) as response:
                require(response.status == 200, "Strict historical native HTTPS probe failed")
        storage_continuity(self.contract["storage_continuity"], coordinator.plan, coordinator.policy,
                           old, coordinator.api)
        require(file_sha(ORIGINAL / "state.json", 0o600) == frozen["original_state_sha256"]
                and file_sha(RESTORATION / "restoration-state.json", 0o600) ==
                frozen["restoration_state_sha256"], "Historical journal changed during full health")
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
        nginx = self.nginx_configuration_proof() if "nginx" in self.state else None
        if postboot:
            require(nginx is not None, "Postboot requires the owned persistent NGINX fragment")
            absence = self.nginx_absence_status()
            require(not absence["remaining"], "Bundled NGINX chart/controller remains; no completion")
            nginx["absence"] = absence
        historical = self.historical_health()
        return {"boot_id": boot, "historical": historical, "storage": counts,
                "native_workers": native, "nginx": nginx}

    def unit_status(self, name):
        keys = ("LoadState", "ActiveState", "SubState", "UnitFileState",
                "Job", "FragmentPath", "DropInPaths", "NeedDaemonReload")
        if name.endswith(".service"):
            keys += ("MainPID", "ControlPID", "ControlGroup")
        result = subprocess.run(["/usr/bin/systemctl", "show", name,
                                 *(a for k in keys for a in ("-p", k))],
                                capture_output=True, timeout=60)
        lines = result.stdout.decode().split("\n")
        if lines[-1] == "":
            lines.pop()
        require(all("=" in line for line in lines), "Malformed native systemd status")
        pairs = [line.split("=", 1) for line in lines]
        value = dict(pairs)
        require(result.returncode == 0 or result.returncode == 1 and value.get("LoadState") == "not-found",
                "Native systemd observation failed; no fabricated unit status")
        require(set(keys) <= set(value), "Incomplete native systemd status")
        require(len(pairs) == len(value), "Ambiguous native systemd status")
        require(value["Job"] == "" or re.fullmatch(r"0|[1-9][0-9]*", value["Job"]) is not None,
                "Malformed native systemd Job property")
        if value["Job"] == "":
            value["Job"] = "0"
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

    def nginx_fragment(self):
        data = read(self.root / "bundle" / NGINX_MEMBER)
        require(sha(data) == self.contract["source_hashes"]["bundle/" + NGINX_MEMBER]
                and config_yaml(data) == {"disable+": [NGINX]},
                "Exact source-bound additive NGINX fragment required")
        return data

    def nginx_config_inventory(self, owned=False):
        require(not os.path.lexists(RKE2_CONFIG_ROOT / "config.yaml"),
                "Default dropin-only layout changed; never create/adopt primary config")
        directories = [config_directory(path) for path in
                       (RKE2_CONFIG_ROOT.parent, RKE2_CONFIG_ROOT, RKE2_CONFIG_DIR)]
        paths = sorted(RKE2_CONFIG_DIR.glob("*.yaml"), key=lambda path: path.name)
        expected = set(EXISTING_CONFIG) | ({NGINX_TARGET.name} if owned else set())
        require({path.name for path in paths} == expected,
                "Foreign/missing RKE2 dropin or preexisting NGINX target; never adopt")
        records, disabled, saw_fragment = {}, [], False
        for path in paths:
            record, value = config_record(
                path, 0o600 if path.name == NGINX_TARGET.name else EXISTING_CONFIG[path.name])
            records[path.name] = record
            require(all(re.fullmatch(r"[a-z][a-z0-9-]*\+?", key)
                        and key.rstrip("+") not in ("config", "config-file", "config-dir") for key in value),
                    "Noncanonical/config-location YAML key; default precedence cannot be proven")
            require(not ("disable" in value and "disable+" in value),
                    "Ambiguous replacing/additive disable keys")
            for key in ("disable", "disable+"):
                if key not in value:
                    continue
                names = value[key]
                require(isinstance(names, list) and all(
                    isinstance(name, str) and re.fullmatch(r"rke2-[a-z0-9-]+", name) for name in names),
                    "RKE2 disable list must contain technical component names")
                require(not (saw_fragment and key == "disable"),
                        "Later replacing disable key defeats the additive fragment")
                disabled = disabled + names if key.endswith("+") else list(names)
            if path.name == NGINX_TARGET.name:
                require(value == {"disable+": [NGINX]}, "Owned additive fragment changed")
                saw_fragment = True
        require(disabled == ([NGINX] if owned else []), "Effective disabled components differ from this scope")
        require(paths == sorted(RKE2_CONFIG_DIR.glob("*.yaml"), key=lambda path: path.name)
                and all(config_record(path, records[path.name]["mode"])[0] == records[path.name]
                        for path in paths), "Configuration inventory changed during inspection")
        require(directories == [config_directory(path) for path in
                                (RKE2_CONFIG_ROOT.parent, RKE2_CONFIG_ROOT, RKE2_CONFIG_DIR)],
                "Configuration directory replaced during precedence inspection")
        return {"schema": "rke2-default-dropin-disable-v1", "main_absent": True,
                "directories": directories, "files": records, "disabled": disabled}

    def nginx_execution_binding(self):
        before = self.unit_status("rke2-server.service")
        require(before["LoadState"] == "loaded" and before["ActiveState"] == "active"
                and before["MainPID"].isdigit() and int(before["MainPID"]) > 1
                and before["ControlPID"] == "0" and before["NeedDaemonReload"] == "no"
                and before["Job"] == "0" and before["FragmentPath"] == str(RKE2_SERVICE_FRAGMENT)
                and before["DropInPaths"] == "",
                "Stable native RKE2 server process/configuration required")
        pid = before["MainPID"]
        start = service_start_status()
        definition = default_start_definition()
        sources = future_startup_sources()
        observed = observed_process_identity(pid, start)
        argv_raw = read(PROC / pid / "cmdline", 0o444)
        process_environment_names(PROC / pid / "environ")
        require(argv_raw.endswith(b"\0"),
                "Incomplete native process metadata")
        argv = argv_raw[:-1].split(b"\0")
        executable = str(RKE2_EXECUTABLE).encode()
        canonical_argv = argv[:2] == [executable, b"server"] and not any(argv[2:])
        rewritten_title = argv[0] in (executable + b" server", b"rke2 server") and not any(argv[1:])
        require(canonical_argv or rewritten_title,
                "Unsupported native process representation; argument values withheld")
        require(default_start_definition() == definition and future_startup_sources() == sources
                and service_start_status() == start
                and observed_process_identity(pid, start) == observed,
                "Native planned startup/process identity changed during inspection")
        after = self.unit_status("rke2-server.service")
        require(all(before[key] == after[key] for key in
                    ("LoadState", "ActiveState", "MainPID", "ControlPID", "NeedDaemonReload",
                     "Job", "FragmentPath", "DropInPaths")),
                "Native RKE2 process changed during override inspection")
        return {"schema": "rke2-planned-startup-binding-v1",
                "receipt_scope": "planned-startup-and-default-configuration",
                "original_argv_verified": False,
                "future_startup": {"definition": definition, "sources": sources,
                                   "executable": observed["executable"]},
                "observed_process": {**observed,
                                     "representation": "rewritten-title" if rewritten_title else "canonical",
                                     "environment_override_and_credential_names_absent": True}}

    def publish_nginx_config(self):
        require(self.state["phase"] == "backup-verified" and "nginx" not in self.state,
                "Only fresh protected execute may publish NGINX config; no replay/adoption")
        self.backup_proof()
        data = self.nginx_fragment()
        before = self.nginx_config_inventory()
        execution = self.nginx_execution_binding()
        self.phase("ingress-config-publication-intent", nginx={
            "phase": "publication-intent", "source_sha256": sha(data),
            "before": before, "execution_before": execution})
        require(self.nginx_config_inventory() == before, "Configuration changed before exclusive publication")
        require(self.nginx_execution_binding() == execution,
                "Planned startup changed before exclusive publication")
        self.state["nginx"]["publication"] = exclusive(NGINX_TARGET, data, 0o600)
        self.save()
        after = self.nginx_config_inventory(owned=True)
        entry = self.state["nginx"]
        require({key: value for key, value in after["files"].items() if key != NGINX_TARGET.name}
                == before["files"] and after["directories"] == before["directories"],
                "Unrelated configuration changed during publication")
        require(all(after["files"][NGINX_TARGET.name][key] == entry["publication"][key]
                    for key in ("dev", "ino", "sha256")), "Exclusive NGINX publication replaced")
        entry.update(phase="published", after=after, published_epoch=time.time())
        self.phase("ingress-config-published")
        self.nginx_configuration_proof()

    def nginx_configuration_proof(self):
        entry = self.state.get("nginx")
        require(isinstance(entry, dict) and entry.get("phase") == "published",
                "No owned completed NGINX config publication")
        self.nginx_fragment()
        inventory = self.nginx_config_inventory(owned=True)
        require(entry["source_sha256"] == self.contract["source_hashes"]["bundle/" + NGINX_MEMBER]
                and inventory == entry["after"]
                and all(inventory["files"][NGINX_TARGET.name][key] == entry["publication"][key]
                        for key in ("dev", "ino", "sha256")),
                "Owned source/inode/precedence binding changed; never adopt rewritten config")
        execution = self.nginx_execution_binding()
        require(execution["future_startup"] == entry["execution_before"]["future_startup"],
                "Owned planned startup source/environment binding changed; never rebind")
        return {"source_sha256": entry["source_sha256"], "configuration": inventory,
                "execution": execution}

    def nginx_absence_status(self):
        remaining = []
        template = ('go-template={{range .items}}{{.metadata.namespace}}{{"\\t"}}'
                    '{{.metadata.name}}{{"\\t"}}{{.metadata.uid}}{{"\\t"}}'
                    '{{if .status.phase}}{{.status.phase}}{{else}}-{{end}}{{"\\n"}}{{end}}')
        for resource in ("helmcharts.helm.cattle.io", "daemonsets", "deployments", "pods"):
            text = self.text_kube("get", resource, "-n", "kube-system", "-o", template)
            for line in text.splitlines():
                columns = line.split("\t")
                require(len(columns) == 4 and columns[0] == "kube-system"
                        and re.fullmatch(r"[a-z0-9][a-z0-9.-]*", columns[1])
                        and re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}",
                                         columns[2]),
                        "Incomplete native NGINX metadata observation")
                namespace, name, uid, phase = columns
                if resource == "pods":
                    require(phase in ("Pending", "Running", "Succeeded", "Failed", "Unknown"),
                            "Incomplete native controller Pod phase")
                if (name == NGINX or name.startswith(NGINX + "-")) and not (
                        resource == "pods" and phase in ("Succeeded", "Failed")):
                    remaining.append({"resource": resource, "namespace": namespace, "name": name, "uid": uid})
        return {"chart_absent": not any(row["resource"] == "helmcharts.helm.cattle.io" for row in remaining),
                "controllers_absent": not any(row["resource"] in ("daemonsets", "deployments") for row in remaining),
                "active_controller_pods_absent": not any(row["resource"] == "pods" for row in remaining),
                "remaining": remaining}

    def wait_nginx_absence(self):
        end = time.monotonic() + 300
        while True:
            self.nginx_configuration_proof()
            result = self.nginx_absence_status()
            if not result["remaining"]:
                return result
            require(time.monotonic() < end, "Bundled NGINX uninstall still pending; no restart/delete/waiver")
            time.sleep(5)

    def register(self):
        with predecessor_fence(self.contract["predecessor"], self, publishing=True):
            self.register_fenced()

    def register_fenced(self):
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
        self.publish_nginx_config()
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
        self.phase("reboot-intent", reboot_authorized_epoch=time.time(), host_packages_complete=True,
                   final_nginx_configuration=self.nginx_configuration_proof())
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
        require(self.state.get("nginx", {}).get("phase") == "published",
                "No postboot acceptance without the owned additive NGINX publication")
        self.wait_postboot_api()
        boot = self.identity(postboot=True)
        self.headless_audit()
        require(not Path("/run/reboot-required").exists(), "New boot still requires a reboot")
        self.state["nginx"]["postboot_absence"] = {
            "boot_id": boot, **self.wait_nginx_absence()}
        self.save()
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
