# cv-research-infra

The team's research infrastructure, building on Robi Rahman's GPU-monitoring work.

## Setup

    git clone https://github.com/spephton/cv-research-infra.git
    cd cv-research-infra
    scripts/setup.sh /path/to/your/GPU-monitoring

The script clones the team notebook (the private `spephton/cv-research-notebook` repo; ask spephton for access) into `notebook/` and links your clone of Robi's repo as `GPU-monitoring`. Both are gitignored here. If you don't have a clone of Robi's repo yet, the script prints the command to make one.

Open `notebook/` in Obsidian with **Open folder as vault**.

## The research platform

A platform for running compute-verification research jobs on rented GPUs. You describe a job in a YAML file and submit it with one command. The platform rents a GPU, runs the job, stores what it produced and destroys the machine.

| Folder | What it is |
| --- | --- |
| `api/` | The HTTP API. It owns job records and is the only thing that talks to SkyPilot, which does the renting. |
| `cli/` | `cvr`, the command-line tool. Every command takes `--json`. |
| `collector/` | Runs on the GPU node: wraps the job's command, sends heartbeats and uploads the output folder. |
| `viewer/` | A web page listing jobs, with a filter for machines that may still be billing. |
| `skypilot/` | The container that runs SkyPilot's API server inside the deployment. |
| `infra/` | Pulumi program for the AWS deployment. |
| `examples/` | Job declarations. |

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

### Using it

    uv sync
    uv run cvr login --api-url https://<deployment address>   # opens the browser
    uv run cvr submit examples/hello.yaml --wait
    uv run cvr list --active
    uv run cvr logs <job id>
    uv run cvr download <job id>

For agents and headless machines, make an access token with `cvr token create <name>` and set `CVR_API_URL` and `CVR_TOKEN`.

### Developing

    uv run pytest                 # runs whole jobs locally; rents nothing
    uv run ruff check . && uv run ruff format --check .
    (cd viewer && pnpm install && pnpm lint && pnpm build)

To run the API on your own machine with jobs as local subprocesses:

    CVR_DEV_TOKEN=dev CVR_ORCHESTRATOR=local uv run cvr-api

`docker compose up --build` runs the deployment's shape locally: Postgres, SkyPilot's API server and the API.

### Deploying

`infra/cvr-infra.sh preview | up | destroy | verify-zero` drives Pulumi. It refuses to run unless the signed-in AWS identity matches `infra/.env`; copy `infra/.env.example` to start. `infra/add-user.sh <name>` creates a sign-in, since there is no self sign-up.

## Working with agents

Agent instructions, including the full workflow for this three-checkout setup, are in [AGENTS.md](AGENTS.md). Claude Code loads them through [CLAUDE.md](CLAUDE.md). Start agent sessions from this directory.

## Licence

Apache License 2.0; see [LICENSE](LICENSE). [CONTRIBUTING.md](CONTRIBUTING.md) covers contributions and our policy on copyleft dependencies.
