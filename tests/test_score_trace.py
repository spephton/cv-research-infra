"""Known-answer tests for tools/score_trace.py.

The two reference traces are Robi's own A100 runs of the workloads the initial
GPU run collects. Both are in the saved detector's training set, so these tests
check that a single trace is read, windowed and scored the way Robi's code does,
not that the detector generalises.

They need the two traces downloaded from Git LFS:

    git -C GPU-monitoring lfs pull --include "<path below>"
"""

import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import score_trace  # noqa: E402
from score_trace import score_traces, summarize  # noqa: E402

REF = REPO / "GPU-monitoring" / "data" / "gcp" / "20260820"
RESNET = REF / "pytorch_resnet_cifar10_NVIDIA_A100_SXM4_40GB_6415c6fd_20260309_041759.parquet"
NBODY = REF / "nbody_sim_NVIDIA_A100_SXM4_40GB_1b48168b_20260309_064118.parquet"


def one_run(paths):
    summary = summarize(score_traces(paths))
    assert len(summary) == 1, summary
    return summary.iloc[0]


def test_reference_training_trace_scores_as_training():
    run = one_run([RESNET])
    assert run["n_windows"] >= 2
    assert run["majority"] == "ml_training"


def test_reference_nbody_trace_scores_as_other():
    run = one_run([NBODY])
    assert run["majority"] == "other"


def test_short_trace_reports_zero_windows(tmp_path):
    # Robi's sliding_windows skips any run with fewer than 5 samples.
    short = tmp_path / NBODY.name
    pd.read_parquet(NBODY).head(4).to_parquet(short)
    run = one_run([short])
    assert run["n_windows"] == 0
    assert pd.isna(run["majority"])


def test_trace_shorter_than_one_window_still_gets_one_window(tmp_path):
    # Characterises Robi's sliding_windows: a run shorter than the 30 s window
    # but with at least 5 samples is scored as one short window, not dropped.
    short = tmp_path / NBODY.name
    pd.read_parquet(NBODY).head(20).to_parquet(short)
    run = one_run([short])
    assert run["n_windows"] == 1


POINTER_TEXT = "version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 1\n"


def test_lfs_pointer_inside_gpu_monitoring_gets_pull_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(score_trace, "GPU_MONITORING", tmp_path)
    pointer = tmp_path / "data" / "nbody_sim_pointer.parquet"
    pointer.parent.mkdir()
    pointer.write_text(POINTER_TEXT)
    with pytest.raises(ValueError) as err:
        score_traces([pointer])
    assert "LFS pointer" in str(err.value)
    assert 'git lfs pull --include "data/nbody_sim_pointer.parquet"' in str(err.value)


def test_lfs_pointer_copied_from_elsewhere_is_not_told_to_pull_in_gpu_monitoring(tmp_path, monkeypatch):
    # e.g. `scp data/*.parquet` from an instance clone made with GIT_LFS_SKIP_SMUDGE=1
    monkeypatch.setattr(score_trace, "GPU_MONITORING", tmp_path / "GPU-monitoring")
    pointer = tmp_path / "results" / "nbody_sim_pointer.parquet"
    pointer.parent.mkdir()
    pointer.write_text(POINTER_TEXT)
    with pytest.raises(ValueError) as err:
        score_traces([pointer])
    assert "LFS pointer" in str(err.value)
    assert "skipped" in str(err.value)
    assert "--include" not in str(err.value)


def test_empty_trace_reports_zero_windows(tmp_path):
    # A launcher run that died before its first sample can still save a file.
    empty = tmp_path / NBODY.name
    pd.read_parquet(NBODY).head(0).to_parquet(empty)
    run = one_run([empty])
    assert run["n_windows"] == 0
    assert pd.isna(run["majority"])


def test_even_split_reports_tie_whatever_the_window_order():
    base = {"run_id": "r", "workload_label": "w", "gpu_name": "g", "expected": "ml_training"}
    for order in (["ml_training", "ml_training", "other", "other"],
                  ["other", "other", "ml_training", "ml_training"]):
        windows = pd.DataFrame([{**base, "predicted": p} for p in order])
        assert summarize(windows).iloc[0]["majority"] == "tie"
