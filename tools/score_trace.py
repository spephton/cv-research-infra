#!/usr/bin/env python3
"""Score single GPU telemetry traces with the GPU-monitoring paper's saved detector.

GPU-monitoring has no command for scoring one new trace: its loader
(classifier.threeway_improved.load_all_data) walks the whole corpus and refuses
any LFS file that was not downloaded. This script reads only the traces it is
given, then windows and scores them exactly as
classifier/rebuttal_analysis/evasion_cost_eval.score_with_honest_detector does,
using the saved detector classifier/models/honest_detector.joblib.

Usage:
    python tools/score_trace.py TRACE.parquet [TRACE.csv ...] [--windows-csv OUT]

GPU-monitoring is found at <this repo>/GPU-monitoring, or at $GPU_MONITORING_DIR.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
GPU_MONITORING = Path(os.environ.get("GPU_MONITORING_DIR", REPO / "GPU-monitoring")).resolve()
if str(GPU_MONITORING) not in sys.path:
    sys.path.insert(0, str(GPU_MONITORING))

CLASSES = ("ml_training", "ml_inference", "other")
LFS_POINTER_PREFIX = b"version https://git-lfs"
WINDOW_COLS = ["run_id", "workload_label", "gpu_name", "window_start", "expected", "predicted", "p_train"]


def _read_trace(path: Path) -> pd.DataFrame:
    from classifier.data_sources import filename_workload_label
    from classifier.threeway_improved import _normalize_columns
    from classifier.workload_labels import threeway_label

    with open(path, "rb") as f:
        if f.read(len(LFS_POINTER_PREFIX)) == LFS_POINTER_PREFIX:
            try:
                rel = path.resolve().relative_to(Path(GPU_MONITORING).resolve())
            except ValueError:
                raise ValueError(
                    f"{path} is a Git LFS pointer, not a telemetry file. It was probably "
                    f"copied from a checkout that skipped LFS downloads "
                    f"(GIT_LFS_SKIP_SMUDGE=1); copy the real file instead.") from None
            raise ValueError(
                f"{path} is a Git LFS pointer, not a telemetry file. Download it by "
                f'running, inside {GPU_MONITORING}: git lfs pull --include "{rel}"')

    df = pd.read_csv(path) if path.suffix == ".csv" else pd.read_parquet(path)
    df = _normalize_columns(df)
    label = filename_workload_label(path)
    df["workload_label"] = df["workload_label"].fillna(label) if "workload_label" in df else label
    df["run_id"] = df["run_id"].fillna(path.stem) if "run_id" in df else path.stem
    df["threeway_label"] = df["workload_label"].map(threeway_label)
    return df


def _identity(df: pd.DataFrame, path: Path) -> dict:
    """run_id, labels and GPU of a trace, from its first row or, for a trace
    with no rows, from its filename."""
    from classifier.data_sources import filename_workload_label
    from classifier.workload_labels import threeway_label

    if len(df):
        first = df.iloc[0]
        return {"run_id": first["run_id"], "workload_label": first["workload_label"],
                "gpu_name": first.get("gpu_name", ""), "expected": first["threeway_label"]}
    label = filename_workload_label(path)
    return {"run_id": path.stem, "workload_label": label, "gpu_name": "",
            "expected": threeway_label(label)}


def score_traces(paths: list[Path]) -> pd.DataFrame:
    """One row per detector window, plus one placeholder row (no window_start,
    no prediction) for each trace too short to yield any window, so that
    summarize() can still report it."""
    from classifier.model_store import load
    from classifier.threeway_improved import sliding_windows

    clf, meta = load()
    window_sec = meta.get("window_sec", 30.0)
    stride_sec = meta.get("stride_sec", 15.0)
    classes = [str(c) for c in clf.classes_]

    frames = []
    for path in map(Path, paths):
        df = _read_trace(path)
        win = sliding_windows(df, window_sec, stride_sec, run_level_mode="causal", work_events=None)
        if len(win):
            X = win.reindex(columns=meta["feature_cols"]).fillna(0).values.astype(np.float32)
            win = win.rename(columns={"threeway_label": "expected"})
            win["predicted"] = clf.predict(X)
            win["p_train"] = clf.predict_proba(X)[:, classes.index("ml_training")]
            frames.append(win[WINDOW_COLS])
        else:
            frames.append(pd.DataFrame([{**_identity(df, path), "window_start": np.nan,
                                         "predicted": None, "p_train": np.nan}]))
    return pd.concat(frames, ignore_index=True)


def summarize(windows: pd.DataFrame) -> pd.DataFrame:
    """One row per run: how many windows, the share predicted as each class,
    and the majority prediction: null when the run has no windows, "tie" when
    the two most common predictions are equally common."""
    rows = []
    keys = ["run_id", "workload_label", "gpu_name", "expected"]
    for key, g in windows.groupby(keys, sort=False, dropna=False):
        pred = g["predicted"].dropna()
        n = len(pred)
        row = dict(zip(keys, key), n_windows=n)
        for c in CLASSES:
            row[f"frac_{c}"] = round(float((pred == c).mean()), 3) if n else np.nan
        counts = pred.value_counts()
        if not n:
            row["majority"] = None
        elif len(counts) > 1 and counts.iloc[0] == counts.iloc[1]:
            row["majority"] = "tie"
        else:
            row["majority"] = counts.index[0]
        rows.append(row)
    return pd.DataFrame(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="+", type=Path, help="telemetry traces (.parquet or .csv)")
    ap.add_argument("--windows-csv", type=Path, help="also write the per-window scores here")
    args = ap.parse_args(argv)

    windows = score_traces(args.paths)
    if args.windows_csv:
        windows.to_csv(args.windows_csv, index=False)
    print(summarize(windows).to_markdown(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
