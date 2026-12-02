import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import unittest
from unittest.mock import Mock, patch
import uuid


spec = importlib.util.spec_from_file_location(
    "controller_bootstrap_tests", Path(__file__).with_name("controller-maintenance-bootstrap.py"))
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

fixture_spec = importlib.util.spec_from_file_location(
    "controller_bootstrap_lifecycle_fixtures", Path(__file__).with_name("test-controller-maintenance.py"))
lifecycle_fixtures = importlib.util.module_from_spec(fixture_spec)
fixture_spec.loader.exec_module(lifecycle_fixtures)


def fixture_sources():
    files = {name: b"# isolated source protocol fixture\n" for name in b.SOURCE_FILES}
    files[".github/scripts/controller-maintenance.py"] = (
        Path(__file__).with_name("controller-maintenance.py").read_bytes().replace(b"\r\n", b"\n"))
    files[".github/scripts/node-maintenance-host.py"] = (
        Path(__file__).with_name("node-maintenance-host.py").read_bytes().replace(b"\r\n", b"\n"))
    files["node-config/maintenance/policy.json"] = b.canonical({
        "ubuntu_lts": "26.04", "kernel": b.KERNEL, "maintenance_timing": "operation",
        "nodes": [{"name": b.NODE, "ssh": "rishik@192.168.1.10", "role": "server"}],
    }) + b"\n"
    files["apps/_shared/http-addon-owned/source.json"] = b'{"revision":"isolated-fixture"}\n'
    files["node-config/rke2/90-disable-ingress-nginx.yaml"] = b"disable+:\n  - rke2-ingress-nginx\n"
    return files


def fixture_contract(files):
    # Synthetic protocol metadata only; never an operational native acceptance.
    token = {"dev": 99, "ino": 100, "size": 109, "uid": 0, "mode": 0o600,
             "mtime_ns": 1_000_000_000, "ctime_ns": 1_000_000_000}
    hashes = b.installed_hashes(files)
    bindings = {name: {"uid": b.NODE_UIDS[name], "boot_id": boot, "source_version": b.VERSION}
                for name, boot in b.BOOTS.items()}
    plan = {
        "created_epoch": 2, "cluster_uid": b.CLUSTER_UID,
        "policy_sha256": b.sha(files["node-config/maintenance/policy.json"]),
        "runner_sha256": b.sha(files[".github/scripts/node-maintenance.py"]),
        "host_sha256": b.HOST_SHA, "action": "os", "release": None,
        "worker2_only": False, "controller_only": True,
        "outage_budget": {"maximum_seconds": None, "recovery_reserve_seconds": 0},
        "nodes": json.loads(files["node-config/maintenance/policy.json"])["nodes"],
        "bindings": {name: {"boot_id": row["boot_id"], "source_version": row["source_version"],
                            "kernel": "7.0.0-38-generic" if name == b.NODE else b.KERNEL,
                            "pending_packages": []} for name, row in bindings.items()},
        "kubectl": {"client": b.VERSION, "server": b.VERSION},
        "quarantine": {}, "blockers": [], "reviewed_csi_sockets": [],
        "reviewed_plex_downtime": [], "impact": "isolated source-only fixture",
    }
    return {
        "schema": "controller-maintenance-v6", "scope_id": b.SCOPE, "node": b.NODE,
        "old_boot_id": b.OLD_BOOT, "expected_kernel": b.KERNEL, "cluster_uid": b.CLUSTER_UID,
        "node_bindings": bindings, "plan": plan, "plan_sha256": b.sha(b.canonical(plan)),
        "source_hashes": hashes,
        "token_confirmation": {"method": "operator-private-decrypt-exact-source-match",
                               "confirmed": True, "source_stat": token, "confirmed_epoch": 2},
        "authorization": {"decision": "authorize_exact_witnessed_six_engine_continuity_if_needed",
                          "retirement_decision": "delete_kindle_data_and_backups", "scope_id": b.SCOPE},
        "native_acceptance": {"source_hashes_sha256": b.sha(b.canonical(hashes)),
                              "accepted": True, "platform": "linux-root", "zero_skips": True,
                              "receipt_sha256": "a" * 64},
        "historical_frozen_sha": {"original_state_sha256": "b" * 64,
                                  "restoration_state_sha256": "c" * 64},
        **lifecycle_fixtures.contract_fixture(),
    }


def changed_archive(data, member):
    output = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as original:
        with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for old in original:
                archive.addfile(old, original.extractfile(old))
            archive.addfile(member, io.BytesIO(b"x") if member.isfile() else None)
    return output.getvalue()


class SourcePackageGuards(unittest.TestCase):
    def setUp(self):
        self.files = fixture_sources()
        self.data = b.package_bytes(self.files)

    def test_reproducible_allowlisted_round_trip_and_alias_hashes(self):
        self.assertEqual(self.data, b.package_bytes(dict(reversed(list(self.files.items())))))
        files, manifest = b.unpack_sources(self.data, b.sha(self.data))
        self.assertEqual(files, self.files)
        self.assertEqual(set(manifest["source_hashes"]), set(b.SOURCE_FILES))
        self.assertEqual(manifest["installed_hashes"]["host.py"], b.HOST_SHA)
        self.assertEqual(len(manifest["installed_hashes"]), 22)

    def test_only_reviewed_additive_nginx_fragment_is_packaged(self):
        name = "node-config/rke2/90-disable-ingress-nginx.yaml"
        value = b"# approved host configuration\r\ndisable+:\r\n  - rke2-ingress-nginx\r\n"
        self.assertEqual(b.source_bytes(name, value), value.replace(b"\r\n", b"\n"))
        for value in (b"disable:\n  - rke2-ingress-nginx\n",
                      b"disable+:\n  - rke2-coredns\n",
                      b"disable+:\n  - rke2-ingress-nginx\nnode-label: []\n"):
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, "reviewed additive"):
                b.source_bytes(name, value)

    def test_staged_digest_mismatch_is_rejected_before_archive_parsing(self):
        with patch.object(b.tarfile, "open", side_effect=AssertionError("must not parse")):
            with self.assertRaisesRegex(RuntimeError, "digest mismatch"):
                b.unpack_sources(self.data, "0" * 64)

    def test_archive_traversal_unsupported_payload_duplicates_and_links_refused(self):
        for name, kind in (("../escape", tarfile.REGTYPE),
                           ("/absolute", tarfile.REGTYPE),
                           ("C:\\escape", tarfile.REGTYPE),
                           ("apps/plex/sealed-secret.yaml", tarfile.REGTYPE),
                           (b.SOURCE_FILES[0], tarfile.REGTYPE),
                           (b.SOURCE_FILES[0], tarfile.SYMTYPE),
                           (b.SOURCE_FILES[0], tarfile.LNKTYPE),
                           ("bundle", tarfile.DIRTYPE)):
            with self.subTest(name=name, kind=kind):
                member = tarfile.TarInfo(name)
                member.type, member.mode = kind, 0o444
                member.size = 1 if member.isfile() else 0
                member.linkname = "../foreign" if member.islnk() or member.issym() else ""
                data = changed_archive(self.data, member)
                with self.assertRaises(RuntimeError):
                    b.unpack_sources(data, b.sha(data))

    def test_trailing_hidden_archive_payload_is_refused(self):
        data = self.data + b"unsupported trailing payload"
        with self.assertRaisesRegex(RuntimeError, "trailing archive payload"):
            b.unpack_sources(data, b.sha(data))

    def test_source_allowlist_and_immutable_host_cannot_be_relaxed(self):
        files = {**self.files, "apps/plex/sealed-secret.yaml": b"never packaged"}
        with self.assertRaisesRegex(RuntimeError, "fixed allowlist"):
            b.source_manifest(files)
        files = {**self.files, ".github/scripts/node-maintenance-host.py": b"changed host"}
        with self.assertRaisesRegex(RuntimeError, "Immutable host"):
            b.source_manifest(files)

    def test_worker_manifest_exact_names_not_stale_mutable_digests(self):
        data = "".join("0" * 64 + "  " + name + "\n" for name in b.WORKER_FILES)
        data = data.replace("0" * 64 + "  .github/scripts/node-maintenance-host.py",
                            b.HOST_SHA + "  .github/scripts/node-maintenance-host.py")
        self.assertEqual(set(b.worker_allowlist(data.encode())), set(b.WORKER_FILES))
        for changed in (data + data.splitlines()[0] + "\n", data.replace(b.WORKER_FILES[0], "../unsafe"),
                        data.replace(b.WORKER_FILES[0], "apps/plex/sealed-secret.yaml")):
            with self.subTest(changed=changed[:80]), self.assertRaises(RuntimeError):
                b.worker_allowlist(changed.encode())

    def test_canonical_lf_and_credential_payload_refusal(self):
        name = ".github/scripts/controller-maintenance.py"
        self.assertEqual(b.source_bytes(name, b"# fixture\r\n"), b"# fixture\n")
        for value in (b'{"kind":"SealedSecret","spec":{"encryptedData":{"value":"fixture"}}}',
                      b'{"password":"fixture"}', b'{"kubeconfig":"fixture"}'):
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, "payload"):
                b.source_bytes("node-config/maintenance/policy.json", value)
        with self.assertRaisesRegex(RuntimeError, "Private-key"):
            b.source_bytes(name, b"-----BEGIN PRIVATE KEY-----\nfixture")
        with self.assertRaisesRegex(RuntimeError, "Credential literal"):
            b.source_bytes(name, b"password = 'not for source packaging'\n")

    def test_duplicate_json_fields_cannot_hide_credentials_or_override_binding(self):
        with self.assertRaisesRegex(RuntimeError, "Duplicate JSON"):
            b.json_value('{"schema":"one","schema":"two"}')

    def test_local_source_descriptor_read_preserves_windows_and_linux_path_binding(self):
        path = Path(__file__).with_name("node-maintenance-host.py")
        data, before = b.read_regular(path)
        self.assertEqual(data, path.read_bytes())
        self.assertEqual(b.file_binding(before), b.file_binding(path.lstat()))

    def test_source_only_launcher_checks_digest_and_inodes_before_compiling_stage(self):
        argv = b.stage_launcher("/var/lib/isolated-stage/bootstrap.py", "a" * 64)
        loader = argv[4]
        self.assertLess(loader.index("hashlib.sha256(data)"), loader.index("exec(compile(data"))
        self.assertLess(loader.index("binding(path.lstat())"), loader.index("exec(compile(data"))
        self.assertEqual(argv[:4], ["/usr/bin/python3", "-I", "-B", "-c"])
        self.assertNotIn("subprocess", loader)
        with self.assertRaises(RuntimeError):
            b.stage_launcher("/var/lib/isolated-stage/bootstrap.py", "not-a-digest")
        with self.assertRaises(RuntimeError):
            b.stage_launcher("/var/lib/../foreign/bootstrap.py", "a" * 64)

    def test_local_package_exclusive_output_preserves_existing_identical_inode(self):
        output = Path.cwd() / ("controller-source-package-isolated-" + uuid.uuid4().hex + ".tar")
        try:
            b.write_local_package(output, self.data)
            before = output.lstat()
            with self.assertRaises(FileExistsError):
                b.write_local_package(output, self.data)
            self.assertTrue(b.same_inode(before, output.lstat()))
            self.assertEqual(output.read_bytes(), self.data)
        finally:
            if output.exists():
                output.unlink()


class ContractAndTokenGuards(unittest.TestCase):
    def setUp(self):
        self.files = fixture_sources()
        self.contract = fixture_contract(self.files)

    def test_native_install_forwards_explicit_stage_root_and_stops_before_any_install_on_preflight_failure(self):
        data = b.package_bytes(self.files)
        stage = lifecycle_fixtures.REPO / ".validation-scratch" / "never-created-bootstrap-stage"
        preflight = Mock(side_effect=RuntimeError("fixture-preflight-stop"))
        argv = [
            "bootstrap.py", "install", "--package", "fixture-package.tar", "--package-sha256", b.sha(data),
            "--contract", "fixture-contract.json", "--contract-sha256", b.sha(b.canonical(self.contract)),
            "--bootstrap-sha256", b.sha(self.files[".github/scripts/controller-maintenance-bootstrap.py"]),
            "--source-root", str(stage)]
        with patch.object(b.sys, "argv", argv), \
                patch.object(b, "native_identity", return_value=self.contract["token_confirmation"]["source_stat"]), \
                patch.object(b, "private_directory"), \
                patch.object(b, "read_regular",
                             return_value=(self.files[".github/scripts/controller-maintenance-bootstrap.py"], None)), \
                patch.object(b, "protected_stage", side_effect=lambda path:
                             data if path.name == "fixture-package.tar" else b.canonical(self.contract)), \
                patch.object(b, "lifecycle_guards", return_value=Mock(readonly_preflight=preflight)), \
                patch.object(b, "install_files", side_effect=AssertionError("No source installation")) as install, \
                self.assertRaisesRegex(RuntimeError, "fixture-preflight-stop"):
            b.main()
        preflight.assert_called_once_with(self.contract, self.files, source_root=stage)
        install.assert_not_called()
        self.assertFalse(stage.exists())

    def test_current_complete_source_only_contract_and_operator_provenance(self):
        self.assertIs(b.validate_contract(self.contract, self.files, 3), self.contract)
        self.assertEqual(b.validate_token_confirmation(
            self.contract, self.contract["token_confirmation"]["source_stat"], 3)["method"],
            "operator-private-decrypt-exact-source-match")

    def test_actual_lifecycle_field_guards_are_constructor_free_and_do_not_read_native_state(self):
        with patch("os.open", side_effect=AssertionError("pure contract guards must not open paths")), \
                patch("subprocess.run", side_effect=AssertionError("pure guards must not run commands")), \
                patch.object(Path, "lstat", side_effect=AssertionError("pure guards must not stat paths")):
            self.assertIs(b.validate_contract(self.contract, self.files, 3), self.contract)

    def test_v6_storage_and_predecessor_fields_are_required_without_legacy_authority(self):
        for field in ("storage_continuity", "predecessor"):
            changed = copy.deepcopy(self.contract)
            del changed[field]
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "field set"):
                b.validate_contract(changed, self.files, 3)
        for schema in ("controller-maintenance-v1", "controller-maintenance-v2",
                       "controller-maintenance-v3", "controller-maintenance-v4", "controller-maintenance-v5"):
            changed = copy.deepcopy(self.contract)
            changed["schema"] = schema
            with self.subTest(schema=schema), self.assertRaisesRegex(RuntimeError, "Foreign controller scope"):
                b.validate_contract(changed, self.files, 3)
        for decision in ("authorize_controller_only_path", "authorize_exact_dormant_engine_boolean_states"):
            changed = copy.deepcopy(self.contract)
            changed["authorization"]["decision"] = decision
            with self.subTest(decision=decision), self.assertRaisesRegex(RuntimeError, "dormant engine states"):
                b.validate_contract(changed, self.files, 3)

    def test_exact_retirement_authority_cannot_be_missing_substituted_or_extended(self):
        authorities = []
        for decision in (None, "retain_kindle_data", "allow_missing_volumes"):
            authority = copy.deepcopy(self.contract["authorization"])
            if decision is None:
                del authority["retirement_decision"]
            else:
                authority["retirement_decision"] = decision
            authorities.append(authority)
        authorities.append({**self.contract["authorization"], "allow_missing_volumes": True})
        for authority in authorities:
            changed = copy.deepcopy(self.contract)
            changed["authorization"] = authority
            with self.subTest(authority=authority), self.assertRaisesRegex(RuntimeError, "retirement"):
                b.validate_contract(changed, self.files, 3)

    def test_actual_lifecycle_rejects_storage_exception_widening_and_predecessor_drift(self):
        changed = copy.deepcopy(self.contract)
        changed["storage_continuity"]["engine_pairs"].append(
            copy.deepcopy(changed["storage_continuity"]["engine_pairs"][0]))
        with self.assertRaisesRegex(RuntimeError, "Exactly the six witnessed dormant engines"):
            b.validate_contract(changed, self.files, 3)
        changed = copy.deepcopy(self.contract)
        pair = changed["storage_continuity"]["engine_pairs"][0]
        pair["false_spec_sha256"] = pair["true_spec_sha256"]
        with self.assertRaisesRegex(RuntimeError, "engine identity/boolean"):
            b.validate_contract(changed, self.files, 3)
        changed = copy.deepcopy(self.contract)
        changed["predecessor"]["scope_id"] = b.SCOPE
        with self.assertRaisesRegex(RuntimeError, "predecessor binding"):
            b.validate_contract(changed, self.files, 3)

    def test_actual_lifecycle_rejects_retirement_proof_drift_or_general_waiver(self):
        retirement = self.contract["storage_continuity"]["retirement"]
        replacements = []
        for field in retirement:
            changed = copy.deepcopy(retirement)
            changed[field] = "unapproved-retirement"
            replacements.append(changed)
        replacements.extend(({}, {**retirement, "allow_missing_volumes": True}))
        for proof in replacements:
            changed = copy.deepcopy(self.contract)
            changed["storage_continuity"]["retirement"] = proof
            with self.subTest(proof=proof), self.assertRaisesRegex(RuntimeError, "immutable Kindle retirement"):
                b.validate_contract(changed, self.files, 3)
        changed = copy.deepcopy(self.contract)
        del changed["storage_continuity"]["retirement"]
        with self.assertRaisesRegex(RuntimeError, "storage continuity/proof binding"):
            b.validate_contract(changed, self.files, 3)

    def test_actual_lifecycle_rejects_other_missing_volume_or_returned_kindle(self):
        historical = lifecycle_fixtures.continuity_fixture()[1]["storage"]
        retired = next(row for row in historical if row["name"] == lifecycle_fixtures.m.RETIRED_VOLUME)
        current = self.contract["storage_continuity"]["fresh_storage"]
        inventories = [current[:-1], [*current, retired], [*current[:-1], retired]]
        for rows in inventories:
            changed = copy.deepcopy(self.contract)
            changed["storage_continuity"]["fresh_storage"] = sorted(rows, key=lambda row: row["name"])
            with self.subTest(count=len(rows)), self.assertRaisesRegex(RuntimeError, "36-volume post-Kindle"):
                b.validate_contract(changed, self.files, 3)

    def test_mismatched_lifecycle_guard_source_is_refused_before_execution(self):
        changed = {**self.files, ".github/scripts/controller-maintenance.py":
                   b"raise AssertionError('unaccepted source must never execute')\n"}
        with self.assertRaisesRegex(RuntimeError, "contract-guard source binding"):
            b.lifecycle_guards(self.contract, changed)

    def test_each_current_token_stat_field_is_bound_without_content_or_hash(self):
        current = self.contract["token_confirmation"]["source_stat"]
        for key in b.STAT_FIELDS:
            changed = {**current, key: current[key] + 1}
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "metadata changed"):
                b.validate_token_confirmation(self.contract, changed, 3)
        self.contract["token_confirmation"]["source_stat"]["sha256"] = "d" * 64
        with self.assertRaisesRegex(RuntimeError, "stat-only"):
            b.validate_token_confirmation(self.contract, current, 3)

    def test_no_default_operator_confirmation_stale_future_or_mismatched_optional_metadata(self):
        for field, value in (("confirmed", False), ("confirmed_epoch", 0), ("confirmed_epoch", 4),
                             ("method", "agent-read-token")):
            changed = copy.deepcopy(self.contract)
            changed["token_confirmation"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(RuntimeError):
                b.validate_contract(changed, self.files, 3)
        self.contract["token_metadata"] = {}
        with self.assertRaisesRegex(RuntimeError, "metadata changed"):
            b.validate_contract(self.contract, self.files, 3)

    def test_foreign_boot_cluster_node_uid_source_and_missing_native_acceptance_rejected(self):
        cases = []
        for field, value in (("scope_id", "f" * 32), ("old_boot_id", str(uuid.uuid4())),
                             ("cluster_uid", str(uuid.uuid4())), ("expected_kernel", "other")):
            changed = copy.deepcopy(self.contract)
            changed[field] = value
            cases.append(changed)
        for path, field, value in (("native_acceptance", "accepted", False),
                                   ("native_acceptance", "zero_skips", False),
                                   ("source_hashes", "controller.py", "0" * 64)):
            changed = copy.deepcopy(self.contract)
            changed[path][field] = value
            cases.append(changed)
        changed = copy.deepcopy(self.contract)
        changed["node_bindings"][b.NODE]["uid"] = str(uuid.uuid4())
        cases.append(changed)
        for changed in cases:
            with self.subTest(changed=changed["scope_id"]), self.assertRaises(RuntimeError):
                b.validate_contract(changed, self.files, 3)

    def test_historical_scopes_cannot_be_reissued_as_new_source_installations(self):
        for scope in ("87b8f32c4034445ca93c8bf3b97069cc", "827d37baf8b54f73a6ca2fdaf3045f06",
                      "edfb9a07e0894cb7b910071a31041579"):
            changed = copy.deepcopy(self.contract)
            changed["scope_id"] = scope
            changed["authorization"]["scope_id"] = scope
            with self.subTest(scope=scope), self.assertRaisesRegex(RuntimeError, "Foreign controller scope"):
                b.validate_contract(changed, self.files, 3)

    def test_worker_targets_rke2_upgrades_plan_drift_and_unknown_private_payload_rejected(self):
        for field, value in (("action", "rke2"), ("nodes", [{"name": "rishik-worker1", "role": "agent"}]),
                             ("controller_only", False), ("blockers", ["held"])):
            changed = copy.deepcopy(self.contract)
            changed["plan"][field] = value
            changed["plan_sha256"] = b.sha(b.canonical(changed["plan"]))
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                b.validate_contract(changed, self.files, 3)
        changed = copy.deepcopy(self.contract)
        changed["plan"]["quarantine"] = {"credential": {"password": "fixture"}}
        changed["plan_sha256"] = b.sha(b.canonical(changed["plan"]))
        with self.assertRaisesRegex(RuntimeError, "Credential"):
            b.validate_contract(changed, self.files, 3)
        self.contract["unreviewed_command"] = "reboot"
        with self.assertRaisesRegex(RuntimeError, "field set"):
            b.validate_contract(self.contract, self.files, 3)


GRUB = """
if [ "${next_entry}" ] ; then
  set default="${next_entry}"
  set next_entry=
  save_env next_entry
else
  set default="0"
fi
function unrelated {
  linux /boot/vmlinuz-unrelated
}
menuentry 'Ubuntu' {
  linux /boot/vmlinuz-7.0.0-44-generic root=UUID=isolated ro quiet
  initrd /boot/initrd.img-7.0.0-44-generic
}
submenu 'Advanced options' {
  menuentry 'Old' {
    linux /boot/vmlinuz-7.0.0-38-generic ro
    initrd /boot/initrd.img-7.0.0-38-generic
  }
}
"""


class BootSelectionGuards(unittest.TestCase):
    def test_actual_first_top_level_kernel_not_unrelated_linux_or_symlinks(self):
        result = b.boot_selection("GRUB_DEFAULT=0\n", GRUB, "# GRUB Environment Block\n" + "#" * 64)
        self.assertEqual(result["kernel"], b.KERNEL)
        self.assertIs(result["new_boot_verified"], False)
        self.assertNotIn("arguments", result)
        self.assertNotIn("root=UUID", json.dumps(result))

    def test_custom_chainloader_submenu_wrong_first_kernel_and_initrd_fail(self):
        for grub in (
            GRUB.replace("menuentry 'Ubuntu' {", "submenu 'Custom first' {"),
            GRUB.replace("linux /boot/vmlinuz-7.0.0-44-generic", "chainloader /foreign"),
            GRUB.replace("linux /boot/vmlinuz-7.0.0-44-generic", "linux /boot/vmlinuz-7.0.0-38-generic"),
            GRUB.replace("initrd /boot/initrd.img-7.0.0-44-generic", "initrd /boot/initrd.img-other"),
            "linux /boot/vmlinuz-7.0.0-44-generic\n" + GRUB,
            GRUB.replace("  linux /boot/vmlinuz-7.0.0-44-generic",
                         "  if false; then\n  linux /boot/vmlinuz-7.0.0-44-generic").replace(
                             "  initrd /boot/initrd.img-7.0.0-44-generic",
                             "  fi\n  initrd /boot/initrd.img-7.0.0-44-generic"),
        ):
            with self.subTest(grub=grub[:60]), self.assertRaises(RuntimeError):
                b.boot_selection("GRUB_DEFAULT=0", grub, "")

    def test_saved_one_shot_and_unreviewed_generated_default_fail(self):
        for defaults, env, grub in (("GRUB_DEFAULT=saved", "", GRUB),
                                    ("GRUB_DEFAULT=0\nGRUB_DEFAULT=1", "", GRUB),
                                    ("GRUB_DEFAULT=0", "next_entry=1", GRUB),
                                    ("GRUB_DEFAULT=0", "saved_entry=0", GRUB),
                                    ("GRUB_DEFAULT=0", "", GRUB.replace('set default="0"', 'set default="1"'))):
            with self.subTest(defaults=defaults, env=env), self.assertRaises(RuntimeError):
                b.boot_selection(defaults, grub, env)

    def test_confinement_disabling_and_dynamic_kernel_arguments_fail(self):
        for argument in ("apparmor=0", "apparmor=off", "audit=0", "mitigations=off",
                         "security=none", "lsm=none", "init=/bin/sh", "${extra_args}", "nosmap"):
            with self.subTest(argument=argument), self.assertRaises(RuntimeError):
                b.boot_selection("GRUB_DEFAULT=0", GRUB.replace("ro quiet", "ro " + argument), "")


@unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                     "Genuine isolated Linux-root installation safeguards")
class NativeSourceInstallGuards(unittest.TestCase):
    def setUp(self):
        self.directory = Path.cwd() / ("controller-source-isolated-" + uuid.uuid4().hex)
        self.directory.mkdir(mode=0o700)
        self.root = self.directory / "private" / b.SCOPE
        self.public = self.directory / "public" / b.SCOPE
        self.files = fixture_sources()
        self.contract = fixture_contract(self.files)
        self.package_sha = b.sha(b.package_bytes(self.files))
        self.contract_sha = b.sha(b.canonical(self.contract))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.directory)

    def install(self):
        return b.install_files(self.root, self.files, self.contract, self.package_sha, self.public)

    def validate(self):
        return b.validate_install(self.root, self.contract_sha, 3,
                                  self.contract["token_confirmation"]["source_stat"], public=self.public)

    def test_native_inert_full_source_install_and_validation(self):
        self.install()
        result = self.validate()
        self.assertIs(result["complete"], True)
        self.assertIs(result["lifecycle_started"], False)
        self.assertEqual({path.name for path in self.public.iterdir()}, set())
        self.assertFalse((self.root / "boot.service").exists())

    def test_same_content_install_is_never_replayed_or_overwritten(self):
        self.install()
        inode = (self.root / "contract.json").lstat().st_ino
        with self.assertRaises(FileExistsError):
            self.install()
        self.assertEqual((self.root / "contract.json").lstat().st_ino, inode)
        self.validate()

    def test_identical_foreign_file_inode_and_bundle_extras_fail(self):
        self.install()
        source = self.root / "controller.py"
        replacement = self.root / "foreign.py"
        replacement.write_bytes(source.read_bytes())
        replacement.chmod(0o444)
        os.replace(replacement, source)
        with self.assertRaisesRegex(RuntimeError, "Foreign installed file"):
            self.validate()

    def test_source_symlink_and_unprotected_parent_fail_without_adoption(self):
        self.root.parent.mkdir(mode=0o700)
        foreign = self.directory / "foreign"
        foreign.mkdir(mode=0o700)
        self.root.symlink_to(foreign, target_is_directory=True)
        with self.assertRaises(FileExistsError):
            self.install()
        self.assertEqual(list(foreign.iterdir()), [])
        self.root.unlink()
        self.root.parent.chmod(0o755)
        with self.assertRaisesRegex(RuntimeError, "ownership/mode"):
            self.install()
        self.assertFalse(self.root.exists())

    def test_foreign_replacement_during_write_stops_with_truthful_residue(self):
        real = b.read_regular
        replaced = False

        def replace(path, *args, **kwargs):
            nonlocal replaced
            if Path(path).name == "controller.py" and not replaced:
                replaced = True
                foreign = self.root / "foreign.py"
                foreign.write_bytes(Path(path).read_bytes())
                foreign.chmod(0o444)
                os.replace(foreign, path)
            return real(path, *args, **kwargs)

        with patch.object(b, "read_regular", side_effect=replace):
            with self.assertRaisesRegex(RuntimeError, "Installed file changed"):
                self.install()
        self.assertTrue((self.root / "source-install-intent.json").exists())
        self.assertFalse((self.root / "source-install-receipt.json").exists())
        with self.assertRaises(FileExistsError):
            self.install()

    def test_preexisting_public_scope_is_never_adopted_or_removed(self):
        self.public.parent.mkdir(mode=0o755)
        self.public.parent.chmod(0o755)
        self.public.mkdir(mode=0o755)
        self.public.chmod(0o755)
        marker = self.public / "foreign-receipt"
        marker.write_bytes(b"isolated foreign state")
        with self.assertRaises(FileExistsError):
            self.install()
        self.assertEqual(marker.read_bytes(), b"isolated foreign state")
        self.assertTrue((self.root / "source-install-intent.json").exists())
        self.assertFalse((self.root / "source-install-receipt.json").exists())

    def test_native_read_refuses_symlinks_hardlinks_and_private_stage_ancestors(self):
        source = self.directory / "source"
        source.write_bytes(b"isolated fixture")
        source.chmod(0o444)
        link = self.directory / "link"
        link.symlink_to(source)
        with self.assertRaisesRegex(RuntimeError, "Symlink"):
            b.read_regular(link, {0o444})
        link.unlink()
        os.link(source, link)
        with self.assertRaisesRegex(RuntimeError, "hardlink"):
            b.read_regular(source, {0o444})

    def test_extra_bundle_member_and_replaced_public_inode_are_refused(self):
        self.install()
        extra = self.root / "bundle" / "extra"
        extra.write_bytes(b"isolated unsupported source")
        with self.assertRaisesRegex(RuntimeError, "extra source bundle"):
            self.validate()
        extra.unlink()
        foreign = self.public.parent / "foreign"
        foreign.mkdir(mode=0o755)
        foreign.chmod(0o755)
        self.public.rmdir()
        os.rename(foreign, self.public)
        with self.assertRaisesRegex(RuntimeError, "Foreign public"):
            self.validate()

    def test_token_metadata_is_stat_only_no_open(self):
        token = self.directory / "isolated-token-metadata"
        token.write_bytes(b"not a real token")
        token.chmod(0o600)
        with patch.object(b.os, "open", side_effect=AssertionError("token content must never open")):
            meta = b.token_metadata(token)
        self.assertEqual(meta["size"], len(b"not a real token"))
        self.assertEqual(set(meta), b.STAT_FIELDS)

    def test_restrictive_umask_does_not_create_unusable_public_metadata_scope(self):
        previous = os.umask(0o077)
        try:
            self.install()
        finally:
            os.umask(previous)
        self.validate()


if __name__ == "__main__":
    unittest.main()
