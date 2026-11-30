"""Local source simulations; native filesystem cases never mock POSIX ownership."""

import copy
from contextlib import ExitStack, contextmanager
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
from types import SimpleNamespace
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
        "schema": "controller-maintenance-v1", "scope_id": m.SCOPE, "node": m.NODE,
        "old_boot_id": m.OLD_BOOT, "expected_kernel": m.KERNEL, "cluster_uid": b.CLUSTER_UID,
        "node_bindings": {
            name: {"uid": b.NODE_UIDS[name], "boot_id": boot, "source_version": m.VERSION}
            for name, boot in b.BOOTS.items()},
        "plan": plan, "plan_sha256": m.sha(m.canonical(plan)), "source_hashes": sources,
        "authorization": {"decision": "authorize_controller_only_path", "scope_id": m.SCOPE},
        "native_acceptance": {"source_hashes_sha256": m.sha(m.canonical(sources)),
                              "accepted": True, "platform": "linux-root", "zero_skips": True,
                              "receipt_sha256": "2" * 64},
        "historical_frozen_sha": {"original_state_sha256": "3" * 64,
                                  "restoration_state_sha256": "4" * 64},
        "token_confirmation": {"method": "operator-private-decrypt-exact-source-match", "confirmed": True,
                               "source_stat": token, "confirmed_epoch": NOW - 3},
        "token_metadata": copy.deepcopy(token),
    }
    return contract, policy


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


if __name__ == "__main__":
    unittest.main()
