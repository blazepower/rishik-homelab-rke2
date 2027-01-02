#!/usr/bin/env python3
"""Regression tests for Renovate regex guardrails."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
RENOVATE_CONFIG = REPO_ROOT / "renovate.json"
SABNZBD_HELMRELEASE = REPO_ROOT / "apps" / "sabnzbd" / "helmrelease.yaml"


@dataclass(frozen=True)
class GuardTest:
    name: str
    package: str
    version: str
    should_reject: bool


def parse_renovate_regex(value: str) -> re.Pattern[str]:
    """Parse Renovate's /pattern/flags or !/pattern/flags regex string."""
    if value.startswith("!"):
        value = value[1:]
    if not value.startswith("/"):
        raise ValueError(f"not a Renovate regex: {value!r}")

    end = value.rfind("/")
    if end == 0:
        end = -1
    if end == -1:
        raise ValueError(f"unterminated Renovate regex: {value!r}")

    pattern = value[1:end]
    flags_text = value[end + 1 :]
    flags = re.IGNORECASE if "i" in flags_text else 0
    return re.compile(pattern, flags)


def package_matches(rule: dict, package: str) -> bool:
    package_names = rule.get("matchPackageNames")
    if not package_names:
        return True

    for matcher in package_names:
        if isinstance(matcher, str) and matcher.startswith("/"):
            if parse_renovate_regex(matcher).search(package):
                return True
        elif matcher == package:
            return True
    return False


def effective_allowed_versions(config: dict, package: str) -> str | None:
    """Model Renovate's ordered merge: later matching scalar values win."""
    effective = None
    for rule in config.get("packageRules", []):
        if package_matches(rule, package) and isinstance(rule.get("allowedVersions"), str):
            effective = rule["allowedVersions"]
    return effective


def version_is_rejected(allowed_versions: str | None, version: str) -> bool:
    if allowed_versions is None:
        return False
    if allowed_versions.startswith("!/"):
        return bool(parse_renovate_regex(allowed_versions).search(version))
    if allowed_versions.startswith("/"):
        return not bool(parse_renovate_regex(allowed_versions).search(version))
    raise ValueError(f"unsupported allowedVersions test constraint: {allowed_versions!r}")


def effective_option(
    config: dict,
    package: str,
    option: str,
    *,
    datasource: str = "docker",
    manager: str = "kubernetes",
    file_path: str | None = None,
) -> object:
    """Resolve options for the exact datasource/path matchers used below."""
    effective = config.get(option)
    for rule in config.get("packageRules", []):
        if not package_matches(rule, package):
            continue
        if datasource not in rule.get("matchDatasources", [datasource]):
            continue
        if manager not in rule.get("matchManagers", [manager]):
            continue
        if "matchFileNames" in rule and file_path not in rule["matchFileNames"]:
            continue
        if option in rule:
            effective = rule[option]
    return effective


def test_upgrade_coordination(config: dict) -> bool:
    bootstrap = "clusters/production/flux-system/gotk-components.yaml"
    controllers = ("source", "kustomize", "helm", "notification")
    checks = [
        (
            f"Flux {controller} controller is held for coordinated bootstrap updates",
            effective_option(
                config, f"ghcr.io/fluxcd/{controller}-controller", "enabled",
                file_path=bootstrap,
            ) is False,
        )
        for controller in controllers
    ]
    checks.extend([
        (
            "Sure stable updates can leave the Docker alpha compatibility suffix in every image manager",
            all(
                effective_option(
                    config, "ghcr.io/we-promise/sure", "versioning", manager=manager,
                ) == "loose"
                for manager in ("kubernetes", "helm-values", "custom.regex")
            ),
        ),
        (
            "Sure version selection does not change unrelated Docker compatibility streams",
            effective_option(config, "node", "versioning") in (None, "docker"),
        ),
        (
            "Flux coordination hold does not disable unrelated images",
            effective_option(config, "nginx", "enabled", file_path=bootstrap) is not False,
        ),
        (
            "Flux coordination hold is scoped to the generated bootstrap",
            effective_option(
                config, "ghcr.io/fluxcd/source-controller", "enabled",
                file_path="apps/example/helmrelease.yaml",
            ) is not False,
        ),
        (
            "Calibre-Web bootstrap and application keep immutable image pins",
            effective_option(config, "lscr.io/linuxserver/calibre-web", "pinDigests") is True,
        ),
        (
            "Infrastructure charts are no longer coupled into one PR",
            all(
                effective_option(
                    config, chart, "groupName", datasource="helm", manager="flux",
                ) is None
                for chart in (
                    "cert-manager", "traefik", "metallb", "longhorn",
                    "sealed-secrets", "kyverno", "tailscale-operator",
                    "trivy-operator", "keda", "descheduler",
                    "node-feature-discovery", "intel-device-plugins-operator",
                )
            ),
        ),
        (
            "Review limits and manual merge approval remain enabled",
            config.get("prConcurrentLimit") == 10
            and config.get("automerge") is False
            and config.get("platformAutomerge") is False,
        ),
        (
            "Longhorn chart updates require a dedicated storage upgrade gate",
            effective_option(
                config, "longhorn", "enabled", datasource="helm", manager="flux",
            ) is False,
        ),
        (
            "Owned node detector image replacement requires full artifact acceptance",
            effective_option(config, "ghcr.io/blazepower/npd-owned", "enabled") is False,
        ),
        (
            "HTTP chart updates cannot cross the accepted owned-runtime contract",
            not version_is_rejected(effective_allowed_versions(config, "keda-add-ons-http"), "0.16.0")
            and all(version_is_rejected(effective_allowed_versions(config, "keda-add-ons-http"), version)
                    for version in ("0.16.1", "0.17.0", "1.0.0")),
        ),
        (
            "All three owned HTTP artifacts require coordinated acceptance",
            all(effective_option(config, "ghcr.io/blazepower/http-addon-owned-" + name, "enabled") is False
                for name in ("operator", "scaler", "interceptor")),
        ),
        (
            "The storage hold does not disable unrelated infrastructure",
            all(
                effective_option(
                    config, chart, "enabled", datasource="helm", manager="flux",
                ) is not False
                for chart in ("cert-manager", "keda", "traefik")
            ),
        ),
    ])
    for name, passed in checks:
        print(f"{'PASS' if passed else 'FAIL'}: {name}")
    return all(passed for _, passed in checks)


def image_parts(image: str) -> tuple[str, str]:
    package, version = image.rsplit(":", 1)
    return package, version


def test_upgrade_visibility(config: dict) -> bool:
    upgrades = [
        ("kube-prometheus-stack", "helm", "flux",
         "infrastructure/monitoring/helmrelease-kube-prometheus-stack.yaml"),
        ("kyverno", "helm", "flux",
         "infrastructure/policies/kyverno-install/helmrelease-kyverno.yaml"),
        ("metallb", "helm", "flux",
         "infrastructure/networking/metallb/helmrelease-metallb.yaml"),
        ("adguard/adguardhome", "docker", "helm-values", "charts/adguard-home/values.yaml"),
        ("plexinc/pms-docker", "docker", "helm-values", "apps/plex/helmrelease.yaml"),
        ("ghcr.io/hotio/whisparr", "docker", "custom.regex", "apps/phantom/helmrelease.yaml"),
        ("docker.io/library/postgres", "docker", "dockerfile", "apps/_shared/rreading-postgresql/Dockerfile"),
        ("docker.io/library/postgres", "docker", "helm-values", "charts/paperless-ngx/values.yaml"),
        ("docker.io/library/redis", "docker", "helm-values", "charts/maybe-finance/values.yaml"),
        ("python", "docker", "helm-values", "apps/qbittorrent/helmrelease.yaml"),
        ("python", "docker", "kubernetes", "apps/media-codec-policy/cronjob.yaml"),
        ("docker.io/library/python", "docker", "custom.regex", "apps/sonarr/cleanup-cronjob.yaml"),
    ]
    checks = []
    for package, datasource, manager, file_path in upgrades:
        options = {"datasource": datasource, "manager": manager, "file_path": file_path}
        checks.append((
            f"{package} in {file_path} remains eligible while verification is completed",
            effective_option(config, package, "dependencyDashboardApproval", **options) is not True
            and effective_option(config, package, "enabled", **options) is not False
            and package not in config.get("ignoreDeps", []),
        ))
    for name, passed in checks:
        print(f"{'PASS' if passed else 'FAIL'}: {name}")
    return all(passed for _, passed in checks)


def test_sabnzbd_registry_alias(config: dict) -> bool:
    manager = next(
        (
            item
            for item in config.get("customManagers", [])
            if item.get("description") == "Fallback Docker image repository/tag pairs in YAML"
        ),
        None,
    )
    if manager is None:
        print("FAIL: repository/tag custom manager is missing")
        return False

    pattern = manager["matchStrings"][0].replace("(?<", "(?P<")
    match = re.search(pattern, SABNZBD_HELMRELEASE.read_text(encoding="utf-8"))
    if match is None:
        print("FAIL: repository/tag custom manager does not match SABnzbd")
        return False

    expected = {
        "depName": "lscr.io/linuxserver/sabnzbd",
        "packageName": "linuxserver/sabnzbd",
    }
    actual = {name: match.group(name) for name in expected}
    if actual != expected:
        print(f"FAIL: SABnzbd registry alias extraction was {actual!r}, expected {expected!r}")
        return False

    expected_template = "{{#if packageName}}{{{packageName}}}{{else}}{{{depName}}}{{/if}}"
    if manager.get("packageNameTemplate") != expected_template:
        print("FAIL: repository/tag custom manager does not prefer the registry lookup alias")
        return False

    print("PASS: SABnzbd deploys from LSCR but Renovate looks up tags on Docker Hub")
    return True


def test_pinned_repository_tag_extraction(config: dict) -> bool:
    manager = next(item for item in config["customManagers"]
                   if item["description"] == "Fallback Docker image repository/tag pairs in YAML")
    pattern = manager["matchStrings"][0].replace("(?<", "(?P<")
    digest = "sha256:" + "a" * 64
    cases = [
        ("unquoted", f"repository: plexinc/pms-docker\ntag: 1.43.7.11114-build@{digest}\n", digest),
        ("double quoted CRLF", f'repository: "plexinc/pms-docker"\r\ntag: "1.43.7.11114-build@{digest}"\r\n', digest),
        ("single quoted", f"repository: 'plexinc/pms-docker'\ntag: '1.43.7.11114-build@{digest}'\n", digest),
        ("unpinned", "repository: plexinc/pms-docker\ntag: 1.43.7.11114-build\n", None),
    ]
    passed = True
    for name, text, expected_digest in cases:
        match = re.search(pattern, text)
        valid = match is not None and match.group("currentValue") == "1.43.7.11114-build"
        valid = valid and match.groupdict().get("currentDigest") == expected_digest
        print(f"{'PASS' if valid else 'FAIL'}: {name} repository/tag version and digest extraction")
        passed = passed and valid
    return passed


def main() -> int:
    config = json.loads(RENOVATE_CONFIG.read_text(encoding="utf-8"))
    if config.get("ignoreUnstable") is not True:
        print("FAIL: Renovate must ignore unstable releases globally")
        return 1

    tests = [
        GuardTest("plex rejects PR-192 arm64 suffix", *image_parts("plexinc/pms-docker:1.43.2-arm64"), True),
        GuardTest("plex rejects armhf suffix", *image_parts("plexinc/pms-docker:1.43.2-armhf"), True),
        GuardTest("plex rejects arm64v8 suffix", *image_parts("plexinc/pms-docker:1.43.2-arm64v8"), True),
        GuardTest("plex rejects arm32v7 suffix", *image_parts("plexinc/pms-docker:1.43.2-arm32v7"), True),
        GuardTest("plex rejects arm32v6 suffix", *image_parts("plexinc/pms-docker:1.43.2-arm32v6"), True),
        GuardTest("plex rejects aarch64 suffix", *image_parts("plexinc/pms-docker:1.43.2-aarch64"), True),
        GuardTest("plex rejects amd64 suffix", *image_parts("plexinc/pms-docker:1.43.2-amd64"), True),
        GuardTest("plex rejects mixed-case arch suffix", *image_parts("plexinc/pms-docker:1.43.2-ARM64"), True),
        GuardTest("plex allows bare amd64 manifest tag", *image_parts("plexinc/pms-docker:1.43.2.10687-563d026ea"), False),
        GuardTest("linuxserver rejects amd64 prefix", *image_parts("lscr.io/linuxserver/foo:amd64-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects arm64v8 prefix", *image_parts("lscr.io/linuxserver/foo:arm64v8-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects arm32v7 prefix", *image_parts("lscr.io/linuxserver/foo:arm32v7-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects arm32v6 prefix", *image_parts("lscr.io/linuxserver/foo:arm32v6-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects aarch64 prefix", *image_parts("lscr.io/linuxserver/foo:aarch64-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects arm64 prefix", *image_parts("lscr.io/linuxserver/foo:arm64-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects arm prefix", *image_parts("lscr.io/linuxserver/foo:arm-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects i386 prefix", *image_parts("lscr.io/linuxserver/foo:i386-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects x86_64 prefix", *image_parts("lscr.io/linuxserver/foo:x86_64-1.0.0-ls123"), True),
        GuardTest("linuxserver rejects amd64 suffix", *image_parts("lscr.io/linuxserver/foo:1.0.0-ls123-amd64"), True),
        GuardTest("linuxserver rejects mixed-case arch suffix", *image_parts("lscr.io/linuxserver/foo:1.0.0-ls123-AMD64"), True),
        GuardTest("linuxserver allows normal build tag", *image_parts("lscr.io/linuxserver/foo:1.0.0-ls123"), False),
        GuardTest("calibre-web rejects orphaned 5.33.2 tag", *image_parts("lscr.io/linuxserver/calibre-web:5.33.2"), True),
        GuardTest("calibre-web rejects 6.x tag", *image_parts("lscr.io/linuxserver/calibre-web:6.0.0"), True),
        GuardTest("calibre-web rejects arch-prefixed 0.6 tag", *image_parts("lscr.io/linuxserver/calibre-web:amd64-0.6.26-ls123"), True),
        GuardTest("calibre-web rejects arch-suffixed 0.6 tag", *image_parts("lscr.io/linuxserver/calibre-web:0.6.26-ls123-arm64v8"), True),
        GuardTest("calibre-web allows bare 0.6 release", *image_parts("lscr.io/linuxserver/calibre-web:0.6.26"), False),
        GuardTest("calibre-web allows LinuxServer 0.6 build tag", *image_parts("lscr.io/linuxserver/calibre-web:0.6.26-ls123"), False),
        GuardTest("sure rejects alpha prerelease", *image_parts("ghcr.io/we-promise/sure:0.7.2-alpha.4"), True),
        GuardTest("sure rejects release candidate", *image_parts("ghcr.io/we-promise/sure:0.8.0-rc1"), True),
        GuardTest("sure allows stable release", *image_parts("ghcr.io/we-promise/sure:0.8.0"), False),
        GuardTest("sure allows published stable security hotfix", *image_parts("ghcr.io/we-promise/sure:0.7.6-hotfix.1"), False),
        GuardTest("sure allows distro suffix", *image_parts("ghcr.io/we-promise/sure:0.8.0-alpine"), False),
        GuardTest("unrelated image allows prerelease-like compatibility suffix", *image_parts("node:24-alpine"), False),
        GuardTest("maintenance kubectl allows current cluster minor", *image_parts("docker.io/alpine/k8s:1.35.12"), False),
        GuardTest("maintenance kubectl allows current-minor patches", *image_parts("docker.io/alpine/k8s:1.35.99"), False),
        GuardTest("maintenance kubectl rejects PR-270 unsupported skew", *image_parts("docker.io/alpine/k8s:1.37.1"), True),
        GuardTest("maintenance kubectl alias rejects unsupported skew", *image_parts("alpine/k8s:1.37.1"), True),
        GuardTest("maintenance kubectl rejects unreviewed minor", *image_parts("docker.io/alpine/k8s:1.36.1"), True),
        GuardTest("maintenance kubectl rejects older minor", *image_parts("docker.io/alpine/k8s:1.34.13"), True),
        GuardTest("descheduler allows reviewed minor patches", *image_parts("descheduler:0.36.1"), False),
        GuardTest("descheduler rejects unreviewed eviction changes", *image_parts("descheduler:0.37.0"), True),
        GuardTest("descheduler rejects later minor", *image_parts("descheduler:0.38.0"), True),
    ]

    failures = 0
    if not test_upgrade_coordination(config):
        failures += 1
    if not test_sabnzbd_registry_alias(config):
        failures += 1
    if not test_pinned_repository_tag_extraction(config):
        failures += 1
    if not test_upgrade_visibility(config):
        failures += 1

    for test in tests:
        allowed_versions = effective_allowed_versions(config, test.package)
        rejected = version_is_rejected(allowed_versions, test.version)
        passed = rejected == test.should_reject
        status = "PASS" if passed else "FAIL"
        expectation = "reject" if test.should_reject else "allow"
        print(f"{status}: {test.name} ({test.package}:{test.version}) expected {expectation}")
        if not passed:
            failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
