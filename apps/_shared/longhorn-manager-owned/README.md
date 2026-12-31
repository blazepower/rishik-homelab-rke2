# Longhorn Manager SUSE package overlay

This linux/amd64 image keeps the deployed v1.12.1 manager, mount helpers and
volume engine versions. It updates `libexpat1` (SUSE-SU-2026:4619-1),
`libldb2` and `samba-client-libs` (SUSE-SU-2026:6029-1), plus `libtalloc2`
for the required TALLOC_2.6.0 ABI. The Samba packages were still flagged in
the official v1.12.2 and v1.13.1 images.

Use the manual **Longhorn Manager SUSE package update** workflow. The build
checks RPM hashes and SUSE signatures, tests the offline transaction, compares
the installed package inventory and manager programs with the vendor image,
checks dynamic linking and scans the resulting image with Trivy. If SUSE
rotates its public 15 SP7 BCI catalog, review and update the pinned URLs,
checksums and expected versions together. Do not disable signature checks.

Publication is opt-in on master. The Longhorn HelmRelease pins the accepted
digest in its Kustomize image transform and both guarded `--manager-image`
patches. Update all three together. Keep `postRenderStrategy: combined` so
the upgrade and uninstall hooks receive the same image as the workloads.
Before activation, verify the published
digest is pullable without credentials, compare its scan with the workflow
evidence and check the rendered chart, including hooks and both
`--manager-image` arguments. Chart 1.12.1 prefers `docker.io` over the
per-image registry value. Do not override the global registry or upgrade the
engine to deploy this change. Verify both managers, the deployer, CSI pods,
recurring Job templates, backups and replica modes after reconciliation.
Old completed Jobs are historical records, not current templates.

Longhorn Share Manager v1.12.1 also contains the affected `libexpat1`.
Shared claims use `nfs-media`, not Longhorn RWX. The HelmRelease removes the
idle preloader but keeps the required `--share-manager-image` argument.
The `disable-longhorn-share-manager` quota in `storage` blocks on-demand
ShareManager creation. Before using Longhorn RWX, deploy a verified fixed
Share Manager image, then remove the quota through GitOps. Preloading is optional.

Retire the overlay once a supported vendor release passes the same package
checks and the separate Longhorn storage upgrade review.
