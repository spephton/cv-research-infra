"""Turns a job declaration into the task a machine actually runs.

The platform wraps the user's commands so that every run reports in and uploads
its output without the job author doing anything.
"""

from __future__ import annotations

from .orchestrator import TaskRequest
from .spec import HEREDOC_DELIMITER, JobSpec

# Fetch the collector wheel from the API. Python's zipimport runs it straight from
# the wheel, so nothing is installed on the node and no pip is needed.
_FETCH_COLLECTOR = r"""
mkdir -p "$HOME/.cvr"
python3 - <<'CVR_FETCH_EOF'
import os, urllib.request
req = urllib.request.Request(
    os.environ["CVR_API_URL"] + "/v1/collector/wheel",
    headers={"Authorization": "Bearer " + os.environ["CVR_RUN_TOKEN"]},
)
with urllib.request.urlopen(req, timeout=120) as resp, open(
    os.path.expanduser("~/.cvr/collector.whl"), "wb"
) as out:
    out.write(resp.read())
CVR_FETCH_EOF
""".strip()

_REPORT = 'PYTHONPATH="$HOME/.cvr/collector.whl" python3 -m cvr_collector'


def build_task(spec: JobSpec, *, job_id: str, api_url: str, run_token: str) -> TaskRequest:
    resources = spec.resources.model_dump(exclude_none=True)
    setup = "\n".join(
        [
            _FETCH_COLLECTOR,
            f"{_REPORT} heartbeat --phase setup || true",
            spec.setup or "",
        ]
    )
    run = "\n".join(
        [
            f"cat > \"$HOME/.cvr/run.sh\" <<'{HEREDOC_DELIMITER}'",
            spec.run,
            HEREDOC_DELIMITER,
            f'{_REPORT} run -- bash "$HOME/.cvr/run.sh"',
        ]
    )
    envs = {
        **spec.envs,
        "CVR_API_URL": api_url.rstrip("/"),
        "CVR_JOB_ID": job_id,
        "CVR_OUTPUT_DIR": spec.collect.output_dir,
        "CVR_HOST_FACTS": "1" if spec.collect.host_facts else "0",
    }
    return TaskRequest(
        name=spec.name,
        resources=resources,
        envs=envs,
        secrets={"CVR_RUN_TOKEN": run_token},
        setup=setup,
        run=run,
    )
