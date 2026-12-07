"""Build the viewer's sample jobs (viewer/sample/jobs.json) from the team's run records.

Run from the repo root, after `git fetch origin`:

    uv run --with pandas --with pyarrow python viewer/sample/build.py

See README.md in this folder for what each sample job is and where it comes from.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = REPO / "viewer/sample/jobs.json"

# Run records that are not on main are read from these commits.
MINI_REF = "f4102d3532df93477eb4c4f7a4cc3f76b7f74d04"  # origin/Stephen/mini-replication
VAST_REF = "78c7cc4a3938e8abc445eab6498770c5a8482ea3"  # origin/hannah-initial-gpu-run
MINI_DIR = "runs/2026-12-07-runpod-mini-replication"
VAST_DIR = "runs/2026-12-05-vast-initial"
RUNPOD_DIR = "runs/2026-12-05-runpod-initial"

UTC = dt.UTC
# Sample jobs that are still in flight are written relative to this moment; the
# viewer shifts their times so they are always "just now".
ANCHOR = dt.datetime(2026, 12, 7, 12, 30, tzinfo=UTC)

MINI_PODS = {
    "a100": "A100-80GB:1",
    "3090": "RTX3090:1",
    "4090": "RTX4090:1",
    "5090": "RTX5090:1",
    "l40s": "L40S:1",
}


def iso(value: dt.datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat(timespec="seconds") if value else None


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def ago(**delta: float) -> dt.datetime:
    return ANCHOR - dt.timedelta(**delta)


def extract(ref: str, path: str, into: Path) -> Path:
    data = subprocess.run(
        ["git", "-C", str(REPO), "archive", ref, path], check=True, capture_output=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(into, filter="data")
    return into / path


def job_id(seed: str) -> str:
    return "job-" + hashlib.sha256(seed.encode()).hexdigest()[:10]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def tidy_log(text: str) -> str:
    """Keep only the final state of lines a progress meter rewrote."""
    lines = [line.split("\r")[-1] for line in text.splitlines()]
    return "\n".join(re.sub(r"^(Updating files: +\d+% \(\d+/\d+\))+", "", line) for line in lines)


def majority(counts: dict[str, int]) -> str | None:
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    if not ranked or (len(ranked) > 1 and ranked[0][1] == ranked[1][1]):
        return None
    return ranked[0][0]


def trace(parquet: Path, windows: list[dict[str, str]], meta: dict[str, str]) -> dict[str, Any]:
    """One collected trace: its telemetry, the launcher's health check and detector windows."""
    frame = pd.read_parquet(parquet)
    start = float(frame["timestamp_epoch"].iloc[0])
    health = json.loads(parquet.with_suffix(".health.json").read_text())
    scored = [w for w in windows if w.get("predicted")]
    counts: dict[str, int] = {}
    for w in scored:
        counts[w["predicted"]] = counts.get(w["predicted"], 0) + 1
    return {
        "file": parquet.name,
        "workload": str(frame["workload_label"].iloc[0]),
        "gpu": str(frame["gpu_name"].iloc[0]),
        "kind": meta.get("kind", "honest"),
        "expected": meta.get("expected") or (scored[0]["expected"] if scored else None),
        "health": health,
        "started_at": iso(dt.datetime.fromtimestamp(start, UTC)),
        "samples": len(frame),
        # The call most windows got; None when nothing was scored or the top calls tie.
        "verdict": majority(counts),
        "windows": [
            {
                "t": round(float(w["window_start"]) - start, 1),
                "predicted": w["predicted"],
                "p_train": round(float(w["p_train"]), 4),
            }
            for w in scored
        ],
        "series": {
            "t": [round(float(v) - start, 1) for v in frame["timestamp_epoch"]],
            "gpu_util_pct": [int(v) for v in frame["gpu_utilization_pct"]],
            "mem_util_pct": [int(v) for v in frame["mem_utilization_pct"]],
            "mem_used_mb": [int(v) for v in frame["mem_used_mb"]],
            "power_w": [round(float(v), 1) for v in frame["power_draw_w"]],
            "temp_c": [int(v) for v in frame["temperature_c"]],
            "sm_clock_mhz": [int(v) for v in frame["sm_clock_mhz"]],
            "mem_clock_mhz": [int(v) for v in frame["mem_clock_mhz"]],
            "pcie_tx_mbps": [round(float(v), 2) for v in frame["pcie_tx_mbps"]],
            "pcie_rx_mbps": [round(float(v), 2) for v in frame["pcie_rx_mbps"]],
        },
        "_end": float(frame["timestamp_epoch"].iloc[-1]),
        "_frame": frame,
    }


def host_facts(frame: pd.DataFrame, power_limit: str | None) -> dict[str, str]:
    row = frame.iloc[0]
    limit = f"{float(power_limit):.2f} W" if power_limit else "[N/A]"
    return {
        "platform": str(row["meta_os"]),
        "nvidia_smi_gpus": (
            "index, name, driver_version, memory.total [MiB], power.limit [W],"
            " power.default_limit [W]\n"
            f"0, {row['gpu_name']}, {row['driver_version']}, {int(row['mem_total_mb'])} MiB,"
            f" {limit}, [N/A]\n"
        ),
    }


def collector_lines(paths: list[str]) -> str:
    """What the collector prints after the command, as in collector/src/cvr_collector/run.py."""
    lines = ["[cvr] command ended with exit code 0"]
    lines += [f"[cvr] uploaded {p}" for p in paths]
    return "\n".join(lines)


def spec(name: str, infra: str, gpu: str, run: str, max_runtime: str, **extra: Any) -> dict:
    resources = {"infra": infra, "accelerators": gpu, **extra.pop("resources", {})}
    return {
        "name": name,
        "resources": resources,
        "envs": extra.pop("envs", {}),
        **extra,
        "run": run,
        "max_runtime": max_runtime,
        "collect": {"output_dir": "cvr-output", "host_facts": True},
    }


def summary(name: str, owner: str, declared: dict, created: dt.datetime) -> dict[str, Any]:
    return {
        "id": job_id(f"{name}/{owner}/{declared['resources']}/{iso(created)}"),
        "name": name,
        "owner": owner,
        "state": "launching",
        "outcome": None,
        "reason": None,
        "exit_code": None,
        "infra": declared["resources"]["infra"],
        "accelerators": declared["resources"]["accelerators"],
        "created_at": iso(created),
        "started_at": None,
        "finished_at": None,
        "last_heartbeat_at": None,
        "torn_down_at": None,
        "cancel_requested": False,
        "attention": None,
        "spec": declared,
        "host_facts": None,
        "events": [{"at": iso(created), "kind": "submitted", "message": f"by {owner}"}],
        "artifacts": [],
    }


def event(job: dict, when: dt.datetime, kind: str, message: str = "") -> None:
    job["events"].append({"at": iso(when), "kind": kind, "message": message})


def finished_job(
    name: str,
    owner: str,
    declared: dict,
    created: dt.datetime,
    started: dt.datetime,
    traces: list[dict],
    folder: Path,
    log: str,
    facts: dict[str, str],
) -> tuple[dict, str, dict[str, str]]:
    """A job that ran to the end: the record the platform would hold for this run."""
    job = summary(name, owner, declared, created)
    finished = dt.datetime.fromtimestamp(max(t["_end"] for t in traces), UTC) + dt.timedelta(
        seconds=20
    )
    gone = finished + dt.timedelta(seconds=15)
    job.update(
        state="succeeded",
        outcome="succeeded",
        exit_code=0,
        started_at=iso(started),
        finished_at=iso(finished),
        last_heartbeat_at=iso(finished - dt.timedelta(seconds=8)),
        torn_down_at=iso(gone),
        host_facts=facts,
    )
    event(job, started, "running")
    event(job, finished, "succeeded")
    event(job, gone, "torn_down", "machine confirmed gone")

    files: dict[str, str] = {}
    stored: list[tuple[str, bytes]] = []
    for t in sorted(traces, key=lambda t: t["file"]):
        for suffix in (".health.json", ".parquet"):
            path = (folder / t["file"]).with_suffix(suffix)
            stored.append((f"output/{path.name}", path.read_bytes()))
            if suffix == ".health.json":
                files[f"output/{path.name}"] = path.read_text()
    stored.sort()
    full_log = "\n".join(part for part in (log, collector_lines([p for p, _ in stored])) if part)
    stored.append(("logs/run.log", full_log.encode()))
    job["artifacts"] = [
        {"id": n, "path": p, "size": len(b), "sha256": hashlib.sha256(b).hexdigest()}
        for n, (p, b) in enumerate(stored, start=1)
    ]
    return job, full_log, files


def entry(kind: str, note: str, job: dict, log: str = "", **more: Any) -> dict[str, Any]:
    return {
        "source": {"kind": kind, "note": note},
        "live": False,
        "detail": job,
        "logs": log,
        **more,
    }


def results(scorer: str, traces: list[dict]) -> dict[str, Any]:
    ordered = sorted(traces, key=lambda t: t["started_at"])
    return {
        "scorer": scorer,
        "traces": [{k: v for k, v in t.items() if not k.startswith("_")} for t in ordered],
    }


def build() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    tmp = Path(tempfile.mkdtemp(prefix="cvr-sample-"))
    smoke = yaml.safe_load((REPO / "examples/smoke-run.yaml").read_text())
    hello = yaml.safe_load((REPO / "examples/hello.yaml").read_text())

    def smoke_spec(infra: str, gpu: str, max_runtime: str = smoke["max_runtime"]) -> dict:
        extra = {k: v for k, v in smoke["resources"].items() if k not in ("infra", "accelerators")}
        return spec(
            "smoke-run",
            infra,
            gpu,
            smoke["run"],
            max_runtime,
            resources=extra,
            envs=smoke["envs"],
            setup=smoke["setup"],
        )

    # 1. Jobs that really ran on the platform, exactly as its API returned them.
    for job in json.loads((HERE / "platform-jobs.json").read_text()):
        entries.append(entry("platform", "Real job record, read from the platform's API.", job))

    # 2. The first RunPod smoke run (Stephen, 2026-12-05), as the platform would record it.
    folder = REPO / RUNPOD_DIR
    windows = read_csv(folder / "results/windows.csv")
    traces = [
        trace(p, [w for w in windows if w["file"] == p.name], {})
        for p in sorted((folder / "results").glob("*.parquet"))
    ]
    log = "\n".join(
        tidy_log((folder / "remote-logs" / name).read_text())
        for name in ("nbody.log", "resnet.log")
    )
    job, log, files = finished_job(
        "smoke-run",
        "stephen",
        smoke_spec("runpod", "A100-80GB:1"),
        at("2026-12-05T07:35:53Z"),
        at("2026-12-05T07:36:13Z"),
        traces,
        folder / "results",
        log,
        host_facts(traces[0]["_frame"], "400"),
    )
    runpod_log = log
    entries.append(
        entry(
            "reconstructed",
            f"From {RUNPOD_DIR} on main, a run made by hand before the platform existed."
            " Submission and start times are the pod's; the DCGM tests that followed are left out.",
            job,
            log,
            files=files,
            results=results(f"{RUNPOD_DIR}/interim_score_trace.py", traces),
        )
    )

    # 3. The first Vast.ai smoke run (Hannah, 2026-12-05).
    folder = extract(VAST_REF, VAST_DIR, tmp) / "results"
    windows = read_csv(folder / "windows.csv")
    traces = []
    for p in sorted(folder.glob("*.parquet")):
        run = p.name.split("_")[-3]
        traces.append(trace(p, [w for w in windows if w["run_id"].startswith(run)], {}))
    first = at(min(t["started_at"] for t in traces))
    job, log, files = finished_job(
        "smoke-run",
        "hannah",
        smoke_spec("vast", "A100:1"),
        first - dt.timedelta(minutes=6),
        first - dt.timedelta(minutes=5),
        traces,
        folder,
        "",
        host_facts(traces[0]["_frame"], None),
    )
    entries.append(
        entry(
            "reconstructed",
            f"From {VAST_DIR} at {VAST_REF[:7]}, a run made by hand before the platform existed."
            " The run record has no output log and no launch times: the log holds only the"
            " collector's own lines, and submission is set six minutes before the first trace.",
            job,
            log,
            files=files,
            results=results("tools/score_trace.py", traces),
        )
    )

    # 4. The mini replication (Stephen, 2026-12-07): thirteen workloads on five GPUs.
    folder = extract(MINI_REF, MINI_DIR, tmp)
    script = (folder / "mini_repl.sh").read_text()
    windows = read_csv(folder / "results/windows.csv")
    kinds = {row["file"]: row for row in read_csv(folder / "results/traces.csv")}
    mini: dict[str, tuple[dict, str]] = {}
    for pod, gpu in MINI_PODS.items():
        raw = (folder / "pods" / pod / "run.log").read_text()
        log = tidy_log(raw)
        traces = []
        for p in sorted((folder / "results" / pod).glob("*.parquet")):
            label = "_".join(p.name.split("_NVIDIA_")[0].split("_"))
            meta = kinds.get(p.name) or {
                "kind": "adversarial" if label.startswith("adversarial") else "honest",
                "expected": "ml_training" if label.startswith("adversarial") else "",
            }
            traces.append(trace(p, [w for w in windows if w["file"] == p.name], meta))
        started = at(re.search(r"^START (\S+)", raw, re.M).group(1))
        cap = re.search(r"(\d+)W / +(\d+)W", raw)
        declared = spec("mini-replication", "runpod", gpu, script, "45m")
        job, log, files = finished_job(
            "mini-replication",
            "stephen",
            declared,
            started - dt.timedelta(seconds=45),
            started,
            traces,
            folder / "results" / pod,
            log,
            host_facts(traces[0]["_frame"], cap.group(2) if cap else None),
        )
        mini[pod] = (job, log)
        entries.append(
            entry(
                "reconstructed",
                f"From {MINI_DIR} at {MINI_REF[:7]}, a run made by hand outside the platform."
                " The declaration is the run's own script, unchanged. Submission is set 45"
                " seconds before the script's START line.",
                job,
                log,
                files=files,
                results=results(f"{MINI_DIR}/analyze.py", traces),
            )
        )

    # 5. Made-up jobs for the states no real run has reached yet. Owner "sample" marks them.
    made_up = "Made up, to show a state no recorded run has been in. Times follow the clock."

    def live(job: dict, log: str = "") -> None:
        entries.append({**entry("synthetic", made_up, job, log), "live": True})

    job = summary("smoke-run", "sample", smoke_spec("vast", "A100:1"), ago(seconds=50))
    live(job)

    donor, donor_log = mini["4090"]
    job = summary("mini-replication", "sample", donor["spec"], ago(minutes=7, seconds=10))
    job.update(
        state="running",
        started_at=iso(ago(minutes=6, seconds=25)),
        last_heartbeat_at=iso(ago(seconds=14)),
        host_facts=donor["host_facts"],
    )
    event(job, ago(minutes=6, seconds=25), "running")
    live(job, "\n".join(donor_log.splitlines()[:110]))

    job = summary("smoke-run", "sample", smoke_spec("runpod", "A100-80GB:1"), ago(minutes=31))
    job.update(
        state="running",
        started_at=iso(ago(minutes=30)),
        last_heartbeat_at=iso(ago(minutes=9)),
        attention="no heartbeat from the node for over 5 minutes",
        host_facts=entries[7]["detail"]["host_facts"],
    )
    event(job, ago(minutes=30), "running")
    live(job, "\n".join(runpod_log.splitlines()[:9]))

    declared = spec("hello", "runpod", "A100-80GB:1", hello["run"], hello["max_runtime"])
    job = summary("hello", "sample", declared, ago(minutes=14))
    job.update(
        state="tearing_down",
        outcome="succeeded",
        exit_code=0,
        started_at=iso(ago(minutes=13)),
        finished_at=iso(ago(minutes=12)),
        last_heartbeat_at=iso(ago(minutes=12, seconds=5)),
        attention="teardown has not been confirmed; the machine may still be billing",
    )
    event(job, ago(minutes=13), "running")
    event(job, ago(minutes=12), "succeeded")
    live(job)

    job = summary(
        "smoke-run", "sample", smoke_spec("runpod", "A100-80GB:1", "10m"), ago(hours=3, minutes=1)
    )
    job.update(
        state="failed",
        outcome="failed",
        reason="ran past max_runtime (10m)",
        started_at=iso(ago(hours=3)),
        finished_at=iso(ago(hours=2, minutes=50)),
        last_heartbeat_at=iso(ago(hours=2, minutes=50, seconds=20)),
        torn_down_at=iso(ago(hours=2, minutes=49, seconds=40)),
        host_facts=entries[7]["detail"]["host_facts"],
    )
    event(job, ago(hours=3), "running")
    event(job, ago(hours=2, minutes=50), "failed", "ran past max_runtime (10m)")
    event(job, ago(hours=2, minutes=49, seconds=40), "torn_down", "machine confirmed gone")
    live(job, "\n".join(runpod_log.splitlines()[:9]))

    return entries


def main() -> None:
    entries = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    body = {"anchor": iso(ANCHOR), "jobs": entries}
    OUT.write_text(json.dumps(body, separators=(",", ":")) + "\n")
    for e in entries:
        d = e["detail"]
        n = len(e.get("results", {}).get("traces", []))
        print(f"{d['id']}  {e['source']['kind']:13} {d['name']:17} {d['state']:12} {n:2} traces")
    print(f"wrote {OUT.relative_to(REPO)}: {OUT.stat().st_size:,} bytes, {len(entries)} jobs")


if __name__ == "__main__":
    main()
