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

The platform answers at its CloudFront address (`*.cloudfront.net`). To serve it at your own domain as well, set `CVR_DOMAIN` and `CVR_HOSTED_ZONE` in `infra/.env` (see `.env.example`). The hosted zone must already exist in Route 53 in the same account; the stack adds a certificate and the DNS records in it, and the domain becomes the address that `/healthz`, job links and GPU nodes use. The CloudFront address keeps working, so runs launched before the switch can still report. After the switch, sign in again with `cvr login --api-url https://<domain>`.

Before deploying a release that changes a schema, `up` takes a snapshot of the database and waits for it. That means a release whose migration files differ from the live release's, or whose SkyPilot version differs, since SkyPilot migrates its own tables. `CVR_SNAPSHOT=always` or `=never` overrides this. The newest 5 are kept, and they outlive `destroy`.

To go back to a snapshot, restore it to a new instance with `aws rds restore-db-instance-from-db-snapshot`, then point the two database addresses in the parameter store (`/cvr/database-url` and `/cvr/skypilot-db-uri`) at it and restart the service. This is manual and has not been rehearsed. It returns the platform's records and SkyPilot's to the same moment.

If a new release never becomes healthy, including because its migration failed, ECS abandons it and restores the previous one, and `up` fails. A deploy stops the old task before starting the new one, so the API is down for a minute or two, and a job that is still launching at that moment may lose its launch (not yet tested).

## Working with agents

Agent instructions, including the full workflow for this three-checkout setup, are in [AGENTS.md](AGENTS.md). Claude Code loads them through [CLAUDE.md](CLAUDE.md). Start agent sessions from this directory.
