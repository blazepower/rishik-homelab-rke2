# qBittorrent with ProtonVPN

qBittorrent torrent client running behind ProtonVPN WireGuard VPN via gluetun sidecar.

## Public CA guards

Separate stock-image snapshots and shared eleven-key SPKI filtering protect qBittorrent and Gluetun
before **any** normal container starts. Separate `emptyDir` stores mount each
image's complete `/etc/ssl` and both source directories read-only; no user PVC is
mounted into guard init. The port gate runs after the guards and hands
control to LinuxServer's original `/init`.

Public PEM mitigation is **not** Qt/qbt-.NET/Go/custom/VPN chain certification.
Credentialed VPN startup is not part of the isolated tests. All isolated
image execution has no outbound networking; no real configs or media are used.
See `.github/security/qbittorrent-runtime.json` for the current image and
`.github/security/fleet-native-app-ca-report.json` for the historical audit. Checks:
`python .github/scripts/test-native-app-ca-hardening.py --registry --docker --render`.
The separate Qt acceptance gate checks native TLS, loopback port/interface
updates and the empty HTTP 204 login with cookie reuse expected by Bookshelf.
Verify the actual VPN, `tun0` binding, forwarded port and Bookshelf after rollout.

## Architecture

- **gluetun**: VPN container providing WireGuard tunnel to ProtonVPN
- **qBittorrent**: Torrent client sharing gluetun's network namespace
- All qBittorrent traffic is forced through VPN (kill switch enabled)
- Port forwarding enabled for better speeds and seeding

### Forwarded port binding

ProtonVPN assigns a dynamic port, not a fixed one. Before the first tracker
announce, the app waits for an IPv4 address on `tun0` and a valid port in
Gluetun's shared `forwarded_port` file. It passes `TORRENTING_PORT` to
LinuxServer's launcher instead of starting with the previous saved port.
The WebUI stays unready while waiting for the lease.

Every 15 seconds `seed-policy` compares the live Web API port and interface
with the lease and `tun0`. After a change it verifies both before requesting
a tracker reannounce for running torrents only. Failed updates are retried;
an absent or invalid lease never selects a fallback port. The on-disk
configuration may show the old port until shutdown; check the live WebUI.

### MyAnonamouse dynamic seedbox authorization

The `vpn-sync` sidecar registers a changed VPN exit address through
`https://t.myanonamouse.net/json/dynamicSeedbox.php`. The `www` host is not
the seedbox API. Its `mam-credentials` Secret must contain a valid `MAM_ID`
session with **Allow Session to set Dynamic Seedbox** enabled and an IP/ASN
restriction compatible with the VPN.

The updater follows [MAM's reference client](https://github.com/myanonamouse/seedboxapi/blob/main/wrapper.sh)
for the endpoint and `mam_id` cookie. It records an address only after a
completed HTTP 200 with `"Success": true`. On a failed HTTP 200 or 4xx response,
the updater recognizes the reference client's messages without printing the
response, cookie or IP. These fixed diagnostics delay another attempt for that
exit by one hour (12 five-minute polls):

| Log reason | Action |
|---|---|
| `invalid_session` | Verify or renew the MAM session. |
| `no_session_cookie` | Check that `vpn-sync` receives `MAM_ID` from `mam-credentials`. |
| `change_too_recent` | Wait for MAM's update window; do not rotate the session for this message. |
| `access_denied` | Other HTTP 401/403: check session validity, Dynamic Seedbox permission and IP/ASN restrictions. |

A different unregistered exit is tried as soon as detected. Other failures,
including incomplete transfers and server errors, retry on the next poll.
The cache and cooldown are local to the running sidecar.

Working tracker announces on a previously registered IP do not confirm that
the updater can register a new one. [HTTP 403](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.4)
alone does not prove that the session expired. If the session is invalid,
enter a replacement through a masked prompt and publish only its
encrypted SealedSecret. The sidecar reads `MAM_ID` at startup, so it needs a
rollout to pick up a replacement. Confirm a new registration success in
`vpn-sync` logs rather than relying on tracker status.

## qBittorrent 5 migration

The deployment pins LinuxServer `5.3.2_v2.1.3-ls498` (qBittorrent 5.3.2
with libtorrent 2.1.3 and `brotli-libs` 1.2.1-r0 on amd64).

- Back up the `qbittorrent-config` PVC before rollout. Let the pod stop
  cleanly; migrated 5.x state may not be safe to downgrade to 4.x.
- Web API automation must use `stoppedUP` and the `start`/`stop` endpoints;
  the seed-policy sidecar follows these 5.x semantics.
- Useful 5.x additions include faster resume-data loading, category-level
  share limits, a separate tracker-status filter, and improved WebUI table
  performance.

## Access

- Local: https://qbittorrent.homelab
- Tailscale: https://qbittorrent (via Tailscale network)

## Default Credentials

On first run, qBittorrent generates a random password. Check the logs:

```bash
kubectl logs -n media -l app.kubernetes.io/name=qbittorrent -c app | grep password
```

Default username: `admin`

## Verify VPN Connection

Check that qBittorrent is using VPN IP:

```bash
# Check gluetun public IP
kubectl exec -n media deploy/qbittorrent -c gluetun -- wget -qO- ifconfig.me

# Check port forwarding status
kubectl logs -n media -l app.kubernetes.io/name=qbittorrent -c gluetun | grep -i "port forward"
```

## Arr Stack Integration

### Sonarr/Radarr Configuration

Add qBittorrent as a download client:

| Setting | Value |
|---------|-------|
| Host | `qbittorrent.media.svc.cluster.local` |
| Port | `8080` |
| Username | `admin` |
| Password | (from logs above) |
| Category | `tv` (Sonarr) / `movies` (Radarr) |

### Recommended qBittorrent Settings

In qBittorrent WebUI → Options → Downloads:

- **Default Save Path**: `/media/torrents/complete`
- **Keep incomplete in**: `/media/torrents/incomplete`

Category paths (auto-created):
- Category `tv`: `/media/torrents/complete/tv`
- Category `movies`: `/media/torrents/complete/movies`

This enables hardlinks when Sonarr/Radarr import files to `/media/tv` or `/media/movies`.

## Security - Executable Blocking

qBittorrent is configured to skip downloading dangerous executable files. This protects against fake releases containing malware.

### Excluded File Names

Files matching these patterns are automatically marked "do not download" - the torrent completes without them.

| Setting | Value |
|---------|-------|
| `excluded_file_names_enabled` | `true` |
| `excluded_file_names` | 110+ wildcard patterns |

### Blocked Extension Categories

| Category | Extensions |
|----------|------------|
| Windows Executables | *.exe, *.com, *.scr, *.pif, *.msi, *.msix, *.msp, *.mst, *.msu, *.dll, *.ocx, *.drv, *.sys, *.cpl, *.bin |
| Scripts - Windows | *.bat, *.cmd, *.vbs, *.vbe, *.vb, *.js, *.jse, *.ws, *.wsf, *.wsc, *.wsh, *.ps1, *.ps1xml, *.ps2, *.ps2xml, *.psc1, *.psc2, *.psm1, *.msh, *.msh1, *.msh2, *.mshxml |
| Scripts - Cross-platform | *.pl, *.sh, *.csh, *.ksh |
| Shortcuts/Links | *.lnk, *.url, *.scf, *.appref-ms, *.website, *.search-ms |
| HTML Applications | *.hta, *.htc, *.mht, *.mhtml, *.xbap |
| Java/JVM | *.jar, *.class, *.jnlp |
| Registry/Config | *.reg, *.inf, *.ins, *.isp, *.job |
| Office Macro-enabled | *.docm, *.dotm, *.xlsm, *.xltm, *.xlam, *.pptm, *.potm, *.ppam, *.ppsm, *.sldm, *.vsdm, *.vstm, *.vssm |
| Access Database | *.ade, *.adp, *.mda, *.mdb, *.mde, *.mdt, *.mdw, *.mdz, *.accda, *.accdb, *.accde, *.accdr |
| Disk Images | *.iso, *.img, *.vhd, *.vhdx |
| Archives (select) | *.cab, *.arj, *.lha, *.lzh, *.ace |
| Windows System | *.gadget, *.diagcab, *.diagcfg, *.diagpkg, *.appinstaller, *.application, *.appx, *.appxbundle, *.settingcontent-ms |
| Legacy/Other | *.chm, *.hlp, *.pcd, *.sct, *.shb, *.grp, *.bas, *.fxp, *.prg, *.crt, *.cer, *.der |

### Sources

Extension list based on:
- [dobin/badfiles](https://github.com/dobin/badfiles) - Curated dangerous file extensions database
- [Microsoft Outlook blocked extensions](https://support.microsoft.com/en-us/office/blocked-file-types-in-outlook)
- [Cleanuparr qBittorrent guide](https://cleanuparr.github.io/Cleanuparr/docs/setup-scenarios/qbit-built-in/)

## Troubleshooting

### VPN not connecting

```bash
kubectl logs -n media -l app.kubernetes.io/name=qbittorrent -c gluetun
```

### qBittorrent not accessible

Ensure gluetun is healthy first - qBittorrent depends on it:

```bash
kubectl get pods -n media -l app.kubernetes.io/name=qbittorrent
kubectl describe pod -n media -l app.kubernetes.io/name=qbittorrent
```

### Port forwarding not working

ProtonVPN port forwarding requires:
1. NAT-PMP enabled when generating WireGuard config
2. P2P-enabled server selected
3. ProtonVPN Plus or higher plan
