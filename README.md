# cv-research-infra

Research infrastructure for compute verification: checking what a GPU is being used for from the outside. It builds on Robi Rahman's [GPU-monitoring](https://github.com/robirahman/GPU-monitoring) work, which detects hidden ML training from GPU telemetry.

## What the project does

The project has two parts.

**A platform for running compute-verification experiments on rented GPUs.** You describe a job in a YAML file and submit it with one command. The platform rents a GPU from a provider such as RunPod or Vast.ai, runs the job, stores what it produced and destroys the machine. It keeps a record of every job, and its viewer shows machines that may still be billing.

**[See a demo of the viewer](https://spephton.github.io/cv-research-infra/).** It shows sample jobs, not the live platform, and needs no sign-in.

**A record of runs.** [runs/](runs/) holds each experiment the team has run on rented hardware, with its traces, logs, cost and what was and was not verified. So far these replicate Robi's pipeline on RunPod, which his notes list as untested.

| Folder | What it is |
| --- | --- |
| `api/` | The HTTP API. It owns job records and is the only thing that talks to SkyPilot, which does the renting. |
| `cli/` | `cvr`, the command-line tool. Every command takes `--json`. |
| `collector/` | Runs on the GPU node: wraps the job's command, sends heartbeats and uploads the output folder. |
| `viewer/` | A web page listing jobs, with a filter for machines that may still be billing. |
| `skypilot/` | The container that runs SkyPilot's API server inside the deployment. |
| `infra/` | Pulumi program for the AWS deployment. |
| `examples/` | Job declarations. |
| `runs/` | Records of experiments run on rented GPUs. |

Robi's repo and the team's notebook are separate checkouts that sit beside this one; see [Setup](#setup).

## Why it matters for AI safety

Proposals to govern AI through compute, such as limits on training runs above a threshold, depend on someone being able to verify what regulated chips are doing. Knowing where the chips are is not enough.

Robi's work tests one way to do that. It classifies a workload as ML training or something else from NVML telemetry: power draw, temperature, utilisation, memory use and similar counters that every NVIDIA GPU already exposes. These counters reveal nothing about model weights, data or code, so a monitor built on them avoids the main objection to inspecting a cloud customer's workload. His paper also tests whether an operator can disguise training to evade the monitor.

This project asks what it takes to run that kind of verification, and research on it, at scale on hardware anyone can rent:

- **Which platforms expose the telemetry?** The method is only useful where the counters can be read. Each provider and each GPU model has to be checked.
- **Do the results hold on fresh hardware?** A detector trained on one set of machines has to work on others.
- **Can experiments be cheap and repeatable?** Research on evasion needs many short runs across many GPU models. Renting by hand is slow and can leave machines billing; the platform makes a run one command and destroys the machine when the job ends or its time limit passes.

The project shares a limit with Robi's work. A deployed monitor also needs hardware support that cannot be built on rented machines: a tamper-resistant path for reading the counters and an authenticated channel for sending them. Without those, an operator with root can forge the telemetry. Everything here assumes honest telemetry.

## How to run it

### Setup

    git clone https://github.com/spephton/cv-research-infra.git
    cd cv-research-infra
    scripts/setup.sh /path/to/your/GPU-monitoring

The script clones the team notebook (the private `spephton/cv-research-notebook` repo; ask spephton for access) into `notebook/` and links your clone of Robi's repo as `GPU-monitoring`. Both are gitignored here. If you don't have a clone of Robi's repo yet, the script prints the command to make one.

Open `notebook/` in Obsidian with **Open folder as vault**.

### A job declaration

    name: hello
    resources:            # same names as SkyPilot's task YAML
      infra: runpod
      accelerators: A100-80GB:1
    run: |
      mkdir -p cvr-output
      nvidia-smi | tee cvr-output/nvidia-smi.txt
    max_runtime: 15m      # the machine is destroyed after this, whatever happens
    collect:
      output_dir: cvr-output   # every file here is stored when the run ends

`resources`, `envs`, `setup` and `run` mean what they mean in SkyPilot. Fields the platform controls itself, such as autostop and recovery, are refused. The full list is in [api/src/cvr_api/spec.py](api/src/cvr_api/spec.py).

Set `disk_size` under `resources`. SkyPilot rents a 256 GB disk unless told otherwise, and the disk is billed for as long as the machine exists. [examples/hello-vast.yaml](examples/hello-vast.yaml) shows this.

### Submit a job

    uv sync
    uv run cvr login --api-url https://<deployment address>   # opens the browser
    uv run cvr submit examples/hello.yaml --wait
    uv run cvr list --active
    uv run cvr logs <job id>
    uv run cvr download <job id>

For agents and headless machines, make an access token with `cvr token create <name>` and set `CVR_API_URL` and `CVR_TOKEN`.

Submitting a job rents a machine and costs money. The `hello` examples cost a few cents each.

### Re-score a recorded run

Each folder under [runs/](runs/) has a README that ends with the commands to reproduce its results from the stored traces. This needs no GPU.

### Developing

    uv run pytest                 # runs whole jobs locally; rents nothing
    uv run ruff check . && uv run ruff format --check .
    (cd viewer && pnpm install && pnpm lint && pnpm build)

Everything targets the newest Python (3.15) except the collector, which runs on whatever the rented image has and so supports 3.9 and up. The lockfile is written with uv 0.13.

To run the API on your own machine with jobs as local subprocesses:

    uv run cvr-api-migrate upgrade      # create or update the local database
    CVR_DEV_TOKEN=dev CVR_ORCHESTRATOR=local uv run cvr-api

`docker compose up --build` runs the deployment's shape locally: Postgres, SkyPilot's API server and the API.

### Changing the database schema

The schema changes only through numbered migrations in `api/src/cvr_api/migrations/versions/`. The API refuses to start on a database that is behind its code.

    # 1. change the models in api/src/cvr_api/db.py, then:
    uv run cvr-api-migrate upgrade                    # bring your local database up to date
    uv run cvr-api-migrate revision -m "add x to jobs"   # writes the next migration from the difference
    # 2. read the generated file, then apply it:
    uv run cvr-api-migrate upgrade

Tests fail if the models and the migrations disagree, on SQLite and, in CI, on Postgres.

Write each migration so the previous release still works on the new schema: add columns as nullable or with a server default, and drop or rename only in a later release. That is what makes rolling the code back safe without touching the database.

### Deploying, releases and rollback

`infra/cvr-infra.sh` drives Pulumi. It refuses to run unless the signed-in AWS identity matches `infra/.env`; copy `infra/.env.example` to start. `infra/add-user.sh <name>` creates a sign-in, since there is no self sign-up.

| Command | What it does |
| --- | --- |
| `preview` | Shows what `up` would change. |
| `up` | Deploys the checked-out commit as a release: builds images tagged with the commit, applies migrations, starts the new API and waits until `/healthz` reports that release. |
| `releases` | Lists what has been deployed and which release is live. |
| `rollback [revision]` | Points the service back at the previous release, or a named one, without rebuilding. |
| `snapshot`, `snapshots` | Takes a database snapshot now, or lists the ones taken. |
| `destroy`, `verify-zero` | Removes the stack and lists what is left. |

Before deploying a release that changes a schema, `up` takes a snapshot of the database and waits for it. That means a release whose migration files differ from the live release's, or whose SkyPilot version differs, since SkyPilot migrates its own tables. `CVR_SNAPSHOT=always` or `=never` overrides this. The newest 5 are kept, and they outlive `destroy`.

To go back to a snapshot, restore it to a new instance with `aws rds restore-db-instance-from-db-snapshot`, then point the two database addresses in the parameter store (`/cvr/database-url` and `/cvr/skypilot-db-uri`) at it and restart the service. This is manual and has not been rehearsed. It returns the platform's records and SkyPilot's to the same moment.

If a new release never becomes healthy, including because its migration failed, ECS abandons it and restores the previous one, and `up` fails. A deploy stops the old task before starting the new one, so the API is down for a minute or two, and a job that is still launching at that moment may lose its launch (not yet tested).

## Key findings

The runs below are at smoke scale: a few short traces per machine. They show that the pipeline works on a platform. They are not evidence about the accuracy figures in Robi's paper.

### RunPod, one A100 (2026-12-05)

The full record is [runs/2026-12-05-runpod-initial/](runs/2026-12-05-runpod-initial/README.md).

- **RunPod Community cloud exposes the NVML telemetry the pipeline needs.** The launcher wrote 15 metric columns at 1 Hz.
- **The paper's saved detector labelled both traces correctly.**

  | Trace | 30 s windows | Detector verdict |
  | --- | --- | --- |
  | ResNet training on CIFAR-10 | 3 | 3 of 3 `ml_training` |
  | N-body simulation | 11 | 11 of 11 `other` |

- **DCGM profiling fields are blocked.** DCGM's basic fields work, but watching the profiling fields fails with error -29, as Robi's notes record for Vast.ai. Secure cloud was not tested.
- **Robi's pinned environment installs unchanged**, in 91 seconds.
- **The whole run took 17 minutes of pod time and cost about $0.40.**

### The platform

- **Vast.ai works through the platform once SkyPilot's offer search is patched.** Unpatched, SkyPilot rented machines other than the one asked for; the fix is [skypilot/patches/vast-offer-search.patch](skypilot/patches/vast-offer-search.patch).
- **Disk size drives the idle cost of a Vast.ai machine**: about $0.19 an hour at SkyPilot's default 256 GB, against $0.014 at 50 GB.
- **SkyPilot's Vast.ai catalogue lists only machines with 32 CPUs and 64 GB of memory**, so the cheapest hosts cannot be requested.

### Not yet on `main`

Two more runs are recorded on branches and have not been merged.

- **Vast.ai, one A100** (branch `hannah-initial-gpu-run`): the same two workloads as the RunPod run. NVML was readable and both traces were labelled correctly.
- **Five GPU models on RunPod** (branch `Stephen/mini-replication`): 13 traces of about 60 seconds on each of an A100, RTX 3090, RTX 4090, RTX 5090 and L40S. On honest workloads the saved detector was right in 89 of 104 windows. It was right on every window on the A100, and missed the training trace on the L40S and most of it on the RTX 3090. It flagged 31 of 81 windows from six evasion strategies, but the saved detector was not trained on evasion runs, so that figure cannot be compared with the paper's. The run's README lists the other caveats.

## Working with agents

Agent instructions, including the full workflow for this three-checkout setup, are in [AGENTS.md](AGENTS.md). Claude Code loads them through [CLAUDE.md](CLAUDE.md). Start agent sessions from this directory.
