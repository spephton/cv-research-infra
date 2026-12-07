# Contributing

## Licence

This repository is licensed under the [Apache License 2.0](LICENSE). Anything you contribute is licensed under the same terms, as section 5 of the licence sets out.

The licence covers this repository only. The team notebook and Robi Rahman's GPU-monitoring repository are separate repositories with their own terms.

## Dependencies: avoid copyleft where an alternative exists

We want everything here to stay usable under permissive terms, so we prefer dependencies under permissive licences: MIT, BSD, ISC, Apache-2.0, PSF, the PostgreSQL licence and similar.

A copyleft licence requires work that includes or modifies the licensed code to be passed on under the same licence. Strong copyleft (GPL, AGPL) reaches the whole program the code becomes part of. Weak copyleft (LGPL, MPL, EPL, CDDL) reaches only the library or files themselves.

1. **Check before adding.** Before you add a dependency, check its licence and the licences of the transitive dependencies it brings in. See [Checking licences](#checking-licences).
2. **Prefer the permissive option.** If a permissive alternative does the job reasonably well, use it, even when the copyleft one is a little more convenient.
3. **No GPL or AGPL code in anything we import or ship.** Running a GPL program as a separate process, as the API image does with `rsync`, is fine.
4. **Weak copyleft only when there is no reasonable alternative**, usually because a dependency we need requires it, or when the team has chosen it for a stated reason. Use it unmodified, as a separately installed package, and add it to the [register](#current-copyleft-dependencies) below in the same pull request, saying why it is needed and what alternatives you looked at.
5. **Never copy copyleft source into this repository.**

### Checking licences

Python, from the repository root:

    uv run --all-packages --all-extras --with pip-licenses pip-licenses --from=mixed --order=license
    uv run --project infra --with pip-licenses pip-licenses --from=mixed --order=license

The viewer:

    (cd viewer && pnpm install && pnpm licenses list)

Package metadata is not always the whole story. Some packages bundle code under a different licence, as `debugpy` does, and some declare no licence at all, as `orloge` does (its repository says MIT). When the metadata is missing or a package bundles other projects, read its licence and notice files.

This policy is the team's working practice, not legal advice.

## Current copyleft dependencies

Audited on 2026-12-07 against `uv.lock`, `infra/uv.lock` and `viewer/pnpm-lock.yaml` at commit `e83c5fe`, by reading each installed package's licence metadata. Update this table whenever a dependency change adds or removes one.

| Package (version) | Licence | Why we have it | Where it ends up | Can we avoid it? |
| --- | --- | --- | --- | --- |
| `psycopg`, `psycopg-binary` (3.3.9) | LGPL-3.0-only | Our choice: the Postgres driver SQLAlchemy uses in `cvr-api` | API container image | **Kept by choice** (spephton, 2026-12-07). It is a good, well-supported driver that we use unmodified, so the LGPL asks little of us. Switching would not remove LGPL from the API image anyway, because SkyPilot requires `psycopg2-binary` (next row). If that changes, `pg8000` (BSD-3-Clause) is the alternative: SQLAlchemy and Alembic support it, and switching means replacing the dependency and changing the `postgresql+psycopg://` URLs to `postgresql+pg8000://`. |
| `psycopg2-binary` (2.9.13) | LGPL, with exceptions | A required dependency of SkyPilot | API container image | Not without replacing SkyPilot, which lists it as a hard requirement. |
| `paramiko` (5.1.0) | LGPL-2.1 | A required dependency of SkyPilot | API container image | Not without replacing SkyPilot. |
| `tqdm` (4.70.1) | MPL-2.0 AND MIT | A required dependency of SkyPilot | API container image | Not without replacing SkyPilot. |
| `orjson` (3.13.0) | MPL-2.0 AND (Apache-2.0 OR MIT) | A required dependency of SkyPilot | API container image | Not without replacing SkyPilot. |
| `certifi` (2026.11.20) | MPL-2.0 | Required by `httpx` (used by `cvr-cli` and the tests) and by `requests` (used by SkyPilot) | CLI installs, API container image | Not in practice: `httpx` requires it. It is Mozilla's certificate bundle, used unmodified. |
| `debugpy` (1.8.22) | MIT, but bundles PyDev.Debugger under EPL-1.0 | A required dependency of Pulumi's Python SDK | `infra/` tooling on our own machines; never shipped | Not while we use Pulumi's Python SDK. |

Not in the table, because they have no copyleft dependencies:

- **`cvr-collector`**, the only code we put on rented GPU nodes. It uses the standard library only.
- **The viewer.** Its dependencies are all development tools, under MIT, ISC, BSD-3-Clause, Apache-2.0, or MIT OR Apache-2.0.

**Container images** were not audited package by package. The API image installs `rsync` (GPL-3.0) from Debian, and SkyPilot runs it as a separate program. The Debian-based images we build on (`python`, `node`, `postgres` and SkyPilot's) contain GPL system tools, as any Linux distribution image does. We push these images only to our own private registry. Review this before publishing an image anywhere others can pull it.
