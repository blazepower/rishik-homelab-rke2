"""Local source simulations; native filesystem cases never mock POSIX ownership."""

import copy
from contextlib import ExitStack, contextmanager
import errno
import importlib.util
import io
import itertools
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
from types import MethodType, SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock, patch


sys.dont_write_bytecode = True
HERE = Path(__file__).parent
REPO = HERE.parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


m = load("controller_lifecycle_source_test", "controller-maintenance.py")
b = load("controller_bootstrap_source_test", "controller-maintenance-bootstrap.py")
shared = load("controller_shared_storage_source_test", "node-maintenance.py")
cold = load("controller_cold_storage_source_test", "node-maintenance-cold.py")
transition_reader = m.transition_evidence
refusal_reader = m.install_refusal_evidence
six_retention_reader = m.six_retention_evidence
NOW = 1796011918
NEW_BOOT = "098dc6a9-4035-441c-a102-c62c9eea9e32"


def fixture():
    policy = json.loads((REPO / "node-config/maintenance/policy.json").read_text())
    sources = {name: "1" * 64 for name in m.SOURCE_NAMES}
    sources["host.py"] = sources["bundle/.github/scripts/node-maintenance-host.py"] = m.HOST_SHA
    plan = {
        "created_epoch": NOW - 5, "cluster_uid": b.CLUSTER_UID,
        "policy_sha256": sources["bundle/node-config/maintenance/policy.json"],
        "runner_sha256": sources["bundle/.github/scripts/node-maintenance.py"],
        "host_sha256": m.HOST_SHA, "action": "os", "release": None,
        "worker2_only": False, "controller_only": True,
        "outage_budget": {"maximum_seconds": None, "recovery_reserve_seconds": 0},
        "nodes": [next(n for n in policy["nodes"] if n["name"] == m.NODE)],
        "bindings": {
            name: {"boot_id": boot, "kernel": "7.0.0-38-generic" if name == m.NODE else m.KERNEL,
                   "source_version": m.VERSION, "pending_packages": []}
            for name, boot in b.BOOTS.items()},
        "kubectl": {"client": m.VERSION, "server": m.VERSION}, "quarantine": {},
        "blockers": [], "reviewed_csi_sockets": [],
        "reviewed_plex_downtime": [{
            "namespace": "media", "pod": "plex-plex-media-server-0", "pod_uid": "fixture-original-plex-pod",
            "controller": "plex-plex-media-server", "controller_uid": "fixture-plex-controller",
            "controller_generation": 1, "revision": "fixture-stable-revision",
            "template_sha256": policy["plex_downtime"]["template_sha256"],
            "pod_spec_sha256": policy["plex_downtime"]["pod_spec_sha256"],
            "node": "rishik-worker1", "probe_url": "https://plex.homelab/identity"}], "impact": "fixture",
    }
    token = {"dev": 66306, "ino": 36056271, "size": 109, "mtime_ns": 1794013159482432977,
             "ctime_ns": 1794013159482432977, "uid": 0, "mode": 0o600}
    contract = {
        "schema": "controller-maintenance-v6", "scope_id": m.SCOPE, "node": m.NODE,
        "old_boot_id": m.OLD_BOOT, "expected_kernel": m.KERNEL, "cluster_uid": b.CLUSTER_UID,
        "node_bindings": {
            name: {"uid": b.NODE_UIDS[name], "boot_id": boot, "source_version": m.VERSION}
            for name, boot in b.BOOTS.items()},
        "plan": plan, "plan_sha256": m.sha(m.canonical(plan)), "source_hashes": sources,
        "authorization": {"decision": "authorize_exact_witnessed_six_engine_continuity_if_needed", "scope_id": m.SCOPE,
                          "retirement_decision": "delete_kindle_data_and_backups"},
        "native_acceptance": {"source_hashes_sha256": m.sha(m.canonical(sources)),
                              "accepted": True, "platform": "linux-root", "zero_skips": True,
                              "receipt_sha256": "2" * 64},
        "historical_frozen_sha": {"original_state_sha256": "3" * 64,
                                  "restoration_state_sha256": "4" * 64},
        "token_confirmation": {"method": "operator-private-decrypt-exact-source-match", "confirmed": True,
                               "source_stat": token, "confirmed_epoch": NOW - 3},
        "token_metadata": copy.deepcopy(token),
        **contract_fixture(),
    }
    return contract, policy


def continuity_fixture():
    """Synthetic historical37/current36 inventory, never a native or deployable approval."""
    inventory = {resource: [] for resource in m.STORAGE_RESOURCES}
    dormant = list(m.SIX_DORMANT_ENGINES)
    for index, name in enumerate([*dormant, *("fixture-volume-%02d" % n for n in range(30)),
                                 m.RETIRED_VOLUME]):
        volume_uid, engine_uid = m.SIX_DORMANT_ENGINES.get(name, ("volume-%d" % index, "engine-%d" % index))
        if name == m.RETIRED_VOLUME:
            volume_uid, engine_uid = ("242d7d7e-569d-4b5c-8557-c275ebfdd61e",
                                      "2802b290-98d3-43cf-aa61-e995fe28332d")
        meta = lambda child, uid: {"name": child, "uid": uid, "namespace": "storage"}
        inventory["volumes.longhorn.io"].append({
            "metadata": meta(name, volume_uid),
            "spec": {"numberOfReplicas": 2, "nodeID": "", "image": "unchanged-image",
                     "disableFrontend": False},
            "status": {"state": "detached"}})
        inventory["engines.longhorn.io"].append({
            "metadata": meta(name + "-e-0", engine_uid),
            "spec": {"volumeName": name, "nodeID": "", "desireState": "stopped",
                     "disableFrontend": name in m.POST_RETENTION_ORIGINAL_HASHES, "image": "unchanged-image"},
            "status": {"currentState": "stopped", "endpoint": ""}})
        inventory["volumeattachments.longhorn.io"].append({
            "metadata": meta(name, "attachment-%d" % index),
            "spec": {"volume": name, "attachmentTickets": {}}})
        for node in m.WORKER_BOOTS:
            replica = name + "-" + node
            inventory["replicas.longhorn.io"].append({
                "metadata": meta(replica, "uid-" + replica),
                "spec": {"volumeName": name, "nodeID": node, "dataDirectoryName": "data-" + replica,
                         "active": True, "healthyAt": "fixed-health", "failedAt": "",
                         "desireState": "stopped", "image": "unchanged-image"},
                "status": {"currentState": "stopped"}})
    inventory.update(persistentvolumeclaims=[], persistentvolumes=[], pods=[],
                     **{r: [] for r in ("snapshots.longhorn.io", "backups.longhorn.io",
                                       "backupvolumes.longhorn.io", "orphans.longhorn.io",
                                       "volumeattachments.storage.k8s.io")})
    api = SimpleNamespace(
        items=lambda resource, namespace=None: inventory[resource],
        get=lambda resource, namespace=None, name=None: next(
            row for row in inventory[resource] if row["metadata"]["name"] == name))
    policy = {"storage_namespace": "storage", "quarantined_volumes": [], "_cold_profile": "worker1"}
    fresh = cold.storage_snapshot(policy, api)
    historical = copy.deepcopy(fresh)
    for resource in m.STORAGE_RESOURCES:
        inventory[resource][:] = [row for row in inventory[resource] if
                                  row["metadata"]["name"] != m.RETIRED_VOLUME
                                  and row.get("spec", {}).get("volumeName") != m.RETIRED_VOLUME]
    pairs = []
    for name, (volume_uid, engine_uid) in m.SIX_DORMANT_ENGINES.items():
        engine = next(row for row in inventory["engines.longhorn.io"] if row["spec"]["volumeName"] == name)
        historical_hash = next(row for row in historical if row["name"] == name)["engines"][0]["spec_sha256"]
        historical_flag = engine["spec"]["disableFrontend"]
        spec = {
            key: item for key, item in engine["spec"].items()
            if key not in ("nodeID", "desireState", "replicaAddressMap", "upgradedReplicaAddressMap")}
        pairs.append({"volume_name": name, "volume_uid": volume_uid, "engine_name": name + "-e-0",
                      "engine_uid": engine_uid, "historical_spec_sha256": historical_hash,
                      "historical_disable_frontend": historical_flag,
                      "false_spec_sha256": m.sha(m.canonical({**spec, "disableFrontend": False})),
                      "true_spec_sha256": m.sha(m.canonical({**spec, "disableFrontend": True}))})
        engine["spec"]["disableFrontend"] = True
    fresh = cold.storage_snapshot(policy, api)
    plan = {"storage": historical, "storage_nodes": [], "claims": [], "quarantine": {}}
    value = {"schema": "controller-storage-continuity-v6", "historical_plan_sha256": m.HISTORICAL_APPROVAL,
             "historical_storage_sha256": m.sha(m.canonical(historical)),
             "proof_sha256": copy.deepcopy(m.STORAGE_PROOFS),
             "native_controller_blob": m.LONGHORN_CONTROLLER_BLOB, "fresh_storage": fresh, "engine_pairs": pairs,
             "retirement": copy.deepcopy(m.RETIREMENT_BINDING),
             "post_retention_witness": copy.deepcopy(m.POST_RETENTION_BINDING),
             "install_refusal_witness": copy.deepcopy(m.INSTALL_REFUSAL_BINDING),
             "six_retention_witnesses": copy.deepcopy(m.SIX_RETENTION_BINDING)}
    observer = SimpleNamespace(storage_snapshot=cold.storage_snapshot,
                               storage_node_bindings=Mock(return_value=[]), snapshot_attachment_gate=Mock(),
                               WORKER="rishik-worker1", PEER="rishik-worker2",
                               m=SimpleNamespace(quarantine_state=Mock(return_value={}),
                                                 storage_check=shared.storage_check))
    return value, plan, policy, observer, api, inventory


def transition_witness_fixture(pairs=None, original_hashes=None):
    """Reproduce public witness metadata only; synthetic API specs use explicit fixture pins."""
    pairs = {row["volume_name"]: row for row in (m.POST_RETENTION_ENGINE_PAIRS if pairs is None else pairs)}
    originals = m.POST_RETENTION_ORIGINAL_HASHES if original_hashes is None else original_hashes
    observations = []
    for name, (volume_uid, engine_uid) in m.DORMANT_ENGINES.items():
        pair = pairs.get(name)
        observations.append({
            "volume": name, "volume_uid": volume_uid, "engine_uid": engine_uid,
            "actual_disable_frontend": True, "historical_disable_frontend": False if pair else True,
            "actual_spec_sha256": pair["current_spec_sha256"] if pair else originals[name],
            "historical_spec_sha256": pair["historical_spec_sha256"] if pair else originals[name],
            "only_possible_engine_spec_delta": "disableFrontend" if pair else None,
            "detached_ticket_free_original_two_stopped_copies": True})
    return {
        "schema": m.POST_RETENTION_BINDING["schema"], "source_sha256": m.POST_RETENTION_BINDING["source_sha256"],
        "native_uid": 0, "native_epoch": m.POST_RETENTION_BINDING["native_epoch"],
        "historical_count": 37, "current_count": 36, "only_retired_volume_absent": m.RETIRED_VOLUME,
        "engine_observations": observations,
        "nodes": [{"name": name, "boot_id": boot,
                   "kernel": "7.0.0-38-generic" if name == m.NODE else m.KERNEL,
                   "unschedulable": name == m.NODE} for name, boot in b.BOOTS.items()],
        "strict_https": {"https://plex.homelab/identity": 200, "https://sure.homelab/": 200,
                         "https://vault.homelab/": 200},
        "all_four_volumes_have_no_active_all_namespace_consumers_or_csi_attachment": True,
        "every_other_storage_binding_matches_historical": True, "full_preflight_accepted": False,
        "new_controller_source_installed": False, "original_records_rewritten": False,
        "read_only": True, "storage_mutated": False}


def refusal_witness_fixture(pairs=None):
    pairs = m.DORMANT_ENGINE_PAIRS if pairs is None else pairs
    return {
        "backup_job": {"completion": "2026-12-02T03:10:07Z", "created": "2026-12-02T03:00:00Z",
                       "name": "backup-daily-29936340", "succeeded": 1,
                       "uid": "2c65e45b-a9ce-4f8e-93c5-9e4387b236b4"},
        "boot_id": m.OLD_BOOT, "contract_mutated": False, "current_count": 36,
        "engine_observations": [
            {"volume": row["volume_name"], "volume_uid": row["volume_uid"], "engine_uid": row["engine_uid"],
             "accepted_true_spec_sha256": row["true_spec_sha256"],
             "current_false_spec_sha256": row["false_spec_sha256"],
             "only_delta_from_accepted_engine_spec": "disableFrontend:true->false",
             "dormant_detached_ticket_endpoint_free_original_two_stopped_copies": True}
            for row in sorted(pairs, key=lambda row: row["volume_name"])
            if row["volume_name"] in m.DORMANT_ENGINES],
        "fresh_snapshot_started": False, "full_preflight_accepted": False, "historical_count": 37,
        "host_disruption_started": False, "install_accepted": False,
        "install_refusal": "Exact post-retention engine disableFrontend=true required",
        "live_scope_public_unit_absent": True, "native_epoch": m.INSTALL_REFUSAL_BINDING["native_epoch"],
        "native_uid": 0, "no_active_all_namespace_consumers_or_csi_attachment": True,
        "observer_source_sha256": m.INSTALL_REFUSAL_BINDING["observer_source_sha256"],
        "only_retired_kindle_absent": True, "other_storage_binding_drift": [], "read_only_api": True,
        "schema": m.INSTALL_REFUSAL_BINDING["schema"], "storage_mutated": False}


def six_retention_witness_fixture(pairs):
    """Isolated protocol fixtures with synthetic projected-spec pins, not copies of live receipts."""
    before, after = ({key: value for key, value in m.SIX_RETENTION_BINDING[phase].items()
                      if key not in ("path", "sha256")} for phase in ("before", "after"))
    for phase, value in (("before", before), ("after", after)):
        value["mutation_performed"] = False
        value["engine_witnesses"] = []
        value["excluded_finance"] = {"fixture-finance": {"unchanged": True}}
        for pair in pairs:
            flag = phase == "after"
            raw = {"volumeName": pair["volume_name"], "nodeID": "", "desireState": "stopped",
                   "disableFrontend": flag, "image": "unchanged-image"}
            row = {
                "volume": pair["volume_name"], "volume_uid": pair["volume_uid"],
                "engine": pair["engine_name"], "engine_uid": pair["engine_uid"],
                "current_disableFrontend": flag, "raw_engine_spec": raw,
                "false_spec_sha256": pair["false_spec_sha256"], "true_spec_sha256": pair["true_spec_sha256"],
                "historical_projection_sha256": pair[("true" if flag else "false") + "_spec_sha256"]}
            if flag:
                row.update(before_disableFrontend=False, raw_engine_spec_sha256=m.sha(m.canonical(raw)))
            value["engine_witnesses"].append(row)
    before.update(full_binding_sha256="5" * 64, preliminary_only=True, physical_acceptance=False,
                  prior_pure_io_validator={"accepted": True})
    after.update(cleanup_scope_accepted=True, full_controller_preflight=False,
                 physical_freshness_applies_only_at_this_capture=True, excluded_finance_exact_before_match=True,
                 strict_https={"https://plex.homelab/identity": 200, "https://sure.homelab/": 200,
                               "https://vault.homelab/": 200})
    fresh = continuity_fixture()[0]["fresh_storage"]
    after["current_storage"] = {row["name"]: row for row in fresh}
    for pair in pairs:
        after["current_storage"][pair["volume_name"]]["engines"][0]["spec_sha256"] = pair["true_spec_sha256"]
    keys = ("paperless-data", "paperless-media", "paperless-export",
            "paperless-consume", "cooklang-config", "sure-recovery")
    start = before["native_epoch"] + 100
    after["journals"] = [{"key": key, "completed_epoch": start + index, "sha256": "6" * 64}
                         for index, key in enumerate(keys)]
    after["physical_inputs"] = {
        key: {"started_epoch": start + 10, "captured_epoch": start + 11, "sha256": "7" * 64}
        for key in ("check", "worker1", "worker2")}
    after["latest_native_check"] = {
        "schema": "six-detached-check-r3-v1", "native_uid": 0, "read_only": True, "cluster_uid": m.CLUSTER_UID,
        "source_sha256": after["actor_sha256"], "full_bindings_sha256": before["full_binding_sha256"],
        "started_epoch": start + 12, "captured_epoch": start + 13,
        "rows": {key: {"target_present": False, "reclaim": "Delete" if key == "cooklang-config" else "Retain"}
                 for key in keys}}
    binding = copy.deepcopy(m.SIX_RETENTION_BINDING)
    raws = {"before": m.canonical(before) + b"\n"}
    binding["before"]["sha256"] = m.sha(raws["before"])
    after["before_sha256"] = binding["after"]["before_sha256"] = binding["before"]["sha256"]
    raws["after"] = m.canonical(after) + b"\n"
    binding["after"]["sha256"] = m.sha(raws["after"])
    return {"before": before, "after": after}, binding, raws


def retirement_fixture(row):
    """Protocol-only metadata derived from the synthetic original row, not private path reads."""
    inv = {
        "volume": {"name": row["name"], "uid": row["uid"], "size": "104857600"},
        "attachment": {"name": row["name"], "uid": row["attachment_uid"]},
        "engines": copy.deepcopy(row["engines"]),
        "replicas": [{"name": child["name"], "uid": child["uid"], "nodeID": child["node"],
                      "dataDirectoryName": child["data_directory"]} for child in row["replicas"]],
        "pvc": {"namespace": "media", "name": "kindle-sender-data",
                "uid": "1dc711b9-a2ab-4028-9040-6aa54a560edd"},
        "pv": {"name": m.RETIRED_VOLUME, "uid": "68c3d06d-4c26-438a-a3df-9172ae9952e5"},
        "snapshots": [{"name": "fixture-retired-snapshot", "uid": "fixture-retired-snapshot-uid"}],
        "backups": [{"name": "fixture-retired-backup-%02d" % n, "uid": "fixture-backup-uid-%02d" % n}
                    for n in range(14)],
        "backupVolumes": [{"name": m.RETIRED_VOLUME + "-931d69d3",
                          "uid": "5c791ce9-c914-4b6f-9c42-4c13a59fd808"}],
    }
    return {"inventory": inv, "backend": {"fixture": True}}, {"fixture": True}


def contract_fixture():
    """Only the two new synthetic fields; bootstrap tests reuse these exact validator fixtures."""
    value = continuity_fixture()[0]
    value["engine_pairs"] = copy.deepcopy(m.SIX_DORMANT_ENGINE_PAIRS)
    for pair in value["engine_pairs"]:
        row = next(row for row in value["fresh_storage"] if row["name"] == pair["volume_name"])
        row["engines"][0]["spec_sha256"] = pair["true_spec_sha256"]
    predecessor = {
        "scope_id": m.PREDECESSOR_SCOPE, "source_sha256": m.PREDECESSOR_SOURCE,
        "contract_sha256": "a" * 64, "state_sha256": "b" * 64, "state_canonical_sha256": "c" * 64,
        "mutex_inode": {"dev": 1, "ino": 117}, "root_inode": {"dev": 1, "ino": 118},
        "state_stat": {"dev": 1, "ino": 119, "uid": 0, "mode": 0o600, "size": 1,
                       "mtime_ns": 1, "ctime_ns": 1},
    }
    return {"storage_continuity": value, "predecessor": predecessor}


def preflight_stage_fixture(stage):
    stage.mkdir(mode=0o700)
    files = {name: (REPO / name).read_bytes().replace(b"\r\n", b"\n") for name in m.MEMBERS}
    payload = {"bundle/" + name: data for name, data in files.items()}
    payload.update({alias: files[name] for alias, name in b.ALIASES.items()})
    for name, data in payload.items():
        path = stage / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o444)
    contract, _ = fixture()
    contract["source_hashes"] = b.installed_hashes(files)
    plan = contract["plan"]
    plan["runner_sha256"] = contract["source_hashes"]["bundle/.github/scripts/node-maintenance.py"]
    plan["policy_sha256"] = contract["source_hashes"]["bundle/node-config/maintenance/policy.json"]
    contract["plan_sha256"] = m.sha(m.canonical(plan))
    contract["native_acceptance"]["source_hashes_sha256"] = m.sha(m.canonical(contract["source_hashes"]))
    c = m.compiled_source(files[".github/scripts/controller-maintenance.py"],
                          stage / "controller.py", "isolated_staged_preflight")
    return c, contract, files


@contextmanager
def inert_preflight_observations(c, stage, files):
    """Only external health/fence observations are fixtures; source imports are real."""
    observed = []

    @contextmanager
    def fence(binding, context):
        observed.append("fence")
        yield
        observed.append("fence-rechecked")

    def health(context, absent_lock=False):
        assert absent_lock and context.root == stage and context.state == {}
        assert Path(context.m.__file__) == stage / "bundle/.github/scripts/node-maintenance.py"
        assert context.m.ROOT == stage / "bundle"
        assert context.m.HOST_BYTES == files[".github/scripts/node-maintenance-host.py"]
        assert c.sha(context.m.HOST_BYTES) == c.HOST_SHA
        context.sources()
        observed.append("full-health-fixture")
        return {"fixture": True}

    with ExitStack() as stack:
        for item in (
            patch.object(c.socket, "gethostname", return_value=c.NODE),
            patch.object(c, "predecessor_fence", side_effect=fence),
            patch.object(c.Lifecycle, "__init__", side_effect=AssertionError("No lifecycle constructor")),
            patch.object(c.Lifecycle, "health", health),
            patch.object(c.Lifecycle, "host_readiness", lambda context: observed.append("host")),
            patch.object(c.Lifecycle, "boot_selection", lambda context: observed.append("boot")),
            patch.object(c.Lifecycle, "nginx_config_inventory", lambda context: observed.append("nginx")),
            patch.object(c.Lifecycle, "nginx_execution_binding", lambda context: observed.append("startup")),
            patch.object(c, "command", side_effect=AssertionError("No native command")),
            patch.object(c, "exclusive", side_effect=AssertionError("No publication")),
        ):
            stack.enter_context(item)
        yield observed


def nodes(contract, postboot=False):
    return [
        {"metadata": {"name": name, "uid": binding["uid"]}, "spec": {"unschedulable": name == m.NODE},
         "status": {
             "nodeInfo": {"bootID": NEW_BOOT if postboot and name == m.NODE else binding["boot_id"],
                          "kernelVersion": m.KERNEL if postboot or name != m.NODE else "7.0.0-38-generic",
                          "kubeletVersion": m.VERSION, "containerRuntimeVersion": "containerd://2.2.10-k3s1"},
             "conditions": [{"type": "Ready", "status": "True"},
                            {"type": "MemoryPressure", "status": "False"}]}}
        for name, binding in contract["node_bindings"].items()]


def pod(name="pod", phase="Running", owners=None, annotations=None):
    return {"kind": "Pod",
            "metadata": {"name": name, "namespace": "kube-system", "uid": "pod-" + name,
                         "resourceVersion": "2", "ownerReferences": owners or [],
                         "annotations": annotations or {}, "labels": {"app": "fixture"}},
            "spec": {"nodeName": m.NODE}, "status": {"phase": phase}}


def accepted_pod():
    value = m.manifest(NEW_BOOT)
    value["metadata"].update(uid="owned-canary", resourceVersion="9")
    value["spec"].update(nodeName=m.NODE, priority=100)
    value["status"] = {
        "phase": "Succeeded",
        "containerStatuses": [{"name": "canary", "imageID": "containerd://" + m.IMAGE.split("@", 1)[1],
                              "restartCount": 0, "state": {"terminated": {"exitCode": 0, "reason": "Completed"}}}],
    }
    return value


LOGS = ("NMCTL:UID70:PROFILE:cri-containerd.apparmor.d (enforce)\n"
        "NMCTL:UID70:SELF-SIGNAL:PROTECTED-READ-DENIED\n")


class MemoryLifecycle(m.Lifecycle):
    """Explicit simulated API/state, never native filesystem or acceptance evidence."""

    def __init__(self):
        self.contract, self.policy = fixture()
        self.contract_sha = m.sha(m.canonical(self.contract))
        self.root = m.ROOT
        self.state = {"phase": "backup-verified", "completed": False, "revision": 0,
                      "started_epoch": NOW, "last_epoch": NOW, "deadline_epoch": None,
                      "lock_uid": "owned-lock", "unit_publication": {"dev": 1, "ino": 2},
                      "backup_started_epoch": NOW, "ready_sha256": "5" * 64}
        self.events, self.saved = [], []
        self.pod, self.lock, self.enabled = None, True, False
        self.fail_at, self.replaced_uid, self.fail_cleanup = None, False, False
        self.h = type("Host", (), {"audit": lambda _: {
            "name": m.NODE, "os": "ubuntu", "os_version": "26.04", "architecture": "x86_64",
            "boot_id": m.OLD_BOOT, "root_free_bytes": 5 * 1024**3,
            "boot_free_bytes": 1024**3, "memory_available_bytes": 2 * 1024**3,
            "sunreclaim_bytes": 0, "kernel_metapackage_installed": True, "pending_packages": []}})()

    def save(self):
        self.state["revision"] += 1
        self.saved.append(copy.deepcopy(self.state))

    def identity(self, postboot=False):
        self.events.append("identity-new" if postboot else "identity-old")
        return NEW_BOOT if postboot else m.OLD_BOOT

    def health(self, postboot=False, absent_lock=False):
        self.events.append("health-new" if postboot else "health-old")
        m.require(self.lock != absent_lock, "Simulated lock state wrong")
        if self.fail_at == "health-new" and postboot:
            raise RuntimeError("simulated strict storage/health failure")
        return {"native_workers": {"both-worker-uids": "unchanged"}}

    def backup_proof(self):
        self.events.append("verified-ciphertext")
        if self.fail_at == "backup":
            raise RuntimeError("simulated changed recovery")
        return {}

    def publish_nginx_config(self):
        self.events.append("nginx-exclusive-config")
        self.phase("ingress-config-published", nginx={"phase": "published"})

    def nginx_configuration_proof(self):
        m.require(self.state.get("nginx", {}).get("phase") == "published",
                  "Simulated missing owned NGINX config")
        self.events.append("nginx-config-proof")
        return {"configuration": {"disabled": [m.NGINX]}}

    def wait_nginx_absence(self):
        self.events.append("nginx-postboot-absence")
        return {"chart_absent": True, "controllers_absent": True,
                "active_controller_pods_absent": True, "remaining": []}

    def drain_inventory(self):
        return [], ["old-forensic"], ["genuine-mirror", "genuine-ds"]

    def boot_selection(self):
        self.events.append("grub-kernel44")
        return {"kernel": m.KERNEL, "new_boot_verified": False}

    def headless_audit(self):
        self.events.append("headless-audit")

    def unit_status(self, name):
        if name == m.UNIT:
            return self.unit_identity()
        return {"LoadState": "not-found"}

    def unit_identity(self):
        return {"LoadState": "loaded", "ActiveState": "inactive",
                "UnitFileState": "enabled" if self.enabled else "disabled",
                "MainPID": "0", "ControlPID": "0", "Job": "0"}

    def cluster_lock(self, absent=False):
        m.require(self.lock != absent, "Simulated foreign/missing lock")
        return {"metadata": {"uid": "owned-lock", "resourceVersion": "15"}}

    def wait_postboot_api(self):
        self.events.append("actual-newboot-api")

    def matching(self, resource, name, namespace):
        if resource == "configmaps":
            return self.cluster_lock() if self.lock else None
        value = copy.deepcopy(self.pod)
        if value is not None and self.replaced_uid:
            value["metadata"]["uid"] = "foreign"
        return value

    def get(self, resource, name, namespace=None):
        if resource == "priorityclass":
            return {"metadata": {"uid": m.PRIORITY_UID}, "value": 100,
                    "preemptionPolicy": "Never", "globalDefault": False}
        raise AssertionError(resource)

    def kube(self, *args, value=None):
        self.events.append(("kube", args, copy.deepcopy(value)))
        if args[0] == "get" and args[1] == "events":
            return {"items": []}
        if args[0] == "create":
            if "--dry-run=server" in args:
                result = copy.deepcopy(value)
                result["spec"]["priority"] = 100
                return result
            m.require(self.state["canary"]["phase"] == "create-intent", "Missing durable create intent")
            if self.fail_at == "create":
                raise RuntimeError("simulated uncertain native create")
            self.pod = accepted_pod()
            return copy.deepcopy(self.pod)
        if args[0] == "delete" and "configmaps" in args[1]:
            m.require(self.state["phase"] == "lock-delete-intent", "Lock deletion before durable intent")
            self.lock = False
            return {}
        if args[0] == "delete":
            m.require(self.state["canary"].get("result"), "Evidence capture must precede deletion")
            m.require(value["preconditions"] == {"uid": "owned-canary", "resourceVersion": "9"},
                      "Missing exact UID/fresh RV delete preconditions")
            if self.fail_cleanup:
                raise RuntimeError("simulated deletion not accepted")
            self.pod = None
            return {}
        raise AssertionError(args)

    def command(self, args, value=None, timeout=120):
        self.events.append(("command", args, copy.deepcopy(value)))
        if self.fail_at == "apt-update" and "update" in args:
            raise RuntimeError("simulated failed apt refresh")
        if self.fail_at == "apt-upgrade" and "upgrade" in args and "-y" in args:
            raise RuntimeError("simulated uncertain package work")
        if "enable" in args:
            self.enabled = True
        if "disable" in args:
            self.enabled = False
        if "logs" in args:
            return LOGS.encode()
        return b""


class RetirementEvidenceTests(unittest.TestCase):
    def setUp(self):
        row = next(r for r in continuity_fixture()[1]["storage"] if r["name"] == m.RETIRED_VOLUME)
        self.intent = retirement_fixture(row)[0]
        self.actor = b"class Native: pass\n"
        self.journal = b'{"event":"fixture-complete"}\n'
        self.binding = copy.deepcopy(m.RETIREMENT_BINDING)
        self.binding["source_sha256"] = m.sha(self.actor)
        self.intent.update(schema="kindle-retirement-intent-v3", authorization="delete_kindle_data_and_backups",
                           source_sha256=self.binding["source_sha256"], actions=[{"fixture": True}] * 19,
                           worker_proofs=[])
        for index, replica in enumerate(self.intent["inventory"]["replicas"]):
            self.intent["worker_proofs"].append({
                "node": replica["nodeID"], "boot_id": m.WORKER_BOOTS[replica["nodeID"]],
                "path": "fixture-replicas/" + replica["dataDirectoryName"],
                "replica_uid": replica["uid"], "device": 1, "inode": 101 + index})
        self.binding["intent_canonical_sha256"] = m.sha(json.dumps(self.intent, sort_keys=True).encode())
        self.proof = {
            "schema": "kindle-retirement-complete-v3", "source_sha256": self.binding["source_sha256"],
            "intent_sha256": self.binding["intent_canonical_sha256"], "volume": m.RETIRED_VOLUME,
            "journal_sha256": m.sha(self.journal), "native_epoch": 410,
            "native_storage_objects_absent": True, "backend_volume_absent": True, "native_orphans_absent": True,
            "actor_requested_shared_NAS_or_other_volume_deletion": False, "physical_absence": []}
        for old in self.intent["worker_proofs"]:
            self.proof["physical_absence"].append({
                "schema": "kindle-replica-directory-absent-v1", "uid": 0, "node": old["node"],
                "boot_id": old["boot_id"], "source_sha256": self.binding["source_sha256"],
                "intent_sha256": self.binding["intent_canonical_sha256"], "path": old["path"],
                "replica_uid": old["replica_uid"], "original_device": old["device"],
                "original_inode": old["inode"], "exists": False, "matching_volume_directory_names": [],
                "data_read": False, "data_changed": False, "native_epoch": 400})
        self.raw = {"intent.json": json.dumps(self.intent, sort_keys=True).encode() + b"\n",
                    "final-proof.json": json.dumps(self.proof, sort_keys=True).encode() + b"\n",
                    "actor.py": self.actor}
        self.binding.update(intent_sha256=m.sha(self.raw["intent.json"]),
                            proof_sha256=m.sha(self.raw["final-proof.json"]), journal_sha256=m.sha(self.journal))

    def evidence(self):
        with patch.object(m, "RETIREMENT_BINDING", self.binding), \
                patch.object(m, "RETIREMENT", REPO / ".validation-scratch" / "retirement-evidence-fixture"), \
                patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)), \
                patch.object(m, "read", side_effect=lambda path, mode=0o444: self.raw[path.name]), \
                patch.object(m, "file_sha", return_value=m.sha(self.journal)), \
                patch.object(m, "exclusive", side_effect=AssertionError("No historical writer")), \
                patch.object(m.time, "time", side_effect=AssertionError("Not a fresh physical proof")):
            return m.retirement_evidence(copy.deepcopy(self.binding))

    def test_completed_bound_proof_is_historical_without_retimestamping_or_reopening_workers(self):
        before = m.canonical([self.intent, self.proof])
        self.assertEqual(self.evidence(), (self.intent, self.proof))
        self.assertEqual(m.canonical([self.intent, self.proof]), before)

    def test_changed_proof_intent_journal_or_actor_bytes_are_rejected(self):
        for name in ("intent.json", "final-proof.json", "actor.py", "journal.jsonl"):
            self.setUp()
            if name == "journal.jsonl":
                self.journal += b"changed"
            else:
                self.raw[name] += b" "
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, "Immutable retirement"):
                self.evidence()

    def test_historical_worker_proof_has_to_match_accepted_completion_not_current_time(self):
        for field in ("replica_uid", "original_inode", "boot_id", "exists", "native_epoch"):
            self.setUp()
            self.proof["physical_absence"][0][field] = {
                "replica_uid": "replacement", "original_inode": 999, "boot_id": NEW_BOOT,
                "exists": True, "native_epoch": 229}[field]
            self.raw["final-proof.json"] = json.dumps(self.proof, sort_keys=True).encode() + b"\n"
            self.binding["proof_sha256"] = m.sha(self.raw["final-proof.json"])
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "Historical worker absence"):
                self.evidence()

    def test_backend_executes_only_pinned_readonly_observer_not_actor_or_cli(self):
        source = b'''class Native:
    def get(self, *args):
        return None
    def backend(self, pinned):
        return {"fixture_only": pinned}
class Actor:
    def __init__(self, *args):
        raise AssertionError("Never construct retirement Actor")
def main():
    raise AssertionError("Never execute retirement CLI")
if __name__ == "__main__":
    main()
'''
        binding = {**m.RETIREMENT_BINDING, "source_sha256": m.sha(source)}
        with patch.object(m, "RETIREMENT", REPO / ".validation-scratch" / "retirement-observer-fixture"), \
                patch.object(m, "RETIREMENT_BINDING", binding), \
                patch.object(m, "read", return_value=source) as read, \
                patch.object(m, "command", side_effect=AssertionError("No live command")), \
                patch.object(m, "exclusive", side_effect=AssertionError("No publication")):
            self.assertEqual(m.retirement_backend({"backend": {"synthetic": True}}),
                             {"fixture_only": {"synthetic": True}})
            self.assertEqual(read.call_count, 2)
            read.side_effect = [source, source + b" "]
            with self.assertRaisesRegex(RuntimeError, "changed during native"):
                m.retirement_backend({"backend": {}})

    def test_retired_volume_reappearing_during_native_backend_observation_is_not_accepted(self):
        observer = SimpleNamespace(
            get=Mock(side_effect=[None, {"metadata": {"name": m.RETIRED_VOLUME}}]),
            backend=Mock(return_value={"fixture_only": True}))
        with patch.object(m, "RETIREMENT", REPO / ".validation-scratch" / "retirement-observer-race"), \
                patch.object(m, "RETIREMENT_BINDING", {"source_sha256": m.sha(self.actor)}), \
                patch.object(m, "read", return_value=self.actor), \
                patch.object(m, "compiled_source", return_value=SimpleNamespace(Native=lambda: observer)), \
                self.assertRaisesRegex(RuntimeError, "reappeared during backend"):
            m.retirement_backend({"backend": {"fixture": True}})
        observer.backend.assert_called_once_with({"fixture": True})


class TransitionEvidenceTests(unittest.TestCase):
    def evidence(self, value, binding=None):
        raw = json.dumps(value, sort_keys=True, indent=2).encode() + b"\n"
        with patch.object(m, "POST_RETENTION_WITNESS", REPO / ".validation-scratch" / "inert-transition.json"), \
                patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)), \
                patch.object(m, "read", return_value=raw) as reader, \
                patch.object(m, "exclusive", side_effect=AssertionError("No historical writer")), \
                patch.object(m.time, "time", side_effect=AssertionError("No freshness relabelling")):
            result = m.transition_evidence(m.POST_RETENTION_BINDING if binding is None else binding)
            reader.assert_called_once_with(m.POST_RETENTION_WITNESS, 0o444)
            return result

    def test_actual_pinned_witness_reader_authenticates_original_failed_preflight_without_relabeling(self):
        value = transition_witness_fixture()
        self.assertEqual(self.evidence(value), value)
        changed = copy.deepcopy(value)
        changed["full_preflight_accepted"] = True
        with self.assertRaisesRegex(RuntimeError, "witness bytes changed"):
            self.evidence(changed)
        with self.assertRaisesRegex(RuntimeError, "immutable post-retention transition witness"):
            self.evidence(value, {**m.POST_RETENTION_BINDING, "sha256": "0" * 64})
        with self.assertRaisesRegex(RuntimeError, "immutable post-retention transition witness"):
            self.evidence(value, {**m.POST_RETENTION_BINDING, "native_uid": False})

    def test_malformed_native_witness_semantics_are_rejected_even_with_fixture_byte_pin(self):
        for change in ("source", "uid", "epoch", "pair", "extra", "missing"):
            value = transition_witness_fixture()
            if change == "source":
                value["source_sha256"] = "0" * 64
            elif change == "uid":
                value["native_uid"] = 1
            elif change == "epoch":
                value["native_epoch"] += 1
            elif change == "pair":
                value["engine_observations"][2]["historical_spec_sha256"] = "0" * 64
            elif change == "extra":
                value["engine_observations"].append(copy.deepcopy(value["engine_observations"][0]))
            else:
                del value["read_only"]
            raw = json.dumps(value, sort_keys=True, indent=2).encode() + b"\n"
            with patch.dict(m.POST_RETENTION_BINDING, sha256=m.sha(raw)), self.subTest(change=change), \
                    self.assertRaises(RuntimeError):
                self.evidence(value)

    def test_exact_refusal_witness_bytes_and_provenance_cannot_be_substituted_or_relabelled(self):
        value = refusal_witness_fixture()
        raw = m.canonical(value) + b"\n"
        self.assertEqual(m.sha(raw), m.INSTALL_REFUSAL_BINDING["sha256"])
        with patch.object(m, "INSTALL_REFUSAL_WITNESS", REPO / ".validation-scratch" / "inert-refusal.json"), \
                patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)), \
                patch.object(m, "read", return_value=raw) as reader, \
                patch.object(m.time, "time", side_effect=AssertionError("No freshness relabelling")):
            self.assertEqual(m.install_refusal_evidence(m.INSTALL_REFUSAL_BINDING), value)
            reader.assert_called_once_with(m.INSTALL_REFUSAL_WITNESS, 0o444)
            with patch.object(m, "read", return_value=raw + b" "), \
                    self.assertRaisesRegex(RuntimeError, "witness bytes changed"):
                m.install_refusal_evidence(m.INSTALL_REFUSAL_BINDING)
            for key, replacement in (("native_uid", False), ("observer_source_sha256", "0" * 64)):
                with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "immutable install-refusal"):
                    m.install_refusal_evidence({**m.INSTALL_REFUSAL_BINDING, key: replacement})
        for field in ("native_epoch", "boot_id", "observer_source_sha256", "install_accepted",
                      "only_retired_kindle_absent", "other_storage_binding_drift", "engine_observations",
                      "backup_job", "read_only_api"):
            changed = copy.deepcopy(value)
            if field == "engine_observations":
                changed[field][0]["current_false_spec_sha256"] = "0" * 64
            elif field == "backup_job":
                changed[field]["uid"] = "replacement"
            else:
                changed[field] = None
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                m.validate_install_refusal_witness(changed)

    def test_six_witness_reader_binds_both_sources_exact_projected_specs_and_capture_not_current_authority(self):
        pairs = continuity_fixture()[0]["engine_pairs"]
        values, binding, raws = six_retention_witness_fixture(pairs)
        paths = {phase: REPO / ".validation-scratch" / ("inert-six-" + phase + ".json")
                 for phase in ("before", "after")}
        with patch.object(m, "SIX_DORMANT_ENGINE_PAIRS", pairs), \
                patch.object(m, "SIX_RETENTION_BINDING", binding), \
                patch.object(m, "SIX_RETENTION_BEFORE_WITNESS", paths["before"]), \
                patch.object(m, "SIX_RETENTION_AFTER_WITNESS", paths["after"]), \
                patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)), \
                patch.object(m, "read", side_effect=lambda path, mode: raws[next(
                    phase for phase in paths if paths[phase] == path)]) as reader, \
                patch.object(m.time, "time", side_effect=AssertionError("Historical capture is not freshness")), \
                patch.object(m, "command", side_effect=AssertionError("No native command")), \
                patch.object(m, "exclusive", side_effect=AssertionError("No publication")):
            self.assertEqual(m.six_retention_evidence(binding), (values["before"], values["after"]))
            self.assertEqual([(call.args, call.kwargs) for call in reader.call_args_list],
                             [((paths[phase], 0o444), {}) for phase in ("before", "after")])
            for phase in paths:
                raws[phase] += b" "
                with self.subTest(phase=phase), self.assertRaisesRegex(RuntimeError, "witness bytes changed"):
                    m.six_retention_evidence(binding)
                raws[phase] = raws[phase][:-1]
                changed = copy.deepcopy(binding)
                changed[phase]["source_sha256"] = "0" * 64
                with self.assertRaisesRegex(RuntimeError, "before/after witnesses required"):
                    m.six_retention_evidence(changed)
            for change in ("before-source", "after-source", "actor", "link", "full-preflight", "uid",
                           "missing-engine", "flag", "raw-hash", "projected-field", "early-physical",
                           "cooklang-reclaim", "finance"):
                altered = copy.deepcopy(values)
                before, after = altered["before"], altered["after"]
                if change.endswith("-source"):
                    altered[change.split("-")[0]]["source_sha256"] = "0" * 64
                elif change == "actor":
                    after["actor_sha256"] = "0" * 64
                elif change == "link":
                    after["before_sha256"] = "0" * 64
                elif change == "full-preflight":
                    after["full_controller_preflight"] = True
                elif change == "uid":
                    after["engine_witnesses"][-1]["engine_uid"] = "foreign-engine"
                elif change == "missing-engine":
                    before["engine_witnesses"].pop()
                elif change == "flag":
                    after["engine_witnesses"][-1]["current_disableFrontend"] = 1
                elif change == "raw-hash":
                    after["engine_witnesses"][-1]["raw_engine_spec_sha256"] = "0" * 64
                elif change == "projected-field":
                    row = after["engine_witnesses"][-1]
                    row["raw_engine_spec"]["image"] = "unrelated-change"
                    row["raw_engine_spec_sha256"] = m.sha(m.canonical(row["raw_engine_spec"]))
                elif change == "early-physical":
                    after["physical_inputs"]["worker2"]["started_epoch"] = after["journals"][-1]["completed_epoch"] - 1
                elif change == "cooklang-reclaim":
                    after["latest_native_check"]["rows"]["cooklang-config"]["reclaim"] = "Retain"
                else:
                    after["excluded_finance"]["fixture-finance"]["unchanged"] = False
                with self.subTest(change=change), self.assertRaises(RuntimeError):
                    m.validate_six_retention_witnesses(**altered)


class StorageContinuityTests(unittest.TestCase):
    def setUp(self):
        self.value, self.plan, self.policy, self.old, self.api, self.inventory = continuity_fixture()
        self.approval = m.sha(m.canonical(self.plan))
        self.value["historical_plan_sha256"] = self.approval
        self.target = next(iter(m.ENGINE_EXCEPTIONS))
        self.engine = next(row for row in self.inventory["engines.longhorn.io"]
                           if row["spec"]["volumeName"] == self.target)
        retired = next(row for row in self.plan["storage"] if row["name"] == m.RETIRED_VOLUME)
        self.retirement = retirement_fixture(retired)
        self.original_hashes = {
            row["name"]: row["engines"][0]["spec_sha256"] for row in self.plan["storage"]
            if row["name"] in m.POST_RETENTION_ORIGINAL_HASHES}
        historical_pairs = [
            {"volume_name": row["volume_name"], "volume_uid": row["volume_uid"],
             "engine_name": row["engine_name"], "engine_uid": row["engine_uid"],
             "historical_disable_frontend": False, "current_disable_frontend": True,
             "historical_spec_sha256": row["false_spec_sha256"], "current_spec_sha256": row["true_spec_sha256"]}
            for row in self.value["engine_pairs"] if row["volume_name"] in m.ENGINE_EXCEPTIONS]
        self.witness = transition_witness_fixture(historical_pairs, self.original_hashes)
        self.raw_witness = json.dumps(self.witness, sort_keys=True, indent=2).encode() + b"\n"
        self.binding = {**m.POST_RETENTION_BINDING, "sha256": m.sha(self.raw_witness)}
        self.value["post_retention_witness"] = self.binding
        self.refusal = refusal_witness_fixture(self.value["engine_pairs"])
        self.raw_refusal = m.canonical(self.refusal) + b"\n"
        self.refusal_binding = {**m.INSTALL_REFUSAL_BINDING, "sha256": m.sha(self.raw_refusal)}
        self.value["install_refusal_witness"] = self.refusal_binding
        self.six_witnesses, self.six_binding, self.raw_six = six_retention_witness_fixture(self.value["engine_pairs"])
        self.value["six_retention_witnesses"] = self.six_binding
        for name, replacement in (("POST_RETENTION_BINDING", self.binding),
                                  ("POST_RETENTION_ENGINE_PAIRS", historical_pairs),
                                  ("POST_RETENTION_ORIGINAL_HASHES", self.original_hashes),
                                  ("DORMANT_ENGINE_PAIRS", [copy.deepcopy(row) for row in self.value["engine_pairs"]
                                                            if row["volume_name"] in m.DORMANT_ENGINES]),
                                  ("SIX_DORMANT_ENGINE_PAIRS", copy.deepcopy(self.value["engine_pairs"])),
                                  ("INSTALL_REFUSAL_BINDING", self.refusal_binding),
                                  ("SIX_RETENTION_BINDING", self.six_binding)):
            pin = patch.object(m, name, replacement)
            self.addCleanup(pin.stop)
            pin.start()
        transition = patch.object(m, "transition_evidence",
                                  side_effect=lambda binding: m.validate_transition_witness(self.witness))
        self.addCleanup(transition.stop)
        transition.start()
        refusal = patch.object(m, "install_refusal_evidence",
                               side_effect=lambda binding: m.validate_install_refusal_witness(self.refusal))
        self.addCleanup(refusal.stop)
        refusal.start()
        six = patch.object(m, "six_retention_evidence",
                           side_effect=lambda binding: m.validate_six_retention_witnesses(**self.six_witnesses))
        self.addCleanup(six.stop)
        six.start()
        evidence = patch.object(m, "retirement_evidence", return_value=self.retirement)
        self.addCleanup(evidence.stop)
        evidence.start()
        self.backend_value = {
            "source_sha256": m.RETIREMENT_BINDING["source_sha256"], "native_uid": 0,
            "native_epoch": time.time(), "volume": m.RETIRED_VOLUME, "volume_present": False,
            "backup_names": [], "orphan_names": [], "volume_names": sorted(
                row["metadata"]["name"] for row in self.inventory["volumes.longhorn.io"])}
        backend = patch.object(m, "retirement_backend", side_effect=lambda intent: self.backend_value)
        self.addCleanup(backend.stop)
        backend.start()

    def validate(self):
        with patch.object(m, "HISTORICAL_APPROVAL", self.approval):
            return m.storage_continuity(self.value, self.plan, self.policy, self.old, self.api)

    def test_exact_native_shaped_pair_passes_without_mutating_plan_or_inventory(self):
        before = m.canonical([self.plan, self.inventory])
        with self.assertRaisesRegex(RuntimeError, "Volume/engine/replica/data-directory/policy drift"):
            cold.cold_storage(self.plan, self.policy, self.api)
        self.assertEqual(self.validate()["detached_two_clean"], 36)
        self.assertEqual(m.canonical([self.plan, self.inventory]), before)
        self.old.storage_node_bindings.assert_called_once_with(self.policy, self.api)
        self.old.snapshot_attachment_gate.assert_called_once_with(self.policy, self.api)
        self.old.m.quarantine_state.assert_called_once()

    def test_both_witnessed_states_per_engine_allow_all_sixty_four_safe_reconciliations(self):
        before_plan = m.canonical(self.plan)
        for flags in itertools.product((False, True), repeat=6):
            for pair, flag in zip(self.value["engine_pairs"], flags):
                engine = next(row for row in self.inventory["engines.longhorn.io"]
                              if row["spec"]["volumeName"] == pair["volume_name"])
                engine["spec"]["disableFrontend"] = flag
            before_inventory = m.canonical(self.inventory)
            with self.checked_transition_observer(), self.subTest(flags=flags):
                # The original contract snapshot is True; current may safely be either exact spec.
                self.assertEqual(self.validate()["detached_two_clean"], 36)
                observed = m.observe_storage_continuity()
                self.assertEqual(m.storage_continuity(observed, self.plan, self.policy, self.old, self.api)
                                 ["detached_two_clean"], 36)
            self.assertEqual(m.canonical(self.plan), before_plan)
            self.assertEqual(m.canonical(self.inventory), before_inventory)
        # A contract freshly observed at all-False also permits runtime reconciliation to all-True.
        for engine in self.inventory["engines.longhorn.io"]:
            if engine["spec"]["volumeName"] in m.SIX_DORMANT_ENGINES:
                engine["spec"]["disableFrontend"] = False
        with self.checked_transition_observer():
            observed = m.observe_storage_continuity()
            for engine in self.inventory["engines.longhorn.io"]:
                if engine["spec"]["volumeName"] in m.SIX_DORMANT_ENGINES:
                    engine["spec"]["disableFrontend"] = True
            self.assertEqual(m.storage_continuity(observed, self.plan, self.policy, self.old, self.api)
                             ["detached_two_clean"], 36)

    def test_fresh_contract_observer_uses_actual_inventory_and_validates_before_returning(self):
        context = SimpleNamespace(plan=self.plan, policy=self.policy, api=self.api)
        with patch.object(m, "HISTORICAL_APPROVAL", self.approval), \
                patch.object(m, "historical_readonly", return_value=(self.old, context, {})):
            before = m.canonical([self.plan, self.inventory])
            self.assertEqual(m.observe_storage_continuity(), self.value)
            self.assertEqual(m.canonical([self.plan, self.inventory]), before)
            self.engine["spec"]["image"] = "unapproved-image"
            with self.assertRaises(RuntimeError):
                m.observe_storage_continuity()

    @contextmanager
    def checked_transition_observer(self):
        context = SimpleNamespace(plan=self.plan, policy=self.policy, api=self.api)
        with patch.object(m, "HISTORICAL_APPROVAL", self.approval), \
                patch.object(m, "historical_readonly", return_value=(self.old, context, {})), \
                patch.object(m, "transition_evidence", side_effect=transition_reader), \
                patch.object(m, "install_refusal_evidence", side_effect=refusal_reader), \
                patch.object(m, "six_retention_evidence", side_effect=six_retention_reader), \
                patch.object(m, "POST_RETENTION_WITNESS", REPO / ".validation-scratch" / "inert-witness.json"), \
                patch.object(m, "INSTALL_REFUSAL_WITNESS", REPO / ".validation-scratch" / "inert-refusal.json"), \
                patch.object(m, "SIX_RETENTION_BEFORE_WITNESS", REPO / ".validation-scratch" / "inert-six-before.json"), \
                patch.object(m, "SIX_RETENTION_AFTER_WITNESS", REPO / ".validation-scratch" / "inert-six-after.json"), \
                patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)), \
                patch.object(m, "read", side_effect=lambda path, mode: (
                    {m.INSTALL_REFUSAL_WITNESS: self.raw_refusal, m.POST_RETENTION_WITNESS: self.raw_witness,
                     m.SIX_RETENTION_BEFORE_WITNESS: self.raw_six["before"],
                     m.SIX_RETENTION_AFTER_WITNESS: self.raw_six["after"]}[path]) if mode == 0o444 else
                             self.fail("Transition proof must use exact public0444")) as reader, \
                patch.object(m, "command", side_effect=AssertionError("No native command")), \
                patch.object(m, "exclusive", side_effect=AssertionError("No publication")):
            yield reader

    def test_real_observer_to_continuity_authenticates_transition_and_keeps_media_sure_originals(self):
        before = m.canonical([self.plan, self.inventory])
        with self.checked_transition_observer() as reader:
            observed = m.observe_storage_continuity()
            self.assertEqual(observed, self.value)
            self.assertEqual(m.storage_continuity(observed, self.plan, self.policy, self.old, self.api)
                             ["detached_two_clean"], 36)
            self.assertEqual(reader.call_count, 8)
        for name in self.original_hashes:
            self.assertEqual(next(row for row in observed["fresh_storage"] if row["name"] == name),
                             next(row for row in self.plan["storage"] if row["name"] == name))
        self.assertEqual(m.canonical([self.plan, self.inventory]), before)

    def test_real_observer_rejects_third_delta_spec_uid_and_unwitnessed_media_sure_specs(self):
        for change in ("third", "spec", "uid", *self.original_hashes):
            self.setUp()
            if change in self.original_hashes or change == "third":
                name = change if change in self.original_hashes else "fixture-volume-00"
                engine = next(row for row in self.inventory["engines.longhorn.io"]
                              if row["spec"]["volumeName"] == name)
                if change == "third":
                    engine["spec"]["disableFrontend"] = not engine["spec"]["disableFrontend"]
                else:
                    engine["spec"]["image"] = "unwitnessed-media-sure-image"
            elif change == "spec":
                self.engine["spec"]["image"] = "unreviewed-spec"
            else:
                self.engine["metadata"]["uid"] = "unreviewed-uid"
            with self.checked_transition_observer(), self.subTest(change=change), self.assertRaises(RuntimeError):
                m.observe_storage_continuity()

    def test_added_consume_cooklang_real_observer_rejects_foreign_identity_spec_and_fresh_running_state(self):
        added = set(m.SIX_DORMANT_ENGINES) - set(m.DORMANT_ENGINES)
        for name, change in itertools.product(sorted(added), ("uid", "spec", "running")):
            self.setUp()
            engine = next(row for row in self.inventory["engines.longhorn.io"] if row["spec"]["volumeName"] == name)
            if change == "uid":
                engine["metadata"]["uid"] = "recreated-engine"
            elif change == "spec":
                engine["spec"]["snapshotMaxCount"] = 999
            else:
                engine["status"]["currentState"] = "running"
            with self.checked_transition_observer(), self.subTest(name=name, change=change), \
                    self.assertRaises(RuntimeError):
                m.observe_storage_continuity()

    def test_cooklang_original_delete_reclaim_binding_is_preserved_not_normalized(self):
        name = "pvc-c3948220-2682-43e6-a3ff-4d5c9a349851"
        pvc = {"metadata": {"namespace": "media", "name": "cooklang-config", "uid": "fixture-cooklang-claim"},
               "spec": {"volumeName": name}}
        pv = {"metadata": {"name": name, "uid": "fixture-cooklang-pv"},
              "spec": {"persistentVolumeReclaimPolicy": "Delete",
                       "csi": {"driver": "driver.longhorn.io", "volumeHandle": name}}}
        self.inventory["persistentvolumeclaims"].append(pvc)
        self.inventory["persistentvolumes"].append(pv)
        self.plan["claims"].append({
            "namespace": "media", "pvc": "cooklang-config", "pvc_uid": pvc["metadata"]["uid"],
            "pv": name, "pv_uid": pv["metadata"]["uid"],
            "pvc_spec_sha256": m.sha(m.canonical(pvc["spec"])), "pv_spec_sha256": m.sha(m.canonical(pv["spec"]))})
        self.approval = self.value["historical_plan_sha256"] = m.sha(m.canonical(self.plan))
        with self.checked_transition_observer():
            observed = m.observe_storage_continuity()
            self.assertEqual(m.storage_continuity(observed, self.plan, self.policy, self.old, self.api)
                             ["detached_two_clean"], 36)
            pv["spec"]["persistentVolumeReclaimPolicy"] = "Retain"
            with self.assertRaisesRegex(RuntimeError, "Claim/PV/encryption-reference drift"):
                m.observe_storage_continuity()

    def test_real_observer_rejects_wrong_bytes_malformed_and_missing_transition_binding(self):
        for change in ("bytes", "malformed", "missing", "binding",
                       "refusal-bytes", "refusal-malformed", "refusal-missing", "refusal-binding",
                       "six-bytes", "six-source", "six-missing", "six-binding"):
            self.setUp()
            if change == "bytes":
                self.raw_witness += b" "
            elif change == "malformed":
                self.witness["engine_observations"][2]["historical_disable_frontend"] = True
                self.raw_witness = json.dumps(self.witness, sort_keys=True, indent=2).encode() + b"\n"
                self.binding["sha256"] = m.sha(self.raw_witness)
            elif change == "missing":
                del self.value["post_retention_witness"]
            elif change == "binding":
                self.binding["source_sha256"] = "0" * 64
            elif change == "refusal-bytes":
                self.raw_refusal += b" "
            elif change == "refusal-malformed":
                self.refusal["engine_observations"][0]["current_false_spec_sha256"] = "0" * 64
                self.raw_refusal = m.canonical(self.refusal) + b"\n"
                self.refusal_binding["sha256"] = m.sha(self.raw_refusal)
            elif change == "refusal-missing":
                del self.value["install_refusal_witness"]
            elif change == "refusal-binding":
                self.value["install_refusal_witness"] = {**self.refusal_binding, "boot_id": NEW_BOOT}
            elif change == "six-bytes":
                self.raw_six["after"] += b" "
            elif change == "six-source":
                self.six_witnesses["before"]["source_sha256"] = "0" * 64
                self.raw_six["before"] = m.canonical(self.six_witnesses["before"]) + b"\n"
                self.six_binding["before"]["sha256"] = m.sha(self.raw_six["before"])
            elif change == "six-missing":
                del self.value["six_retention_witnesses"]
            else:
                self.value["six_retention_witnesses"] = {**self.six_binding, "allow_other_engines": True}
            with self.checked_transition_observer(), self.subTest(change=change), self.assertRaises(RuntimeError):
                if change in ("missing", "refusal-missing", "refusal-binding", "six-missing", "six-binding"):
                    m.storage_continuity(self.value, self.plan, self.policy, self.old, self.api)
                else:
                    m.observe_storage_continuity()

    def test_both_state_hash_pins_and_actual_flag_hash_binding_cannot_be_tampered(self):
        for name in m.SIX_DORMANT_ENGINES:
            for field in ("false_spec_sha256", "true_spec_sha256", "historical_spec_sha256",
                          "historical_disable_frontend", "engine_uid", "volume_uid"):
                self.setUp()
                pair = next(row for row in self.value["engine_pairs"] if row["volume_name"] == name)
                pair[field] = (not pair[field]) if field == "historical_disable_frontend" else "0" * 64
                with self.subTest(name=name, field=field), self.assertRaises(RuntimeError):
                    self.validate()
        self.setUp()
        snapshot = self.old.storage_snapshot
        for flag in (False, True):
            self.engine["spec"]["disableFrontend"] = flag
            pair = next(row for row in self.value["engine_pairs"] if row["volume_name"] == self.target)

            def mismatched_snapshot(policy, api):
                result = snapshot(policy, api)
                next(row for row in result if row["name"] == self.target)["engines"][0]["spec_sha256"] = \
                    pair[("false" if flag else "true") + "_spec_sha256"]
                return result

            with patch.object(self.old, "storage_snapshot", side_effect=mismatched_snapshot), \
                    self.subTest(flag=flag), self.assertRaisesRegex(RuntimeError, "flag/hash"):
                self.validate()

    def test_all_six_dormant_volume_frontends_and_csi_consumers_are_rechecked(self):
        for name in m.SIX_DORMANT_ENGINES:
            self.setUp()
            for engine in self.inventory["engines.longhorn.io"]:
                if engine["spec"]["volumeName"] in m.SIX_DORMANT_ENGINES:
                    engine["spec"]["disableFrontend"] = False
            volume = next(row for row in self.inventory["volumes.longhorn.io"]
                          if row["metadata"]["name"] == name)
            volume["spec"]["disableFrontend"] = True
            with self.checked_transition_observer(), self.subTest(name=name), self.assertRaises(RuntimeError):
                m.observe_storage_continuity()
            volume["spec"]["disableFrontend"] = False
            self.inventory["persistentvolumes"] = [{
                "metadata": {"name": "retained-pv", "uid": "fixture-pv"}, "spec": {
                    "csi": {"driver": "driver.longhorn.io", "volumeHandle": name}}}]
            self.inventory["volumeattachments.storage.k8s.io"] = [{
                "metadata": {"name": "still-attached"}, "spec": {
                    "source": {"persistentVolumeName": "retained-pv"}}}]
            with self.checked_transition_observer(), self.subTest(name=name), \
                    self.assertRaisesRegex(RuntimeError, "CSI attachment"):
                m.observe_storage_continuity()

    def test_other_field_uid_engine_and_replica_directory_drift_fail(self):
        for change in ("field", "uid", "engine", "directory"):
            self.setUp()
            if change == "field":
                self.engine["spec"]["image"] = "other-image"
            elif change == "uid":
                self.engine["metadata"]["uid"] = "replacement"
            elif change == "engine":
                self.engine["metadata"]["name"] += "-replacement"
            else:
                self.inventory["replicas.longhorn.io"][0]["spec"]["dataDirectoryName"] = "different-directory"
            with self.subTest(change=change), self.assertRaises((RuntimeError, KeyError)):
                self.validate()

    def test_foreign_volume_additional_or_orphan_engine_and_replica_fail(self):
        for resource, operation in (("volumes.longhorn.io", "add"), ("engines.longhorn.io", "add"),
                                    ("engines.longhorn.io", "orphan"), ("replicas.longhorn.io", "add"),
                                    ("volumeattachments.longhorn.io", "add"),
                                    ("volumes.longhorn.io", "remove")):
            self.setUp()
            if operation == "remove":
                self.inventory[resource].pop()
            else:
                row = copy.deepcopy(self.inventory[resource][0])
                row["metadata"]["name"] += "-extra"
                row["metadata"]["uid"] += "-extra"
                if operation == "orphan":
                    row["spec"]["volumeName"] = "foreign-volume"
                self.inventory[resource].append(row)
            with self.subTest(resource=resource, operation=operation), self.assertRaises((RuntimeError, KeyError)):
                self.validate()

    def test_absent_nonboolean_or_unapproved_pair_fails(self):
        for name in m.SIX_DORMANT_ENGINES:
            engine = next(row for row in self.inventory["engines.longhorn.io"] if row["spec"]["volumeName"] == name)
            for flag in (None, 0, 1, "false", "true"):
                engine["spec"]["disableFrontend"] = flag
                with self.subTest(name=name, flag=flag), self.assertRaises(RuntimeError):
                    self.validate()
            del engine["spec"]["disableFrontend"]
            with self.subTest(name=name, flag="missing"), self.assertRaises(RuntimeError):
                self.validate()
            engine["spec"]["disableFrontend"] = True
        self.setUp()
        pair = self.value["engine_pairs"][0]
        pair["historical_disable_frontend"] = not pair["historical_disable_frontend"]
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_active_frontend_tickets_attachment_start_or_dirty_copy_fail(self):
        for name, flag, change in itertools.product(m.SIX_DORMANT_ENGINES, (False, True),
                ("endpoint", "running", "ticket", "attached", "copy", "node", "engine-start",
                 "engine-rebuild", "replica-failed", "replica-missing")):
            self.setUp()
            engine = next(row for row in self.inventory["engines.longhorn.io"] if row["spec"]["volumeName"] == name)
            engine["spec"]["disableFrontend"] = flag
            volume = next(row for row in self.inventory["volumes.longhorn.io"] if row["metadata"]["name"] == name)
            attachment = next(row for row in self.inventory["volumeattachments.longhorn.io"]
                              if row["metadata"]["name"] == name)
            copy_row = next(row for row in self.inventory["replicas.longhorn.io"] if row["spec"]["volumeName"] == name)
            if change == "endpoint":
                engine["status"]["endpoint"] = "active"
            elif change == "running":
                engine["status"]["currentState"] = "running"
            elif change == "ticket":
                attachment["spec"]["attachmentTickets"] = {"new": {}}
            elif change == "attached":
                volume["status"]["state"] = "attached"
            elif change == "node":
                engine["spec"]["nodeID"] = "rishik-worker1"
            elif change.startswith("engine-"):
                engine["status"]["starting" if change == "engine-start" else "rebuilding"] = True
            elif change == "replica-failed":
                copy_row["spec"]["failedAt"] = "failed"
            elif change == "replica-missing":
                self.inventory["replicas.longhorn.io"].remove(copy_row)
            else:
                copy_row["status"]["rebuilding"] = True
            with self.subTest(name=name, flag=flag, change=change), self.assertRaises(RuntimeError):
                self.validate()

    def test_all_namespace_consumers_including_terminating_pending_are_rejected(self):
        self.engine["spec"]["disableFrontend"] = False
        self.inventory["persistentvolumes"] = [{
            "metadata": {"name": "target-pv", "uid": "fixture-other-pv"}, "spec": {"csi": {
                "driver": "driver.longhorn.io", "volumeHandle": self.target}}}]
        self.inventory["persistentvolumeclaims"] = [{
            "metadata": {"name": "claim", "namespace": "different-namespace", "uid": "fixture-other-claim"},
            "spec": {"volumeName": "target-pv"}}]
        consumer = {"metadata": {"name": "consumer", "namespace": "different-namespace",
                                "deletionTimestamp": "still-present"},
                    "spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "claim"}}]},
                    "status": {"phase": "Pending"}}
        self.inventory["pods"] = [consumer]
        with self.assertRaisesRegex(RuntimeError, "all-namespace consumer"):
            self.validate()
        consumer["status"]["phase"] = "Succeeded"
        self.assertEqual(self.validate()["detached_two_clean"], 36)

    def test_proof_hash_historical_digest_and_attempted_rebase_fail(self):
        for change in ("proof", "digest", "rebase", "fresh-other"):
            self.setUp()
            if change == "proof":
                self.value["proof_sha256"]["single_field"] = "0" * 64
            elif change == "digest":
                self.value["historical_storage_sha256"] = "0" * 64
            elif change == "rebase":
                self.plan["storage"] = copy.deepcopy(self.value["fresh_storage"])
            else:
                self.value["fresh_storage"][-1]["spec_sha256"] = "0" * 64
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                self.validate()

    def test_retirement_scope_proof_intent_journal_and_source_cannot_be_substituted(self):
        for field in m.RETIREMENT_BINDING:
            self.setUp()
            self.value["retirement"][field] = "unapproved"
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "immutable Kindle"):
                self.validate()
        self.setUp()
        self.value["retirement"]["another_missing_volume"] = "not-authorized"
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_exact_retired_historical_identities_and_directories_remain_bound(self):
        for field in ("volume", "engine", "replica", "directory", "attachment"):
            self.setUp()
            row = next(r for r in self.plan["storage"] if r["name"] == m.RETIRED_VOLUME)
            if field == "volume":
                row["uid"] = "replacement"
            elif field == "engine":
                row["engines"][0]["uid"] = "replacement"
            elif field == "replica":
                row["replicas"][0]["uid"] = "replacement"
            elif field == "directory":
                row["replicas"][0]["data_directory"] = "replacement"
            else:
                row["attachment_uid"] = "replacement"
            self.approval = m.sha(m.canonical(self.plan))
            self.value["historical_plan_sha256"] = self.approval
            self.value["historical_storage_sha256"] = m.sha(m.canonical(self.plan["storage"]))
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "Historical Kindle identity"):
                self.validate()

    def test_retired_snapshots_backups_and_backup_volume_reappearance_fail(self):
        for resource, kind in (("snapshots.longhorn.io", "snapshots"), ("backups.longhorn.io", "backups"),
                               ("backupvolumes.longhorn.io", "backupVolumes")):
            for binding in ("name", "uid", "volume", "backupVolume"):
                self.setUp()
                old = self.retirement[0]["inventory"][kind][0]
                obj = {"metadata": {"name": "foreign", "uid": "foreign", "namespace": "storage"},
                       "spec": {}, "status": {}}
                if binding in ("name", "uid"):
                    obj["metadata"][binding] = old[binding]
                elif binding == "volume":
                    obj["status"]["volumeName"] = m.RETIRED_VOLUME
                else:
                    obj["spec"]["backupVolumeName"] = self.retirement[0]["inventory"]["backupVolumes"][0]["name"]
                self.inventory[resource].append(obj)
                with self.subTest(resource=resource, binding=binding), self.assertRaisesRegex(
                        RuntimeError, "Retired Kindle storage/backup"):
                    self.validate()

    def test_retired_pvc_pv_csi_and_orphan_reappearance_fail(self):
        for kind in ("pvc", "pv", "csi", "orphan"):
            self.setUp()
            if kind == "pvc":
                self.inventory["persistentvolumeclaims"].append({
                    "metadata": {"name": "kindle-sender-data", "namespace": "media", "uid": "new-uid"}, "spec": {}})
            elif kind == "pv":
                self.inventory["persistentvolumes"].append({
                    "metadata": {"name": "new-pv", "uid": "new-uid"},
                    "spec": {"csi": {"volumeHandle": m.RETIRED_VOLUME}}})
            elif kind == "csi":
                self.inventory["volumeattachments.storage.k8s.io"].append({
                    "spec": {"source": {"persistentVolumeName": m.RETIRED_VOLUME}}})
            else:
                self.inventory["orphans.longhorn.io"].append({
                    "spec": {"parameters": {"directory": m.RETIRED_VOLUME + "-retired-directory"}}})
            with self.subTest(kind=kind), self.assertRaisesRegex(RuntimeError, "Retired Kindle"):
                self.validate()

    def test_retired_pending_consumer_is_refused_even_without_a_pvc(self):
        consumer = {"metadata": {"name": "retired-consumer", "namespace": "media"},
                    "spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "kindle-sender-data"}}]},
                    "status": {"phase": "Pending"}}
        self.inventory["pods"] = [consumer]
        with self.assertRaisesRegex(RuntimeError, "Retired Kindle has an active"):
            self.validate()
        consumer["status"]["phase"] = "Succeeded"
        self.assertEqual(self.validate()["detached_two_clean"], 36)

    def test_backend_reappearance_unrelated_loss_or_stale_receipt_fails(self):
        changes = {"volume_present": True, "backup_names": ["retired-backup"], "orphan_names": ["orphan"],
                   "volume_names": self.backend_value["volume_names"][:-1], "native_epoch": time.time() - 181,
                   "source_sha256": "0" * 64, "native_uid": 1000}
        for field, value in changes.items():
            self.setUp()
            self.backend_value[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "Fresh native backend"):
                self.validate()

    def test_only_exact_retired_original_claim_can_be_absent(self):
        inv = self.retirement[0]["inventory"]
        row = {"namespace": inv["pvc"]["namespace"], "pvc": inv["pvc"]["name"],
               "pvc_uid": inv["pvc"]["uid"], "pv": inv["pv"]["name"], "pv_uid": inv["pv"]["uid"]}
        self.plan["claims"] = [row]
        self.approval = m.sha(m.canonical(self.plan))
        self.value["historical_plan_sha256"] = self.approval
        self.assertEqual(self.validate()["detached_two_clean"], 36)
        row["pvc_uid"] = "replacement"
        self.approval = m.sha(m.canonical(self.plan))
        self.value["historical_plan_sha256"] = self.approval
        with self.assertRaisesRegex(RuntimeError, "exact original Kindle binding"):
            self.validate()

    def test_nonexception_engine_flag_is_still_exactly_historical(self):
        engine = self.inventory["engines.longhorn.io"][-1]
        engine["spec"]["disableFrontend"] = True
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_missing_or_foreign_storage_profile_cannot_skip_remaining_cold_guards(self):
        for profile in (None, "worker2"):
            self.policy["_cold_profile"] = profile
            with self.subTest(profile=profile), self.assertRaises(RuntimeError):
                self.validate()

    def test_every_remaining_cold_guard_remains_mandatory(self):
        for guard in ("disk", "snapshot", "quarantine", "copies", "claim"):
            self.setUp()
            if guard == "disk":
                self.old.storage_node_bindings.return_value = ["drift"]
            elif guard == "snapshot":
                self.old.snapshot_attachment_gate.side_effect = RuntimeError("snapshot hold")
            elif guard == "quarantine":
                self.old.m.quarantine_state.side_effect = RuntimeError("physical preserved copy")
            elif guard == "copies":
                self.inventory["replicas.longhorn.io"][-1]["status"]["currentState"] = "running"
            else:
                self.plan["claims"] = [{"namespace": "fixture", "pvc": "claim", "pv": "pv",
                                       "pvc_uid": "expected", "pv_uid": "expected",
                                       "pvc_spec_sha256": "0" * 64, "pv_spec_sha256": "0" * 64}]
                self.approval = m.sha(m.canonical(self.plan))
                self.value["historical_plan_sha256"] = self.approval
                self.inventory["persistentvolumeclaims"] = [{
                    "metadata": {"namespace": "fixture", "name": "claim", "uid": "different"}, "spec": {}}]
                self.inventory["persistentvolumes"] = [{
                    "metadata": {"name": "pv", "uid": "different"}, "spec": {}}]
            with self.subTest(guard=guard), self.assertRaises(RuntimeError):
                self.validate()

    def test_readonly_dispatcher_rejects_writes_and_credentials_before_command(self):
        with patch.object(m, "command", side_effect=AssertionError("Must not execute")):
            for args in (("delete", "pods"), ("get", "secrets"), ("get", "sealedsecrets"),
                         ("get", "--raw=/other"), ("patch", "volumes.longhorn.io"),
                         ("version",), ("version", "--client", "-o", "json"),
                         ("version", "-o", "yaml"), ("version", "-o", "json", "--context=foreign")):
                with self.subTest(args=args), self.assertRaises(RuntimeError):
                    m.readonly_text_kube(*args)
        healthcheck = ("-n", "media", "exec", "deploy/qbittorrent", "-c", "gluetun", "--",
                       "/gluetun-entrypoint", "healthcheck")
        with patch.object(m, "command", return_value=b"healthy") as command:
            self.assertEqual(m.readonly_text_kube(*healthcheck), "healthy")
            command.assert_called_once_with([*m.K, *healthcheck], timeout=120)
        with patch.object(m, "command", side_effect=AssertionError("No broader exec")):
            with self.assertRaises(RuntimeError):
                m.readonly_text_kube(*healthcheck[:-1], "other-operation")

    def test_actual_historical_gate_retains_full_scope_after_continuity_validation(self):
        inv = self.retirement[0]["inventory"]
        self.plan.update(controllers=[{}] * 37, temporary_pdbs=[{"workload": {}}] * 10,
                         migration={"controllers": [{}], "claims": [{
                             "namespace": inv["pvc"]["namespace"], "name": inv["pvc"]["name"],
                             "uid": inv["pvc"]["uid"], "pv": inv["pv"]["name"], "pv_uid": inv["pv"]["uid"]}]},
                         application_probes=[],
                         source_bindings={"immutable": "binding"})
        self.approval = m.sha(m.canonical(self.plan))
        self.value["historical_plan_sha256"] = self.approval
        self.old.source_bindings = lambda: self.plan["source_bindings"]
        self.old.native_gate = Mock()
        self.old.h = SimpleNamespace(worker_unit_status=Mock(), worker_cgroup_empty=Mock())
        coordinator = SimpleNamespace(plan=self.plan, policy=self.policy, api=self.api,
                                      original_state=Mock(), ha_restored=Mock(), replicas_ready=Mock())
        contract = fixture()[0]
        contract["storage_continuity"] = self.value
        context = SimpleNamespace(contract=contract, unit_status=lambda unit: {"UnitFileState": "disabled"})
        restoration = SimpleNamespace(old_units_idle=Mock(), unit_bytes=lambda: {}, PREFIX="fixture",
                                      OLD_PREFIX="fixture-old")
        restored = {"completed": True, "maintenance_success": False,
                    "phase": "external-failed-run-recovered", "owned_lock_absent": True,
                    "restoration_source_sha256": m.RESTORATION_SHA}
        with patch.object(m, "ORIGINAL", REPO / ".validation-scratch" / "historical-original"), \
                patch.object(m, "RESTORATION", REPO / ".validation-scratch" / "historical-restoration"), \
                patch.object(m, "file_sha", side_effect=lambda path, mode:
                          contract["historical_frozen_sha"]["original_state_sha256"
                          if path.parent == m.ORIGINAL else "restoration_state_sha256"]), \
                patch.object(m, "read", return_value=m.canonical(restored)), \
                patch.object(m, "module", return_value=restoration), \
                patch.object(m, "historical_readonly", return_value=(
                    self.old, coordinator, {"completed": False, "host_complete": False})), \
                patch.object(m, "HISTORICAL_APPROVAL", self.approval):
            result = m.Lifecycle.historical_health(context)
        self.assertEqual((result["controllers"], result["budgets"]), (37, 10))
        self.old.native_gate.assert_called_once_with(self.plan, self.policy, self.api, returned=True)
        coordinator.original_state.assert_called_once()
        coordinator.ha_restored.assert_called_once()
        self.assertEqual(coordinator.replicas_ready.call_count, 11)
        restoration.old_units_idle.assert_called_once()
        restricted = restoration.old_units_idle.call_args.args[0]
        self.assertIs(restricted.h.worker_unit_status, self.old.h.worker_unit_status)
        self.assertFalse(hasattr(restricted, "Journal"))

    def test_preflight_executes_actual_same_health_path_without_lifecycle_constructor(self):
        contract, policy = fixture()
        files = {name: (REPO / name).read_bytes().replace(b"\r\n", b"\n") for name in m.MEMBERS}
        contract["source_hashes"] = b.installed_hashes(files)
        contract["plan"]["runner_sha256"] = contract["source_hashes"]["bundle/.github/scripts/node-maintenance.py"]
        contract["plan"]["policy_sha256"] = contract["source_hashes"]["bundle/node-config/maintenance/policy.json"]
        contract["plan_sha256"] = m.sha(m.canonical(contract["plan"]))
        contract["native_acceptance"]["source_hashes_sha256"] = m.sha(m.canonical(contract["source_hashes"]))
        observed = []
        common = SimpleNamespace(
            HOST=REPO / ".validation-scratch" / "preflight-context" /
                 "bundle/.github/scripts/node-maintenance-host.py",
            HOST_BYTES=files[".github/scripts/node-maintenance-host.py"],
            reviewed_plex_downtime=lambda policy, pods: contract["plan"]["reviewed_plex_downtime"],
            profile_policy=shared.profile_policy,
            health=lambda policy: observed.append("current-full-storage") or {"strict": True})

        def historical(context):
            observed.append("historical-full")
            return {"controllers": 37, "budgets": 10}

        @contextmanager
        def fence(binding, observer):
            observed.append("fence-held")
            yield
            observed.append("fence-rechecked")

        with patch.object(m, "ROOT", REPO / ".validation-scratch" / "preflight-context"), \
                patch.object(m, "preflight_source_tree", return_value={"fixture": True}), \
                patch.object(m, "os", SimpleNamespace(name="posix", geteuid=lambda: 0)), \
                patch.object(m.socket, "gethostname", return_value=m.NODE), \
                patch.object(m, "compiled_source", side_effect=lambda data, path, name:
                             common if name.endswith("_m") else SimpleNamespace()), \
                patch.object(m, "predecessor_fence", side_effect=fence), \
                patch.object(m.Lifecycle, "__init__", side_effect=AssertionError("No lifecycle constructor")), \
                patch.object(m.Lifecycle, "identity", return_value=m.OLD_BOOT), \
                patch.object(m.Lifecycle, "cluster_lock"), patch.object(m.Lifecycle, "rows", return_value=[]), \
                patch.object(m.Lifecycle, "historical_health", historical), \
                patch.object(m.Lifecycle, "native_workers", return_value={}), \
                patch.object(m.Lifecycle, "host_readiness"), patch.object(m.Lifecycle, "boot_selection"), \
                patch.object(m.Lifecycle, "nginx_config_inventory"), \
                patch.object(m.Lifecycle, "nginx_execution_binding"), \
                patch.object(m, "command", side_effect=AssertionError("No live command")), \
                patch.object(m, "exclusive", side_effect=AssertionError("No publication")):
            result = m.readonly_preflight(contract, files, source_root=m.ROOT)
            self.assertEqual(observed, ["fence-held", "current-full-storage",
                                        "historical-full", "fence-rechecked"])
            self.assertFalse(result["lifecycle_constructed"])
            observed.clear()
            with patch.object(m.Lifecycle, "historical_health", side_effect=RuntimeError("storage mismatch")), \
                    self.assertRaisesRegex(RuntimeError, "storage mismatch"):
                m.readonly_preflight(contract, files, source_root=m.ROOT)
            self.assertEqual(observed, ["fence-held", "current-full-storage"])

    def test_readonly_preflight_real_identity_uses_exact_native_version_query(self):
        contract, _ = fixture()
        files = {name: (REPO / name).read_bytes().replace(b"\r\n", b"\n") for name in m.MEMBERS}
        contract["source_hashes"] = b.installed_hashes(files)
        contract["plan"]["runner_sha256"] = contract["source_hashes"]["bundle/.github/scripts/node-maintenance.py"]
        contract["plan"]["policy_sha256"] = contract["source_hashes"]["bundle/node-config/maintenance/policy.json"]
        contract["plan_sha256"] = m.sha(m.canonical(contract["plan"]))
        contract["native_acceptance"]["source_hashes_sha256"] = m.sha(m.canonical(contract["source_hashes"]))
        binary = REPO / ".validation-scratch" / "readonly-version-containerd"
        binding = {
            "containerd_path": str(binary), "containerd_resolved_path": str(binary),
            "containerd_sha256": "7" * 64, "containerd_revision": "fixture-revision",
            "profile_sha256": "8" * 64, "profile_raw_sha256": "9" * 64}
        host = SimpleNamespace(
            apparmor_binding=lambda: binding,
            _enforced_profile_raw_digest=lambda *args: binding["profile_raw_sha256"])
        bootstrap = SimpleNamespace(token_metadata=Mock(return_value=contract["token_metadata"]),
                                    validate_token_confirmation=Mock())
        common = SimpleNamespace(
            HOST=REPO / ".validation-scratch" / "preflight-real-identity" /
                 "bundle/.github/scripts/node-maintenance-host.py",
            HOST_BYTES=files[".github/scripts/node-maintenance-host.py"],
            reviewed_plex_downtime=lambda policy, pods: contract["plan"]["reviewed_plex_downtime"],
            profile_policy=shared.profile_policy, health=lambda policy: {"fixture": True})
        responses = {
            ("version", "-o", "json"): {key: {"gitVersion": m.VERSION}
                                      for key in ("clientVersion", "serverVersion")},
            ("get", "namespace", "kube-system", "-o", "json"): {"metadata": {"uid": m.CLUSTER_UID}},
            ("get", "nodes", "-A", "-o", "json"): {"items": nodes(contract)},
            ("get", "helmrelease", "kured", "-n", "monitoring", "-o", "json"): {"spec": {"suspend": True}},
            ("get", "pods", "-A", "-o", "json"): {"items": []},
        }
        queries = []

        def command(argv, **kwargs):
            if argv == [str(binary), "--version"]:
                return ("containerd github.com/k3s-io/containerd v2.2.10-k3s1 "
                        + binding["containerd_revision"]).encode()
            self.assertEqual(argv[:len(m.K)], m.K)
            query = tuple(argv[len(m.K):])
            self.assertIn(query, responses)
            self.assertEqual(kwargs, {"timeout": 120})
            queries.append(query)
            return m.canonical(responses[query])

        def unit_status(context, unit):
            return ({"LoadState": "loaded", "ActiveState": "active", "UnitFileState": "enabled"}
                    if unit == "apparmor.service" else
                    {"LoadState": "loaded", "ActiveState": "active", "MainPID": "123", "ControlPID": "0"})

        @contextmanager
        def fence(binding, observer):
            yield

        patches = (
                patch.object(m, "ROOT", REPO / ".validation-scratch" / "preflight-real-identity"),
                patch.object(m, "preflight_source_tree", return_value={"fixture": True}),
                patch.object(m, "os", SimpleNamespace(name="posix", geteuid=lambda: 0)),
                patch.object(m.socket, "gethostname", return_value=m.NODE),
                patch.object(m.platform, "machine", return_value="x86_64"),
                patch.object(m.platform, "release", return_value="7.0.0-38-generic"),
                patch.object(Path, "resolve", autospec=True, side_effect=lambda path, **kwargs: path),
                patch.object(Path, "read_text", autospec=True, side_effect=lambda path, **kwargs:
                             m.OLD_BOOT if path.name == "boot_id" else "fixture-enforced-profile"),
                patch.object(m, "read", return_value=b'ID=ubuntu\nVERSION_ID="26.04"\n'),
                patch.object(m, "file_sha", side_effect=lambda path, mode:
                             binding["containerd_sha256"] if path == binary else
                             binding["profile_sha256"] if path.name == m.PROFILE else m.CLIENT),
                patch.object(m, "compiled_source", side_effect=lambda data, path, name:
                             common if name.endswith("_m") else host if name.endswith("_h") else bootstrap),
                patch.object(m, "predecessor_fence", side_effect=fence),
                patch.object(m.Lifecycle, "__init__", side_effect=AssertionError("No lifecycle constructor")),
                patch.object(m.Lifecycle, "cluster_lock"), patch.object(m.Lifecycle, "unit_status", unit_status),
                patch.object(m.Lifecycle, "historical_health", return_value={"controllers": 37, "budgets": 10}),
                patch.object(m.Lifecycle, "native_workers", return_value={}),
                patch.object(m.Lifecycle, "host_readiness"), patch.object(m.Lifecycle, "boot_selection"),
                patch.object(m.Lifecycle, "nginx_config_inventory"),
                patch.object(m.Lifecycle, "nginx_execution_binding"),
                patch.object(m, "command", side_effect=command),
                patch.object(m, "exclusive", side_effect=AssertionError("No publication")))
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            result = m.readonly_preflight(contract, files, source_root=m.ROOT)
        self.assertEqual(queries, list(responses))
        self.assertEqual(result["health"]["boot_id"], m.OLD_BOOT)
        self.assertFalse(result["lifecycle_constructed"])

    def test_pinned_historical_loader_has_no_runtime_journal_clock_or_coordinator_constructor(self):
        names = ("original_state", "original_controllers", "autoscaling_restored", "ha_restored",
                 "replicas_ready", "controllers_stopped")
        coordinator_class = type("PinnedC47CoordinatorShape", (), {
            **{name: getattr(cold.Coordinator, name) for name in names},
            "__init__": lambda *args: self.fail("Never construct original Coordinator")})
        policy = fixture()[1]
        policy_data = m.canonical(policy)
        source_data = {relative: (policy_data if relative.endswith("policy.json") else b"fixture-source\n")
                       for relative in m.HISTORICAL_SOURCES}
        source_hashes = {relative: m.sha(data) for relative, data in source_data.items()}
        plan = {"source_bindings": source_hashes, "policy_sha256": m.sha(policy_data),
                "controller_client": {"sha256": m.CLIENT}, "cluster_uid": m.CLUSTER_UID}
        old = SimpleNamespace(
            Coordinator=coordinator_class, select_profile=Mock(), source_bindings=lambda: source_hashes,
            m=SimpleNamespace(profile_policy=shared.profile_policy,
                              get=Mock(return_value={"metadata": {"uid": m.CLUSTER_UID}}), items=Mock()),
            Journal=Mock(side_effect=AssertionError("No Journal")),
            load_runtime=Mock(side_effect=AssertionError("No load_runtime")))

        def historical_bytes(path, mode=0o444):
            self.assertEqual(mode, 0o600, "Every historical source/plan/state read is exactly private")
            relative = path.relative_to(m.ORIGINAL).as_posix()
            return m.canonical(plan) if relative == "plan.json" else (
                b'{"completed":false,"host_complete":false}' if relative == "state.json" else source_data[relative])

        root = REPO / ".validation-scratch" / "historical-loader-fixture"
        with patch.object(m, "ORIGINAL", root), \
                patch.object(m, "K", [str(HERE / "test-controller-maintenance.py")]), \
                patch.object(m, "HISTORICAL_SOURCES", source_hashes), \
                patch.object(m, "HISTORICAL_APPROVAL", m.sha(m.canonical(plan))), \
                patch.object(m, "read", side_effect=historical_bytes), \
                patch.object(m.Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)), \
                patch.object(m.Path, "resolve", return_value=HERE / "test-controller-maintenance.py"), \
                patch.object(m, "file_sha", return_value=m.CLIENT), \
                patch.object(m, "module", return_value=old) as loader, \
                patch.object(m, "command", side_effect=AssertionError("No native command")):
            result, coordinator, original = m.historical_readonly()
        self.assertIs(result, old)
        loader.assert_called_once_with(
            root / ".github/scripts/node-maintenance-cold.py",
            source_hashes[".github/scripts/node-maintenance-cold.py"],
            "controller_constructor_free_original", mode=0o600)
        old.Journal.assert_not_called()
        old.load_runtime.assert_not_called()
        old.select_profile.assert_called_once_with("worker1")
        self.assertEqual(set(vars(coordinator.api)), {"get", "items"})
        self.assertNotIn("journal", vars(coordinator))
        self.assertNotIn("now", vars(coordinator))
        self.assertFalse(original["completed"])


class PredecessorTests(unittest.TestCase):
    def state(self):
        return {"scope_id": m.PREDECESSOR_SCOPE, "source_sha256": m.PREDECESSOR_SOURCE,
                "contract_sha256": "a" * 64, "phase": "registration-intent", "revision": 2,
                "started_epoch": NOW - 2, "last_epoch": NOW, "deadline_epoch": None, "completed": False,
                "mutex_inode": {"dev": 1, "ino": 117},
                "failure": {"operation": "register", "type": "RuntimeError",
                            "captured_epoch": NOW - 1, "phase": "registration-intent"}}

    def observation(self, state):
        meta = SimpleNamespace(st_dev=1, st_ino=119, st_uid=0, st_mode=stat.S_IFREG | 0o600,
                               st_size=1, st_mtime_ns=1, st_ctime_ns=1)
        return m.predecessor_observation(m.canonical(state), SimpleNamespace(st_dev=1, st_ino=117),
                                         meta, SimpleNamespace(st_dev=1, st_ino=118))

    def test_pure_predecessor_binding_retains_raw_canonical_and_inode_identity(self):
        state = self.state()
        with patch.object(m, "command", side_effect=AssertionError("No native command")), \
                patch.object(m.os, "open", side_effect=AssertionError("No filesystem open")):
            value = self.observation(state)
        self.assertEqual(value["state_canonical_sha256"], m.sha(m.canonical(state)))
        self.assertEqual(value["mutex_inode"], state["mutex_inode"])

    def test_registration_started_or_relabelled_state_cannot_be_fenced_as_inert(self):
        for key, item in (("registration_started", True), ("unit_publication", {"dev": 1, "ino": 2}),
                          ("lock_uid", "owned"), ("phase", "registered"), ("completed", True),
                          ("source_sha256", "0" * 64), ("scope_id", m.SCOPE)):
            state = self.state()
            state[key] = item
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                self.observation(state)

    def test_actual_registration_holds_fence_until_owned_global_reservation_is_published(self):
        contract = fixture()[0]
        events, global_lock, inside = [], [], []
        context = SimpleNamespace(contract=contract, contract_sha=m.sha(m.canonical(contract)),
                                  state={"phase": "registration-intent"}, bootstrap=SimpleNamespace(
                                      owned_directory=Mock()), host_readiness=Mock(), boot_selection=lambda: {},
                                  unit_status=lambda unit: {"MainPID": "117"}, save=Mock())
        context.health = lambda absent_lock=False: {"native_workers": {}}
        context.lock_value = MethodType(m.Lifecycle.lock_value, context)

        def phase(name, **details):
            context.state.update(phase=name, **details)
            events.append(name)

        def cluster_lock(absent=False):
            self.assertTrue(inside, "Ownership checks must remain inside predecessor fence")
            self.assertEqual(bool(global_lock), not absent)
            if not absent:
                self.assertEqual(context.state["lock_uid"], "new-owned-uid")

        def kube(*args, **kwargs):
            self.assertTrue(inside, "No API publication outside predecessor fence")
            result = copy.deepcopy(context.lock_value())
            if "--dry-run=server" not in args:
                global_lock.append("new-owned-uid")
                result["metadata"]["uid"] = "new-owned-uid"
                events.append("global-published")
            return result

        @contextmanager
        def fence(binding, observer, publishing=False):
            self.assertIs(binding, contract["predecessor"])
            self.assertTrue(publishing)
            inside.append(True)
            events.append("fence-acquired")
            yield
            cluster_lock()
            events.append("fence-released")
            inside.pop()

        context.phase, context.cluster_lock, context.kube = phase, cluster_lock, kube
        context.unit_identity = lambda: {"ActiveState": "inactive", "UnitFileState": "disabled",
                                         "Job": "0", "MainPID": "0", "ControlPID": "0"}
        context.register_fenced = MethodType(m.Lifecycle.register_fenced, context)
        with patch.object(m, "UNIT_PATH", REPO / ".validation-scratch" / "registration-unit"), \
                patch.object(m, "predecessor_fence", side_effect=fence), \
                patch.object(m.os.path, "lexists", return_value=False), \
                patch.object(m, "exclusive", return_value={"dev": 1, "ino": 117}), \
                patch.object(m, "command", return_value=b""):
            m.Lifecycle.register(context)
        self.assertEqual(events[0], "fence-acquired")
        self.assertLess(events.index("global-published"), events.index("fence-released"))
        self.assertEqual(context.state["phase"], "registered")

class ContractTests(unittest.TestCase):
    def test_complete_schema_and_fixed_allowlists_agree(self):
        contract, policy = fixture()
        m.contract_scope(contract, policy, NOW)
        self.assertEqual(m.SOURCE_NAMES, {"bundle/" + n for n in b.SOURCE_FILES} | set(b.ALIASES))
        self.assertEqual(m.PLAN_FIELDS, b.PLAN_FIELDS)
        self.assertEqual(m.CONTRACT_FIELDS, b.CONTRACT_FIELDS)
        b.validate_token_confirmation(contract, contract["token_metadata"], NOW)

    def test_bootstrap_and_lifecycle_accept_same_actual_source_contract(self):
        files = {name: (REPO / name).read_bytes().replace(b"\r\n", b"\n") for name in b.SOURCE_FILES}
        contract, policy = fixture()
        contract["source_hashes"] = b.installed_hashes(files)
        plan = contract["plan"]
        plan["runner_sha256"] = contract["source_hashes"]["bundle/.github/scripts/node-maintenance.py"]
        plan["policy_sha256"] = contract["source_hashes"]["bundle/node-config/maintenance/policy.json"]
        contract["plan_sha256"] = m.sha(m.canonical(plan))
        contract["native_acceptance"]["source_hashes_sha256"] = m.sha(m.canonical(contract["source_hashes"]))
        b.validate_contract(contract, files, NOW)
        m.contract_scope(contract, policy, NOW)

    def test_exact_dormant_states_decision_rejects_old_missing_extra_or_foreign_authority(self):
        files = {name: (REPO / name).read_bytes().replace(b"\r\n", b"\n") for name in b.SOURCE_FILES}
        for change in ("old-decision", "v4-decision", "missing", "extra", "scope", "v3-schema", "v4-schema"):
            contract, policy = fixture()
            contract["source_hashes"] = b.installed_hashes(files)
            if change == "old-decision":
                contract["authorization"]["decision"] = "authorize_exact_three_engine_contract"
            elif change == "v4-decision":
                contract["authorization"]["decision"] = "authorize_exact_post_cleanup_contract"
            elif change == "missing":
                del contract["authorization"]["decision"]
            elif change == "extra":
                contract["authorization"]["allow_other_engine"] = True
            elif change == "scope":
                contract["scope_id"] = contract["authorization"]["scope_id"] = "6a1cd12cb2024c068f2a24f062d79268"
            else:
                contract["schema"] = "controller-maintenance-v4" if change == "v4-schema" else "controller-maintenance-v3"
            with self.subTest(change=change):
                with self.assertRaises(RuntimeError):
                    m.contract_scope(contract, policy, NOW)
                with self.assertRaises(RuntimeError):
                    b.validate_contract(contract, files, NOW)

    def test_no_scope_or_native_acceptance_waiver(self):
        for key, value in (("node", "rishik-worker1"), ("expected_kernel", "7.0.0-45-generic"),
                           ("old_boot_id", NEW_BOOT)):
            contract, policy = fixture()
            contract[key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.contract_scope(contract, policy, NOW)
        for key, value in (("accepted", False), ("zero_skips", False), ("platform", "windows"),
                           ("source_hashes_sha256", "0" * 64)):
            contract, policy = fixture()
            contract["native_acceptance"][key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.contract_scope(contract, policy, NOW)

    def test_complete_plan_not_selector_only_or_all_nodes(self):
        contract, policy = fixture()
        plan = contract["plan"]
        for key, value in (("controller_only", False), ("action", "rke2"), ("release", {"version": "1.36"}),
                           ("nodes", policy["nodes"]), ("blockers", ["PDB"]), ("reviewed_plex_downtime", [{}]),
                           ("outage_budget", {"maximum_seconds": 43200, "recovery_reserve_seconds": 7200})):
            changed = copy.deepcopy(plan)
            changed[key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.controller_plan(changed, policy, contract["source_hashes"], NOW)

    def test_no_alias_extra_payload_or_historical_rewriting(self):
        contract, policy = fixture()
        contract["source_hashes"]["bundle/apps/secret.yaml"] = "a" * 64
        with self.assertRaises(RuntimeError):
            m.contract_scope(contract, policy, NOW)
        contract, policy = fixture()
        contract["source_hashes"]["controller.py"] = "a" * 64
        with self.assertRaises(RuntimeError):
            m.contract_scope(contract, policy, NOW)
        contract, policy = fixture()
        contract["historical_frozen_sha"]["new_clock"] = "a" * 64
        with self.assertRaises(RuntimeError):
            m.contract_scope(contract, policy, NOW)

    def test_token_stat_conflict_and_private_match_not_agent_digest(self):
        contract, policy = fixture()
        contract["token_metadata"]["ino"] += 1
        with self.assertRaises(RuntimeError):
            m.contract_scope(contract, policy, NOW)
        contract, policy = fixture()
        contract["token_confirmation"]["source_stat"]["token_sha256"] = "a" * 64
        with self.assertRaises(RuntimeError):
            m.contract_scope(contract, policy, NOW)

    def test_no_future_plan_clock(self):
        contract, policy = fixture()
        with self.assertRaises(RuntimeError):
            m.controller_plan(contract["plan"], policy, contract["source_hashes"], NOW - 10)

    def test_controller_plan_keeps_exact_worker1_ready_observation_without_waiver(self):
        contract, policy = fixture()
        m.controller_plan(contract["plan"], policy, contract["source_hashes"], NOW)
        for key, replacement in (("node", m.NODE), ("pod_uid", ""), ("controller_generation", 0),
                                 ("probe_url", "https://unreviewed.invalid"),
                                 ("template_sha256", "a" * 64), ("pod_spec_sha256", "a" * 64),
                                 ("skip_probe", True), ("allow_pending", True)):
            review = copy.deepcopy(contract["plan"]["reviewed_plex_downtime"])
            review[0][key] = replacement
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.plex_readiness_review(policy, review)
        with self.assertRaises(RuntimeError):
            m.plex_readiness_review(policy, [])
        with self.assertRaises(RuntimeError):
            m.plex_readiness_review(policy, contract["plan"]["reviewed_plex_downtime"] * 2)

    def test_worker_uid_boot_version_cordon_and_ready_never_relaxed(self):
        contract, _ = fixture()
        live = nodes(contract, True)
        m.node_scope(live, contract, NEW_BOOT, True)
        for operation in ("uid", "boot", "version", "cordon", "ready", "pressure"):
            changed = copy.deepcopy(live)
            worker = next(n for n in changed if n["metadata"]["name"] == "rishik-worker1")
            if operation == "uid":
                worker["metadata"]["uid"] = "foreign"
            elif operation == "boot":
                worker["status"]["nodeInfo"]["bootID"] = NEW_BOOT
            elif operation == "version":
                worker["status"]["nodeInfo"]["kubeletVersion"] = "v1.36.6+rke2r1"
            elif operation == "cordon":
                worker["spec"]["unschedulable"] = True
            elif operation == "ready":
                worker["status"]["conditions"][0]["status"] = "False"
            else:
                worker["status"]["conditions"][1]["status"] = "True"
            with self.subTest(operation=operation), self.assertRaises(RuntimeError):
                m.node_scope(changed, contract, NEW_BOOT, True)

    def test_oldboot_cannot_be_postboot_proof(self):
        contract, _ = fixture()
        with self.assertRaises(RuntimeError):
            m.node_scope(nodes(contract), contract, NEW_BOOT, True)
        with self.assertRaises(RuntimeError):
            m.manifest(m.OLD_BOOT)

    def test_encrypted_recovery_requires_real_scoped_stream_and_offnode_provenance(self):
        contract, _ = fixture()
        proof = {"scope_id": m.SCOPE, "node": m.NODE, "boot_id": m.OLD_BOOT, "native_uid": 0,
                 "source_sha256": contract["source_hashes"]["recovery.py"], "host_helper_sha256": m.HOST_SHA,
                 "prepare_helper_sha256": m.RECOVERY_PREPARE_SHA, "restore_exercise_performed": False,
                 "host_disruption_started": False, "token_confirmation": contract["token_confirmation"],
                 "token_metadata": contract["token_metadata"],
                 "token_confirmation_provenance": "operator-reported-private-exact-source-match",
                 "agent_read_token_content": False, "encrypted_backup_verified": True,
                 "off_node_verified": True, "stream_decryption_compared": True,
                 "off_node_plaintext_copied": False, "server_token_exported": False,
                 "snapshot_created_epoch": NOW - 2, "native_revision": 123, "native_keys": 45,
                 "snapshot_sha256": "a" * 64, "ciphertext_sha256": "b" * 64}
        m.recovery_receipt(proof, contract, NOW - 4, NOW)
        for key, changed in (("stream_decryption_compared", False), ("off_node_verified", False),
                             ("server_token_exported", True), ("off_node_plaintext_copied", True),
                             ("agent_read_token_content", True), ("snapshot_created_epoch", NOW - 10),
                             ("restore_exercise_performed", True), ("native_keys", 0),
                             ("prepare_helper_sha256", "c" * 64),
                             ("token_confirmation_provenance", "agent-read-token")):
            value = {**proof, key: changed}
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.recovery_receipt(value, contract, NOW - 4, NOW)


class DrainTests(unittest.TestCase):
    def setUp(self):
        contract, _ = fixture()
        self.node = next(n for n in nodes(contract) if n["metadata"]["name"] == m.NODE)
        self.ds = {"metadata": {"name": "agent", "namespace": "kube-system", "uid": "ds"},
                   "spec": {"selector": {"matchLabels": {"app": "fixture"}}}}
        self.daemon = pod("daemon", owners=[{"kind": "DaemonSet", "apiVersion": "apps/v1",
                                            "controller": True, "name": "agent", "uid": "ds"}])
        self.mirror = pod("mirror", owners=[{"kind": "Node", "apiVersion": "v1", "controller": True,
                                           "name": m.NODE, "uid": self.node["metadata"]["uid"]}],
                          annotations={"kubernetes.io/config.mirror": "hash",
                                       "kubernetes.io/config.hash": "hash",
                                       "kubernetes.io/config.source": "file"})

    def test_genuine_noop_drain_preserves_completed_forensic_pods(self):
        old = pod("old-helm", "Succeeded")
        active, completed, exempt = m.controller_pods([self.daemon, self.mirror, old], [self.ds], self.node)
        self.assertEqual(active, [])
        self.assertEqual(completed, ["pod-old-helm"])
        self.assertEqual(exempt, ["pod-daemon", "pod-mirror"])

    def test_spoofed_daemonset_must_not_get_noop_exemption(self):
        for changed in ("uid", "controller", "apiVersion"):
            value = copy.deepcopy(self.daemon)
            value["metadata"]["ownerReferences"][0][changed] = "foreign"
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                m.controller_pods([value], [self.ds], self.node)

    def test_spoofed_mirror_must_not_get_noop_exemption(self):
        for changed in ("uid", "name", "controller"):
            value = copy.deepcopy(self.mirror)
            value["metadata"]["ownerReferences"][0][changed] = "foreign"
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                m.controller_pods([value], [self.ds], self.node)
        self.mirror["metadata"]["annotations"]["kubernetes.io/config.hash"] = "foreign"
        with self.assertRaises(RuntimeError):
            m.controller_pods([self.mirror], [self.ds], self.node)

    def test_active_normal_pods_are_not_hidden_with_completed(self):
        active, completed, _ = m.controller_pods([pod("normal"), pod("old", "Failed")], [], self.node)
        self.assertEqual([p["metadata"]["name"] for p in active], ["normal"])
        self.assertEqual(completed, ["pod-old"])

    def test_uncertain_terminating_controller_pod_blocks_drain(self):
        value = copy.deepcopy(self.daemon)
        value["metadata"]["deletionTimestamp"] = "2026-11-29T00:00:00Z"
        with self.assertRaises(RuntimeError):
            m.controller_pods([value], [self.ds], self.node)

    def eviction_fixture(self):
        value = MemoryLifecycle()
        value.m = load("controller_eviction_pure_checks", "node-maintenance.py")
        current = pod("ordinary", owners=[{"kind": "ReplicaSet", "apiVersion": "apps/v1",
                                         "controller": True, "name": "replicas", "uid": "rs"}])
        current["spec"]["containers"] = [{"name": "app", "resources": {
            "requests": {"cpu": "5m", "memory": "16Mi"}}}]
        owner = {"metadata": {"uid": "rs"}, "spec": {"selector": {"matchLabels": {"app": "fixture"}}}}
        budget = {"metadata": {"name": "budget", "namespace": "kube-system", "generation": 1},
                  "spec": {"selector": {"matchLabels": {"app": "fixture"}}, "minAvailable": 1},
                  "status": {"observedGeneration": 1, "disruptionsAllowed": 1}}
        workers = [n for n in nodes(value.contract) if n["metadata"]["name"] in m.WORKER_BOOTS]
        for worker in workers:
            worker["metadata"]["labels"] = {}
            worker["status"]["allocatable"] = {"cpu": "1", "memory": "1Gi", "pods": "20"}
        value.get = lambda resource, name, namespace=None: owner
        value.rows = lambda resource, namespace=None: {
            "nodes": workers, "pods": [current], "poddisruptionbudgets": [budget]}[resource]
        return value, current, owner, budget, workers

    def test_ordinary_eviction_requires_fresh_owner_capacity_pdb_uid_rv_and_no_data_loss(self):
        value, current, owner, budget, workers = self.eviction_fixture()
        request = value.eviction_gate(current)
        self.assertEqual(request["deleteOptions"], {"preconditions": {"uid": "pod-ordinary", "resourceVersion": "2"}})
        for failure in ("owner", "PDB", "capacity", "emptyDir"):
            value, current, owner, budget, workers = self.eviction_fixture()
            if failure == "owner":
                owner["metadata"]["uid"] = "foreign"
            elif failure == "PDB":
                budget["status"]["disruptionsAllowed"] = 0
            elif failure == "capacity":
                for worker in workers:
                    worker["status"]["allocatable"]["memory"] = "0"
            else:
                current["spec"]["volumes"] = [{"name": "scratch", "emptyDir": {}}]
            with self.subTest(failure=failure), self.assertRaises(RuntimeError):
                value.eviction_gate(current)

    def test_no_controller_storage_restart_exception(self):
        for resource in ("engines.longhorn.io", "replicas.longhorn.io"):
            value = MemoryLifecycle()
            value.rows = lambda requested, namespace=None: (
                [{"spec": {"nodeID": m.NODE}, "status": {}}] if requested == resource else [])
            with self.subTest(resource=resource), self.assertRaises(RuntimeError):
                value.native_workers()


class CanaryTests(unittest.TestCase):
    def test_actual_uid70_profile_signal_marker_required(self):
        value = accepted_pod()
        m.pod_scope(value, NEW_BOOT, "owned-canary")
        row = {"phase": "Succeeded", "exit_code": 0, "restart_count": 0, "node": m.NODE,
               "image_id": value["status"]["containerStatuses"][0]["imageID"], "logs": LOGS}
        m.accepted_result(row)
        for key, replacement in (("exit_code", 42), ("restart_count", 1), ("node", "rishik-worker1"),
                                 ("image_id", "wrong"), ("logs", LOGS.splitlines()[1]),
                                 ("phase", "Failed")):
            changed = {**row, key: replacement}
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.accepted_result(changed)

    def test_injected_token_volume_environment_or_host_namespace_rejected(self):
        for key, value in (("volumes", [{"name": "secret", "secret": {"secretName": "x"}}]),
                           ("hostPID", True), ("nodeName", "rishik-worker1"),
                           ("automountServiceAccountToken", True)):
            pod_value = accepted_pod()
            pod_value["spec"][key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                m.pod_scope(pod_value, NEW_BOOT, "owned-canary")
        value = accepted_pod()
        value["spec"]["containers"][0]["env"] = [{"name": "TOKEN", "value": "not-a-real-token"}]
        with self.assertRaises(RuntimeError):
            m.pod_scope(value, NEW_BOOT, "owned-canary")

    def test_wrong_profile_preemption_and_uid_replacement_rejected(self):
        value = accepted_pod()
        value["spec"]["containers"][0]["securityContext"]["appArmorProfile"] = {"type": "Unconfined"}
        with self.assertRaises(RuntimeError):
            m.pod_scope(value, NEW_BOOT, "owned-canary")
        value = accepted_pod()
        value["spec"]["preemptionPolicy"] = "PreemptLowerPriority"
        with self.assertRaises(RuntimeError):
            m.pod_scope(value, NEW_BOOT, "owned-canary")
        with self.assertRaises(RuntimeError):
            m.pod_scope(accepted_pod(), NEW_BOOT, "foreign")

    def test_native_signal_dollar_expansion_has_exact_shell_pid(self):
        script = m.manifest(NEW_BOOT)["spec"]["containers"][0]["command"][2]
        self.assertIn('kill -USR1 "$$$$"', script)
        self.assertNotIn('kill -USR1 "$$"', script)
        self.assertIn('kill -USR1 "$$"', script.replace("$$", "$"))

    @unittest.skipUnless(os.name == "posix", "Actual POSIX shell self-signal execution required")
    def test_actual_expanded_shell_signal_runs_without_other_processes(self):
        expanded = m.SCRIPT.replace("$$", "$")
        inner = expanded.split("gosu 70:70 /bin/sh -ec '", 1)[1].rsplit("'", 1)[0]
        signal = inner[inner.index('trap ":" USR1'):inner.index("if denial=")]
        result = subprocess.run(["/bin/sh", "-ec", signal], capture_output=True)
        self.assertEqual(result.returncode, 0)


class LifecycleTests(unittest.TestCase):
    def plex_health_fixture(self):
        value = MemoryLifecycle()
        review = value.contract["plan"]["reviewed_plex_downtime"]
        value.m = type("ObservedCommon", (), {})()
        value.m.reviewed_plex_downtime = Mock(return_value=copy.deepcopy(review))
        value.m.profile_policy = shared.profile_policy
        value.m.health = Mock(return_value={})
        value.rows = lambda resource, namespace=None: []
        value.historical_health = lambda: {}
        value.native_workers = lambda: {}
        return value

    def test_health_revalidates_worker1_plex_without_pending_or_probe_skip_arguments(self):
        value = self.plex_health_fixture()
        m.Lifecycle.health(value)
        value.m.reviewed_plex_downtime.assert_called_once_with(value.policy, [])
        value.m.health.assert_called_once_with({
            **value.policy, "_cold_profile": "worker1",
            "_quarantine": value.contract["plan"]["quarantine"]})
        self.assertEqual(value.m.health.call_args.kwargs, {})
        self.assertNotIn("_cold_profile", value.policy)

    def test_changed_or_unready_plex_observation_blocks_full_gate_no_adoption(self):
        value = self.plex_health_fixture()
        value.m.reviewed_plex_downtime.return_value[0]["pod_uid"] = "replacement"
        with self.assertRaises(RuntimeError):
            m.Lifecycle.health(value)
        value.m.health.assert_not_called()
        value = self.plex_health_fixture()
        value.m.reviewed_plex_downtime.side_effect = RuntimeError("Native Plex not Ready")
        with self.assertRaises(RuntimeError):
            m.Lifecycle.health(value)
        value.m.health.assert_not_called()

    def test_simulated_complete_execute_postboot_does_not_claim_oldboot_success(self):
        value = MemoryLifecycle()
        with patch.object(m, "command", value.command), patch.object(m.time, "sleep"), \
                patch.object(m.Path, "exists", return_value=False):
            value.execute()
            self.assertEqual(value.state["phase"], "reboot-intent")
            self.assertFalse(value.state["completed"])
            value.postboot()
        self.assertTrue(value.state["completed"])
        self.assertEqual(value.state["phase"], "completed")
        self.assertFalse(value.state["unit_inactivity_audited"])
        self.assertTrue(value.state["owned_cluster_lock_absent"])
        self.assertEqual(value.state["canary"]["phase"], "deleted")
        self.assertTrue(value.state["drain"]["no_op"])
        self.assertEqual(value.state["drain"]["preserved_completed_uids"], ["old-forensic"])
        operations = [e[1] for e in value.events if isinstance(e, tuple) and e[0] == "command"]
        self.assertIn(["/usr/bin/apt-get", "update", "--error-on=any"], operations)
        self.assertTrue(any("--no-remove" in args and "-y" in args for args in operations))
        self.assertFalse(any("drain" in args or "uncordon" in args or "--force" in args for args in operations))
        self.assertFalse(any(s["completed"] for s in value.saved
                             if not s.get("owned_cluster_lock_absent") or not s.get("canary", {}).get("absent")))

    def test_failed_apt_refresh_retains_truthful_host_intent_no_reboot(self):
        value = MemoryLifecycle()
        value.fail_at = "apt-update"
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.execute()
        self.assertEqual(value.state["phase"], "apt-refresh-intent")
        self.assertFalse(value.state["completed"])
        self.assertFalse(any(isinstance(e, tuple) and "reboot" in e[1] for e in value.events))
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.execute()

    def test_uncertain_package_work_cannot_be_replayed_or_called_complete(self):
        value = MemoryLifecycle()
        value.fail_at = "apt-upgrade"
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.execute()
        self.assertEqual(value.state["phase"], "apt-upgrade-intent")
        self.assertFalse(value.state["completed"])
        self.assertNotIn("host_packages_complete", value.state)

    def test_recovery_change_blocks_first_host_side_effect(self):
        value = MemoryLifecycle()
        value.fail_at = "backup"
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.execute()
        self.assertFalse(any(isinstance(e, tuple) and e[0] == "command" for e in value.events))

    def test_foreign_create_and_uncertain_creation_are_never_adopted(self):
        value = MemoryLifecycle()
        value.pod = accepted_pod()
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.canary(NEW_BOOT)
        self.assertNotIn("canary", value.state)
        value = MemoryLifecycle()
        value.fail_at = "create"
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.canary(NEW_BOOT)
        self.assertEqual(value.state["canary"]["phase"], "create-intent")
        self.assertNotIn("uid", value.state["canary"])
        with self.assertRaises(RuntimeError):
            value.cleanup()

    def test_logs_events_termination_imageid_before_fresh_uid_rv_delete(self):
        value = MemoryLifecycle()
        with patch.object(m, "command", value.command):
            value.canary(NEW_BOOT)
        observed = next(s["canary"] for s in value.saved
                        if s.get("canary", {}).get("phase") == "observed")
        self.assertEqual(observed["result"]["logs"], LOGS)
        self.assertEqual(observed["result"]["termination"]["exitCode"], 0)
        self.assertIn("events", observed["result"])
        self.assertTrue(value.state["canary"]["absent"])
        self.assertEqual(value.state["canary"]["delete_options"]["preconditions"],
                         {"uid": "owned-canary", "resourceVersion": "9"})

    def test_cleanup_failure_prevents_completion_and_never_force_deletes(self):
        value = MemoryLifecycle()
        value.fail_cleanup = True
        with patch.object(m, "command", value.command), self.assertRaises(RuntimeError):
            value.canary(NEW_BOOT)
        self.assertEqual(value.state["canary"]["phase"], "delete-intent")
        self.assertFalse(value.state["completed"])
        self.assertNotIn("absent", value.state["canary"])

    def test_replaced_canary_uid_is_not_deleted(self):
        value = MemoryLifecycle()
        value.pod, value.replaced_uid = accepted_pod(), True
        value.state["canary"] = {"name": value.pod["metadata"]["name"], "uid": "owned-canary",
                                 "boot_id": NEW_BOOT, "phase": "created"}
        with self.assertRaises(RuntimeError):
            value.cleanup()
        self.assertFalse(any(isinstance(e, tuple) and e[0] == "kube" and e[1][0] == "delete"
                             for e in value.events))

    def test_full_postboot_health_failure_preserves_lock_and_completed_false(self):
        value = MemoryLifecycle()
        value.state.update(phase="reboot-intent", host_packages_complete=True,
                           nginx={"phase": "published"})
        value.fail_at = "health-new"
        with patch.object(m.Path, "exists", return_value=False), self.assertRaises(RuntimeError):
            value.postboot()
        self.assertFalse(value.state["completed"])
        self.assertTrue(value.lock)
        self.assertNotIn("canary", value.state)

    def test_unit_source_is_inert_bound_and_has_no_reboot_restore_or_retry_command(self):
        unit = m.unit_bytes("a" * 64).decode()
        self.assertIn(" postboot --directory " + str(m.ROOT), unit)
        self.assertIn("--contract-sha256 " + "a" * 64, unit)
        self.assertIn("Restart=no", unit)
        self.assertNotIn("reboot", unit)
        self.assertNotIn("cluster-reset", unit)
        self.assertNotIn("Environment", unit)

    def test_native_api_startup_wait_does_not_accept_cached_oldboot(self):
        value = MemoryLifecycle()
        value.sources = lambda: None
        old = nodes(value.contract)
        new = nodes(value.contract, True)
        responses = [subprocess.CompletedProcess([], 0, json.dumps({"items": old}).encode()),
                     subprocess.CompletedProcess([], 0, json.dumps({"items": new}).encode()),
                     subprocess.CompletedProcess([], 0, b"ok")]
        with patch.object(m.Path, "read_text", return_value=NEW_BOOT), \
                patch.object(m.platform, "release", return_value=m.KERNEL), \
                patch.object(m.subprocess, "run", side_effect=responses), patch.object(m.time, "sleep") as sleep:
            m.Lifecycle.wait_postboot_api(value)
        self.assertEqual(value.state["new_boot_id"], NEW_BOOT)
        sleep.assert_called_once()

    def test_native_api_startup_worker_drift_is_not_a_wait_or_waiver(self):
        value = MemoryLifecycle()
        value.sources = lambda: None
        live = nodes(value.contract, True)
        live[1]["status"]["nodeInfo"]["bootID"] = NEW_BOOT
        with patch.object(m.Path, "read_text", return_value=NEW_BOOT), \
                patch.object(m.platform, "release", return_value=m.KERNEL), \
                patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, json.dumps({"items": live}).encode())), self.assertRaises(RuntimeError):
            m.Lifecycle.wait_postboot_api(value)

    def test_native_systemd_missing_status_is_explicit_not_success_fallback(self):
        value = object.__new__(m.Lifecycle)
        keys = ("LoadState", "ActiveState", "SubState", "UnitFileState", "MainPID", "ControlPID",
                "Job", "FragmentPath", "DropInPaths", "ControlGroup", "NeedDaemonReload")
        output = "\n".join(k + "=" + ("not-found" if k == "LoadState" else "") for k in keys).encode()
        with patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, output)):
            self.assertEqual(value.unit_status("absent.service")["LoadState"], "not-found")
        with patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, b"")):
            with self.assertRaises(RuntimeError):
                value.unit_status("failed.service")

    def test_native_package_commands_list_needrestart_instead_of_restarting_services(self):
        with patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"")) as run:
            m.command(["/usr/bin/apt-get", "update", "--error-on=any"], timeout=None)
        self.assertEqual(run.call_args.kwargs["env"]["NEEDRESTART_MODE"], "l")
        self.assertEqual(run.call_args.kwargs["env"]["DEBIAN_FRONTEND"], "noninteractive")
        self.assertIsNone(run.call_args.kwargs["timeout"])


class UnitStatusTests(unittest.TestCase):
    @staticmethod
    def properties(job=""):
        return {"LoadState": "loaded", "ActiveState": "active", "SubState": "running",
                "UnitFileState": "enabled", "MainPID": "7", "ControlPID": "0", "Job": job,
                "FragmentPath": "/usr/lib/systemd/system/fixture.service", "DropInPaths": "",
                "ControlGroup": "/system.slice/fixture.service", "NeedDaemonReload": "no"}

    @staticmethod
    def output(properties):
        return "".join(key + "=" + value + "\n" for key, value in properties.items()).encode()

    def test_actual_reader_normalizes_only_complete_exact_empty_job(self):
        for job in ("", "0"):
            properties = self.properties(job)
            with self.subTest(job=job), patch.object(
                    m.subprocess, "run", return_value=subprocess.CompletedProcess(
                        [], 0, self.output(properties))) as run:
                observed = m.Lifecycle.unit_status(None, "fixture.service")
            self.assertEqual(observed, {**properties, "Job": "0"})
            self.assertEqual(run.call_args.args[0][:3],
                             ["/usr/bin/systemctl", "show", "fixture.service"])
            self.assertEqual(observed["ActiveState"], "active")
            self.assertEqual(observed["MainPID"], "7")

    def test_actual_reader_requires_every_property_before_normalization(self):
        original = self.properties()
        for missing in original:
            properties = {key: value for key, value in original.items() if key != missing}
            with self.subTest(missing=missing), patch.object(
                    m.subprocess, "run", return_value=subprocess.CompletedProcess(
                        [], 0, self.output(properties))), self.assertRaisesRegex(
                            RuntimeError, "Incomplete native systemd status"):
                m.Lifecycle.unit_status(None, "fixture.service")

    def test_actual_nonservice_reader_requires_common_keys_without_fabricating_service_pids(self):
        common = {key: value for key, value in self.properties().items()
                  if key not in ("MainPID", "ControlPID", "ControlGroup")}
        for name in ("fixture.timer", "fixture.socket"):
            with self.subTest(unit=name), patch.object(
                    m.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, self.output(common))):
                observed = m.Lifecycle.unit_status(None, name)
                self.assertEqual(observed, {**common, "Job": "0"})
                self.assertNotIn("MainPID", observed)
            for missing in common:
                partial = {key: value for key, value in common.items() if key != missing}
                with self.subTest(unit=name, missing=missing), patch.object(
                        m.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, self.output(partial))), \
                        self.assertRaises(RuntimeError):
                    m.Lifecycle.unit_status(None, name)

    def test_actual_headless_idle_guard_rejects_preserved_queued_jobs(self):
        for job in ("1", "42", "4294967295"):
            properties = {**self.properties(job), "LoadState": "masked", "UnitFileState": "masked",
                          "ActiveState": "inactive", "SubState": "dead", "MainPID": "0",
                          "ControlPID": "0", "FragmentPath": "/dev/null", "ControlGroup": ""}
            with self.subTest(job=job), patch.object(m, "HEADLESS", ("fixture.service",)), \
                    patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess(
                        [], 0, self.output(properties))), \
                    patch.object(m, "command", return_value=b"multi-user.target\n") as command:
                self.assertEqual(m.Lifecycle.unit_status(None, "fixture.service")["Job"], job)
                with self.assertRaisesRegex(RuntimeError, "not inert/masked"):
                    m.Lifecycle.headless_audit(object.__new__(m.Lifecycle))
                command.assert_called_once_with(["/usr/bin/systemctl", "get-default"])

    def test_actual_reader_rejects_whitespace_malformed_and_ambiguous_jobs(self):
        for job in (" ", "\t", "\r", "\n", "\v", "\f", "\x85", "\u2028", "0 ", " 0",
                    "00", "01", "-1", "+0", "1.0", "unknown", "0 /job/1"):
            with self.subTest(job=repr(job)), patch.object(
                    m.subprocess, "run", return_value=subprocess.CompletedProcess(
                        [], 0, self.output(self.properties(job)))), self.assertRaises(RuntimeError):
                m.Lifecycle.unit_status(None, "fixture.service")
        for duplicate in ("", "0"):
            output = self.output(self.properties("42")) + ("Job=" + duplicate + "\n").encode()
            with self.subTest(duplicate=duplicate), patch.object(
                    m.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output)), \
                    self.assertRaisesRegex(RuntimeError, "Ambiguous native systemd status"):
                m.Lifecycle.unit_status(None, "fixture.service")


class EnvironmentFramingTests(unittest.TestCase):
    def test_native_shaped_interspersed_empty_records_preserve_all_named_entries(self):
        names = [b"ENVIRONMENT_META_CASE"] + [("ENV_META_%02d" % index).encode() for index in range(1, 9)]
        records = []
        for index, name in enumerate(names):
            if index < 8:
                records.append(b"")
            records.append(name + b"=" + b"v" * (21 if index == 0 else 26))
            records.append(b"")
        data = b"\0".join(records) + b"\0"
        self.assertEqual((len(data), len(records), records.count(b"")), (373, 26, 17))
        self.assertEqual(max(map(len, names)), 21)
        self.assertEqual(m.environment_names(io.BytesIO(data)), set(names))
        self.assertEqual(m.environment_names(io.BytesIO(b"\0" * 17)), set())

    def test_padding_cannot_hide_overrides_or_credential_names_or_read_their_values(self):
        prefix = b"\0" * 8 + b"ENV_META=opaque\0" + b"\0" * 9
        for name in (b"RKE2_CONFIG_FILE", b"RKE2_DISABLE", b"RKE2_TOKEN"):
            stream = io.BytesIO(prefix + name + b"=unread-sentinel\0")
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                m.environment_names(stream)
            self.assertEqual(stream.tell(), len(prefix) + len(name) + 1)

    def test_padding_does_not_relax_malformed_key_termination_or_size_guards(self):
        for record in (b"MISSING_EQUALS\0", b"BAD-KEY=opaque\0", b"=opaque\0",
                       b"A" * 257 + b"=opaque\0", b"ENV_META=unterminated", b"UNTERMINATED_KEY"):
            with self.subTest(record_type=record[:16]), self.assertRaises(RuntimeError):
                m.environment_names(io.BytesIO(b"\0" * 17 + record))
        with self.assertRaisesRegex(RuntimeError, "exceeds its bound"):
            m.environment_names(io.BytesIO(b"\0" * (1024 * 1024 + 1)))


def config_fixture(directory):
    value = object.__new__(m.Lifecycle)
    value.contract, value.policy = fixture()
    value.root = directory / "source"
    root = directory / "rke2"
    dropins = root / "config.yaml.d"
    proc = directory / "proc"
    fragment = (REPO / m.NGINX_MEMBER).read_bytes().replace(b"\r\n", b"\n")
    value.contract["source_hashes"]["bundle/" + m.NGINX_MEMBER] = m.sha(fragment)
    value.state = {"phase": "backup-verified", "completed": False, "deadline_epoch": None}
    value.save = Mock()
    value.backup_proof = Mock(return_value={})
    value.unit_status = Mock(return_value={**UnitStatusTests.properties(), "MainPID": "117", "Job": "0"})
    files = {
        value.root / "bundle" / m.NGINX_MEMBER: (fragment, 0o444),
        dropins / "90-helm-job-tolerations.yaml": (b"helm-job-tolerations: []\n", 0o600),
        dropins / "99-max-pods.yaml": (b"kubelet-arg:\n  - max-pods=250\n", 0o644),
        proc / "117" / "cmdline": (b"/usr/local/bin/rke2\0server\0", 0o444),
        proc / "117" / "environ": (b"PATH=/usr/bin\0", 0o400),
    }
    for path, (data, mode) in files.items():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
        path.chmod(mode if os.name == "posix" else 0o600)
    return value, root, dropins, proc


class ProtectedReadTests(unittest.TestCase):
    class SysctlStream(io.BytesIO):
        def __init__(self, value, fail_after=None):
            super().__init__(value)
            self.requests = []
            self.fail_after = fail_after

        def fileno(self):
            return 117

        def read(self, size=-1):
            self.requests.append(size)
            if size < 0 or size > 4096 or (
                    self.fail_after is not None and len(self.requests) > self.fail_after):
                raise OSError(errno.ENOMEM, "simulated request-size/sysctl failure")
            return super().read(size)

    @contextmanager
    def protected_stream(self, value, fail_after=None):
        stream = self.SysctlStream(value, fail_after)
        metadata = SimpleNamespace(st_dev=1, st_ino=117, st_size=0, st_mtime_ns=1, st_ctime_ns=1)
        with patch.object(m, "checked", return_value=metadata) as checked, \
                patch.object(m.os, "O_NOFOLLOW", 0x20000, create=True), \
                patch.object(m.os, "open", return_value=117) as opened, \
                patch.object(m.os, "fdopen", return_value=stream) as wrapped, \
                patch.object(m.os, "fstat", return_value=metadata):
            yield stream, checked, opened, wrapped

    def test_actual_protected_read_bounds_syscalls_for_native_sized_zero_stat_sysctl(self):
        data = b"00000000-0000-0000-0000-000000000000\n"
        with self.protected_stream(data) as (stream, checked, opened, wrapped):
            self.assertEqual(len(m.read(Path("synthetic-boot-id"))), 37)
            self.assertEqual(stream.requests, [4096, 4096])
            opened.assert_called_once_with(Path("synthetic-boot-id"), m.os.O_RDONLY | m.os.O_NOFOLLOW)
            wrapped.assert_called_once_with(117, "rb", buffering=0)
            self.assertEqual(checked.call_count, 2)

    def test_actual_protected_read_keeps_total_limit_and_requires_eof_not_stat_size(self):
        limit = 16 * 1024 * 1024
        for size in (limit, limit + 1):
            with self.subTest(size=size), self.protected_stream(b"x" * size) as (stream, _, _, _):
                if size == limit:
                    self.assertEqual(len(m.read(Path("synthetic-bounded-metadata"))), limit)
                    self.assertEqual(stream.requests[-1], 1)
                else:
                    with self.assertRaisesRegex(RuntimeError, "exceeds its bounded size"):
                        m.read(Path("synthetic-bounded-metadata"))
                self.assertLessEqual(max(stream.requests), 4096)

    def test_actual_protected_read_propagates_small_request_enomem_without_fallback(self):
        with self.protected_stream(b"x" * 4097, fail_after=1) as (stream, checked, _, _):
            with self.assertRaises(OSError) as error:
                m.read(Path("synthetic-failing-metadata"))
            self.assertEqual(error.exception.errno, errno.ENOMEM)
            self.assertEqual(stream.requests, [4096, 4096])
            self.assertEqual(checked.call_count, 1)


class StartupReaderTests(unittest.TestCase):
    def test_actual_typed_reader_requires_signature_complete_unique_structure(self):
        record = [[str(m.RKE2_EXECUTABLE), [str(m.RKE2_EXECUTABLE), "server"], False] + [0] * 7]
        with patch.object(m, "command", return_value=m.canonical({
                "type": "a(sasbttttuii)", "data": record})):
            self.assertEqual(m.typed_service_property("ExecStart", "a(sasbttttuii)"), record)
        for data in (b'{"type":"as","data":[]}', b'{"type":"a(sasbttttuii)"}',
                     b'{"type":"a(sasbttttuii)","data":[],"data":[]}',
                     b'{"type":"a(sasbttttuii)","data":[],"extra":0}'):
            with self.subTest(data=data), patch.object(m, "command", return_value=data), \
                    self.assertRaises(RuntimeError):
                m.typed_service_property("ExecStart", "a(sasbttttuii)")

    def test_names_only_file_reader_accepts_native_shape_and_refuses_keys_before_values(self):
        stream = io.BytesIO(b"PATH=/sbin\n")
        self.assertEqual(len(stream.getvalue()), 11)
        self.assertEqual(m.assignment_names(stream), ["PATH"])
        for name in (b"RKE2_CONFIG_FILE", b"RKE2_DISABLE", b"RKE2_TOKEN", b"OTHER_PASSWORD"):
            stream = io.BytesIO(name + b"=unread-sentinel\n")
            with self.subTest(name=name), self.assertRaises(RuntimeError) as error:
                m.assignment_names(stream)
            self.assertEqual(stream.tell(), len(name) + 1)
            self.assertNotIn("unread-sentinel", str(error.exception))
        for data in (b"PATH", b"PATH=/sbin\\\nRKE2_DISABLE=hidden\n", b'PATH="/sbin"\n',
                     b"PATH=x\0\n", b"PATH=x\nPATH=y\n", b"PATH =x\n"):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                m.assignment_names(io.BytesIO(data))

    def test_manager_names_only_json_reader_guards_before_values_and_rejects_framing(self):
        self.assertEqual(m.json_environment_names(io.BytesIO(
            b'{"type":"as","data":["LANG=opaque","PATH=opaque\\\\path\\u0022"]}\n')),
            {"LANG", "PATH"})
        for name in (b"RKE2_CONFIG_FILE", b"RKE2_DISABLE", b"RKE2_TOKEN"):
            prefix = b'{"type":"as","data":["' + name + b"="
            stream = io.BytesIO(prefix + b'unread-sentinel"]}')
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                m.json_environment_names(stream)
            self.assertEqual(stream.tell(), len(prefix))
        for data in (b'{"type":"a s","data":[]}', b'{"type":"as","data":["PATH"]}',
                     b'{"type":"as","data":["PATH=x]', b'{"type":"as","data":[]}x',
                     b'{"type":"as","data":["PATH=\\q"]}'):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                m.json_environment_names(io.BytesIO(data))

    def test_native_start_reader_uses_numeric_bus_timestamp_not_human_systemctl_timestamp(self):
        def reply(args):
            if args[0] == "/usr/bin/systemctl":
                return (b"ExecMainPID=303168\nExecMainStartTimestampMonotonic=1041016040916\n"
                        b"InvocationID=0a7b38930c524cc7a38d124b1e33620d\n")
            self.assertEqual(args[-1], "ExecMainStartTimestamp")
            return b"t 1794013158421719\n"

        with patch.object(m, "command", side_effect=reply):
            value = m.service_start_status()
            self.assertEqual(value["ExecMainStartTimestamp"], "1794013158421719")
        with patch.object(m, "command", side_effect=[
                b"ExecMainPID=303168\nExecMainPID=303168\nInvocationID=" + b"0" * 32 + b"\n"]), \
                self.assertRaises(RuntimeError):
            m.service_start_status()


@contextmanager
def startup_fixture(value, directory, proc):
    """Only project-local files; systemd replies are explicitly simulated."""
    executable, service = directory / "executable", directory / "units/rke2-server.service"
    envfiles = (directory / "default-env", directory / "sysconfig-env", directory / "service-env")
    manager, grub = directory / "manager", directory / "grub"
    files = {executable: (b"isolated executable source\n", 0o755),
             service: (b"isolated fixed service source\n", 0o644),
             envfiles[2]: (b"PATH=/sbin\n", 0o644),
             grub: (b"linux /boot/vmlinuz-7.0.0-44-generic root=isolated ro\n", 0o600),
             proc / "sys/kernel/random/boot_id": ((m.OLD_BOOT + "\n").encode(), 0o444),
             proc / "117/stat": (b"117 (rke2 server) " + b" ".join(
                 [b"S"] + [b"0"] * 18 + [b"104101604", b"0"]) + b"\n", 0o444)}
    for path, (data, mode) in files.items():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode if os.name == "posix" else 0o600)
    manager.mkdir(mode=0o700)
    cmdline = proc / "117/cmdline"
    cmdline.chmod(0o600)
    cmdline.write_bytes(str(executable).encode() + b"\0server\0")
    cmdline.chmod(0o444 if os.name == "posix" else 0o600)
    link = proc / "117/exe"
    if os.name == "posix":
        link.symlink_to(executable)
    else:
        link.write_bytes(b"explicitly simulated Windows process link\n")
    value.unit_status.return_value["FragmentPath"] = str(service)
    properties = {
        "ExecStart": [ [str(executable), [str(executable), "server"], False] + [0] * 7 ],
        "EnvironmentFiles": [[str(path), True] for path in envfiles],
        "Environment": [], "PassEnvironment": [], "UnsetEnvironment": []}
    start = {"ExecMainPID": "117", "ExecMainStartTimestampMonotonic": "1041016040916",
             "ExecMainStartTimestamp": str(time.time_ns() // 1000 + 1000),
             "InvocationID": "0a7b38930c524cc7a38d124b1e33620d"}
    with ExitStack() as stack:
        for name, item in (("RKE2_EXECUTABLE", executable), ("RKE2_SERVICE_FRAGMENT", service),
                           ("RKE2_EXECUTABLE_SHA", m.sha(files[executable][0])),
                           ("RKE2_SERVICE_FRAGMENT_SHA", m.sha(files[service][0])),
                           ("RKE2_ENVIRONMENT_FILES", envfiles), ("SYSTEMD_ROOTS", (manager,)),
                           ("SYSTEMD_UNIT_ROOTS", (service.parent,)), ("GRUB_CONFIG", grub)):
            stack.enter_context(patch.object(m, name, item))
        stack.enter_context(patch.object(m, "typed_service_property",
                                       side_effect=lambda name, signature: copy.deepcopy(properties[name])))
        stack.enter_context(patch.object(m, "service_start_status",
                                       side_effect=lambda: copy.deepcopy(start)))
        stack.enter_context(patch.object(m, "manager_environment_names", return_value={"LANG", "PATH"}))
        if os.name != "posix":
            stack.enter_context(patch.object(m.os, "sysconf", return_value=100, create=True))
            stack.enter_context(patch.object(m.os, "O_NOFOLLOW", 0, create=True))
        yield {"properties": properties, "start": start, "executable": executable,
               "service": service, "envfiles": envfiles, "manager": manager, "grub": grub, "link": link,
               "modes": {path.stat().st_ino: mode for path, (_, mode) in files.items()},
               "paths": {path.stat().st_ino: path for path in files}}


class ConfigurationTests(unittest.TestCase):
    """Actual lifecycle methods with explicitly simulated ownership/publication on local fixtures."""

    def setUp(self):
        parent = Path.cwd() / ".validation-scratch"
        parent.mkdir(mode=0o700, exist_ok=True)
        self.directory = parent / ("controller-config-" + uuid.uuid4().hex)
        self.directory.mkdir(mode=0o700)
        self.value, self.root, self.dropins, self.proc = config_fixture(self.directory)
        self.target = self.dropins / "90-disable-ingress-nginx.yaml"
        self.stack = ExitStack()
        for name, value in (("RKE2_CONFIG_ROOT", self.root), ("RKE2_CONFIG_DIR", self.dropins),
                            ("NGINX_TARGET", self.target), ("PROC", self.proc)):
            self.stack.enter_context(patch.object(m, name, value))
        self.startup = self.stack.enter_context(startup_fixture(self.value, self.directory, self.proc))
        original_metadata, original_lstat, original_stat = m.protected_metadata, os.lstat, os.stat
        original_fstat = os.fstat

        def metadata(meta):
            result = original_metadata(meta)
            result["uid"] = 0
            if meta.st_ino in self.startup["modes"]:
                result["mode"] = self.startup["modes"][meta.st_ino]
            return result

        def checked(path, mode, directory=False):
            self.assertTrue(path.is_relative_to(self.directory), "No native ownership access")
            meta = original_stat(path)
            return SimpleNamespace(**{name: getattr(meta, name) for name in (
                "st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink")},
                st_uid=0, st_mode=(stat.S_IFDIR if directory else stat.S_IFREG) | mode)

        def lstat(path, *args, **kwargs):
            meta = original_lstat(path, *args, **kwargs)
            if Path(path) == self.startup["link"]:
                return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=0)
            if meta.st_ino in self.startup["modes"]:
                return checked(Path(path), self.startup["modes"][meta.st_ino])
            return meta

        def actual_stat(path, *args, **kwargs):
            if kwargs.get("follow_symlinks") is False:
                return lstat(path, *args)
            return original_stat(self.startup["executable"] if Path(path) == self.startup["link"]
                                 else path, *args, **kwargs)

        self.stack.enter_context(patch.object(m, "checked", side_effect=checked))
        self.stack.enter_context(patch.object(m, "protected_metadata", side_effect=metadata))
        self.stack.enter_context(patch.object(m.os, "lstat", side_effect=lstat))
        self.stack.enter_context(patch.object(m.os, "stat", side_effect=actual_stat))
        self.stack.enter_context(patch.object(m.os, "readlink", return_value=str(self.startup["executable"])))
        if os.name != "posix":
            def fstat(fd):
                meta = original_fstat(fd)
                return original_stat(self.startup["paths"][meta.st_ino]) \
                    if meta.st_ino in self.startup["paths"] else meta

            self.stack.enter_context(patch.object(m.os, "fstat", side_effect=fstat))

        def read(path, mode=0o444):
            self.assertTrue(path.is_relative_to(self.directory), "Never read native config/proc paths")
            return path.read_bytes()

        def record(path, mode):
            meta = path.stat()
            data = read(path, mode)
            return ({"dev": meta.st_dev, "ino": meta.st_ino, "size": meta.st_size,
                     "mtime_ns": meta.st_mtime_ns, "ctime_ns": meta.st_ctime_ns,
                     "mode": mode, "sha256": m.sha(data)}, m.config_yaml(data))

        def publish(path, data, mode):
            self.assertEqual(self.value.state["phase"], "ingress-config-publication-intent")
            with path.open("xb") as stream:
                stream.write(data)
            meta = path.stat()
            return {"dev": meta.st_dev, "ino": meta.st_ino, "sha256": m.sha(data)}

        self.stack.enter_context(patch.object(m, "read", side_effect=read))
        self.stack.enter_context(patch.object(m, "config_record", side_effect=record))
        def names(path):
            self.assertTrue(path.is_relative_to(self.directory))
            with path.open("rb") as stream:
                return m.environment_names(stream)

        self.stack.enter_context(patch.object(m, "process_environment_names", side_effect=names))
        self.stack.enter_context(patch.object(m, "config_directory", side_effect=lambda path: {
            "dev": path.stat().st_dev, "ino": path.stat().st_ino, "mode": 0o700}))
        self.stack.enter_context(patch.object(m, "exclusive", side_effect=publish))

    def tearDown(self):
        self.stack.close()
        shutil.rmtree(self.directory)

    def publish(self):
        m.Lifecycle.publish_nginx_config(self.value)

    def test_actual_publication_preserves_dropin_only_layout_and_requires_fresh_recovery(self):
        before = m.Lifecycle.nginx_config_inventory(self.value)
        self.value.backup_proof.side_effect = RuntimeError("changed encrypted recovery")
        with self.assertRaises(RuntimeError):
            self.publish()
        self.assertFalse(self.target.exists())
        self.assertNotIn("nginx", self.value.state)
        self.value.backup_proof.side_effect = None
        self.publish()
        proof = m.Lifecycle.nginx_configuration_proof(self.value)
        self.assertEqual(proof["configuration"]["disabled"], [m.NGINX])
        self.assertEqual({key: value for key, value in proof["configuration"]["files"].items()
                          if key != self.target.name}, before["files"])
        self.assertFalse((self.root / "config.yaml").exists())
        self.assertEqual(self.target.read_bytes(), (REPO / m.NGINX_MEMBER).read_bytes().replace(b"\r\n", b"\n"))
        self.assertEqual(self.value.state["nginx"]["phase"], "published")

    def test_actual_publication_rejects_foreign_target_main_file_and_unknown_dropin(self):
        for path in (self.target, self.root / "config.yaml", self.dropins / "100-foreign.yaml"):
            path.write_bytes(b"disable+:\n  - rke2-ingress-nginx\n")
            before = path.stat().st_ino
            with self.subTest(path=path.name), self.assertRaises(RuntimeError):
                self.publish()
            self.assertEqual(path.stat().st_ino, before)
            self.assertNotIn("nginx", self.value.state)
            path.unlink()

    def test_actual_uncertain_publication_retains_intent_and_never_replays(self):
        def uncertain(path, data, mode):
            path.write_bytes(b"incomplete\n")
            raise OSError("simulated fsync failure")

        with patch.object(m, "exclusive", side_effect=uncertain), self.assertRaises(OSError):
            self.publish()
        self.assertEqual(self.value.state["phase"], "ingress-config-publication-intent")
        self.assertNotIn("publication", self.value.state["nginx"])
        inode = self.target.stat().st_ino
        with self.assertRaises(RuntimeError):
            self.publish()
        self.assertEqual(self.target.stat().st_ino, inode)
        self.assertEqual(self.target.read_bytes(), b"incomplete\n")

    def test_actual_precedence_rejects_later_replacement_and_ambiguous_yaml(self):
        self.publish()
        (self.dropins / "99-max-pods.yaml").write_bytes(b"disable: []\n")
        with self.assertRaisesRegex(RuntimeError, "Later replacing disable"):
            m.Lifecycle.nginx_config_inventory(self.value, owned=True)
        for data in (b"disable+: []\ndisable+: []\n", b"disable+: &a []\nother: *a\n",
                     b"disable+: scalar\n", b"disable: []\ndisable+: []\n"):
            (self.dropins / "99-max-pods.yaml").write_bytes(data)
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                m.Lifecycle.nginx_config_inventory(self.value, owned=True)

    def test_actual_proof_rejects_same_bytes_rewrites_of_owned_and_unrelated_config(self):
        self.publish()
        for path in (self.target, self.dropins / "90-helm-job-tolerations.yaml"):
            original = path.read_bytes()
            path.write_bytes(original)
            with self.subTest(path=path.name), self.assertRaises(RuntimeError):
                m.Lifecycle.nginx_configuration_proof(self.value)

    def test_actual_process_reader_rejects_cli_and_environment_overrides_without_values(self):
        argv, environment = self.proc / "117" / "cmdline", self.proc / "117" / "environ"
        safe_argv, safe_env = argv.read_bytes(), environment.read_bytes()
        proof = m.Lifecycle.nginx_execution_binding(self.value)
        self.assertTrue(proof["future_startup"]["definition"]["default_exec_start_pair"])
        self.assertIs(proof["original_argv_verified"], False)
        for option in (b"--config=/not-allowed", b"-c/not-allowed", b"--disable=not-allowed",
                       b"--config", b"-c", b"--disable"):
            argv.write_bytes(safe_argv + option + b"\0")
            with self.subTest(option=option), self.assertRaises(RuntimeError) as error:
                m.Lifecycle.nginx_execution_binding(self.value)
            self.assertNotIn("not-allowed", str(error.exception))
        argv.write_bytes(safe_argv)
        for name in (b"RKE2_CONFIG_FILE", b"RKE2_DISABLE"):
            environment.write_bytes(safe_env + name + b"=/not-allowed\0")
            with self.subTest(name=name), self.assertRaises(RuntimeError) as error:
                m.Lifecycle.nginx_execution_binding(self.value)
            self.assertNotIn("not-allowed", str(error.exception))
        environment.write_bytes(b"")
        self.assertTrue(m.Lifecycle.nginx_execution_binding(self.value)["observed_process"][
            "environment_override_and_credential_names_absent"])
        stream = io.BytesIO(b"RKE2_TOKEN=unread-sentinel\0")
        with self.assertRaises(RuntimeError):
            m.environment_names(stream)
        self.assertEqual(stream.tell(), len(b"RKE2_TOKEN="))

    def test_actual_native_single_title_zero_execution_record_is_only_future_startup_proof(self):
        path = self.proc / "117/cmdline"
        path.write_bytes(str(self.startup["executable"]).encode() + b" server\0")
        original = copy.deepcopy(self.value.state)
        proof = m.Lifecycle.nginx_execution_binding(self.value)
        self.assertEqual(proof["receipt_scope"], "planned-startup-and-default-configuration")
        self.assertIs(proof["original_argv_verified"], False)
        self.assertEqual(proof["observed_process"]["representation"], "rewritten-title")
        self.assertEqual(proof["observed_process"]["start_ticks"], 104101604)
        self.assertEqual(self.startup["properties"]["ExecStart"][0][3:], [0] * 7)
        self.assertEqual(self.value.state, original)
        self.startup["properties"]["ExecStart"][0][1].append("--config=unread-sentinel")
        with self.assertRaises(RuntimeError) as error:
            m.Lifecycle.nginx_execution_binding(self.value)
        self.assertNotIn("unread-sentinel", str(error.exception))

    def test_actual_future_definition_refuses_wrappers_extra_args_and_environment_routes(self):
        saved = copy.deepcopy(self.startup["properties"])
        variants = []
        for change in (
                lambda row: row.__setitem__(0, "/bin/sh"),
                lambda row: row[1].append("--disable=unread-sentinel"),
                lambda row: row.__setitem__(2, True),
                lambda row: row.__setitem__(7, "0"),
                lambda row: row.pop()):
            item = copy.deepcopy(saved)
            change(item["ExecStart"][0])
            variants.append(item)
        for name in ("Environment", "PassEnvironment", "UnsetEnvironment"):
            item = copy.deepcopy(saved)
            item[name] = ["RKE2_DISABLE=unread-sentinel"]
            variants.append(item)
        item = copy.deepcopy(saved)
        item["EnvironmentFiles"][0][1] = False
        variants.append(item)
        for index, item in enumerate(variants):
            self.startup["properties"].clear()
            self.startup["properties"].update(item)
            with self.subTest(index=index), self.assertRaises(RuntimeError):
                m.Lifecycle.nginx_execution_binding(self.value)

    def test_actual_startup_and_service_drift_before_publication_never_writes_fragment(self):
        native_binding = self.value.nginx_execution_binding
        calls = 0

        def drifting():
            nonlocal calls
            calls += 1
            if calls == 2:
                self.startup["envfiles"][2].write_bytes(b"PATH=/sbin\n")
                meta = self.startup["envfiles"][2].stat()
                os.utime(self.startup["envfiles"][2], ns=(meta.st_atime_ns, meta.st_mtime_ns + 1000000))
            return native_binding()

        self.value.nginx_execution_binding = drifting
        with self.assertRaisesRegex(RuntimeError, "before exclusive publication"):
            self.publish()
        self.assertFalse(self.target.exists())
        self.assertEqual(self.value.state["nginx"]["phase"], "publication-intent")

    def test_actual_owned_startup_refuses_same_content_envfile_rewrite_without_value_digest(self):
        self.publish()
        record = self.value.state["nginx"]["execution_before"]["future_startup"]["sources"][
            "environment_files"][str(self.startup["envfiles"][2])]
        self.assertNotIn("sha256", record)
        self.assertNotIn("names", record)
        self.assertEqual(record["assignments"], 1)
        self.assertEqual(record["key_lengths"], [4])
        self.startup["envfiles"][2].write_bytes(b"PATH=/sbin\n")
        meta = self.startup["envfiles"][2].stat()
        os.utime(self.startup["envfiles"][2], ns=(meta.st_atime_ns, meta.st_mtime_ns + 1000000))
        with self.assertRaisesRegex(RuntimeError, "never rebind"):
            m.Lifecycle.nginx_configuration_proof(self.value)

    def test_actual_future_sources_refuse_unit_shadow_global_defaults_and_kernel_injection(self):
        shadow = self.directory / "shadow"
        shadow.mkdir()
        (shadow / "rke2-server.service").write_bytes(b"foreign\n")
        with patch.object(m, "SYSTEMD_UNIT_ROOTS", (shadow, self.startup["service"].parent)), \
                self.assertRaisesRegex(RuntimeError, "unit precedence"):
            m.Lifecycle.nginx_execution_binding(self.value)
        configuration = self.startup["manager"] / "system.conf"
        configuration.write_bytes(b"[Manager]\nDefaultEnvironment=unread-sentinel\n")
        self.startup["modes"][configuration.stat().st_ino] = 0o644
        self.startup["paths"][configuration.stat().st_ino] = configuration
        with self.assertRaisesRegex(RuntimeError, "DefaultEnvironment"):
            m.Lifecycle.nginx_execution_binding(self.value)
        configuration.unlink()
        self.startup["grub"].write_bytes(b"linux /boot/vmlinuz-7.0.0-44-generic "
                                        b"systemd.setenv=RKE2_DISABLE=unread-sentinel\n")
        with self.assertRaisesRegex(RuntimeError, "kernel environment"):
            m.Lifecycle.nginx_execution_binding(self.value)

    def test_actual_process_identity_requires_pid_start_executable_and_idle_loaded_unit(self):
        start = copy.deepcopy(self.startup["start"])
        for field, value in (("ExecMainPID", "118"), ("ExecMainStartTimestampMonotonic", "1041016060916")):
            self.startup["start"][field] = value
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                m.Lifecycle.nginx_execution_binding(self.value)
            self.startup["start"].update(start)
        changed = {**start, "InvocationID": "1" * 32}
        with patch.object(m, "service_start_status", side_effect=(start, changed)), \
                self.assertRaisesRegex(RuntimeError, "changed during inspection"):
            m.Lifecycle.nginx_execution_binding(self.value)
        with patch.object(m.os, "readlink", return_value="/not-the-executable"), \
                self.assertRaisesRegex(RuntimeError, "Actual native executable"):
            m.Lifecycle.nginx_execution_binding(self.value)
        properties = copy.deepcopy(self.value.unit_status.return_value)
        for field, value in (("Job", "123"), ("NeedDaemonReload", "yes"), ("DropInPaths", "/foreign")):
            self.value.unit_status.return_value[field] = value
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                m.Lifecycle.nginx_execution_binding(self.value)
            self.value.unit_status.return_value.update(properties)

    def test_actual_tick_quantization_accepts_one_below_but_not_above_or_two_below(self):
        path = self.proc / "117/stat"
        original = path.read_bytes()
        expected = int(self.startup["start"]["ExecMainStartTimestampMonotonic"]) * 100 // 1000000
        self.assertEqual(expected, 104101604)
        path.write_bytes(original.replace(b"104101604", str(expected - 1).encode()))
        proof = m.Lifecycle.nginx_execution_binding(self.value)
        self.assertEqual(proof["observed_process"]["start_ticks"], expected - 1)
        self.assertEqual(proof["observed_process"]["start_monotonic_us"], 1041016040916)
        for ticks in (expected + 1, expected - 2):
            path.write_bytes(original.replace(b"104101604", str(ticks).encode()))
            with self.subTest(ticks=ticks), self.assertRaisesRegex(RuntimeError, "start identity differs"):
                m.Lifecycle.nginx_execution_binding(self.value)

    def test_actual_metadata_observer_requires_chart_controller_and_active_pod_absence(self):
        uid = "131bd160-7d63-4467-b0d0-9d6062d83902"
        responses = {resource: "" for resource in
                     ("helmcharts.helm.cattle.io", "daemonsets", "deployments", "pods")}
        responses["pods"] = "kube-system\thelm-install-rke2-ingress-nginx-old\t" + uid + "\tSucceeded"
        self.value.text_kube = Mock(side_effect=lambda *args: responses[args[1]])
        self.assertFalse(m.Lifecycle.nginx_absence_status(self.value)["remaining"])
        for resource in responses:
            old = responses[resource]
            responses[resource] = "kube-system\t" + m.NGINX + "-controller\t" + uid + "\tRunning"
            with self.subTest(resource=resource):
                self.assertTrue(m.Lifecycle.nginx_absence_status(self.value)["remaining"])
            responses[resource] = old
        for phase in ("Succeeded", "Failed"):
            responses["pods"] = "kube-system\t" + m.NGINX + "-old\t" + uid + "\t" + phase
            self.assertFalse(m.Lifecycle.nginx_absence_status(self.value)["remaining"])
        self.assertTrue(all("go-template=" in call.args[-1] for call in self.value.text_kube.call_args_list))
        responses["helmcharts.helm.cattle.io"] = "incomplete"
        with self.assertRaises(RuntimeError):
            m.Lifecycle.nginx_absence_status(self.value)

    def test_actual_postboot_pending_uninstall_blocks_canary_and_completion_without_mutation(self):
        self.publish()
        self.value.state.update(phase="reboot-intent", host_packages_complete=True)
        self.value.wait_postboot_api = Mock()
        self.value.identity = Mock(return_value=NEW_BOOT)
        self.value.headless_audit = Mock()
        self.value.nginx_absence_status = Mock(return_value={"remaining": [{"resource": "daemonsets"}]})
        self.value.canary = Mock()
        with patch.object(m.time, "monotonic", side_effect=(0, 301)), \
                patch.object(m.Path, "exists", return_value=False), \
                patch.object(m, "command") as command, self.assertRaisesRegex(RuntimeError, "uninstall still pending"):
            m.Lifecycle.postboot(self.value)
        self.value.canary.assert_not_called()
        command.assert_not_called()
        self.assertFalse(self.value.state["completed"])
        self.assertEqual(self.value.state["phase"], "reboot-intent")


class PreservedStorageObserverTests(unittest.TestCase):
    def setUp(self):
        fixtures = load("controller_existing_two_copy_fixtures", "test-node-maintenance-cold.py")
        self.existing = fixtures.Worker1Tests()
        self.existing.setUp()
        self.common, self.api = self.existing.c.m, self.existing.api
        self.raw_policy = copy.deepcopy(self.existing.policy)
        self.raw_policy.pop("_cold_profile")
        self.protected = self.existing.historical_guard()

    def storage_health(self, policy, pods=None):
        return {"quarantine": self.common.quarantine_state(
            policy, self.api.items("volumes.longhorn.io"), self.api.items("engines.longhorn.io"),
            self.api.items("replicas.longhorn.io"))}

    def lifecycle(self):
        value = MemoryLifecycle()
        value.policy, value.m = self.raw_policy, self.common
        value.contract["plan"]["quarantine"] = self.protected
        value.rows = self.api.items
        value.historical_health = lambda: {}
        value.native_workers = lambda: {}
        return value

    def test_actual_shared_two_copy_branch_is_selected_only_for_controller_health(self):
        value = self.lifecycle()
        with self.existing.api_reads(), \
                patch.object(self.common, "reviewed_plex_downtime",
                             return_value=value.contract["plan"]["reviewed_plex_downtime"]), \
                patch.object(self.common, "health", side_effect=self.storage_health) as health:
            with self.assertRaises(RuntimeError):
                self.storage_health(self.raw_policy)
            result = m.Lifecycle.health(value)
        self.assertEqual(result["storage"]["quarantine"], self.protected)
        self.assertEqual(len(self.protected), 2)
        for name in self.protected:
            copies = [r for r in self.api.items("replicas.longhorn.io") if r["spec"]["volumeName"] == name]
            engines = [e for e in self.api.items("engines.longhorn.io") if e["spec"]["volumeName"] == name]
            self.assertEqual(len(copies), 2)
            self.assertIs(engines[0]["spec"]["salvageRequested"], False)
        self.assertEqual(health.call_args.args[0]["_cold_profile"], "worker1")
        self.assertEqual(health.call_args.kwargs, {})
        self.assertNotIn("_cold_profile", self.raw_policy)
        self.assertTrue(value.contract["plan"]["controller_only"])
        self.assertEqual([n["name"] for n in value.contract["plan"]["nodes"]], [m.NODE])

    def test_actual_shared_missing_replaced_and_extra_copy_guards_remain_enforced(self):
        original = copy.deepcopy(self.api.resources)
        name = next(iter(self.protected))
        for change in ("missing", "replaced", "extra"):
            self.api.resources = copy.deepcopy(original)
            copies = [r for r in self.api.items("replicas.longhorn.io") if r["spec"]["volumeName"] == name]
            if change == "missing":
                self.api.resources["replicas.longhorn.io"].remove(copies[0])
            elif change == "replaced":
                copies[0]["metadata"]["uid"] = "replaced-physical-copy"
            else:
                extra = copy.deepcopy(copies[0])
                extra["metadata"].update(name="extra-copy", uid="extra-copy")
                self.api.resources["replicas.longhorn.io"].append(extra)
            value = self.lifecycle()
            with self.subTest(change=change), self.existing.api_reads(), \
                    patch.object(self.common, "reviewed_plex_downtime",
                                 return_value=value.contract["plan"]["reviewed_plex_downtime"]), \
                    patch.object(self.common, "health", side_effect=self.storage_health), \
                    self.assertRaises(RuntimeError):
                m.Lifecycle.health(value)

    def test_preinstall_shared_observer_planning_keeps_only_controller_target(self):
        observer = self.common.profile_policy(self.raw_policy, "worker1")
        inventory = {
            name: {"name": name, "os": "ubuntu", "os_version": "26.04", "architecture": "x86_64",
                   "kernel": "7.0.0-38-generic" if name == m.NODE else m.KERNEL,
                   "boot_id": boot, "pending_packages": [], "root_free_bytes": 10 * 1024**3,
                   "boot_free_bytes": 1024**3, "memory_available_bytes": 10 * 1024**3,
                   "kernel_metapackage_installed": True, "sunreclaim_bytes": 0,
                   "apt_metadata_epoch": m.time.time()}
            for name, boot in b.BOOTS.items()}
        versions = {"clientVersion": {"gitVersion": m.VERSION}, "serverVersion": {"gitVersion": m.VERSION}}
        review = fixture()[0]["plan"]["reviewed_plex_downtime"]
        with self.existing.api_reads(), \
                patch.object(self.common, "kube", return_value=json.dumps(versions)), \
                patch.object(self.common, "reviewed_plex_downtime", return_value=review), \
                patch.object(self.common, "health", side_effect=self.storage_health), \
                patch.object(self.common, "remote", side_effect=AssertionError("No ordinary SSH audit")):
            plan = self.common.build_plan(observer, "os", None, inventory, controller_only=True)
        self.assertTrue(plan["controller_only"])
        self.assertFalse(plan["worker2_only"])
        self.assertEqual([n["name"] for n in plan["nodes"]], [m.NODE])
        self.assertEqual(plan["quarantine"], self.protected)
        self.assertEqual(plan["reviewed_plex_downtime"], review)
        self.assertEqual(plan["blockers"], [])
        self.assertNotIn("_cold_profile", self.raw_policy)


class StagedPreflightImportTests(unittest.TestCase):
    def test_real_main_sibling_dependency_uses_loaded_stage_not_nonexistent_live_scope(self):
        parent = Path.cwd() / ".validation-scratch"
        parent.mkdir(mode=0o700, exist_ok=True)
        directory = parent / ("portable-preflight-" + uuid.uuid4().hex)
        directory.mkdir(mode=0o700)
        try:
            stage = directory / "installed"
            c, contract, files = preflight_stage_fixture(stage)
            missing_live = directory / "never-installed-live"
            before = {path.relative_to(stage): path.read_bytes() for path in stage.rglob("*") if path.is_file()}
            with patch.object(c, "ROOT", missing_live), \
                    patch.object(c, "os", SimpleNamespace(name="posix", geteuid=lambda: 0)), \
                    patch.object(c, "preflight_source_tree", return_value={"protocol-fixture": True}) as tree, \
                    inert_preflight_observations(c, stage, files) as observed:
                receipt = c.readonly_preflight(contract, files)
                self.assertTrue(all(call.args[0] == stage for call in tree.call_args_list))
            self.assertEqual(observed, ["fence", "full-health-fixture", "host", "boot", "nginx",
                                        "startup", "fence-rechecked"])
            self.assertFalse(receipt["lifecycle_constructed"])
            self.assertFalse(receipt["runtime_loaded"])
            self.assertFalse(missing_live.exists())
            self.assertFalse(list(stage.rglob("__pycache__")))
            self.assertEqual(before, {path.relative_to(stage): path.read_bytes()
                                      for path in stage.rglob("*") if path.is_file()})
        finally:
            for path in directory.rglob("*"):
                if path.is_file():
                    path.chmod(0o600)
            shutil.rmtree(directory)


@unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                     "Actual Linux-root systemd observation required; no native status mocks")
class NativeSystemdObservationTests(unittest.TestCase):
    def test_existing_ssh_empty_job_is_read_only_and_needs_no_lifecycle_construction(self):
        raw = subprocess.run(["/usr/bin/systemctl", "show", "ssh.service", "-p", "Job"],
                             capture_output=True, timeout=60)
        self.assertEqual(raw.returncode, 0, "Actual systemd/ssh.service observation unavailable")
        self.assertEqual(raw.stdout, b"Job=\n", "Existing ssh.service has no genuine empty native Job")
        observed = m.Lifecycle.unit_status(None, "ssh.service")
        self.assertEqual(observed["LoadState"], "loaded")
        self.assertEqual(observed["Job"], "0")
        timer = m.Lifecycle.unit_status(None, "systemd-tmpfiles-clean.timer")
        self.assertEqual(timer["LoadState"], "loaded")
        self.assertNotIn("MainPID", timer)


@unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                     "Actual isolated Linux-root ownership/inode/fsync acceptance required; no permission mocks")
class NativeFilesystemTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path.cwd() / ".validation-scratch"
        self.parent.mkdir(mode=0o700, exist_ok=True)
        self.directory = self.parent / ("controller-" + uuid.uuid4().hex)
        self.directory.mkdir(mode=0o700)

    def tearDown(self):
        shutil.rmtree(self.directory)

    def test_actual_protected_staged_preflight_imports_sibling_without_live_root_or_state_writes(self):
        stage = self.directory / "installed"
        c, contract, files = preflight_stage_fixture(stage)
        missing_live = self.directory / "never-installed-live"
        before = {path.relative_to(stage): (m.protected_metadata(path.lstat()), path.read_bytes())
                  for path in stage.rglob("*") if path.is_file()}
        with patch.object(c, "ROOT", missing_live), inert_preflight_observations(c, stage, files) as observed:
            receipt = c.readonly_preflight(contract, files)
            self.assertEqual(observed, ["fence", "full-health-fixture", "host", "boot", "nginx",
                                        "startup", "fence-rechecked"])
            with self.assertRaisesRegex(RuntimeError, "never the live scope"):
                c.readonly_preflight(contract, files, source_root=missing_live)
        self.assertFalse(receipt["attempt_accepted"])
        self.assertFalse(missing_live.exists())
        self.assertFalse(list(stage.rglob("__pycache__")))
        self.assertEqual(before, {path.relative_to(stage): (m.protected_metadata(path.lstat()), path.read_bytes())
                                 for path in stage.rglob("*") if path.is_file()})

    def test_actual_staged_sources_reject_wrong_host_modes_bytes_symlinks_and_import_inode_race(self):
        for change in ("mode", "bytes", "missing", "symlink", "inode-race"):
            stage = self.directory / change
            c, contract, files = preflight_stage_fixture(stage)
            host = stage / "bundle/.github/scripts/node-maintenance-host.py"
            compiler = c.compiled_source

            def compile_fixture(data, path, name):
                if name.endswith("_m") and change == "inode-race":
                    replacement = stage / "replacement-host"
                    replacement.write_bytes(host.read_bytes())
                    replacement.chmod(0o444)
                    os.replace(replacement, host)
                return compiler(data, path, name)

            if change == "mode":
                host.chmod(0o600)
            elif change == "bytes":
                host.chmod(0o600)
                host.write_bytes(host.read_bytes() + b"\n")
                host.chmod(0o444)
            elif change == "missing":
                host.unlink()
            elif change == "symlink":
                host.unlink()
                host.symlink_to(stage / "host.py")
            with patch.object(c, "ROOT", self.directory / "never-installed-live"), \
                    patch.object(c, "compiled_source", side_effect=compile_fixture) as compiled, \
                    inert_preflight_observations(c, stage, files) as observed, self.subTest(change=change):
                with self.assertRaises((RuntimeError, FileNotFoundError)):
                    c.readonly_preflight(contract, files, source_root=stage)
                self.assertEqual(observed, [])
                if change != "inode-race":
                    compiled.assert_not_called()
            self.assertFalse((self.directory / "never-installed-live").exists())

    def test_actual_immutable_transition_read_is_public0444_historical_and_fail_closed(self):
        for path_constant, binding, reader, value in (
                ("POST_RETENTION_WITNESS", m.POST_RETENTION_BINDING, m.transition_evidence, transition_witness_fixture()),
                ("INSTALL_REFUSAL_WITNESS", m.INSTALL_REFUSAL_BINDING,
                 m.install_refusal_evidence, refusal_witness_fixture())):
            witness = self.directory / (path_constant + ".json")
            raw = (json.dumps(value, sort_keys=True, indent=2).encode() if path_constant == "POST_RETENTION_WITNESS"
                   else m.canonical(value)) + b"\n"
            m.exclusive(witness, raw, 0o444)
            before = (m.protected_metadata(witness.lstat()), witness.read_bytes())
            with patch.object(m, path_constant, witness), self.subTest(witness=path_constant), \
                    patch.object(m.time, "time", side_effect=AssertionError("Historical epoch is not freshness")), \
                    patch.object(m, "command", side_effect=AssertionError("No native command")), \
                    patch.object(m, "exclusive", side_effect=AssertionError("No publication")):
                self.assertEqual(reader(binding), value)
                self.assertEqual(before, (m.protected_metadata(witness.lstat()), witness.read_bytes()))
                with patch.object(m, path_constant, self.directory / "missing.json"), self.assertRaises(FileNotFoundError):
                    reader(binding)
                self.directory.chmod(0o777)
                try:
                    with self.assertRaisesRegex(RuntimeError, "Unprotected .* witness ancestor"):
                        reader(binding)
                finally:
                    self.directory.chmod(0o700)
                for mode in (0o600, 0o644):
                    witness.chmod(mode)
                    with self.subTest(mode=mode), self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                        reader(binding)
                witness.chmod(0o444)
                link = self.directory / ("linked-" + witness.name)
                link.symlink_to(witness)
                with patch.object(m, path_constant, link), self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                    reader(binding)
                witness.chmod(0o600)
                witness.write_bytes(raw + b" ")
                witness.chmod(0o444)
                with self.assertRaisesRegex(RuntimeError, "witness bytes changed"):
                    reader(binding)

    def test_actual_six_witness_pair_has_protected_public_modes_and_never_uses_live_paths(self):
        pairs = continuity_fixture()[0]["engine_pairs"]
        values, binding, raws = six_retention_witness_fixture(pairs)
        paths = {phase: self.directory / ("six-" + phase + ".json") for phase in ("before", "after")}
        for phase in paths:
            m.exclusive(paths[phase], raws[phase], 0o444)
        with patch.object(m, "SIX_DORMANT_ENGINE_PAIRS", pairs), \
                patch.object(m, "SIX_RETENTION_BINDING", binding), \
                patch.object(m, "SIX_RETENTION_BEFORE_WITNESS", paths["before"]), \
                patch.object(m, "SIX_RETENTION_AFTER_WITNESS", paths["after"]), \
                patch.object(m.time, "time", side_effect=AssertionError("Historical capture is not freshness")), \
                patch.object(m, "command", side_effect=AssertionError("No native command")), \
                patch.object(m, "exclusive", side_effect=AssertionError("No publication")):
            self.assertEqual(m.six_retention_evidence(binding), (values["before"], values["after"]))
            self.directory.chmod(0o777)
            try:
                with self.assertRaisesRegex(RuntimeError, "Unprotected six-retention witness ancestor"):
                    m.six_retention_evidence(binding)
            finally:
                self.directory.chmod(0o700)
            for phase in paths:
                constant = "SIX_RETENTION_" + phase.upper() + "_WITNESS"
                path = paths[phase]
                with patch.object(m, constant, self.directory / "missing.json"), self.assertRaises(FileNotFoundError):
                    m.six_retention_evidence(binding)
                for mode in (0o600, 0o644):
                    path.chmod(mode)
                    with self.subTest(phase=phase, mode=mode), self.assertRaises(RuntimeError):
                        m.six_retention_evidence(binding)
                path.chmod(0o444)
                link = self.directory / ("linked-" + path.name)
                link.symlink_to(path)
                with patch.object(m, constant, link), self.assertRaises(RuntimeError):
                    m.six_retention_evidence(binding)
                path.chmod(0o600)
                path.write_bytes(raws[phase] + b" ")
                path.chmod(0o444)
                with self.assertRaisesRegex(RuntimeError, "witness bytes changed"):
                    m.six_retention_evidence(binding)
                path.chmod(0o600)
                path.write_bytes(raws[phase])
                path.chmod(0o444)

    @contextmanager
    def historical_fixture(self):
        """Real private current-source copies test the historical import protocol, not live health."""
        root = self.directory / ("historical-" + uuid.uuid4().hex)
        root.mkdir(mode=0o700)
        names = (
            ".github/scripts/node-maintenance.py", ".github/scripts/node-maintenance-host.py",
            ".github/scripts/node-maintenance-cold.py", ".github/scripts/node-maintenance-peer.py",
            "node-config/maintenance/policy.json", "apps/_shared/http-addon-owned/source.json")
        files = {name: (REPO / name).read_bytes().replace(b"\r\n", b"\n") for name in names}
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            m.exclusive(path, data, 0o600)
        client = root / "fixture-client-never-executed"
        m.exclusive(client, b"isolated client digest fixture; never executed\n", 0o755)
        client_sha = m.file_sha(client, 0o755)
        sources = {name: m.sha(data) for name, data in files.items()}
        plan = {"source_bindings": sources, "policy_sha256": sources["node-config/maintenance/policy.json"],
                "controller_client": {"sha256": client_sha}, "cluster_uid": m.CLUSTER_UID}
        m.exclusive(root / "plan.json", m.canonical(plan), 0o600)
        m.exclusive(root / "state.json", b'{"completed":false,"host_complete":false}\n', 0o600)

        def readonly_cluster_fixture(args, **kwargs):
            self.assertEqual(args, [str(client), "get", "namespace", "kube-system", "-o", "json"])
            self.assertEqual(kwargs, {"timeout": 120})
            return m.canonical({"metadata": {"uid": m.CLUSTER_UID}})

        with patch.object(m, "ORIGINAL", root), patch.object(m, "K", [str(client)]), \
                patch.object(m, "CLIENT", client_sha), \
                patch.object(m, "HISTORICAL_SOURCES", {name: sources[name] for name in m.HISTORICAL_SOURCES}), \
                patch.object(m, "HISTORICAL_APPROVAL", m.sha(m.canonical(plan))), \
                patch.object(m, "command", side_effect=readonly_cluster_fixture) as command:
            yield root, files, plan, command

    def test_actual_private_historical_loader_imports_and_rechecks_complete_sources_readonly(self):
        with self.historical_fixture() as (root, files, plan, command):
            before = {path.relative_to(root).as_posix(): (m.protected_metadata(path.lstat()), path.read_bytes())
                      for path in root.rglob("*") if path.is_file()}
            old, coordinator, original = m.historical_readonly()
            self.assertEqual(old.source_bindings(), plan["source_bindings"])
            self.assertEqual(old.m.HOST_BYTES, files[".github/scripts/node-maintenance-host.py"])
            self.assertEqual(coordinator.policy["_cold_profile"], "worker1")
            self.assertEqual(set(vars(coordinator.api)), {"get", "items"})
            self.assertFalse(original["completed"])
            self.assertFalse(hasattr(coordinator, "journal"))
            command.assert_called_once()
            after = {path.relative_to(root).as_posix(): (m.protected_metadata(path.lstat()), path.read_bytes())
                     for path in root.rglob("*") if path.is_file()}
            self.assertEqual(before, after)
            self.assertFalse(list(root.rglob("__pycache__")))

    def test_actual_historical_loader_refuses_wrong_source_modes_hashes_and_keeps_public_default(self):
        with self.historical_fixture() as (root, files, _, command):
            for name, data in files.items():
                path = root / name
                for mode in (0o444, 0o644):
                    path.chmod(mode)
                    with self.subTest(name=name, mode=mode), self.assertRaisesRegex(
                            RuntimeError, "ownership/type/mode changed"):
                        m.historical_readonly()
                    path.chmod(0o600)
                path.write_bytes(data + b"\n")
                with self.subTest(name=name, change="hash"), self.assertRaisesRegex(
                        RuntimeError, "source.*changed"):
                    m.historical_readonly()
                path.write_bytes(data)
            command.assert_not_called()
            public = root / "public-fixture.py"
            m.exclusive(public, b"fixture_only = True\n", 0o444)
            self.assertTrue(m.module(public, m.sha(public.read_bytes()), "public_mode_fixture").fixture_only)
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.read(public, 0o600)
            private = root / "private-fixture.py"
            m.exclusive(private, b"fixture_only = True\n", 0o600)
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.module(private, m.sha(private.read_bytes()), "private_without_explicit_mode")
            self.assertTrue(m.module(
                private, m.sha(private.read_bytes()), "explicit_private_mode", mode=0o600).fixture_only)

    def test_actual_historical_loader_refuses_foreign_owner_type_symlink_and_hardlink(self):
        with self.historical_fixture() as (root, files, _, command):
            source = root / ".github/scripts/node-maintenance-cold.py"
            data, owner = source.read_bytes(), source.stat()
            os.chown(source, 1, owner.st_gid)
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.historical_readonly()
            os.chown(source, owner.st_uid, owner.st_gid)
            alias = root / "fixture-source-alias"
            os.link(source, alias)
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.historical_readonly()
            alias.unlink()
            source.rename(alias)
            source.symlink_to(alias)
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.historical_readonly()
            source.unlink()
            source.mkdir(mode=0o700)
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.historical_readonly()
            source.rmdir()
            alias.rename(source)
            self.assertEqual(source.read_bytes(), data)
            command.assert_not_called()

    def test_actual_historical_loader_refuses_unprotected_source_ancestors(self):
        with self.historical_fixture() as (root, _, _, command):
            for relative in (".github/scripts", "node-config/maintenance", "apps/_shared/http-addon-owned"):
                directory = root / relative
                directory.chmod(0o777)
                with self.subTest(ancestor=relative), self.assertRaisesRegex(
                        RuntimeError, "Unprotected original observer ancestor"):
                    m.historical_readonly()
                directory.chmod(0o700)
            command.assert_not_called()

    def test_actual_historical_loader_refuses_inode_replacement_during_protected_read(self):
        with self.historical_fixture() as (root, _, _, command):
            source = root / ".github/scripts/node-maintenance-cold.py"
            replacement = root / "replacement-source.py"
            m.exclusive(replacement, source.read_bytes(), 0o600)
            original_open = os.open
            replaced = False

            def replacing_open(path, flags, *args, **kwargs):
                nonlocal replaced
                if Path(path) == source and not replaced:
                    replacement.replace(source)
                    replaced = True
                return original_open(path, flags, *args, **kwargs)

            with patch.object(m.os, "open", side_effect=replacing_open), \
                    self.assertRaisesRegex(RuntimeError, "Protected read inode changed"):
                m.historical_readonly()
            self.assertTrue(replaced)
            command.assert_not_called()

    def test_actual_boot_selection_accepts_private_images_and_rejects_0644(self):
        defaults, grub, boot = self.directory / "defaults", self.directory / "grub", self.directory / "boot"
        boot.mkdir(mode=0o700)
        m.exclusive(defaults, b"GRUB_DEFAULT=0\n", 0o600)
        m.exclusive(grub, (
            'set default="0"\n'
            "menuentry 'Ubuntu' {\n"
            "  linux /boot/vmlinuz-" + m.KERNEL + " root=UUID=isolated ro quiet\n"
            "  initrd /boot/initrd.img-" + m.KERNEL + "\n}\n").encode(), 0o600)
        images = [boot / (prefix + m.KERNEL) for prefix in ("vmlinuz-", "initrd.img-")]
        for image in images:
            m.exclusive(image, b"isolated boot-image fixture\n", 0o600)
        value = object.__new__(m.Lifecycle)
        value.bootstrap = b
        value.h = type("KernelPackages", (), {})()
        value.h.installed = Mock(return_value=True)
        fixtures = {"/etc/default/grub": defaults, "/boot/grub/grub.cfg": grub, "/boot": boot}

        def fixture_path(path):
            self.assertIn(path, fixtures, "Never access a live boot path")
            return fixtures[path]

        with patch.object(m, "Path", side_effect=fixture_path), \
                patch.object(m, "command", return_value=b"") as command:
            selection = m.Lifecycle.boot_selection(value)
            self.assertEqual(selection["kernel"], m.KERNEL)
            self.assertIs(selection["new_boot_verified"], False)
            value.h.installed.assert_called_once_with("linux-generic")
            command.assert_called_once_with(
                ["/usr/bin/grub-editenv", "/boot/grub/grubenv", "list"])
            for image in images:
                with self.subTest(image=image.name):
                    image.unlink()
                    m.exclusive(image, b"isolated boot-image fixture\n", 0o644)
                    with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                        m.Lifecycle.boot_selection(value)
                    image.unlink()
                    m.exclusive(image, b"isolated boot-image fixture\n", 0o600)

    def test_exclusive_publication_does_not_adopt_identical_existing_file(self):
        path = self.directory / "unit"
        value = m.exclusive(path, b"inert\n", 0o644)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertEqual(value["ino"], path.stat().st_ino)
        with self.assertRaises(FileExistsError):
            m.exclusive(path, b"inert\n", 0o644)

    def test_actual_nginx_config_publication_preserves_original_protected_files(self):
        value, root, dropins, proc = config_fixture(self.directory)
        with patch.object(m, "RKE2_CONFIG_ROOT", root), patch.object(m, "RKE2_CONFIG_DIR", dropins), \
                patch.object(m, "NGINX_TARGET", dropins / "90-disable-ingress-nginx.yaml"), \
                patch.object(m, "PROC", proc), startup_fixture(value, self.directory, proc):
            before = value.nginx_config_inventory()
            value.publish_nginx_config()
            proof = value.nginx_configuration_proof()
            self.assertEqual(proof["configuration"]["disabled"], [m.NGINX])
            self.assertEqual({key: record for key, record in proof["configuration"]["files"].items()
                              if key in m.EXISTING_CONFIG}, before["files"])
            self.assertEqual(stat.S_IMODE(m.NGINX_TARGET.stat().st_mode), 0o600)
            self.assertFalse((root / "config.yaml").exists())

    def test_actual_nginx_config_foreign_target_and_late_replacement_are_refused(self):
        value, root, dropins, proc = config_fixture(self.directory)
        target = dropins / "90-disable-ingress-nginx.yaml"
        with patch.object(m, "RKE2_CONFIG_ROOT", root), patch.object(m, "RKE2_CONFIG_DIR", dropins), \
                patch.object(m, "NGINX_TARGET", target), patch.object(m, "PROC", proc), \
                startup_fixture(value, self.directory, proc):
            m.exclusive(target, value.nginx_fragment(), 0o600)
            inode = target.stat().st_ino
            with self.assertRaises(RuntimeError):
                value.publish_nginx_config()
            self.assertEqual(target.stat().st_ino, inode)
            target.unlink()
            value.publish_nginx_config()
            path = dropins / "99-max-pods.yaml"
            path.write_bytes(b"disable: []\n")
            with self.assertRaisesRegex(RuntimeError, "Later replacing disable"):
                value.nginx_configuration_proof()

    def test_actual_native_startup_metadata_refuses_envfile_rewrite_and_symlink(self):
        value, root, dropins, proc = config_fixture(self.directory)
        with patch.object(m, "RKE2_CONFIG_ROOT", root), patch.object(m, "RKE2_CONFIG_DIR", dropins), \
                patch.object(m, "NGINX_TARGET", dropins / "90-disable-ingress-nginx.yaml"), \
                patch.object(m, "PROC", proc), startup_fixture(value, self.directory, proc) as inputs:
            value.publish_nginx_config()
            path = inputs["envfiles"][2]
            meta = path.stat()
            os.utime(path, ns=(meta.st_atime_ns, meta.st_mtime_ns + 1000000))
            with self.assertRaisesRegex(RuntimeError, "never rebind"):
                value.nginx_configuration_proof()
            path.unlink()
            path.symlink_to(inputs["service"])
            with self.assertRaisesRegex(RuntimeError, "ownership/type/mode changed"):
                m.assignment_file(path)

    def test_symlink_hardlink_and_nonprivate_state_are_refused(self):
        original = self.directory / "original"
        m.exclusive(original, b"{}\n", 0o600)
        alias = self.directory / "alias"
        alias.symlink_to(original)
        with self.assertRaises(RuntimeError):
            m.read(alias, 0o600)
        alias.unlink()
        os.link(original, alias)
        with self.assertRaises(RuntimeError):
            m.read(original, 0o600)
        alias.unlink()
        original.chmod(0o644)
        with self.assertRaises(RuntimeError):
            m.read(original, 0o600)

    def journal(self):
        value = object.__new__(m.Lifecycle)
        value.root, value.path = self.directory, self.directory / "state.json"
        value.locked, value.disk_sha, value.state_inode = True, None, None
        value.state = {"revision": 0, "started_epoch": 1, "last_epoch": 1, "phase": "initial"}
        return value

    def test_real_cas_replacement_blocks_foreign_write_even_identical_bytes(self):
        value = self.journal()
        value.save()
        foreign = self.directory / "foreign"
        m.exclusive(foreign, value.path.read_bytes(), 0o600)
        os.replace(foreign, value.path)
        with self.assertRaises(RuntimeError):
            value.save()

    def test_uncertain_pending_cas_and_clock_rollback_are_not_repaired(self):
        value = self.journal()
        m.exclusive(self.directory / "state.next.json", b"uncertain\n", 0o600)
        with self.assertRaises(RuntimeError):
            value.save()
        self.assertEqual((self.directory / "state.next.json").read_bytes(), b"uncertain\n")
        (self.directory / "state.next.json").unlink()
        value.state["last_epoch"] = 10**12
        with self.assertRaises(RuntimeError):
            value.save()

    def runtime_mutex(self):
        value = self.journal()
        value.locked = False
        value.contract, _ = fixture()
        value.contract_sha = "a" * 64
        value.register = lambda: value.phase("registered")
        return value

    def test_actual_mutex_replacement_never_writes_the_authoritative_journal(self):
        value = self.runtime_mutex()
        value.mutex("register")
        original = value.path.read_bytes()
        foreign = self.directory / "foreign-lock"
        m.exclusive(foreign, b"", 0o600)
        os.replace(foreign, self.directory / "lifecycle.lock")
        with self.assertRaises(RuntimeError):
            value.mutex("register")
        self.assertEqual(value.path.read_bytes(), original)

    def test_uncertain_initial_mutex_is_never_adopted(self):
        value = self.runtime_mutex()
        m.exclusive(self.directory / "lifecycle.lock", b"", 0o600)
        with self.assertRaises(RuntimeError):
            value.mutex("register")
        self.assertFalse(value.path.exists())

    @contextmanager
    def inert_predecessor(self):
        root = self.directory / ("predecessor-" + uuid.uuid4().hex)
        root.mkdir(mode=0o700)
        units = self.directory / ("units-" + uuid.uuid4().hex)
        units.mkdir(mode=0o700)
        source = b"isolated predecessor source; never executed\n"
        m.exclusive(root / "controller.py", source, 0o444)
        m.exclusive(root / "lifecycle.lock", b"", 0o600)
        lock_meta = (root / "lifecycle.lock").stat()
        state = PredecessorTests().state()
        state["source_sha256"] = m.sha(source)
        contract = {"synthetic": "inert predecessor"}
        state["contract_sha256"] = m.sha(m.canonical(contract))
        m.exclusive(root / "contract.json", m.canonical(contract), 0o444)
        state["mutex_inode"] = {"dev": lock_meta.st_dev, "ino": lock_meta.st_ino}
        m.exclusive(root / "state.json", m.canonical(state) + b"\n", 0o600)
        observer = SimpleNamespace(unit_status=lambda unit: {
            "LoadState": "not-found", "ActiveState": "inactive", "Job": "0", "MainPID": "0", "ControlPID": "0"})
        global_lock = []

        def reservation(absent=False):
            m.require(bool(global_lock) != absent, "Isolated global reservation ownership mismatch")

        observer.cluster_lock = reservation
        with patch.object(m, "PREDECESSOR", root), patch.object(m, "PREDECESSOR_SOURCE", m.sha(source)), \
                patch.object(m, "UNIT_PATH", units / m.UNIT):
            binding = m.observe_predecessor()
            yield root, binding, observer, global_lock

    def test_actual_native_flock_blocks_competing_retry_through_global_publication(self):
        contender = (
            "import fcntl,os,sys\n"
            "fd=os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW)\n"
            "try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
            "except BlockingIOError: sys.exit(23)\n"
            "os.close(fd)\n")
        with self.inert_predecessor() as (root, binding, observer, reservation):
            original = (root / "state.json").read_bytes()
            with m.predecessor_fence(binding, observer, publishing=True):
                for when in ("before-publication", "after-publication"):
                    if when == "after-publication":
                        reservation.append("successor-owned-UID")
                    result = subprocess.run([sys.executable, "-I", "-B", "-c", contender,
                                             str(root / "lifecycle.lock")], capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 23, when + ": genuine competing flock must fail")
            result = subprocess.run([sys.executable, "-I", "-B", "-c", contender,
                                     str(root / "lifecycle.lock")], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, "Flock released only after global reservation proof")
            self.assertEqual((root / "state.json").read_bytes(), original)
            self.assertEqual(m.observe_predecessor(), binding)

    def test_actual_native_predecessor_race_and_mutex_replacement_stop_publication(self):
        with self.inert_predecessor() as (root, binding, observer, reservation):
            original = (root / "state.json").read_bytes()
            with self.assertRaisesRegex(RuntimeError, "changed inside fence"):
                with m.predecessor_fence(binding, observer, publishing=True):
                    state = json.loads(original)
                    state["revision"] += 1
                    (root / "state.json").write_bytes(m.canonical(state))
                    reservation.append("owned")
            self.assertNotEqual((root / "state.json").read_bytes(), original, "No journal repair/adoption")
        with self.inert_predecessor() as (root, binding, observer, reservation):
            with self.assertRaises(RuntimeError):
                with m.predecessor_fence(binding, observer, publishing=True):
                    replacement = root / "replacement"
                    m.exclusive(replacement, b"", 0o600)
                    os.replace(replacement, root / "lifecycle.lock")
                    reservation.append("owned")

    def test_actual_native_state_change_during_flock_acquisition_never_reaches_body(self):
        with self.inert_predecessor() as (root, binding, observer, reservation):
            observe = m.observe_predecessor
            calls = []

            def raced_observation():
                if calls:
                    state = json.loads((root / "state.json").read_bytes())
                    state["revision"] += 1
                    (root / "state.json").write_bytes(m.canonical(state))
                calls.append(True)
                return observe()

            with patch.object(m, "observe_predecessor", side_effect=raced_observation), \
                    self.assertRaisesRegex(RuntimeError, "drift while acquiring"):
                with m.predecessor_fence(binding, observer, publishing=True):
                    self.fail("No publication after a predecessor race")
            self.assertFalse(reservation)


if __name__ == "__main__":
    unittest.main()
