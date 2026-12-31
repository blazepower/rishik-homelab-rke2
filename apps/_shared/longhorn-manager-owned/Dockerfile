FROM scratch AS packages
ADD --checksum=sha256:e7943986d875ec055b7dc01abca9b571bceddac8b8b967eefa16da7933f03b5c \
    https://public-dl.suse.com/SUSE/Products/SLE-BCI/15-SP7/x86_64/product/x86_64/libexpat1-2.10.0-150700.3.24.1.x86_64.rpm /rpms/
ADD --checksum=sha256:0404348037952ff680af7286d756107f11c06670e8622ef6e745d70284db3946 \
    https://public-dl.suse.com/SUSE/Products/SLE-BCI/15-SP7/x86_64/product/x86_64/libldb2-4.21.10+git.651.aaf57e9419-150700.3.37.3.x86_64.rpm /rpms/
ADD --checksum=sha256:939fe5754b6136216414d96a0958f25b5191a4d2284d60d0fc0fa0721f6aae0d \
    https://public-dl.suse.com/SUSE/Products/SLE-BCI/15-SP7/x86_64/product/x86_64/samba-client-libs-4.21.10+git.651.aaf57e9419-150700.3.37.3.x86_64.rpm /rpms/
ADD --checksum=sha256:b9d8b7fe23ad9f1481d1abd0d95c4dc645739ac5854219a088535ffe65f6a42c \
    https://public-dl.suse.com/SUSE/Products/SLE-BCI/15-SP7/x86_64/product/x86_64/libtalloc2-2.6.0-150700.3.3.1.x86_64.rpm /rpms/

FROM docker.io/longhornio/longhorn-manager:v1.12.1@sha256:83b79f57043fe1405e68bc0d4c7987accbc6bb512def3e0db12b31966c070801
# Use only the vendor image's existing trust store. Keep the RPMs out of the runtime.
RUN --network=none --mount=type=bind,from=packages,source=/rpms,target=/rpms \
    set -eu; \
    for file in /rpms/*.rpm; do \
        check="$(rpmkeys --checksig --verbose "$file")"; \
        printf '%s\n' "$check" | grep -Ei 'signature, key ID (f74f09bc)?3fa1d6ce: OK'; \
    done; \
    rpm -U --test /rpms/*.rpm; \
    rpm -U /rpms/*.rpm

LABEL org.opencontainers.image.source="https://github.com/blazepower/rishik-homelab-rke2" \
      org.opencontainers.image.description="Longhorn Manager v1.12.1 with SUSE-SU-2026:4619-1 and SUSE-SU-2026:6029-1 package updates"
