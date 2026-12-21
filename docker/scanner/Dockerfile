# syntax=docker/dockerfile:1
#
# The virus scanner (ClamAV). One image, used by two containers:
#   scanner          clamd. Scans what the app streams to it. No network.
#   scanner-updates  freshclam. Fetches new signatures. Never sees a file.
# The image comes with the signatures of the day it was built, so the
# scanner works before the first update, and with no internet at all.
FROM clamav/clamav:1.5@sha256:46eb6eaa5c37f92e472b9347090a5bb09f6d2ed57a0fce36af0843ddea98eddd
RUN install -d -m 0755 /etc/medextract \
    && install -d -o clamav -g clamav -m 0755 /run/scanner
COPY --chown=root:root --chmod=0444 clamd.conf freshclam.conf /etc/medextract/
# The stock start script runs as root and rewrites its settings. These two
# programs are started directly instead, as the unprivileged clamav user.
USER 100:101
ENTRYPOINT []
CMD ["clamd", "--config-file=/etc/medextract/clamd.conf"]
