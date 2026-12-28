# syntax=docker/dockerfile:1
#
# PostgreSQL for the review app. It accepts encrypted connections only, checks
# passwords with SCRAM-SHA-256, records who did what with pgaudit, and holds
# no password, key or certificate: those arrive from a volume at start.
FROM postgres:19-bookworm@sha256:4883da92f5782327992f60b6ce96c4f20040c73bad8486cf8c40f9ed4c0b578b
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends "postgresql-${PG_MAJOR}-pgaudit" \
    && rm -rf /var/lib/apt/lists/* \
    # The server starts as the postgres user, so the helpers that switch user
    # are not needed. Nothing here should be able to raise its privileges.
    && find / -xdev -perm /6000 -type f -exec chmod a-s {} +
COPY --chown=root:root --chmod=0444 postgresql.conf pg_hba.conf /etc/postgresql/
COPY --chown=root:root --chmod=0555 initdb/ /docker-entrypoint-initdb.d/
ENV POSTGRES_DB=medextract \
    POSTGRES_USER=medextract_owner \
    POSTGRES_PASSWORD_FILE=/run/db/owner-password \
    POSTGRES_INITDB_ARGS="--data-checksums --auth-host=scram-sha-256 --auth-local=scram-sha-256"
USER postgres
CMD ["postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"]
