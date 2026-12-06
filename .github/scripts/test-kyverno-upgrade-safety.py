"""Prevent a desired policy-engine upgrade from passing tests on the old engine."""

import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

spec = importlib.util.spec_from_file_location(
    "image_policy", Path(__file__).with_name("test-kyverno-image-policy.py"),
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
cel_spec = importlib.util.spec_from_file_location(
    "cel_tests", Path(__file__).with_name("test-kyverno-cel-native.py"),
)
cel = importlib.util.module_from_spec(cel_spec)
cel_spec.loader.exec_module(cel)


class EngineCompatibilityTests(unittest.TestCase):
    def test_accepts_the_actual_desired_engine(self):
        module.require_matching_engine(
            "3.9.2", {"name": "kyverno", "version": "3.9.2", "appVersion": "v1.19.2"}, "1.19.2",
        )

    def test_rejects_upgrades_tested_on_the_old_engine(self):
        for chart, app in (("3.9.3", "1.19.3"), ("3.10.0", "1.20.0")):
            with self.subTest(chart=chart), self.assertRaisesRegex(RuntimeError, "native tests use"):
                module.require_matching_engine(
                    chart, {"name": "kyverno", "version": chart, "appVersion": "v" + app}, "1.19.2",
                )

    def test_rejects_unexpected_chart_metadata(self):
        for name, version in (("different-chart", "3.9.2"), ("kyverno", "3.9.1")):
            with self.subTest(name=name, version=version), self.assertRaisesRegex(RuntimeError, "metadata"):
                module.require_matching_engine(
                    "3.9.2", {"name": name, "version": version, "appVersion": "v1.19.2"}, "1.19.2",
                )

    def test_matching_new_engine_cannot_remove_owned_legacy_policies(self):
        with self.assertRaisesRegex(RuntimeError, "removes legacy policy execution"):
            module.require_matching_engine(
                "3.10.0", {"name": "kyverno", "version": "3.10.0", "appVersion": "v1.20.0"}, "1.20.0",
            )

    def test_legacy_exceptions_alone_still_block_the_upgrade(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "kyverno-install"
            folder.mkdir()
            path = folder / "exception.yaml"
            path.write_text(yaml.safe_dump({
                "apiVersion": "kyverno.io/v2", "kind": "PolicyException",
                "metadata": {"name": "fixture"}, "spec": {},
            }), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "exception.yaml"):
                module.require_policy_api_compatibility("1.20.0", root)
            path.write_text(yaml.safe_dump({
                "apiVersion": "policies.kyverno.io/v1", "kind": "PolicyException",
                "metadata": {"name": "fixture"}, "spec": {},
            }), encoding="utf-8")
            module.require_policy_api_compatibility("1.20.0", root)


class HeldMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policies, cls.exceptions = cel.candidate.build()
        cls.suite = cel.fixtures(cls.policies, cls.exceptions)
        cls.mutations = cel.candidate.build_mutations()
        cls.mutation_cases = cel.mutation_fixtures(cls.mutations)

    def test_actions_preserve_every_source_rule(self):
        sources = cel.candidate.reviewed_sources()
        mapped = set()
        for policy in self.policies:
            labels = policy["metadata"]["labels"]
            name = labels["homelab.rishik.dev/legacy-policy"]
            rule = labels["homelab.rishik.dev/legacy-rule"]
            mapped.add((name, rule))
            expected = "Deny" if sources[name]["spec"]["validationFailureAction"] == "Enforce" else "Audit"
            self.assertEqual(policy["spec"]["validationActions"], [expected])
        self.assertEqual(mapped, {
            (source["metadata"]["name"], rule["name"])
            for source in sources.values() if source["kind"] == "ClusterPolicy"
            for rule in source["spec"]["rules"]
        })

    def test_false_and_missing_nonroot_remain_audit_failures(self):
        observed = set()
        for case in self.suite["cases"]:
            if not case["policy"].startswith("require-run-as-nonroot-"):
                continue
            self.assertEqual(case["expectedActions"], ["Audit"])
            self.assertEqual(case["legacyExpected"], case["expected"])
            if case["operation"] != "CREATE" or case["expected"] != "fail":
                continue
            for field in ("containers", "initContainers", "ephemeralContainers"):
                for container in cel.pod_spec(case["object"]).get(field, []):
                    context = container.get("securityContext", {})
                    if context.get("runAsNonRoot") is False:
                        observed.add((case["object"]["kind"], field, "false"))
                    elif "runAsNonRoot" not in context:
                        observed.add((case["object"]["kind"], field, "missing"))
        self.assertTrue({
            (kind, field, value) for kind in cel.KINDS
            for field in ("containers", "initContainers", "ephemeralContainers")
            for value in ("false", "missing")
        }.issubset(observed))

    def test_update_never_mutates_security_or_topology(self):
        sources = cel.candidate.reviewed_sources(cel.candidate.REVIEWED_MUTATIONS)
        create_only = set()
        for policy in self.mutations:
            labels = policy["metadata"]["labels"]
            source = sources[labels["homelab.rishik.dev/legacy-policy"]]
            if source["metadata"]["name"] == "mutate-ingress-annotations":
                continue
            create_only.add(policy["metadata"]["name"])
            for rule in policy["spec"]["matchConstraints"]["resourceRules"]:
                self.assertEqual(rule["operations"], ["CREATE"])
        updates = [case for case in self.mutation_cases
                   if case["policy"] in create_only and case["operation"] == "UPDATE"]
        self.assertTrue(updates)
        for case in updates:
            with self.subTest(case=case["id"]):
                self.assertEqual(case["expectedPatched"], case["object"])
                self.assertEqual(case["legacyExpectedPatched"], case["object"])
                self.assertFalse(case["legacyExpectedError"])
        transitions = [case for case in updates if ":legacy-" in case["id"]]
        self.assertTrue(transitions)
        for case in transitions:
            self.assertNotEqual(case["oldObject"], case["object"])
            self.assertEqual(case["oldObject"]["metadata"]["name"], case["object"]["metadata"]["name"])

    def test_explicit_false_preserves_custom_create_defaults(self):
        cases = [case for case in self.mutation_cases
                 if "-explicit-false-CREATE" in case["id"]]
        self.assertTrue(cases)
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(case["expectedPatched"], case["object"])
                self.assertEqual(case["legacyExpectedPatched"], case["object"])

    def test_unmapped_legacy_source_fails_closed(self):
        for kind in ("ClusterPolicy", "Policy", "CleanupPolicy", "PolicyException"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                folder = root / "kyverno-policies"
                folder.mkdir()
                (folder / "unmapped.yaml").write_text(yaml.safe_dump({
                    "apiVersion": "kyverno.io/v1", "kind": kind,
                    "metadata": {"name": "new-unmapped"}, "spec": {},
                }), encoding="utf-8")
                with patch.object(cel.candidate, "POLICIES", root):
                    with self.assertRaisesRegex(RuntimeError, "Unmapped legacy policy"):
                        cel.candidate.reviewed_sources()

    def test_preparation_receipt_never_claims_native_acceptance(self):
        with tempfile.TemporaryDirectory() as temporary, patch("builtins.print"):
            evidence = Path(temporary)
            cel.run(SimpleNamespace(evidence=evidence, sdk_version="1.19.2", fixtures_only=True))
            receipt = json.loads((evidence / "evidence.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["outcome"], "incomplete")
            self.assertFalse(receipt["production_activation"])
            self.assertFalse(receipt["intentional_mutation_order_repair"]
                             ["original_and_candidate_exact_objects_checked_separately"])
            self.assertNotIn("requests_passed", receipt)
            self.assertNotIn("engine_sha256", receipt)


if __name__ == "__main__":
    unittest.main()
