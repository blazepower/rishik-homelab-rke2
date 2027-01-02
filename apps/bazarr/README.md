# Bazarr

Bazarr is a companion application to Sonarr and Radarr that manages and downloads subtitles based on your requirements.

## Overview

This deployment uses the [bjw-s app-template Helm chart](https://github.com/bjw-s/helm-charts/tree/main/charts/other/app-template) with the linuxserver.io Bazarr container image.

## Configuration

| Setting | Value |
|---------|-------|
| **Namespace** | `media` |
| **Node** | `rishik-worker1` (pinned via nodeSelector) |
| **Storage Class** | `longhorn` |
| **Config PVC Size** | 1Gi |
| **User/Group** | PUID=1000, PGID=1000 |
| **Timezone** | America/Los_Angeles |
| **Media Mount** | `/media/rishik/Expansion` → `/media` (hostPath) |
| **Service Type** | ClusterIP (internal only) |
| **Ingress** | `bazarr.homelab` |
| **Port** | 6767 |
| **TLS** | Enabled via cert-manager with `cluster-ca` ClusterIssuer |

## Resource Limits

| Component | CPU Request | CPU Limit | Memory Request | Memory Limit |
|-----------|-------------|-----------|----------------|--------------|
| Bazarr | 100m | 1000m (1 core) | 256Mi | 1536Mi |

Bazarr hit its previous 1Gi container limit during repeated subtitle search
windows. The HelmRelease limits the job queue to two concurrent jobs and
queries providers sequentially within each search. These Dynaconf overrides
take precedence over the corresponding UI settings. Searches may take longer.
Check `memory.peak` and `memory.events` in the app's cgroup after scheduled
searches; periodic working-set samples missed the short spikes.

## Certifi and CA overlays

The application and both CA init containers pin `v1.6.3-ls379`. It includes
Certifi 2026.10.23 and preserves the Python 3.12 pip path. Keep the OS and
both Certifi packages mounted read-only even when the vendor stores pass.
The `ls380` rebuild moves pip to Python 3.14; before adopting it, update the
copy script, filter paths and Helm mounts together or `ca-copy` will fail.

## Access

- **HTTPS**: `https://bazarr.homelab` (via Traefik ingress with TLS)

## Port Forwarding (for debugging)

To access Bazarr directly via port forwarding:
```bash
kubectl port-forward -n media svc/bazarr 6767:6767
```
Then access at: `http://localhost:6767`

## Files

- `helmrelease.yaml` - HelmRelease using bjw-s app-template chart
- `pvc.yaml` - 1Gi Longhorn PVC for config storage
- `configmap.yaml` - Environment variables (PUID, PGID, TZ)
- `ingress.yaml` - Traefik ingress for bazarr.homelab
- `certificate.yaml` - TLS certificate via cert-manager
- `kustomization.yaml` - Kustomize configuration

## Purpose

Bazarr automates subtitle management:
- Monitors Sonarr and Radarr libraries
- Searches for subtitles in multiple languages
- Downloads and organizes subtitle files
- Supports multiple subtitle providers
- Handles subtitle synchronization

## Setup

This is a new setup (not migrated from backup). Initial configuration required:
1. Connect to Sonarr and Radarr APIs
2. Configure subtitle languages
3. Add subtitle providers
4. Set download preferences

## Environment Variables

Configured via ConfigMap:
- `PUID=1000` - User ID for file permissions
- `PGID=1000` - Group ID for file permissions
- `TZ=America/Los_Angeles` - Timezone for scheduling

Set directly in the HelmRelease:
- `DYNACONF_GENERAL__CONCURRENT_JOBS=2` - Job queue concurrency
- `DYNACONF_GENERAL__MULTITHREADING=false` - Sequential provider queries

## Integration

Bazarr integrates with:
- **Sonarr**: For TV show subtitle management
- **Radarr**: For movie subtitle management
- Accesses media files via shared `/media` mount
