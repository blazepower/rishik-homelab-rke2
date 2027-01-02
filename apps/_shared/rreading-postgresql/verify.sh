#!/usr/bin/env bash
set -euo pipefail

candidate=${1:?supply the locally built image}
previous=ghcr.io/blazepower/rreading-postgresql@sha256:6f4258315b36b48ad7874a0b4674a0fc9c90a325ce37fe22fa4395f82fc8e228
mount=/var/lib/postgresql/data
network="rreading-pg-$$"
container=
volume=
cleanup() {
  if [[ -n "$container" ]]; then docker rm -fv "$container" >/dev/null; fi
  if [[ -n "$volume" ]]; then docker volume rm "$volume" >/dev/null; fi
  docker network rm "$network" >/dev/null
}
expect() {
  if [[ "$2" != "$3" ]]; then
    printf '%s: expected %s, got %s\n' "$1" "$2" "$3" >&2
    exit 1
  fi
  printf '%s: %s\n' "$1" "$3"
}

docker pull --platform linux/amd64 "$previous"
expect 'Image user and layer count' '999:999 1' "$(docker image inspect -f '{{.Config.User}} {{len .RootFS.Layers}}' "$candidate")"
docker run --rm --network none "$candidate" sh -ec '
  for pkg in busybox=1.37.0-r35 busybox-binsh=1.37.0-r35 ssl_client=1.37.0-r35 krb5-libs=1.22.5-r0; do
    apk info --exists "$pkg" || { echo "Missing required package: $pkg" >&2; exit 1; }
  done
  for f in /usr/local/bin/gosu /usr/local/bin/su-exec; do
    if test -e "$f" || test -L "$f"; then echo "Unexpected helper: $f" >&2; exit 1; fi
  done
  test -s /usr/lib/libnss_wrapper.so || { echo "Missing nss_wrapper" >&2; exit 1; }
  test "$(postgres --version)" = "postgres (PostgreSQL) $PG_VERSION" || { postgres --version >&2; exit 1; }
'
inventory() {
  docker run --rm --network none "$1" sh -ec '
    cat /etc/alpine-release
    grep -A1 -E "^P:(musl|icu-libs|icu-data-full|nss_wrapper)$" /lib/apk/db/installed
    ls -1 /usr/local/share/postgresql/extension/*.control
  '
}
baseline=$(inventory "$previous")
updated=$(inventory "$candidate")
diff -u <(echo "$baseline") <(echo "$updated")

docker network create --internal "$network" >/dev/null
trap cleanup EXIT
options=(--network "$network" --user 999:999 --cap-drop ALL --security-opt no-new-privileges
  --memory 512m --cpus 0.5 -e PGDATA="$mount/pgdata" -e POSTGRES_DB=rreading_glasses
  -e POSTGRES_USER=rreading_user -e POSTGRES_PASSWORD=synthetic-disposable-only)
db=(-U rreading_user -d rreading_glasses)
sql() {
  docker exec "$container" psql -XAtq -v ON_ERROR_STOP=1 "${db[@]}" -c "$1"
}
start() {
  container=$(docker run -d "${options[@]}" "${pvc[@]}" "$1")
  # The temporary init server listens only on the Unix socket.
  for _ in {1..60}; do
    if docker exec "$container" pg_isready -q -h 127.0.0.1 "${db[@]}"; then break; fi
    sleep 1
  done
  if ! docker exec "$container" pg_isready -h 127.0.0.1 "${db[@]}"; then
    docker logs "$container"
    exit 1
  fi
  docker exec "$container" pg_isready "${db[@]}"
  expect 'PVC UID:GID:mode' 0:999:2775 "$(docker exec "$container" stat -c %u:%g:%a "$mount")"
  expect 'PGDATA UID:GID:mode' 999:999:700 "$(docker exec "$container" stat -c %u:%g:%a "$mount/pgdata")"
  expect 'Data major' 16 "$(docker exec "$container" cat "$mount/pgdata/PG_VERSION")"
  docker exec "$container" sh -ec '
    grep -Fxq "host all all all scram-sha-256" "$PGDATA/pg_hba.conf" || { echo "Missing host SCRAM rule" >&2; exit 1; }
    PGPASSWORD="$POSTGRES_PASSWORD" psql -X -w -h "$(hostname)" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT 1"
  '
  expect 'Locale and encoding' 'en_US.utf8|en_US.utf8|c|UTF8' \
    "$(sql "SELECT datcollate,datctype,datlocprovider,pg_encoding_to_char(encoding) FROM pg_database WHERE datname=current_database()")"
  expect 'Extensions' 'plpgsql|1.0' "$(sql 'SELECT extname,extversion FROM pg_extension')"
}
stop() {
  docker stop -t 30 "$container" >/dev/null
  expect 'Shutdown status' 0 "$(docker inspect -f '{{.State.ExitCode}}' "$container")"
  docker rm "$container" >/dev/null
  container=
}

docker run --rm "${options[@]}" --tmpfs "$mount:uid=0,gid=999,mode=2775" \
  "$candidate" docker-enforce-initdb.sh

for initial in "$previous" "$candidate"; do
  echo "Initializing $initial and reopening with $candidate"
  volume=$(docker volume create)
  # Disable copy-up on every mount: the first database start still sees an empty volume,
  # so Docker would otherwise replace the kubelet-style ownership with the image directory's.
  pvc=(--mount "type=volume,src=$volume,dst=$mount,volume-nocopy")
  docker run --rm --network none --user 0:999 --cap-drop ALL --security-opt no-new-privileges \
    "${pvc[@]}" --entrypoint sh "$candidate" \
    -ec 'chgrp 999 /var/lib/postgresql/data; chmod 2775 /var/lib/postgresql/data'
  start "$initial"
  sql 'CREATE TABLE fixture (id int PRIMARY KEY); INSERT INTO fixture VALUES (42)'
  cluster=$(sql 'SELECT system_identifier FROM pg_control_system()')
  auth=$(docker exec "$container" sha256sum "$mount/pgdata/pg_hba.conf")
  stop

  docker run --rm "${options[@]}" "${pvc[@]}" "$candidate" docker-ensure-initdb.sh
  start "$candidate"
  expect 'Server version' 160016 "$(sql 'SHOW server_version_num')"
  [[ "$(sql 'SELECT system_identifier FROM pg_control_system()')" == "$cluster" ]] || { echo 'Cluster identifier changed' >&2; exit 1; }
  [[ "$(docker exec "$container" sha256sum "$mount/pgdata/pg_hba.conf")" == "$auth" ]] || { echo 'pg_hba.conf changed' >&2; exit 1; }
  expect 'Retained row after update' 43 "$(sql 'UPDATE fixture SET id=id+1 RETURNING id')"
  stop
  docker volume rm "$volume" >/dev/null
  volume=
done
