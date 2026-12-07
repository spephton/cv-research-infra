# The SkyPilot API server, pinned to the same version as the SDK in uv.lock.
FROM berkeleyskypilot/skypilot:0.14.3
# The base image has RunPod's SDK but not Vast.ai's, so SkyPilot reports Vast.ai as
# disabled and every `infra: vast` job fails at launch. Asking for the extra at the
# version already installed adds the SDK and leaves SkyPilot itself alone. The SDK is
# pinned so that a rebuild gives the same image.
# The SDK pins cryptography 49, which the base image's pyOpenSSL rejects, so pyOpenSSL
# is raised too. msal (Azure only) still caps cryptography below 49.
RUN pip install --no-cache-dir "skypilot[vast]==0.14.3" "vastai-sdk==1.14.0" \
    "pyopenssl==26.5.1"
# SkyPilot 0.14.3 with this SDK rents Vast.ai machines of any card in any region:
# the SDK drops the search's filters. The patch fixes the search, refuses a machine
# that was not asked for, and logs which machine each cluster was given. The check
# fails the build if the patch no longer has that effect, for example after either
# package is upgraded. Remove both when SkyPilot and the SDK agree again.
COPY patches/vast-offer-search.patch check_vast_launch.py /tmp/cvr/
RUN patch -p1 -d "$(python -c 'import sky, os; print(os.path.dirname(os.path.dirname(sky.__file__)))')" \
        < /tmp/cvr/vast-offer-search.patch \
    && python /tmp/cvr/check_vast_launch.py \
    && rm -r /tmp/cvr
COPY entrypoint.sh /usr/local/bin/cvr-skypilot-entrypoint
EXPOSE 46580
ENTRYPOINT ["tini", "--", "/usr/local/bin/cvr-skypilot-entrypoint"]
