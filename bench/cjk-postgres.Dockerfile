# Disposable benchmark image. Keep the base in step with compose.yaml.
FROM pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        automake build-essential ca-certificates git libicu-dev libtool pkg-config postgresql-server-dev-16; \
    fetch() { \
        git init --quiet "$1"; \
        git -C "$1" fetch --quiet --depth=1 "$2" "$3"; \
        git -C "$1" checkout --quiet --detach FETCH_HEAD; \
        test "$(git -C "$1" rev-parse HEAD)" = "$3"; \
    }; \
    fetch /tmp/scws https://github.com/hightman/scws.git a04ef5e655213eb6b07fb57761d0eac72c281ad4; \
    (cd /tmp/scws && touch README && autoreconf --force --install && ./configure && make -j2 && make install); \
    fetch /tmp/zhparser https://github.com/amutu/zhparser.git 21ee29212e9f3b3c34bafb096e184f26c84111b5; \
    make -C /tmp/zhparser -j2 SCWS_HOME=/usr/local; \
    make -C /tmp/zhparser SCWS_HOME=/usr/local install; \
    fetch /tmp/pg_bigm https://github.com/pgbigm/pg_bigm.git a372ba66e192bc2cdc9dfe6e482d167fecc9a1c2; \
    make -C /tmp/pg_bigm -j2 USE_PGXS=1; \
    make -C /tmp/pg_bigm USE_PGXS=1 install; \
    rm -rf /tmp/scws /tmp/zhparser /tmp/pg_bigm /var/lib/apt/lists/*
