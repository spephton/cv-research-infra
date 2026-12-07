# The SkyPilot API server, pinned to the same version as the SDK in uv.lock.
FROM berkeleyskypilot/skypilot:0.14.3
# The base image has RunPod's SDK but not Vast.ai's, so SkyPilot reports Vast.ai as
# disabled and every `infra: vast` job fails at launch. Asking for the extra at the
# version already installed adds the SDK and leaves SkyPilot itself alone. The SDK is
# pinned so that a rebuild gives the same image.
#
# The SDK's `vastai` package pins cryptography==49.0.0 exactly (every vastai release
# pins one exact version, none of them the base image's 48.0.1), so cryptography moves
# to 49. pyOpenSSL 26.2.0 in the base image caps cryptography below 49, so it is moved
# to 26.5.1, which accepts 49 and changes nothing else.
#
# `pip check` still reports one conflict, on purpose: msal 1.35.1 caps cryptography
# below 49. azure-cli pins that msal exactly, and clearing it means upgrading the Azure
# CLI, which moves 23 installed packages. msal is used only by Azure, which is not in
# CVR_ALLOWED_INFRA today. That list is only the providers enabled now, not the set the
# platform will use, and Azure is planned: before enabling it, clear this conflict or
# show that msal works with cryptography 49.
#
# No older Vast.ai SDK avoids the move (checked 2026-12-07): SDK 1.0 to 1.3 pin
# cryptography 46.0.5, which breaks the RunPod SDK (it needs 48.0.1 or later), and the
# 0.x SDKs lack the `client` attribute that SkyPilot reads when it sets up a machine.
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
