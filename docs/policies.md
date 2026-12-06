# Policies - Kyverno

This document describes the Kyverno policy engine deployment and the cluster policies configured in the homelab.

## Overview

[Kyverno](https://kyverno.io/) is a Kubernetes-native policy engine that manages policies as Kubernetes resources. It provides:

- **Validation**: Ensure resources meet specific criteria before being created
- **Mutation**: Automatically modify resources during admission
- **Generation**: Create additional resources when certain conditions are met

## Installation

Kyverno is deployed via Flux HelmRelease in the `kyverno` namespace:

- **Version**: tracked in `infrastructure/policies/kyverno-install/helmrelease-kyverno.yaml`
- **Namespace**: `kyverno`
- **Components**: Admission Controller, Background Controller, Cleanup Controller, Reports Controller

### Upgrade acceptance

The native image-policy test reads the exact desired chart's metadata from the
official Kyverno Helm repository and requires its `appVersion` to match the
actual hash-verified test CLI. An upgrade must not pass policy tests on the
previous engine; update the CLI pin and checksum together with the reviewed
chart change.

Chart 3.10.0 deploys Kyverno 1.20.0.
[Kyverno's migration guide](https://kyverno.io/docs/guides/migration-to-cel/)
states that 1.20 removes legacy `ClusterPolicy`, `Policy`, `CleanupPolicy` and
legacy policy-exception support. Migrate and test the existing validation,
mutation, generation and exception resources before that upgrade, preserving
the four enforced controls. Deprecated policy resources or stale reports are
not proof that the new engine still enforces them.

### Held CEL migration source and activation gates

The preparation scripts and native runner reuse held commit
`23e577e0c198589b634a9e6f9e480d94be1b60ef`, not a new policy framework.
Its [native workflow](https://github.com/blazepower/rishik-homelab-rke2/actions/runs/43968347103)
passed both 1.19.2 and 1.20.0 engine jobs on that old source. That evidence
does **not** accept subsequent source changes or installed admission.

`.github/scripts/kyverno-cel-candidate.py` renders local-only replacements for
all 18 validation rules: **8 Deny and 10 Audit**, preserving the four Enforce
policies, messages, resource scope and namespace exclusions. It also renders
four mutation rules and the two workload-specific exceptions, plus eight
rule-specific existing-violation UPDATE exceptions. Those UPDATE exceptions
require both old and new objects to violate the same enforced rule; they do
not waive clean-to-invalid transitions or CREATE. Tailscale and MetalLB
exceptions retain their exact names, namespace, kind, labels, service account
and privilege scope, and are admission-only. No broad infrastructure waiver
or Audit-to-Deny promotion is introduced.

Source specification hashes fail closed on drift, duplicate or unmapped
legacy policy resources. `test-kyverno-image-policy.py` additionally refuses
Kyverno >=1.20 while any legacy policy or exception remains in the two owned
source directories, **even if the chart and test CLI versions match**. The
desired HelmRelease remains chart 3.9.2; generated CEL documents are not
referenced by a production Kustomization. Keeping the old engine temporarily
is a migration hold, not a claim of current community patch support.

The first native run of the refreshed source,
[47702687017](https://github.com/blazepower/rishik-homelab-rke2/actions/runs/47702687017),
failed both engines on the runner's assumption that a skipped mutation always
contains a Skip rule. Both versioned engines return no rules and no patch when
the operation is excluded by `matchConstraints`. The runner accepts that
response only when every declared resource rule explicitly excludes the actual
operation, the patch is nil and the returned input is unchanged. Omitted/empty
operations, wildcard/permitted-operation empty responses and evaluation errors
still fail. Executable response-guard regressions run against both actual SDK
versions in the same matrix. The complete expected UPDATE object comparison is
retained. Failed-run artifacts are evidence of failure, not acceptance.

The held mutation port is updated to match current CREATE-only security and
topology rules. Explicit `allowPrivilegeEscalation: false` preserves custom
capabilities instead of being treated as missing. Every UPDATE expectation
for these rules is the complete unchanged input object. Ingress annotation
mutation retains CREATE/UPDATE and preserves existing annotations. The
candidate preserves regular/init container order; native acceptance compares
the original strategic-merge ordering separately. The expressions-only
Deployment selector fallback remains an intentional candidate repair of an
original-engine error, not claimed exact legacy equivalence.

The original `require-run-as-nonroot` Audit rule now uses the JMESPath JSON
literal `` `false` ``, not an unquoted identifier, in all three container
loops. Genuine boolean false/missing settings without a true pod-level
fallback must report violations. Native legacy fixtures no longer accept
the historical false-success reporting defect. The action remains Audit;
no admission enforcement is promoted by this correction.

Source-only checks and fixture preparation from the repository root:

```powershell
python -B .github\scripts\test-kyverno-upgrade-safety.py
python -B .github\scripts\test-kyverno-cel-native.py --sdk-version 1.19.2 --fixtures-only --evidence "$env:TEMP\homelab-cel-fixtures"
python -B .github\scripts\kyverno-cel-candidate.py --render "$env:TEMP\homelab-cel-held"
```

`--fixtures-only` never downloads/builds an engine or evaluates admission.
Its receipt remains incomplete and binds the fixture suite, reviewed specs
and actual script bytes. Portable checks, structural CRD validation and old
same-head jobs are not activation clearance.

After protected controller recovery/maintenance, the parent operator must:

1. Run `Kyverno CEL Acceptance` on the exact new commit for **both** engines
   (1.19.2 legacy CLI, actual 1.19.2/1.20.0 SDK engines, pinned Go 1.27.4).
   Require every generated request, exact mutation result, validation action
   and versioned CRD schema check. Retain the source/suite/module receipts;
   any changed code or policy bytes invalidate earlier acceptance.
2. On the unchanged migration-capable 1.19 engine, verify the actual
   served v1 CRDs and server dry-run all candidate policies/exceptions.
   CLI Values deep-merges old objects; the SDK runner uses distinct wire
   slots, but neither proves installed webhook/CRD CEL behavior. Do not apply
   the whole synthetic suite to production.
3. Deliver reviewed replacements without removing legacy enforcement first.
   Before retiring each legacy rule, require actual violating CREATE and
   clean-to-invalid UPDATE denial for every Deny control; permitted
   existing-invalid recovery UPDATE, exact exception positive/negative
   checks, ephemeral-container subresource checks, and Audit failures that
   remain admitted and produce fresh reports. Check the scalar seccomp
   DELETE behavior and background exception scope separately.
4. Repeat legacy Pod image/deadline UPDATE and Deployment scale,
   metadata-only and intentional template UPDATE server dry runs. Compare
   complete objects/specs with only the requested changes; verify CREATE
   still supplies defaults and explicit false/custom capabilities survive.
5. With replacement enforcement/reporting proven, retire legacy objects
   through their owning Flux inventory without a protection gap. Then review
   the 3.10.0 chart, CRD changes, exception configuration and exact 1.20 CLI
   checksum together. Require zero desired and live legacy resources,
   healthy admission/background/report controllers and fresh reports before
   the engine upgrade. Node and admission disruptions are separate steps.

Until legacy removal, a failed candidate check leaves original policies
active. Before retirement retain the reviewed legacy source and installed
inventory/status in private operator evidence. Once legacy execution is
removed, reverting only YAML does not restore protection: rollback requires
an explicitly supported engine/CRD recovery and verified policies. Do not
assume Kyverno/CRD downgrade or stale reports provide rollback.

## Resource Configuration

All Kyverno components have explicit resource requests and limits:

| Component | CPU Request | CPU Limit | Memory Request | Memory Limit |
|-----------|-------------|-----------|----------------|--------------|
| Admission Controller | 100m | 500m | 256Mi | 512Mi |
| Background Controller | 50m | 200m | 128Mi | 256Mi |
| Cleanup Controller | 25m | 100m | 64Mi | 128Mi |
| Reports Controller | 25m | 100m | 64Mi | 128Mi |

## Cluster Policies

Validation policies are staged individually. `block-risky-capabilities`,
`disallow-host-namespaces`, `enforce-namespace-labels` and `restrict-host-ports`
are already **Enforce**. Remaining validation policies stay **Audit** until
current workload violations, required exceptions and recovery behavior are
reviewed. Mutation rules do not become preventative validation controls by
changing this setting.

### 1. Require Resources and Limits

**Policy**: `require-resources-limits`

Ensures all containers have CPU and memory requests/limits defined to prevent resource starvation.

**Excludes**: `kube-system`, `kube-node-lease`, `kube-public`, `flux-system`, `kyverno`, `longhorn-system`, `storage`, `monitoring`, `cert-manager`

### 2. Block Risky Capabilities

**Policy**: `block-risky-capabilities`

Blocks security-risky configurations in user namespaces:
- Privileged containers (`privileged: true`)
- Host networking (`hostNetwork: true`)
- Host path volumes (`hostPath`)

**Excludes**: Same as above (infrastructure namespaces need these capabilities)

### 3. Enforce Namespace Labels

**Policy**: `enforce-namespace-labels`

Requires namespaces to have:
- `environment` label (for environment identification)
- `owner` label (for ownership tracking)

Useful for Prometheus/Loki queries and future multi-tenant experiments.

**Excludes**: `default`, `kube-system`, `kube-node-lease`, `kube-public`, `flux-system`

### 4. Mutate Topology Spread

**Policy**: `mutate-topology-spread`

Automatically injects `topologySpreadConstraints` for Deployments to ensure workloads are spread across nodes.

**Mutation**: Adds node-aware scheduling (topology spread constraints across nodes) with `maxSkew: 1` and `whenUnsatisfiable: ScheduleAnyway`.

Applies only when constraints are absent and the Deployment is created.
All UPDATE requests, including scaling, metadata changes and intentional
template changes, are excluded. Declare topology changes to existing
Deployments in Git. Existing constraints are never replaced.

### Security Context Defaults

**Policy**: `add-security-defaults`

Adds `allowPrivilegeEscalation: false` and drops `ALL` capabilities to normal
and init containers without an explicit escalation setting. The missing-value
check uses JMESPath null comparison, not `value || fallback`: explicit `false`
is a valid boolean and must not be mistaken for a missing value or cause
configured capabilities to be overwritten.

Both direct Pod rules and autogenerated controller rules are CREATE-only.
All UPDATE requests are excluded, including permitted Pod image/deadline
changes and intentional controller-template changes. Existing templates do
not receive injected defaults during UPDATE; newly created Pods still receive
defaults on CREATE. Set desired security contexts explicitly in Git.
Namespace exclusions and all validation policies are unchanged.

### Maintenance-safe mutation acceptance

The November 2026 cold-maintenance scale-down submitted a Deployment UPDATE.
Mutation admission added missing security defaults to Homebox through an
autogenerated rule and missing topology constraints to legacy Deployments.
These were template changes, not just the requested replica change, so the
maintenance operation's exact full-spec binding correctly refused restoration.
`background: false` does not disable admission-time UPDATE mutation, and a
mutation rule is not made harmless by an Audit validation setting.

Do not bypass or rewrite an issued maintenance operation's immutable bindings.
Guarded old/new-template comparisons passed native CLI tests but repeated
live server dry runs still intermittently injected security defaults during
replica-only UPDATE. The precise engine/cache mechanism remains unconfirmed;
single successful requests and matching policy specs were not acceptance.
The approved permanent fix excludes UPDATE from these two mutation policies.
All three match blocks explicitly declare `operations: [CREATE]`, including
autogenerated controller rules. Deliver this source through the owning Flux
`kyverno-policies` Kustomization and coordinate with run-owned suspension so
resumption does not reinstall UPDATE mutation.
Kyverno 1.19.2 rejects disabling both admission and background
processing, so `admission: false` with `background: false` is not a valid way
to suspend these policies. Preserve CREATE defaults and validating policies.

Run the existing hash-pinned CLI from the policy CI job:

```bash
python3 -B .github/scripts/test-kyverno-mutation-policy.py --kyverno ./kyverno
```

This evaluates the actual desired mutation engine using CLI Values and compares
complete resulting resources, not policy text. CLI Values **deep-merges**
`request.oldObject` with the current object; fields absent from the supplied
old object can inherit newly added fields. These are not exact AdmissionReview
contexts. Fixtures supply previous values explicitly for changed fields,
including metadata annotations, and do not claim to test Kubernetes API
immutability or the installed webhooks.

The tests cover CREATE hardening and exact non-mutation of direct legacy Pod
image/deadline UPDATE, legacy scale-down, metadata-only and meaningful
controller-template UPDATE, generated Deployment/StatefulSet/CronJob rules, explicit booleans,
pre-existing custom defaults, and the separate Scale resource shape. These
rules do not target `Deployment/scale`; using `/scale` is not a substitute for
safe full-resource UPDATE admission.

After policy delivery, the operator must also compare the complete spec from
server dry-run against the original spec with **only** replicas changed, using
a legacy workload that lacks defaults. For example, in PowerShell:

```powershell
kubectl -n <namespace> patch deployment <name> --type=json --patch '[{"op":"replace","path":"/spec/replicas","value":0}]' --dry-run=server -o json
```

Repeat the scaling checks and also dry-run metadata-only and intentional controller-template updates, plus a
permitted image/deadline UPDATE of a legacy Pod without security contexts.
Verify that every UPDATE retains only its requested changes and that Pod
CREATE still receives defaults. Native CLI acceptance does not verify
Kubernetes API immutability or the installed webhook configuration and does
not replace these non-persistent live checks.

### 5. Mutate Ingress Annotations

**Policy**: `mutate-ingress-annotations`

Adds standard annotations to Ingress resources:
- `traefik.ingress.kubernetes.io/router.tls: "true"`
- `homelab.rishik.dev/managed-by: "kyverno"`
- `homelab.rishik.dev/log-level: "info"`

### 6. Disallow Latest Tag

**Policy**: `disallow-latest-tag`

Enforces image hygiene by:
- Blocking images tagged `:latest`
- Blocking images without explicit tags
- Requiring images from trusted registries: `docker.io`, `ghcr.io`, `quay.io`, `gcr.io`, `registry.k8s.io`, `mcr.microsoft.com`, `lscr.io`
- Allowing only `aquasec/trivy` and `aquasec/trivy-operator` on `mirror.gcr.io`,
  used by the installed scanner; other mirror repositories remain untrusted.

Docker Hub library images (e.g., `nginx:1.21`) are allowed.

The native policy tests cover normal/init/ephemeral containers, generated
controller rules, digest pins and mirror lookalikes. The privilege-escalation
rule separately tests explicit `false`, `true`, missing fields and missing
security contexts: its default applies only to null, never to explicit `false`.

### 7. Require Image Signatures

**Policy**: `require-image-signatures`

Verifies that container images are signed using Cosign/Sigstore for supply chain security:
- Uses keyless signature verification with Sigstore's Rekor transparency log
- Reports unsigned images in policy reports without blocking deployments (Audit mode)
- Helps identify and track unsigned images for future remediation

**Excludes**: `kube-system`, `kube-public`, `kube-node-lease`, `kyverno`, `flux-system`, `cert-manager`, `longhorn-system`, `storage`, `monitoring`

**Note**: This policy uses `required: false` initially. Once all images are signed, set `required: true` and transition to Enforce mode for full supply chain security.

## Transitioning to Enforce Mode

To switch a policy from Audit to Enforce mode:

1. Monitor policy violations in the Kyverno Policy Reports
2. Address any violations in existing resources
3. Update the policy's `validationFailureAction` from `Audit` to `Enforce`

```yaml
spec:
  validationFailureAction: Enforce  # Changed from Audit
```

## Troubleshooting

### View Policy Reports

```bash
kubectl get policyreports -A
kubectl get clusterpolicyreports
```

### Check Policy Status

```bash
kubectl get clusterpolicies
kubectl describe clusterpolicy <policy-name>
```

### View Admission Logs

```bash
kubectl logs -n kyverno -l app.kubernetes.io/component=admission-controller
```

## File Structure

Kyverno installation and policies are separated to ensure proper ordering (CRDs must exist before ClusterPolicies can be created).

```
clusters/production/
├── kyverno-install.yaml         # Flux Kustomization for Kyverno install (with healthChecks)
└── kyverno-policies.yaml        # Flux Kustomization for policies (dependsOn: kyverno-install)

infrastructure/policies/
├── kustomization.yaml
├── kyverno-install/             # Kyverno installation resources
│   ├── kustomization.yaml
│   ├── namespace.yaml
│   ├── helmrepository-kyverno.yaml
│   └── helmrelease-kyverno.yaml
├── kyverno-policies/            # ClusterPolicy resources (applied after Kyverno is ready)
│   ├── kustomization.yaml
│   ├── cluster-policies/        # Custom validation and mutation policies
│   │   ├── kustomization.yaml
│   │   ├── require-resources-limits.yaml
│   │   ├── block-risky-capabilities.yaml
│   │   ├── enforce-namespace-labels.yaml
│   │   ├── mutate-topology-spread.yaml
│   │   ├── mutate-ingress-annotations.yaml
│   │   ├── disallow-latest-tag.yaml
│   │   └── require-image-signatures.yaml
│   └── pss-baseline/            # Pod Security Standards Baseline policies
│       ├── kustomization.yaml
│       ├── disallow-host-namespaces.yaml
│       ├── restrict-host-ports.yaml
│       ├── restrict-capabilities.yaml
│       ├── disallow-privilege-escalation.yaml
│       ├── require-run-as-nonroot.yaml
│       ├── restrict-seccomp.yaml
│       └── restrict-apparmor.yaml
├── network-policies/
│   ├── kustomization.yaml
│   ├── default-deny.yaml
│   ├── allow-dns.yaml
│   ├── allow-ingress-controller.yaml
│   ├── allow-monitoring.yaml
│   ├── allow-prometheus-internal.yaml
│   ├── allow-sealed-secrets.yaml
│   └── allow-flux-system.yaml
└── rwx-access/
    ├── kustomization.yaml
    ├── rwx-clusterrole.yaml
    └── rwx-clusterrolebinding.yaml
```

### Deployment Order

The Flux Kustomizations ensure proper ordering:

1. **kyverno-install** deploys first: namespace, HelmRepository, and HelmRelease
2. **healthChecks** wait for the HelmRelease to be ready (Kyverno CRDs registered)
3. **kyverno-policies** deploys after via `dependsOn: kyverno-install`

This prevents the "no matches for kind ClusterPolicy" error that occurs when ClusterPolicy resources are applied before Kyverno's CRDs exist.

## Pod Security Standards (Baseline)

These policies implement the Kubernetes Pod Security Standards baseline profile using Kyverno ClusterPolicies, complementing the existing "Cluster Policies" (particularly the `block-risky-capabilities` policy) by providing additional, fine-grained controls at the pod level to strengthen overall cluster security.

> **Important:** All policies are shown in **Audit** mode for safe testing. For production clusters, you **must** set `validationFailureAction: Enforce` for all critical pod security policies (privileged, host namespace/network, hostPath, capability, non-root, seccomp/AppArmor restrictions) to ensure enforcement and prevent privileged pod creation. You may use environment-based overrides to allow Audit mode in non-production environments, but production clusters must enforce these controls.

### 8. Disallow Host Namespaces

**Policy**: `disallow-host-namespaces`

Blocks sharing of host PID and IPC namespaces:
- `hostPID: true` - Allows container to access host process IDs
- `hostIPC: true` - Allows container to access host IPC resources

**Note**: `hostNetwork` is already blocked by the `block-risky-capabilities` policy.

### 9. Restrict Host Ports

**Policy**: `restrict-host-ports`

Blocks containers from binding to host ports, which could allow network traffic snooping or circumvent network policies.

### 10. Restrict Capabilities

**Policy**: `restrict-capabilities`

Enforces Linux capability restrictions:
- Requires containers to drop ALL capabilities
- Allows only safe capabilities to be added: `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `FSETID`, `KILL`, `SETGID`, `SETUID`, `SETPCAP`, `NET_BIND_SERVICE`, `SYS_CHROOT`, `SETFCAP`

### 11. Disallow Privilege Escalation

**Policy**: `disallow-privilege-escalation`

Requires `allowPrivilegeEscalation: false` on all containers to prevent processes from gaining more privileges than their parent.

### 12. Require Run as Non-Root

**Policy**: `require-run-as-nonroot`

Requires either pod-level or container-level `runAsNonRoot: true` to ensure containers don't run as the root user.

### 13. Restrict Seccomp

**Policy**: `restrict-seccomp`

Restricts seccomp profiles to `RuntimeDefault` or `Localhost`. Blocks `Unconfined` profiles which disable seccomp filtering.

### 14. Restrict AppArmor

**Policy**: `restrict-apparmor`

Restricts AppArmor profiles to `runtime/default` or `localhost/*`. Blocks `unconfined` profiles.

## Network Policies

Kubernetes NetworkPolicies for namespace-level network isolation. These policies are applied to the `default` namespace as templates. Copy them to other namespaces as needed.

### Default Deny All

**Policy**: `default-deny-all`

Denies all ingress and egress traffic by default. Apply to namespaces that need network isolation.

### Allow DNS

**Policy**: `allow-dns`

Allows egress to kube-dns (UDP/TCP port 53) for DNS resolution. Essential for pods to resolve service names.

### Allow Ingress Controller

**Policy**: `allow-ingress-controller`

Allows ingress from Traefik ingress controller in `kube-system` namespace. Required for services exposed via Ingress resources.

### Allow Monitoring

**Policy**: `allow-monitoring-scrape`

Allows ingress from the `monitoring` namespace on common application metrics ports (8080, 8443, 9100, 9090). Required for Prometheus to scrape application and node metrics.

### Allow Prometheus Internal

**Policy**: `allow-prometheus-internal`

Allows ingress within the `monitoring` namespace for Prometheus component-to-component communication. Covers ports for Prometheus server (9090), Pushgateway (9091), Alertmanager (9093, 9094), and Thanos (10901, 10902).

### Allow Sealed Secrets

**Policy**: `allow-sealed-secrets`

Allows traffic to the sealed-secrets controller for kubeseal CLI access:
- The Kubernetes API server proxy connects directly to pod IPs, bypassing the Service
- Allows ingress from the API server/node network to the sealed-secrets pod on port 8080
- Allows metrics scraping on port 8081 from the monitoring namespace

### Allow Flux System

**Policy**: `allow-flux-system`

Allows the flux-system namespace pods to function properly. Flux components and sealed-secrets need:
- Egress to DNS (kube-system, port 53)
- Egress to Kubernetes API server (ports 443, 6443, 9345)
- Egress to external registries for pulling charts/artifacts (ports 80, 443)
- Ingress from anywhere for webhooks and sealed-secrets API access

## RWX Access Controls

RBAC resources for managing ReadWriteMany (RWX) PersistentVolumeClaims with Longhorn storage.

### RWX PVC Manager ClusterRole

**ClusterRole**: `rwx-pvc-manager`

Provides permissions for:
- PVC creation, management, and deletion
- PV read access for debugging
- StorageClass read access
- Longhorn volume and share manager read access

### RWX PVC Manager Binding

**ClusterRoleBinding**: `rwx-pvc-manager-binding`

Binds the `rwx-pvc-manager` role to:
- `kustomize-controller` in `flux-system` namespace
- `helm-controller` in `flux-system` namespace
