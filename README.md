# cv-research-infra

The team's research infrastructure, building on Robi Rahman's GPU-monitoring work.

## Setup

    git clone https://github.com/spephton/cv-research-infra.git
    cd cv-research-infra
    scripts/setup.sh /path/to/your/GPU-monitoring

The script clones the team notebook (the private `spephton/cv-research-notebook` repo; ask spephton for access) into `notebook/` and links your clone of Robi's repo as `GPU-monitoring`. Both are gitignored here. If you don't have a clone of Robi's repo yet, the script prints the command to make one.

Open `notebook/` in Obsidian with **Open folder as vault**.

## Working with agents

Agent instructions, including the full workflow for this three-checkout setup, are in [AGENTS.md](AGENTS.md). Claude Code loads them through [CLAUDE.md](CLAUDE.md). Start agent sessions from this directory.
