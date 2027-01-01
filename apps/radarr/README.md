# Radarr

Radarr is a movie collection manager for Usenet and BitTorrent users. It can monitor multiple RSS feeds for new movies and will interface with clients and indexers to grab, sort, and rename them.

## Overview

This deployment uses the [bjw-s app-template Helm chart](https://github.com/bjw-s/helm-charts/tree/main/charts/other/app-template) with the linuxserver.io Radarr container image.

## Configuration

| Setting | Value |
|---------|-------|
| **Namespace** | `media` |
| **Node** | Scheduled on an eligible worker |
| **Storage Class** | `longhorn` |
| **Config PVC Size** | 1Gi |
| **User/Group** | PUID=1000, PGID=1000 |
| **Timezone** | America/Los_Angeles |
| **Media Mount** | `media-root` PVC at `/media/Movies` and `/media/torrents` |
| **Service Type** | ClusterIP (internal only) |
| **Ingress** | `radarr.homelab` |
| **Port** | 7878 |
| **TLS** | Enabled via cert-manager with `cluster-ca` ClusterIssuer |

## Resource Limits

| Component | CPU Request | CPU Limit | Memory Request | Memory Limit |
|-----------|-------------|-----------|----------------|--------------|
| Radarr | 100m | 1000m (1 core) | 256Mi | 1Gi |

## Access

- **HTTPS**: `https://radarr.homelab` (via Traefik ingress with TLS)

## Port Forwarding (for debugging)

To access Radarr directly via port forwarding:
```bash
kubectl port-forward -n media svc/radarr 7878:7878
```
Then access at: `http://localhost:7878`

## Files

- `helmrelease.yaml` - HelmRelease using bjw-s app-template chart
- `pvc.yaml` - 1Gi Longhorn PVC for config storage
- `configmap.yaml` - Environment variables (PUID, PGID, TZ)
- `ingress.yaml` - Traefik ingress for radarr.homelab
- `certificate.yaml` - TLS certificate via cert-manager
- `kustomization.yaml` - Kustomize configuration

## Purpose

Radarr automates the management of movies:
- Monitors for new releases and quality upgrades
- Searches indexers (via Prowlarr) for releases
- Sends download requests to SABnzbd
- Organizes and renames files after download
- Updates library metadata

## Directory Structure

- `/media/Movies` - `movies` subdirectory of `media-root`
- `/media/torrents` - `downloads/torrents` subdirectory of `media-root`

## Migration

Radarr 7 applies SQLite migration 243 to the existing movie file audio and
subtitle metadata. Before upgrading, verify the database, a fresh Longhorn
snapshot and completed backup of `radarr-config`. Start only when idle.
`Recreate` keeps one writer and `/ping` gates readiness.

Compare movie, file and media-info counts, quality profiles, download clients,
indexers and both media mounts with the pre-upgrade baseline. If migration
fails, stop the writer and restore the pre-upgrade config to a separate volume
before reverting the image. Never start Radarr 6 against the migrated database.

## Environment Variables

Configured via ConfigMap:
- `PUID=1000` - User ID for file permissions
- `PGID=1000` - Group ID for file permissions
- `TZ=America/Los_Angeles` - Timezone for scheduling

## Integration

Future downloads use the shared High 10 H.264 rejection policy described
in [Sonarr's TV codec compatibility section](../sonarr/README.md#tv-codec-compatibility).
It leaves normal H.264 and HEVC available and does not launch replacement searches.

Radarr integrates with:
- **Prowlarr**: For indexer management
- **SABnzbd**: For downloading content
- **Plex**: For media library updates
