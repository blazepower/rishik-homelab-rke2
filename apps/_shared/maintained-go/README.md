# Maintained same-version Go derivatives

These are user-owned rebuilds, not official vendor releases. No
HelmRelease is changed here. Deployment remains a separate serial operation
behind fresh storage/backup gates; retain all existing read-only CA guards.

`sources.json` locks public source, original amd64 runtime, app version and the
musl builder. Stash retains the shared Go 1.27.4 compiler/builder; Gluetun
overrides that pair with pinned Go 1.27.5. The runtime inherits every vendor
layer, configuration, entrypoint, user and healthcheck. Stash replaces only the application binary.
Gluetun additionally has the explicit security overlay described below;
license and corresponding-source/build evidence are added under
`/usr/share/maintained-go`. Original upstream repositories and exact revisions
provide corresponding source, with the compiler recipe maintained here.

## Declared Gluetun security overlay

The Go compiler update alone did not patch older separately linked modules or
Alpine packages. Gluetun now applies the SHA-256-locked `gluetun-security.patch`
to **only** `go.mod` and `go.sum` at the original source revision. It updates
circl, compress, x/crypto, x/net and x/text plus their required module graph.
Exact post-patch module-file hashes reject drift; application source, version,
VPN settings and original linker values remain unchanged. The manifest declares
these changes separately: this Gluetun build is no longer compiler-only.

The December 9 refresh adds Go 1.27.5 and x/net v0.64.0 for the newly published
Go HTTP/JSON/MIME advisories. x/net's declared module graph requires
x/crypto v0.60.0; only those two selected module versions change from the
previous overlay. The original source revision, other selected modules,
generator and Stash compiler remain unchanged. The Go module checksum
database authenticates the new module downloads; updated patch and module-file
SHA-256 locks bind the resulting graph. These are source-preparation claims,
not native acceptance or publication. Existing source and actual-binary
advisory gates must pass against current metadata; UNKNOWN image findings
must remain visible rather than being treated as zero.

The inherited Alpine 3.22 runtime upgrades **only** the ten packages locked in
`security.runtime_packages`: `busybox=1.37.0-r21`, `busybox-binsh=1.37.0-r21`,
`ssl_client=1.37.0-r21`, `pcre2=10.46-r1`, `libcrypto3=3.5.10-r0`,
`libssl3=3.5.10-r0`, `musl=1.2.5-r13`, `musl-utils=1.2.5-r13`,
`openvpn=2.6.23-r1` and `zlib=1.4-r0`.
These versions are available in the original stable branch's signed amd64
package index; no edge repository, floating upgrade or distribution migration
is used. The ABI-coupled OpenSSL libraries are pinned together. Native acceptance
compares the complete actual before/after APK inventories and rejects any
undeclared package, version or architecture change. Inherited vendor layers
remain intact, but the explicit package overlay is not whole-rootfs identity.

The complete December 9 candidate scan retained three HIGH package occurrences
of one advisory, CVE-2026-140044, in the BusyBox source-package family.
The coupled `busybox`, `busybox-binsh` and `ssl_client` pins move only those
already-installed packages from 1.37.0-r20 to Alpine's fixed 1.37.0-r21.
The stable index signature is checked against the unchanged vendor APK keyring;
native installation also retains APK's default signature verification.
All earlier application, module, compiler and other runtime-package pins stay
unchanged. This addresses the affected package versions, not proof of a
reachable BusyBox httpd exploit. Complete installed-package comparisons reject
hidden additions or upgrades, and exact-image scanning remains required.

The primary [Alpine 3.22 security database](https://secdb.alpinelinux.org/v3.22/main.json)
records the OpenSSL fixes at 3.5.8-r0, musl CVE-2026-107891 at 1.2.5-r13,
zlib CVE-2026-85091 at 1.3.2-r1 and CVE-2026-4738 at 1.4-r0.
The scanner reported these library findings as **UNKNOWN**, some with scores
up to 8.1: zero HIGH/CRITICAL counters were not evidence of a patched image.
PCRE2's backport addresses CVE-2026-89157 and CVE-2026-89161; the former's
32-bit applicability must not be generalized to the other advisory.

The December 6 refresh found OpenSSL 3.5.9-r0 in the currently pinned derivative,
not merely in its recipe. The stable amd64 index now provides 3.5.10-r0.
The coupled library update includes Alpine's 3.5.9-r1/r2 backports and the
upstream [November 17](https://openssl-library.org/news/secadv/20261117.txt)
and [November 24](https://openssl-library.org/news/secadv/20261124.txt) fixes.
Those advisories have configuration-dependent exposure; installed affected
versions do not prove a reachable exploit. This recipe change is not a new
accepted artifact: native APK signature/inventory checks, immutable publication,
fresh image scanning and separate guarded rollout remain required. The deployed
HelmRelease pin and already accepted Go compiler/module overlay are unchanged.

The same refresh found the packaged OpenVPN binary at 2.6.20-r0.
The stable amd64 index provides 2.6.23-r1 with dependencies already installed
in the pinned runtime. The [upstream 2.6.23 release](https://github.com/OpenVPN/openvpn/releases/tag/v2.6.23)
fixes the Linux TLS reliability/lifecycle issues CVE-2026-84732 and
CVE-2026-84471; Alpine also records the r1 security backports.
Native acceptance runs the actual `/usr/sbin/openvpn --version` with no network
or capabilities and rejects an older executable even if APK metadata claims
the new version. This does not exercise a real VPN or patch/certify the
vendor's separately copied `/usr/sbin/openvpn2.5`; that legacy binary's
applicability remains a separate evidence gap. No VPN configuration is changed.

The actual patched source passes upstream short tests and govulncheck v1.9.0
source **and actual built-binary** scans. JSON mode can return exit zero with
findings, so acceptance parses every finding and rejects function or
package-wide matches, including wildcard function entries and package-only
traces with no function field. A package-only result can reflect conservative
analysis rather than a proven reachable function; it still blocks acceptance.
Module-only matches
and the real advisory DB timestamp remain in provenance rather than being
silently treated as clearance. The image retains the exact patch, updated
module licenses and corresponding-source/build evidence. An independent
runtime-ELF check verifies the declared dependency versions and scan/hash binding,
including after immutable publication. This does not prove hostile-input runtime
reachability, full-image vulnerability coverage or a working production VPN.

## Compiler and native acceptance

Gluetun uses its original no-CGO, trimpath and version/date/commit linker
flags. Stash uses the upstream static-PIE release make targets and SQLite,
osusergo/netgo tags, the exact released UI archive (SHA-256 checked), generated
backend/login assets, and original version linker values. Stash's historical
`officialBuild` feature flag is retained for behavior compatibility; this
derivative is **not** an official Stash distribution.

The locked gqlgen version cannot load Go 1.27 export data. Its generated
source is prepared separately with pinned Go 1.26.11. Its module files stay
unchanged in both stages; Gluetun permits only the hash-locked patch above.
Gluetun is compiled with Go 1.27.5 and Stash with its retained Go 1.27.4,
and acceptance checks that actual runtime ELF, not the generator toolchain.

Hosted Linux CI copies the actual rebuilt ELF out of the runtime image,
checks its compiler, flags, source binding and hash, and exercises it rather
than a helper executable. Stash serves locked native UI assets and writes,
reads and reopens a disposable synthetic SQLite database on a network-none
container. Gluetun's native startup rejects the missing default route and
reports its native unhealthy state without keys, NET_ADMIN or privileged
network workarounds. That is not acceptance of a real VPN connection.

After native acceptance, the existing Gluetun job saves that exact local image
by its immutable Docker image ID, without rebuilding or authenticating to a
registry. The helper compares the saved execution configuration, ordered layer
hashes, platform and creation metadata with the existing accepted runtime
identity, rather than assuming a Docker-local descriptor ID is a config digest.
It records that local ID, the separate config digest, archive SHA-256, byte
length and accepted ELF hash.
The existing evidence artifact retains both the JSON and
`maintained-go-gluetun-image.tar`; Stash remains JSON-only. A failed save keeps
any partial archive and the explicit pending stage for inspection, not acceptance.
The archive enables an independent complete-image scan with real APK and ELF
package coverage. Such a scan must retain UNKNOWN/unfixed/suppressed findings
and its database timestamp; it does not certify untracked vendor executables
such as `openvpn2.5`, lower-layer exposure, or production VPN behavior.

PRs never publish. After exact-head PR checks and merge, explicitly dispatch
`maintained-go-build.yaml` on master with `publish=true`. Each accepted local
artifact is pushed without rebuilding, pulled by immutable digest and its
actual ELF checked again. Evidence artifacts include immutable amd64 image
values, source revisions, compiler output and bounded behavior results.
An OCI index digest is recorded separately from its unique linux/amd64 runtime
manifest. Platform selection excludes attestation descriptors and rejects
missing or ambiguous runtimes; the selected manifest is pulled and its actual
ELF must still match the accepted local artifact before it is recorded.
Docker-local image IDs are recorded for diagnostics, not used as portable
runtime identity across an index/platform pull. Acceptance instead requires the
complete execution configuration, ordered filesystem layer hashes, platform and
creation metadata to match the accepted local image exactly, then repeats the
actual ELF/provenance checks. Evidence is retained even when publication fails;
its explicit stage distinguishes an uploaded-but-unaccepted image from an
accepted immutable publication. A successful push alone never authorizes rollout.

The Hardcover rreading-glasses factory provenance identifies revision
`97dd4a676d435abc400fac93f303a725cde6b0d9`, unavailable from public upstream
Git, commit API and codeload. The factory-matched rebuild remains unavailable;
that source has not been recovered or silently replaced. A separately approved
replacement-source line is locked in `../rreading-owned/source.json`. Its
public GPL fork preserves the selected signed PR587 base, adds the queue-owned
pending metric fix tracked in upstream issue612, and patches advisory-affected
dependencies. The separate `rreading-owned-build.yaml` publisher requires
the actual clean Go 1.27.4 image to pass original race regressions, native
TLS/API/restored-cache tests, and source plus binary advisory gates before
master-only publication. Production activation remains separate, with real-cache
and cold-factory rollback compatibility, fresh durable backup and unchanged
two-worker storage gates. PostgreSQL and its original claim are not migrated.

This proves a patched compiler and bounded native behavior, not universal
custom/intermediate TLS validation, a vulnerability-free dependency tree,
media compatibility or forensic clearance.
