FROM ghcr.io/pennydreadful/bookshelf@sha256:fd6183d0eacf1cac6ce3a0c8ff2b0d5af9ddf2101141f6c86c928a136c9b2d95

RUN apk --no-cache --repositories-file /dev/null \
    --repository https://dl-cdn.alpinelinux.org/alpine/v3.21/main \
    add brotli-libs=1.1.1-r0 libcrypto3=3.3.7-r2 libssl3=3.3.7-r2

COPY --chown=0:0 --chmod=0644 Readarr.Core.dll /app/readarr/bin/Readarr.Core.dll
