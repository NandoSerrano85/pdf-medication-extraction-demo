# syntax=docker/dockerfile:1
#
# PostgreSQL for the review app. It accepts encrypted connections only, checks
# passwords with SCRAM-SHA-256, records who did what with pgaudit, and holds
# no password, key or certificate: those arrive from a volume at start.
FROM postgres:17-bookworm@sha256:d37cf83f425854e3332fe14def56d7f1562ee512fe7b7888b9754e3b62d32a85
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
