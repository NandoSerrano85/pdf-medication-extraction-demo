# syntax=docker/dockerfile:1
#
# The only container with a published port. It ends HTTPS, adds the browser
# security headers, and passes requests to the app over a second encrypted
# connection.
FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
# The stock binary is marked so it may bind low ports. This one listens on
# 8443 and needs no such mark. A plain copy drops it.
RUN cp /usr/bin/caddy /usr/bin/caddy.plain && mv /usr/bin/caddy.plain /usr/bin/caddy
COPY --chown=root:root --chmod=0444 Caddyfile /etc/caddy/Caddyfile
# Caddy keeps nothing on disk here. Its state folders point at a memory disk.
ENV XDG_CONFIG_HOME=/tmp/caddy-config XDG_DATA_HOME=/tmp/caddy-data
USER 10002:10002
EXPOSE 8443
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
