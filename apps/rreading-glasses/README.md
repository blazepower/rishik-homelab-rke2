# rreading-glasses

rreading-glasses is a metadata backend service that enhances book information by integrating with Hardcover.app API.

## Overview

- **Image**: `docker.io/blampe/rreading-glasses:hardcover`
- **Port**: 8080
- **Access**: Internal only (ClusterIP service, no ingress)
- **Namespace**: media
- **Node**: rishik-worker1

## Architecture

rreading-glasses consists of two components:
1. **Application Container**: The metadata service
2. **PostgreSQL Database**: Data persistence for cached metadata

## Storage

- **PostgreSQL PVC**: 8Gi Longhorn volume for database data

## Configuration

### Environment Variables (via SealedSecret)

- `HARDCOVER_API_KEY` reads only the bare token from
  `media/hardcover-sync-credentials`, not the sync job's Bookshelf key.
  Store it without a `Bearer ` prefix or trailing newline.
- `HARDCOVER_AUTH` must follow `HARDCOVER_API_KEY` in the environment list.
  Kubernetes expands `Bearer $(HARDCOVER_API_KEY)` before startup. RReading
  sends this value unchanged as `Authorization`, so a prefixed token would
  send the prefix twice.
- `POSTGRES_PASSWORD` still reads `rreading-glasses-credentials/POSTGRES_PASSWORD`,
  shared with PostgreSQL.

### PostgreSQL Configuration

- Database: `rreading_glasses`
- User: `rreading_user`
- Port: 5432
- Service: `rreading-glasses-postgresql`

The owned-image workflow runs the full native acceptance against both PostgreSQL
16 (the deployed major) and 19 using separate disposable databases. Publication
waits for both matrix jobs and reuses the exact PostgreSQL 16-tested image; it
does not upgrade or migrate the production database.

### Non-root PostgreSQL rebuild

`postgresql.yaml` pins the accepted `ghcr.io/blazepower/rreading-postgresql`
image from [build 53302423867](https://github.com/blazepower/rishik-homelab-rke2/actions/runs/53302423867).
Track upstream patches in the Dockerfile, not by changing the deployment to
an unmodified `postgres` image.

The [database recipe](../_shared/rreading-postgresql/Dockerfile) uses the
official PostgreSQL 16.16 Alpine 3.24 filesystem without `gosu` or its
`su-exec` alias. BuildKit fetches SHA-256-pinned `busybox`, `busybox-binsh`,
`ssl_client` and `krb5-libs` APKs from Alpine 3.24 main for amd64. `apk`
checks their signatures offline with the base image's keys. When Alpine
supersedes a package, refresh its URL, checksum and `verify.sh` version together.
The image is for UID/GID 999 only; the upstream root entrypoint is unsupported.
It requires the existing group-writable mount at `/var/lib/postgresql/data`
and `PGDATA=/var/lib/postgresql/data/pgdata`.

`rreading-postgresql-build.yaml` checks the installed APK versions, fresh
initialization and reopening a disposable database created by the pinned
non-root 16.16 image with the same restrictions, locale, PL/pgSQL and
SCRAM configuration. Dispatch on `master` with `publish=true` to publish the
tested image. Confirm the cluster can pull the reported GHCR digest before
pinning it in `postgresql.yaml` in a separate release. No dump/restore is
required; review the [16.16 reindex notes](https://www.postgresql.org/docs/release/16.16/)
before rollout.

## Sealing Secrets

Rotate Hardcover only in [Hardcover Sync](../hardcover-sync/README.md#sealing-secrets).
Do not copy it into the database Secret or replace the database password
when rotating Hardcover.

For a new database only, seal a generated password from a protected file
without a trailing newline:

```bash
kubectl create secret generic rreading-glasses-credentials \
  --namespace=media \
  --from-file=POSTGRES_PASSWORD=/secure/rreading-postgres-password \
  --dry-run=client -o yaml | \
kubeseal --format yaml \
  --controller-name=sealed-secrets \
  --controller-namespace=flux-system \
  > apps/rreading-glasses/sealedsecret-rreading-glasses-credentials.yaml
```

## Security

### Pod Security
- Runs as non-root user (UID 1000, GID 1000)
- FSGroup set to 1000 for volume permissions
- All capabilities dropped
- Read-only root filesystem where possible

### Network Policy
- **Ingress**: Only accepts connections from Bookshelf on port 8080
- **Egress**: 
  - DNS (port 53)
  - PostgreSQL database (port 5432) within media namespace
  - HTTPS (port 443) for Hardcover.app API access

## Resource Limits

### Application
- **Requests**: 50m CPU, 128Mi memory
- **Limits**: 200m CPU, 256Mi memory

### PostgreSQL
- **Requests**: 50m CPU, 128Mi memory
- **Limits**: 200m CPU, 256Mi memory

## Integration

### Used By
- **Bookshelf**: Connects to `http://rreading-glasses:8080` for enhanced metadata

## Troubleshooting

### Check pod status
```bash
kubectl get pods -n media -l app.kubernetes.io/name=rreading-glasses
kubectl get pods -n media -l app.kubernetes.io/name=postgresql
```

### View application logs
```bash
kubectl logs -n media -l app.kubernetes.io/name=rreading-glasses
```

### View PostgreSQL logs
```bash
kubectl logs -n media -l app.kubernetes.io/instance=rreading-glasses-postgresql
```

### Test database connection
```bash
kubectl exec -n media -it <rreading-glasses-pod> -- wget -O- http://rreading-glasses-postgresql:5432
```

### Check database health
```bash
kubectl exec -n media -it <postgresql-pod> -- pg_isready -U rreading_user -d rreading_glasses
```

### Hardcover returns 400 or 401
After rotation, confirm the RReading pod was recreated to pick up the new
environment value. Request a known, uncached `/work/<hardcover-id>` from an
allowed client and confirm it returns the expected metadata without an upstream
400 or 401. A cache hit or health check does not exercise authentication. Do not dump
Secrets, environment variables or request headers.

## API Endpoints

The service exposes these endpoints:
- `/health` - Health check endpoint
- `/book/<edition-id>` - Book edition lookup
- `/work/<hardcover-id>` - Work metadata lookup

## Notes

- This service is internal-only and should not be exposed via ingress
- The PostgreSQL database is dedicated to this service
- Metadata is cached in PostgreSQL to reduce API calls to Hardcover.app
- Ensure you have a valid Hardcover.app API key before deployment
- The service will fail to start without proper database credentials
