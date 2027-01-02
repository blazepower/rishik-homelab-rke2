FROM docker.io/library/postgres:16.16-alpine3.24@sha256:42914b05f8e415ea80eb523e0e969468b03c9275dbe9de3fe7d465d2b0f3b7c9 AS upstream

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
