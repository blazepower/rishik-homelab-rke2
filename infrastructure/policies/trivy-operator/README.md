# Standalone scanner cache

Each standalone Job scans the workload's regular and init-container images in
parallel. Its scanners share the downloaded, read-only vulnerability database.
They must not also share Trivy's exclusive BoltDB filesystem scan cache: that
causes `cache may be in use by another process` failures and missing reports.

The chart's supported custom-volume settings mount `scan-cache-config.yaml`
read-only at `/trivy.yaml`. The pinned upstream scanner starts in `/` and loads
`trivy.yaml` by default. `cache.backend: memory` gives each process an independent
scan cache while retaining the shared vulnerability database. It does not disable
vulnerability/secret scanning or registry TLS verification, add privileges,
introduce Redis, or modify application Pods.

Operator 0.36.1 reads the custom-volume configuration at startup. The chart's own
`checksum/config` does not track it. `podAnnotations.checksum/scan-cache` therefore
binds the volumes, mounts and public cache configuration to the operator Pod
template so Flux/Helm rolls the operator when they change. The acceptance script
recomputes that checksum from the actual rendered settings; update it alongside
those settings. Merely updating the ConfigMaps does not activate the mounts in an
already-running operator.

Keep the two-Job limit, worker2 placement and per-container resource bounds.
Memory cache discards per-process analysis after the scan; subsequent scans
repeat that analysis. The Job limit is not a scanner
process limit: a multi-container workload starts multiple bounded processes.

## Job turnover and report coverage

Operator 0.36.1 [counts all matching Jobs](https://github.com/aquasecurity/trivy-operator/blob/v0.36.1/pkg/operator/jobs/limit_checker.go),
even after completion. With a Job TTL set, it [leaves cleanup to Kubernetes](https://github.com/aquasecurity/trivy-operator/blob/v0.36.1/pkg/vulnerabilityreport/controller/scanjob.go).
One-hour retention limited throughput to at most 48 Jobs per 24-hour report
lifetime, before scan time or retries. `scanJobTTL: 5m` keeps a short diagnostic
window without raising concurrency or changing the 24-hour report TTL.

The 10-minute Job deadline includes scheduling and database initialization.
Trivy gets up to eight minutes once started, leaving two minutes of startup
headroom. The five-minute retention window starts only after the Job finishes.

Existing Jobs keep their original deadline and TTL. After rollout, check
turnover over multiple batches:

```sh
kubectl -n trivy-system get jobs -l vulnerabilityReport.scanner=Trivy -o custom-columns=NAME:.metadata.name,END:.status.completionTime,DEADLINE:.spec.activeDeadlineSeconds,TTL:.spec.ttlSecondsAfterFinished
kubectl get vulnerabilityreports -A -o name
```

Expect a 600-second deadline and 300-second TTL for new Jobs, with new batches
as slots free while work is queued. Compare report owners, containers and
artifact digests with current in-scope workloads; missing or unmatched reports
are not zero findings.

## Cache acceptance

`python3 -B .github/scripts/test-trivy-scan-cache.py` renders the exact pinned
chart and uses its actual scanner image, volume wiring and rollout checksum. On a Linux Docker
host it first proves an exclusive filesystem-cache lock causes failure, then
proves the mounted configuration allows an offline, non-root, network-isolated
fixture scan while the same lock is held. `--render-only` checks chart wiring
without claiming native acceptance. No cluster scan or private data is used.

Chart 0.39.0 pairs operator 0.37.0 with scanner 0.77.0. Keep the scanner
digest aligned with the Longhorn manager build's offline image check.

References:

- [Upstream cache-lock guidance](https://trivy.dev/docs/v0.76/guide/references/troubleshooting/#cache-lock-errors)
- [Scanner 0.77.0 release](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0)
