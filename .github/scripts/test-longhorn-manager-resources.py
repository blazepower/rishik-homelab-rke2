"""Keep Longhorn manager recovery separate from data-plane upgrades."""

from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
RELEASE = yaml.safe_load(
    (ROOT / "infrastructure/storage/longhorn/helmrelease-longhorn.yaml").read_text()
)
VALUES = RELEASE["spec"]["values"]


class LonghornManagerResourceTests(unittest.TestCase):
    def test_manager_has_bounded_cpu_and_memory_headroom(self):
        self.assertEqual(VALUES["longhornManager"]["resources"], {
            "requests": {"cpu": "250m", "memory": "512Mi"},
            "limits": {"cpu": "2000m", "memory": "2Gi"},
        })

    def test_recovery_keeps_current_chart_and_sequential_rollout(self):
        self.assertEqual(RELEASE["spec"]["chart"]["spec"]["version"], "1.12.1")
        self.assertEqual(VALUES["longhornManager"]["updateStrategy"], {
            "rollingUpdate": {"maxUnavailable": 1},
        })
        self.assertNotIn("defaultEngineImage", VALUES["defaultSettings"])

    def test_manager_hooks_csi_and_recurring_jobs_share_one_immutable_image(self):
        spec = RELEASE["spec"]
        self.assertEqual(spec["postRenderStrategy"], "combined")
        renderer = spec["postRenderers"][0]["kustomize"]
        image, = renderer["images"]
        self.assertEqual(image["name"], "docker.io/longhornio/longhorn-manager")
        self.assertEqual(image["newName"], "ghcr.io/blazepower/longhorn-manager-owned")
        self.assertRegex(image["digest"], r"^sha256:[a-f0-9]{64}$")
        ref = image["newName"] + "@" + image["digest"]
        targets = set()
        for patch in renderer["patches"]:
            ops = yaml.safe_load(patch["patch"])
            if not isinstance(ops, list):
                continue
            target = patch["target"]["name"]
            index = {"longhorn-manager": 14, "longhorn-driver-deployer": 4}[target]
            path = "/spec/template/spec/containers/0/command/"
            self.assertEqual(ops, [
                {"op": "test", "path": path + str(index - 1), "value": "--manager-image"},
                {"op": "test", "path": path + str(index),
                 "value": image["name"] + ":v" + spec["chart"]["spec"]["version"]},
                {"op": "replace", "path": path + str(index), "value": ref},
            ])
            targets.add(target)
        self.assertEqual(targets, {"longhorn-manager", "longhorn-driver-deployer"})

    def test_replica_and_control_plane_protections_are_preserved(self):
        self.assertEqual(VALUES["persistence"]["defaultClassReplicaCount"], 2)
        self.assertIs(VALUES["defaultSettings"]["replicaSoftAntiAffinity"], False)
        self.assertEqual(VALUES["defaultSettings"]["concurrentReplicaRebuildPerNodeLimit"], 1)
        patches = RELEASE["spec"]["postRenderers"][0]["kustomize"]["patches"]
        manager = next(p for p in patches if p["target"]["name"] == "longhorn-manager")
        affinity = yaml.safe_load(manager["patch"])["spec"]["template"]["spec"]["affinity"]
        terms = affinity["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
        self.assertEqual(terms["nodeSelectorTerms"], [{
            "matchExpressions": [{
                "key": "node-role.kubernetes.io/control-plane",
                "operator": "DoesNotExist",
            }],
        }])

    def test_manager_readiness_tolerates_bounded_control_plane_load(self):
        patches = RELEASE["spec"]["postRenderers"][0]["kustomize"]["patches"]
        manager = next(p for p in patches if p["target"]["name"] == "longhorn-manager")
        containers = yaml.safe_load(manager["patch"])["spec"]["template"]["spec"]["containers"]
        self.assertIn({
            "name": "longhorn-manager",
            "readinessProbe": {"timeoutSeconds": 5},
        }, containers)

    def test_unused_share_manager_is_neither_preloaded_nor_started_on_demand(self):
        patches = RELEASE["spec"]["postRenderers"][0]["kustomize"]["patches"]
        manager = next(p for p in patches if p["target"]["name"] == "longhorn-manager")
        containers = yaml.safe_load(manager["patch"])["spec"]["template"]["spec"]["containers"]
        self.assertIn({"name": "pre-pull-share-manager-image", "$patch": "delete"}, containers)
        storage = ROOT / "infrastructure/storage/longhorn"
        resources = yaml.safe_load((storage / "kustomization.yaml").read_text())["resources"]
        self.assertIn("disable-share-manager.yaml", resources)
        quota = yaml.safe_load((storage / "disable-share-manager.yaml").read_text())
        self.assertEqual(quota["kind"], "ResourceQuota")
        self.assertEqual(quota["metadata"]["namespace"], RELEASE["metadata"]["namespace"])
        self.assertEqual(quota["spec"]["hard"], {"count/sharemanagers.longhorn.io": "0"})

    def test_ci_runs_manager_regression_tests(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yaml").read_text())
        commands = [s.get("run", "") for s in workflow["jobs"]["yaml-lint"]["steps"]]
        self.assertIn("python3 .github/scripts/test-longhorn-manager-resources.py", commands)


if __name__ == "__main__":
    unittest.main()
