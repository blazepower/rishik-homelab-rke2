#!/usr/bin/env bash
set -euo pipefail

candidate=${1:?supply the locally built image}
previous=postgres:16.15-alpine@sha256:aa6cb33cf4c19c765cefcf48d96176258800870a9a1e930ad126200f9d825139
mount=/var/lib/postgresql/data
network="rreading-pg-$$"
container=
volume=
cleanup() {
  if [[ -n "$container" ]]; then docker rm -fv "$container" >/dev/null; fi
  if [[ -n "$volume" ]]; then docker volume rm "$volume" >/dev/null; fi
  docker network rm "$network" >/dev/null
}

docker pull --platform linux/amd64 "$previous"
test "$(docker image inspect -f '{{.Config.User}} {{len .RootFS.Layers}}' "$candidate")" = '999:999 1'
docker run --rm --network none "$candidate" sh -ec '
  for f in /usr/local/bin/gosu /usr/local/bin/su-exec; do
    test ! -e "$f" && test ! -L "$f" || exit 1
  done
  test -s /usr/lib/libnss_wrapper.so
  test "$(postgres --version)" = "postgres (PostgreSQL) $PG_VERSION"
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
  container=$(docker run -d "${options[@]}" -v "$volume:$mount" "$1")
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
  docker exec "$container" sh -ec '
    test "$(stat -c %u:%g:%a /var/lib/postgresql/data)" = 0:999:2775
    test "$(stat -c %u:%g:%a "$PGDATA")" = 999:999:700
    test "$(cat "$PGDATA/PG_VERSION")" = 16
    grep -Fx "host all all all scram-sha-256" "$PGDATA/pg_hba.conf"
    PGPASSWORD="$POSTGRES_PASSWORD" psql -X -w -h "$(hostname)" -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT 1"
  '
  test "$(sql "SELECT datcollate,datctype,datlocprovider,pg_encoding_to_char(encoding) FROM pg_database WHERE datname=current_database()")" = 'en_US.utf8|en_US.utf8|c|UTF8'
  test "$(sql 'SELECT extname,extversion FROM pg_extension')" = 'plpgsql|1.0'
}
stop() {
  docker stop -t 30 "$container" >/dev/null
  test "$(docker inspect -f '{{.State.ExitCode}}' "$container")" = 0
  docker rm "$container" >/dev/null
  container=
}

docker run --rm "${options[@]}" --tmpfs "$mount:uid=0,gid=999,mode=2775" \
  "$candidate" docker-enforce-initdb.sh

for initial in "$previous" "$candidate"; do
  echo "Initializing $initial and reopening with $candidate"
  volume=$(docker volume create)
  # Model the kubelet's fsGroup ownership on an empty PVC, without running postgres as root.
  docker run --rm --network none --user 0:999 --cap-drop ALL --security-opt no-new-privileges \
    --mount "type=volume,src=$volume,dst=$mount,volume-nocopy" --entrypoint sh "$candidate" \
    -ec 'chgrp 999 /var/lib/postgresql/data; chmod 2775 /var/lib/postgresql/data'
  start "$initial"
  sql 'CREATE TABLE fixture (id int PRIMARY KEY); INSERT INTO fixture VALUES (42)'
  cluster=$(sql 'SELECT system_identifier FROM pg_control_system()')
  auth=$(docker exec "$container" sha256sum "$mount/pgdata/pg_hba.conf")
  stop

  docker run --rm "${options[@]}" -v "$volume:$mount" "$candidate" docker-ensure-initdb.sh
  start "$candidate"
  test "$(sql 'SHOW server_version_num')" = 160016
  test "$(sql 'SELECT system_identifier FROM pg_control_system()')" = "$cluster"
  test "$(docker exec "$container" sha256sum "$mount/pgdata/pg_hba.conf")" = "$auth"
  test "$(sql 'UPDATE fixture SET id=id+1 RETURNING id')" = 43
  stop
  docker volume rm "$volume" >/dev/null
  volume=
done
