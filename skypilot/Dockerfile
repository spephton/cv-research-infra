# The SkyPilot API server, pinned to the same version as the SDK in uv.lock.
FROM berkeleyskypilot/skypilot:0.14.3
COPY entrypoint.sh /usr/local/bin/cvr-skypilot-entrypoint
EXPOSE 46580
ENTRYPOINT ["tini", "--", "/usr/local/bin/cvr-skypilot-entrypoint"]
