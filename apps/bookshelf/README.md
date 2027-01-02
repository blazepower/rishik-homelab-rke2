# Bookshelf

Bookshelf is a Readarr fork optimized for book management in the homelab environment.

## Public CA guard

Before the unchanged Bookshelf entrypoint runs, `ca-copy` uses the same
digest as the application to snapshot public trust into an
`emptyDir`; the shared exact-SPKI guard removes the eleven policy keys.
The complete `/etc/ssl` (including the bundle alias) and both vendor source
directories are mounted read-only. Guard init containers never mount user PVCs.
Private/custom application trust is not rewritten. This is public PEM mitigation,
not certification of Bookshelf's .NET/custom chain handling or rollout approval.
See `.github/security/fleet-native-app-ca-report.json` and the isolated checks:
`python .github/scripts/test-native-app-ca-hardening.py --registry --docker --render`.

## Overview

- **Image**: `ghcr.io/blazepower/bookshelf-compat` (digest-pinned compatibility derivative of `hardcover-v0.4.20.91`)
- **Port**: 8787
- **Access URL**: https://bookshelf.homelab
- **Namespace**: media
- **Node**: rishik-worker1

## Architecture

Bookshelf serves as the primary book management interface, integrating with:
- **rreading-glasses**: Metadata backend for enhanced book information
- **Shared Media**: Accesses `/media/rishik/Expansion/books` for book storage

## Storage

- **Config PVC**: 1Gi Longhorn volume for application configuration
- **Media Mount**: `media-root` PVC with separate book and torrent subpaths
  - Books are stored at: `/media/books`
  - Torrent downloads are mounted at `/media/torrents` from the same
    `media-root` claim, matching qBittorrent's paths.

### qBittorrent integration

The persistent Bookshelf download-client settings use
`qbittorrent.media.svc.cluster.local:8080` with category `books`.
Configure credentials in the application, not in Git.
The NetworkPolicy permits this connection on TCP 8080.

The qBittorrent `books` category saves new downloads to
`/media/torrents/complete/books`. Do not use `/media/books` as qBittorrent's
save path: that path is not a persistent mount in its container.
Bookshelf imports completed books into `/media/books`; Calibre-Web's staging
bridge then discovers the imported EPUBs. Keep completed-download removal
disabled for this client so book torrents remain available for seeding.

The `compat` directory contains the qBittorrent 5.2 authentication patch for
the exact deployed upstream source revision
`f6f6f4be7ec052558fe804c68ecfcdb7da98ed45`. It accepts an authentication challenge
during API detection, handles successful HTTP 204 logins, and retries expired
sessions once while continuing to reject invalid credentials.
`bookshelf-compat-build.yaml` runs the focused upstream-project tests on Linux
and replaces only `Readarr.Core.dll` in the application. The Dockerfile also
installs signed `brotli-libs=1.1.1-r0`, `libcrypto3=3.3.7-r2` and
`libssl3=3.3.7-r2` from the factory's Alpine 3.21 main branch. Alpine 3.21
[receives fixes only on request](https://alpinelinux.org/releases/); this is a
targeted backport, not a supported-base migration or a .NET upgrade.

Before publication, `compat/verify-image.py` checks the exact package inventory,
library hashes and links, tested assembly, unchanged runtime configuration and
remaining filesystem (including public trust stores). When refreshing the pins,
update the verifier with SHA-256 hashes of the corresponding x86_64 APK library
payloads. The build also starts Bookshelf without external networking, using
temporary config, the CA overlay and the application capability set.
Published releases have unique tags; deploy only the reported immutable digest.
The selected image and its factory binding are recorded in
`.github/security/bookshelf-compat-runtime.json`, with the Linux publication
and filesystem-comparison evidence.
The pinned public upstream source plus `compat/qbittorrent-auth.patch` provide
the corresponding source for the replacement assembly under GPL-3.0.

## Configuration

Environment variables are managed via ConfigMap:
- `PUID`: 1000
- `PGID`: 1000
- `TZ`: America/Los_Angeles

## Security

### Pod Security
- The image entrypoint starts as root and uses `PUID=1000`, `PGID=1000`
- FSGroup set to 1000 for volume permissions
- All capabilities dropped except `CHOWN`, `SETUID` and `SETGID`

### Network Policy
- **Ingress**: Traefik, Tailscale, Prowlarr and hardcover-sync on port 8787
- **Egress**: 
  - DNS (port 53)
  - HTTPS (ports 80, 443) for general internet access
  - rreading-glasses (8080/8788), Prowlarr (9696), qBittorrent and SABnzbd (8080) in `media`

## Resource Limits

- **Requests**: 100m CPU, 256Mi memory
- **Limits**: 1000m CPU, 1Gi memory

## Access

Once deployed, access Bookshelf at: https://bookshelf.homelab

Initial setup will guide you through:
1. Creating admin user
2. Configuring book root path: `/media/books`
3. Connecting to rreading-glasses metadata service

## Integration with rreading-glasses

Bookshelf connects to rreading-glasses for enhanced metadata:
- Service endpoint: `http://rreading-glasses:8080`
- Configure in Bookshelf Settings → Metadata

## Troubleshooting

### Check pod status
```bash
kubectl get pods -n media -l app.kubernetes.io/name=bookshelf
```

### View logs
```bash
kubectl logs -n media -l app.kubernetes.io/name=bookshelf
```

### Verify network connectivity to rreading-glasses
```bash
kubectl exec -n media -it <bookshelf-pod> -- wget -O- http://rreading-glasses:8080/health
```

### Check PVC
```bash
kubectl get pvc -n media bookshelf-config
```

### Verify media mount
```bash
kubectl exec -n media -it <bookshelf-pod> -- ls -la /media/books
```

## Notes

- Bookshelf requires the books directory to exist at `/media/books` on the host
- The media mount is read-write to allow Bookshelf to organize and manage files
- Initial configuration may take a few minutes as Bookshelf indexes existing books
