# The SkyPilot API server, pinned to the same version as the SDK in uv.lock.
FROM berkeleyskypilot/skypilot:0.14.3
# The base image has RunPod's SDK but not Vast.ai's, so SkyPilot reports Vast.ai as
# disabled and every `infra: vast` job fails at launch. Asking for the extra at the
# version already installed adds the SDK and leaves SkyPilot itself alone. The SDK is
# pinned so that a rebuild gives the same image.
RUN pip install --no-cache-dir "skypilot[vast]==0.14.3" "vastai-sdk==1.14.0"
COPY entrypoint.sh /usr/local/bin/cvr-skypilot-entrypoint
EXPOSE 46580
ENTRYPOINT ["tini", "--", "/usr/local/bin/cvr-skypilot-entrypoint"]
