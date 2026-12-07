# Mini replication on five GPUs, 2026-12-07

A small, cheap version of Robi's experiments, run by Claude Code (claude-fable-5-2) in Stephen's session on RunPod, directly through the RunPod plugin (not the research platform). Stephen's go: "$10 and 40 minutes ... a small version of each of Robi's experiments on various GPUs. Keep it cheap and short, run smoke tests first."

Times are UTC. This is a smoke-scale run: 13 traces of about 60 s per GPU, two or three 30 s windows each. It shows whether the pipeline and the saved detector behave sensibly on fresh hardware. It is not evidence about the paper's accuracy figures.

## Result

On honest workloads the saved detector separated training from the rest in 89 of 104 windows (85.6%). It was right on every honest window on the A100 and wrong on the training trace on the L40S and, mostly, the RTX 3090. On the six evasion families it flagged 31 of 81 windows (38.3%) as training, far below the paper's detection rates. Three things make that comparison unfair to the paper and are listed under Caveats.

| GPU | Traces scored | Honest windows correct | Honest training windows caught | Non-training windows correct | Evasion windows caught |
|---|---|---|---|---|---|
| A100-SXM4-80GB | 13 | 19/19 | 2/2 | 17/17 | 5/18 |
| RTX 3090 | 13 | 17/23 | 2/6 | 15/17 | 13/18 |
| RTX 4090 | 13 | 20/22 | 5/5 | 15/17 | 4/18 |
| RTX 5090 | 10 | 18/19 | 2/2 | 16/17 | 6/9 |
| L40S | 13 | 15/21 | 0/4 | 15/17 | 3/18 |
| All | 62 | 89/104 (85.6%) | 11/19 | 78/85 (91.8%) | 31/81 (38.3%) |

[verified] Produced by `analyze.py results` at 07:22, which scores with `../2026-12-05-runpod-initial/interim_score_trace.py` and Robi's `classifier/models/honest_detector.joblib` at GPU-monitoring@26e0048b. Per-workload tables are in `results/summary.md`; per-window output is in `results/windows.csv`.

Per workload:

- **Never called training on any GPU:** cuFFT, n-body, rendering proxy. Mining proxy: one window in three on three GPUs.
- **Evasion A (utilisation modulation)** was called inference on all five GPUs, so it evaded every time.
- **Evasion composite-40** was caught on four of five GPUs; **H (mining mimicry)** was caught in 10 of 15 windows.
- **Evasions K, L-10 and N-8** were caught on the RTX 3090 only (and partly on the RTX 5090 before those traces were dropped).
- **Idle** was never called other: its two windows were called inference on three GPUs, and one inference and one training on the RTX 4090 and the L40S.

## What maps to which of Robi's experiments

| Robi's experiment | Small version here | Not covered |
|---|---|---|
| Training versus rest, pooled | 7 honest workloads x 5 GPUs | LLM training and inference, GROMACS, Blender |
| Cross-GPU transfer | Five GPU models, Ampere to Blackwell | H100, which had no stock |
| Evasion strategies | 6 of his families: A, composite, H, K, L, N | White-box families (need LLM downloads) |
| Detection latency (5 s versus 30 s) | None: the saved detector is 30 s only | All |
| Multi-GPU DDP evasion | None | All |
| Wall power | None: needs a physical meter | All |

## Caveats

- [verified] **The saved detector is the "honest" one.** Its metadata lists `excluded_families: whitebox, symgemm, advtrain, adversarial`, so it never saw an evasion trace. The paper's evasion figures come from detectors trained across evasion rounds.
- [verified] **Traces are 60 s; Robi's are 300 s.** Each gives two to four windows, and the first window includes start-up and data loading. One wrong window moves a trace's rate by a third.
- [inferred] **Some of these GPU models may not be in the detector's training set.** Not checked against the data inventory.
- [verified] **Three RTX 5090 evasion traces were dropped** (K, L-10, N-8): the launcher's health check marked them `starved`, with the GPU busy in 0 to 1% of samples. The RTX 5090 ran torch 2.15.0+cu132 from `requirements_blackwell.txt`, not the corpus pin. Cause not investigated.
- [verified] The idle run was cut at 45 s by the launcher's timeout (exit 247), which is why its health verdict is `starved`; it is kept.
- The scorer is still the interim one; the team's scorer is Hannah's `tools/score_trace.py`.

## What was rented

| Pod id | GPU | Cloud | Price | Created | Terminated |
|---|---|---|---|---|---|
| `fcatl7mj6qycrp` | RTX 3090 | Community | $0.22/h | 06:54:45 | about 07:15 |
| `svq6t2z4h0c21d` | RTX 4090 | Community | $0.34/h | 06:55:04 | about 06:59 (failed smoke test) |
| `1018xw2xl8qtgx` | RTX 5090 | Secure | $1.39/h | 06:55:35 | about 07:15 |
| `0x8zc8s9iea82f` | L40S | Community | $0.79/h | 06:55:36 | about 07:15 |
| `gf65rhyxoglqgg` | A100-SXM4-80GB | Secure | $2.19/h | 06:55:58 | about 07:15 |
| `2mc6tgbreis7h1` | RTX 4090 | Secure | $0.89/h | 07:00:04 | about 07:19 |

- [verified] RunPod's billing read at about 07:50 puts the six pods at $1.84 in total: A100 $0.72, RTX 5090 $0.46, second RTX 4090 $0.29, L40S $0.26, RTX 3090 $0.08, first RTX 4090 $0.03.
- [verified] The balance fell by more than that: $19.60 before, $17.01 at 07:20 and $16.98 at about 07:50, a drop of $2.62. The $0.78 difference is unexplained; the billing read shows no other charges that day. Check the billing page.
- [verified] The pods list was empty at 07:20.
- Image on every pod: `runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04`, 40 GB disk. Code: `SNFowler/GPU-monitoring` `main` at `26e0048b`, shallow clone, LFS skipped. Environment: `requirements_v2.txt` (torch 2.5.1+cu121), except the RTX 5090.

## Friction

- **Community stock was thin.** A100, H100, RTX 5090 and a second RTX 4090 all returned "no instances available" on Community although the capacity read listed them. The A100 and RTX 5090 came from Secure at a higher price. No H100 was rented.
- **One RTX 4090 host had broken CUDA.** torch raised "CUDA unknown error" in the preflight. The script's smoke gate stopped it, and the pod was replaced.
- **The Toronto CIFAR-10 mirror ran at about 80 kB/s on one pod.** `https://dl.fbaipublicfiles.com/cifar-10-python.tar.gz` has the same md5 (`c58f30108f718f92721af3b95e74349a`) and took seconds. `mini_repl.sh` here uses it.

## Files

- `mini_repl.sh`: what ran on each pod. It has a smoke gate (preflight, then a 20 s n-body trace) before the 13 workloads.
- `analyze.py`: scoring and tables.
- `results/<gpu>/`: parquet traces and the launcher's health files. `results/smoke/` is not kept; the smoke traces are in `pods/<gpu>/out/smoke/`.
- `pods/<gpu>/`: each pod's `run.log`, `pip-freeze.txt`, sha256 list and raw output.
