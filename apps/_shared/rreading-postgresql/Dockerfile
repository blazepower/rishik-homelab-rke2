FROM scratch AS packages
ADD --checksum=sha256:a3b1ce37f7196f6996a01815b530cbabbef2240880d453302b5a6e5bc9f24dc2 \
    https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/busybox-1.37.0-r35.apk /apks/
ADD --checksum=sha256:be137b9cc3e728ce2535d1f32eaeb7700865e7595562c61a2962913e21bf7b6e \
    https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/busybox-binsh-1.37.0-r35.apk /apks/
ADD --checksum=sha256:80d68aab6e9dbab419e3c0b1db4ad09ba3bd383fcb70661508fc2f1a2625bbcf \
    https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/ssl_client-1.37.0-r35.apk /apks/
ADD --checksum=sha256:3a900c49c9e56dd4350f53cc8bf906b7d92aaa95b7f7467d677329bce8dd01c5 \
    https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/krb5-libs-1.22.5-r0.apk /apks/

FROM docker.io/library/postgres:16.16-alpine3.24@sha256:42914b05f8e415ea80eb523e0e969468b03c9275dbe9de3fe7d465d2b0f3b7c9 AS upstream

# Verify signed local APKs with the base image's keys, without resolving against live repositories.
RUN --network=none --mount=type=bind,from=packages,source=/apks,target=/apks \
    apk add --no-cache --repositories-file /dev/null /apks/*.apk

# Only the root-to-postgres transition needs gosu. Exclude its bytes from all published layers.
RUN rm /usr/local/bin/gosu /usr/local/bin/su-exec

FROM scratch
COPY --from=upstream / /
ENV LANG=en_US.utf8 \
    PG_MAJOR=16 \
    PG_VERSION=16.16 \
    PGDATA=/var/lib/postgresql/data
USER 999:999
VOLUME ["/var/lib/postgresql/data"]
ENTRYPOINT ["docker-entrypoint.sh"]
STOPSIGNAL SIGINT
EXPOSE 5432
CMD ["postgres"]
