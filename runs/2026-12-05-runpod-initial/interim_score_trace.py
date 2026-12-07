#!/usr/bin/env python3
"""Score single telemetry traces with the saved detector in Robi's GPU-monitoring repo.

INTERIM. This produced results/windows.csv for the 2026-12-05 RunPod run and is
kept here only as the provenance of that file. The team's scorer is
tools/score_trace.py from the initial-gpu-run workstream (branch
hannah-initial-gpu-run), which was not on the remote on 2026-12-05. This one was
written to the interface in that workstream's PLAN.md (Task 1). Use the team's
scorer for new work, and re-score these traces with it once it has merged.

Usage: python interim_score_trace.py PATH... [--windows-csv OUT]
GPU_MONITORING_DIR overrides the default <repo>/GPU-monitoring.
"""

from __future__ import annotations

import argparse
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

GPU_MONITORING_DIR = Path(
    os.environ.get("GPU_MONITORING_DIR", Path(__file__).resolve().parents[2] / "GPU-monitoring")
).resolve()
sys.path.insert(0, str(GPU_MONITORING_DIR))

LFS_MAGIC = b"version https://git-lfs.github.com/spec/v1"


def _read(path: Path) -> pd.DataFrame:
    with path.open("rb") as f:
        if f.read(len(LFS_MAGIC)) == LFS_MAGIC:
            raise ValueError(
                f"{path} is a Git LFS pointer, not data. Fetch it with: "
                f'git -C GPU-monitoring lfs pull --include "<path>"'
            )
    return pd.read_csv(path) if path.suffix == ".csv" else pd.read_parquet(path)


def score_traces(paths: list[Path]) -> pd.DataFrame:
    """One row per detector window."""
    from classifier.data_sources import filename_workload_label
    from classifier.model_store import load
    from classifier.threeway_improved import _normalize_columns, sliding_windows
    from classifier.workload_labels import threeway_label

    clf, meta = load()
    classes = [str(c) for c in clf.classes_]
    out = []
    for path in map(Path, paths):
        df = _normalize_columns(_read(path))
        if "workload_label" not in df or df["workload_label"].isna().all():
            df["workload_label"] = filename_workload_label(path)
        if "run_id" not in df or df["run_id"].isna().all():
            df["run_id"] = path.stem
        df["threeway_label"] = df["workload_label"].map(threeway_label)
        base = {
            "file": path.name,
            "run_id": df["run_id"].iloc[0] if len(df) else path.stem,
            "workload_label": df["workload_label"].iloc[0] if len(df) else None,
            "gpu_name": df["gpu_name"].iloc[0] if len(df) and "gpu_name" in df else "",
            "expected": df["threeway_label"].iloc[0] if len(df) else None,
            "n_rows": len(df),
        }
        win = pd.DataFrame()
        if len(df) >= 5:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                win = sliding_windows(
                    df,
                    float(meta["window_sec"]),
                    float(meta["stride_sec"]),
                    run_level_mode=meta.get("run_level_mode", "causal"),
                    work_events=None,
                )
        if win.empty:
            out.append(
                pd.DataFrame(
                    [{**base, "window_start": np.nan, "predicted": None, "p_train": np.nan}]
                )
            )
            continue
        X = win.reindex(columns=meta["feature_cols"]).fillna(0).values.astype(np.float32)
        proba = clf.predict_proba(X)
        rows = pd.DataFrame(
            {
                "window_start": win["window_start"].values,
                "predicted": [classes[i] for i in proba.argmax(axis=1)],
                "p_train": proba[:, classes.index("ml_training")],
            }
        )
        for k, v in base.items():
            rows[k] = v
        out.append(rows)
    return pd.concat(out, ignore_index=True)


def summarize(windows: pd.DataFrame) -> pd.DataFrame:
    """One row per trace. majority is null with 0 windows or on a tie."""
    rows = []
    for file, g in windows.groupby("file", sort=False):
        scored = g.dropna(subset=["predicted"])
        n = len(scored)
        frac = {
            c: float((scored["predicted"] == c).mean()) if n else np.nan
            for c in ("ml_training", "ml_inference", "other")
        }
        majority = None
        if n:
            top = sorted(frac.items(), key=lambda kv: -kv[1])
            majority = top[0][0] if top[0][1] > top[1][1] else None
        first = g.iloc[0]
        rows.append(
            {
                "file": file,
                "workload_label": first["workload_label"],
                "gpu_name": first["gpu_name"],
                "expected": first["expected"],
                "n_rows": first["n_rows"],
                "n_windows": n,
                "frac_ml_training": frac["ml_training"],
                "frac_ml_inference": frac["ml_inference"],
                "frac_other": frac["other"],
                "mean_p_train": float(scored["p_train"].mean()) if n else np.nan,
                "majority": majority,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--windows-csv", type=Path)
    args = ap.parse_args()
    windows = score_traces(args.paths)
    if args.windows_csv:
        windows.to_csv(args.windows_csv, index=False)
    s = summarize(windows)
    cols = list(s.columns)
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for _, r in s.iterrows():
        print("| " + " | ".join(f"{v:.3f}" if isinstance(v, float) else str(v) for v in r) + " |")


if __name__ == "__main__":
    main()
