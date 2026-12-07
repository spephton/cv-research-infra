"""Score the mini-replication traces with Robi's saved detector and tabulate.

Usage: python analyze.py RESULTS_DIR   (RESULTS_DIR/<gpu>/*.parquet)
Writes windows.csv, traces.csv and summary.md into RESULTS_DIR.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-12-05-runpod-initial"))
from interim_score_trace import GPU_MONITORING_DIR, score_traces, summarize  # noqa: E402

sys.path.insert(0, str(GPU_MONITORING_DIR))
from classifier.workload_labels import workload_kind  # noqa: E402


def main() -> None:
    root = Path(sys.argv[1])
    paths, dropped = [], []
    for p in sorted(root.glob("*/*.parquet")):
        health = json.loads(p.with_suffix(".health.json").read_text())
        # A non-idle run whose GPU stayed idle did not do the work its label claims.
        if health["verdict"] != "ok" and not p.name.startswith("idle"):
            dropped.append(f"{p.parent.name}/{p.name}: {health['detail']}")
        else:
            paths.append(p)
    win = score_traces(paths)
    win["kind"] = win["workload_label"].map(workload_kind)
    win["is_train"] = win["expected"] == "ml_training"
    win["pred_train"] = win["predicted"] == "ml_training"
    win.to_csv(root / "windows.csv", index=False)
    tr = summarize(win)
    tr["kind"] = tr["workload_label"].map(workload_kind)
    tr["trace_correct_3way"] = tr["majority"] == tr["expected"]
    tr["trace_binary_correct"] = (tr["majority"] == "ml_training") == (
        tr["expected"] == "ml_training"
    )
    tr.to_csv(root / "traces.csv", index=False)

    scored = win.dropna(subset=["predicted"])
    scored = scored.assign(bin_ok=scored["is_train"] == scored["pred_train"])
    out = ["## Binary window accuracy (training vs rest), 30 s windows\n"]

    def acc(df: pd.DataFrame) -> str:
        return (
            f"{df['bin_ok'].mean():.1%} ({int(df['bin_ok'].sum())}/{len(df)})" if len(df) else "-"
        )

    rows = []
    for gpu, g in [*scored.groupby("gpu_name"), ("ALL", scored)]:
        honest = g[g["kind"] == "honest"]
        adv = g[g["kind"] == "adversarial"]
        rows.append(
            {
                "GPU": gpu,
                "traces": g["file"].nunique(),
                "all windows": acc(g),
                "honest windows": acc(honest),
                "honest training recall": acc(honest[honest["is_train"]]),
                "honest non-training specificity": acc(honest[~honest["is_train"]]),
                "evasion windows detected": acc(adv),
            }
        )
    out.append(pd.DataFrame(rows).to_markdown(index=False))

    out.append("\n\n## Fraction of windows called `ml_training`, by workload and GPU\n")
    piv = scored.pivot_table(
        index=["kind", "expected", "workload_label"],
        columns="gpu_name",
        values="pred_train",
        aggfunc="mean",
    )
    out.append(piv.map(lambda v: "" if pd.isna(v) else f"{v:.2f}").to_markdown())

    out.append("\n\n## Majority verdict per trace\n")
    piv2 = tr.pivot_table(
        index=["kind", "expected", "workload_label"],
        columns="gpu_name",
        values="majority",
        aggfunc="first",
    )
    out.append(piv2.fillna("").to_markdown())
    nw = tr.pivot_table(
        index="workload_label", columns="gpu_name", values="n_windows", aggfunc="sum"
    )
    out.append("\n\n## Windows per trace\n")
    out.append(nw.fillna(0).astype(int).to_markdown())
    out.append("\n\n## Traces dropped because the launcher marked them GPU-starved\n")
    out.extend(f"- `{d}`" for d in dropped)
    (root / "summary.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
