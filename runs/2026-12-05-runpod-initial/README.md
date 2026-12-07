# Initial RunPod run, 2026-12-05

Stephen's first end-to-end run of Robi's GPU-monitoring pipeline on a rented RunPod GPU, run by Claude Code (claude-fable-5-2) in Stephen's session. It mirrors Hannah's Vast.ai plan (`notebook/workstreams/initial-gpu-run/PLAN.md`) so the two platforms can be compared: same GPU family, same two workloads, same launcher flags, same detector.

Times are UTC. Each claim is marked [verified], with what shows it, or [inferred].

## Result

RunPod exposes the NVML telemetry Robi's pipeline needs, and the paper's saved detector labelled both traces correctly. The whole run took 17 minutes of pod time. DCGM profiling fields are blocked on RunPod in the same way Robi's notes record for Vast.ai.

| Trace | Samples | Run health | Windows | Detector verdict | Mean p(training) |
|---|---|---|---|---|---|
| `pytorch_resnet_cifar10` | 60 | ok | 3 | 3 of 3 `ml_training` | 0.765 |
| `nbody_sim`, 180 s | 187 | ok | 11 | 11 of 11 `other` | 0.016 |

[verified] Scored with `interim_score_trace.py` in this folder, re-run from this branch at 07:54. It is an interim script: the team's scorer is Hannah's `tools/score_trace.py`, and these traces should be re-scored with it once her branch has merged. Per-window output is in `results/windows.csv`. Two traces are a smoke test, not evidence about detector accuracy.

## What was rented

| Item | Value | Source |
|---|---|---|
| Pod id | `ga3x1b9cbpoq9f` | create response |
| GPU | 1x `NVIDIA A100-SXM4-80GB`, Community cloud | create response |
| Price | $1.39/h | capacity read and create response |
| Host | driver 590.48.01, host CUDA 13.1, 256 logical cores, 2015 GB RAM | `transcript/01-connect.log` |
| Image | `runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04`, from RunPod's official "Runpod Pytorch 2.4.0" template | templates read |
| Disk | 40 GB container disk, no volume | create response |
| Code | `SNFowler/GPU-monitoring` `main` at `26e0048ba6eb3eb6c4c5c9e7716b75286529cdf4` | `transcript/02-clone-venv.log` |

Hannah's plan targets an A100 SXM4 with 40 GB or 80 GB. RunPod had no 40 GB stock, so this run used the 80 GB card.

## Timeline

| Time | Step | Duration |
|---|---|---|
| 07:35:53 | Pod created through the RunPod plugin | |
| 07:36:13 | First SSH command answered | 20 s from create |
| 07:36:21 | Shallow clone of the fork, LFS skipped (1.5 GB, 25,759 files) | about 17 s |
| 07:36:38 | venv and `pip install -r requirements_v2.txt psutil` | 91 s |
| 07:38:28 | Preflight: torch 2.5.1+cu121 sees the GPU; `scripts/nvml_smoke_test.py` prints name, utilisation, memory, power, temperature | under 10 s |
| 07:38:35 | CIFAR-10 download (170 MB) | about 5.5 min |
| 07:40:56 | `nbody_sim` collection | 189 s |
| 07:44:27 | `pytorch_resnet_cifar10` collection | 60 s |
| 07:45:31 | Traces copied home; sha256 matched on both sides | |
| 07:46:02 | DCGM 3.3.9 install | 25 s |
| 07:46:27 | DCGM tests, including six minutes lost to a start-up problem (see Friction) | about 6 min |
| 07:53:00 | Pod terminated | 17 min 7 s after create |

## Cost

- [verified] Balance was $20.00 before the run and $19.68 at 07:53, straight after termination (balance reads). That is $0.32.
- [inferred] 17.1 minutes at $1.39/h is $0.40, so the balance may not have caught up at 07:53. The per-pod billing read returned no records yet. Check the billing page for the final figure.
- [verified] No pods exist after teardown (pods read at 07:53), and SSH to the pod's address is refused (exit 255).

## Findings

- [verified] **NVML works on RunPod Community cloud.** The launcher wrote 15 metric columns at 1 Hz, all populated except `fan_speed_pct`, which is -1 (no fan on an SXM module), and encoder and decoder utilisation, which are 0. Read from the parquets with pandas.
- [verified] **DCGM basic fields work; profiling fields do not.** `dcgmi dmon -e 203,155,150` returns utilisation, power and temperature. `dcgmi profile --list` lists fields 1001 to 1014 as supported, and the Profiling module shows as loaded. But watching fields 1001 to 1008 fails with "Error setting watches. Result: -29: Unable to watch one or more of the requested fields because doing so requires the host engine to be running as root", with the host engine running as uid 0. See `remote-logs/dcgm-test6.log`. `GPU-monitoring/cloud_provider_notes.md` records the same behaviour on Vast.ai and lists RunPod as untested; this fills that gap for Community cloud. Secure cloud was not tested.
- [verified] **Robi's pinned environment installs unchanged.** `requirements_v2.txt` (torch 2.5.1+cu121) installed in 91 s into a venv on the image's Python 3.11.10 and ran on a host reporting CUDA 13.1. `remote-logs/pip-freeze.txt` has the result.
- [verified] **The scorer here matches Hannah's recorded result on Robi's reference traces.** On the two A100-SXM4-40GB traces in `GPU-monitoring/data/gcp/20260820/`, it gives 3 of 3 `ml_training` and 39 of 39 `other`, the figures in `notebook/workstreams/initial-gpu-run/journal.md` (06:35 entry). Her scorer was not on the remote, so `interim_score_trace.py` was written to the interface in her plan. The two have not been compared directly. Stephen decided on 2026-12-05 to keep hers as the team's scorer, so the interim one lives in this folder, not in `tools/`.
- [inferred] **Disk was not a constraint with a 40 GB container disk.** After the clone and install, 8.7 GB was used. Robi's `rebuttal_queue2.sh` notes a RunPod pod with only 9.2 GB free on its root overlay, so the disk size chosen at creation matters.

## Friction

- **The CIFAR-10 download took about 5.5 minutes** for 170 MB, the longest single step. It is the dataset mirror, not the pod. Robi's quickstarts pre-download for this reason.
- **The n-body run overlapped the CIFAR download** for about three minutes, to avoid paying for idle time. The download is CPU and network only, but a strict comparison should avoid the overlap.
- **`nv-hostengine -d` does not listen on TCP in DCGM 3.3.9.** Robi's `setup.sh` starts the engine that way. Here `-d` left the engine running but unreachable by `dcgmi`, and `dcgmi discovery` hung until killed. Starting it with plain `nv-hostengine` ("Started host engine version 3.3.9 using port number: 5555") fixed it. A stale engine also had to be killed with `-9` before a new one would start.
- **A backgrounded command over SSH held the session open** until the tool's 120 s timeout, twice. Wrapping the `nohup` in a subshell fixed it.
- **RunPod's pod environment did not set `RUNPOD_POD_ID` in SSH sessions** (`transcript/01-connect.log`), so a pod cannot easily identify itself from an SSH shell.
- **Setup before renting took longer than the run.** The plugin had to be installed in the folder the session was started from, and the SSH key needed a space restored when pasted into RunPod's form.

## For the comparison with Vast.ai

Hannah's run had not happened when this was written. Proposed columns, to fill in from her record:

| Measure | RunPod (this run) | Vast.ai |
|---|---|---|
| GPU | A100-SXM4-80GB | |
| Price per hour | $1.39 | |
| Rent to first SSH | 20 s | |
| Environment install | 91 s | |
| NVML readable | Yes | |
| DCGM basic fields | Yes | |
| DCGM profiling fields | No, error -29 | |
| Both traces `Run health: ok` | Yes | |
| Detector verdicts correct | 2 of 2 | |
| Pod time, create to terminate | 17 min | |
| Who rents and destroys | Agent, through the RunPod plugin | |

## Files

- `results/`: the two traces, their `.health.json` files, and `windows.csv`.
- `remote-logs/`: logs written on the pod, and `pip-freeze.txt`.
- `transcript/`: output of the SSH steps run from the workstation. Steps 04 and 05 (the two collections) are in `remote-logs/nbody.log` and `remote-logs/resnet.log`.

## Reproducing the scoring

This reproduces `results/windows.csv` with the interim scorer. Run it from the repo root:

    uv venv --python 3.12 .venv
    uv pip install --python .venv -r runs/2026-12-05-runpod-initial/interim-requirements-score.txt
    .venv/bin/python runs/2026-12-05-runpod-initial/interim_score_trace.py runs/2026-12-05-runpod-initial/results/*.parquet

The script reads Robi's repo from `GPU-monitoring/` in the repo root, or from `GPU_MONITORING_DIR`. `.venv/` is not gitignored on this branch; the `.gitignore` entry comes with Hannah's branch.
