"""Schema migrations for the platform's own tables.

The schema changes only through numbered migrations in ``migrations/versions``.
``cvr-api-migrate upgrade`` applies them; the deployment runs it before the API starts.

SkyPilot keeps its tables, and its own Alembic version tables, in the same database.
Ours are told apart by the ``cvr_`` prefix, and our version table has its own name.
"""

import argparse
import logging
import sys
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from .db import Base, make_engine

log = logging.getLogger(__name__)

VERSION_TABLE = "cvr_alembic_version"
TABLE_PREFIX = "cvr_"
BASELINE = "0001"
# Any constant works; it only has to differ from other users of advisory locks.
_LOCK_KEY = 0x637672  # "cvr"


class SchemaBehindError(RuntimeError):
    """The database lacks migrations that this code needs."""


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    """Look only at our own tables, so SkyPilot's never appear as differences."""
    if type_ == "table":
        return bool(name) and name.startswith(TABLE_PREFIX)
    return True


def context_options(connection: Connection) -> dict:
    return {
        "version_table": VERSION_TABLE,
        "include_name": include_name,
        "compare_type": True,
        # SQLite cannot alter most things in place; batch mode rebuilds the table.
        "render_as_batch": connection.dialect.name == "sqlite",
    }


def _config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.set_main_option("file_template", "%%(rev)s_%%(slug)s")
    config.attributes["connection"] = connection
    return config


def head() -> str:
    found = ScriptDirectory.from_config(_config()).get_current_head()
    if found is None:
        raise RuntimeError("no migrations found")
    return found


def current(connection: Connection) -> str | None:
    return MigrationContext.configure(
        connection, opts={"version_table": VERSION_TABLE}
    ).get_current_revision()


def _known(revision: str) -> bool:
    script = ScriptDirectory.from_config(_config())
    return any(found.revision == revision for found in script.walk_revisions())


def _lock(connection: Connection) -> None:
    """Make two migration runs at once take turns, where the database can."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})


def _adopt_unversioned(connection: Connection) -> None:
    """Record the baseline on a database whose tables predate migrations.

    The first deployment created its tables directly, in the shape the baseline
    migration describes, so it is marked as being at the baseline, not rebuilt.
    """
    if current(connection) is None and inspect(connection).has_table("cvr_jobs"):
        log.info("tables exist without a schema version; recording baseline %s", BASELINE)
        command.stamp(_config(connection), BASELINE)


def upgrade(engine: Engine, revision: str = "head") -> None:
    with engine.begin() as connection:
        _lock(connection)
        _adopt_unversioned(connection)
        found = current(connection)
        if found is not None and not _known(found):
            # An older release starting on a newer schema, as after a rollback.
            # It has nothing to apply, and it does not know how to undo the rest.
            log.warning("database schema %s is newer than this code; nothing to apply", found)
            return
        command.upgrade(_config(connection), revision)


def downgrade(engine: Engine, revision: str) -> None:
    with engine.begin() as connection:
        _lock(connection)
        command.downgrade(_config(connection), revision)


def require_current(engine: Engine) -> None:
    """Refuse to serve from a database that is behind this code.

    A database that is *ahead* is allowed, with a warning. That is the state after
    rolling the code back to an older release, and migrations are written so the
    previous release keeps working on the newer schema.
    """
    with engine.connect() as connection:
        found = current(connection)
    wanted = head()
    if found == wanted:
        return
    if found is not None and not _known(found):
        log.warning("database schema %s is newer than this code (%s); continuing", found, wanted)
        return
    raise SchemaBehindError(
        f"database schema is at {found or 'no version'}, this code needs {wanted}. "
        "Run `cvr-api-migrate upgrade` (locally: `uv run cvr-api-migrate upgrade`)."
    )


def differences(engine: Engine) -> list:
    """What a new migration would have to change to make the database match the models."""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts=context_options(connection))
        return compare_metadata(context, Base.metadata)


def new_revision(engine: Engine, message: str) -> str:
    """Write the next numbered migration from the difference between database and models."""
    with engine.connect() as connection:
        if current(connection) != head():
            raise SchemaBehindError("upgrade the database to the latest migration first")
        number = f"{int(head()) + 1:04d}"
        script = command.revision(
            _config(connection), message=message, autogenerate=True, rev_id=number
        )
    return str(script.path)  # type: ignore[union-attr]


def main(argv: list[str] | None = None) -> int:
    from .config import get_settings

    parser = argparse.ArgumentParser(
        prog="cvr-api-migrate", description="Manage the schema of the database in CVR_DATABASE_URL."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("upgrade", help="apply migrations (default: all of them)")
    up.add_argument("revision", nargs="?", default="head")
    down = commands.add_parser("downgrade", help="undo migrations back to a revision")
    down.add_argument("revision")
    commands.add_parser("current", help="print the database's revision and the code's")
    commands.add_parser("check", help="fail if the models differ from the migrated database")
    new = commands.add_parser("revision", help="write a new migration from the models")
    new.add_argument("-m", "--message", required=True)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    engine = make_engine(get_settings().database_url)

    if args.command == "upgrade":
        upgrade(engine, args.revision)
    elif args.command == "downgrade":
        downgrade(engine, args.revision)
    elif args.command == "current":
        with engine.connect() as connection:
            print(f"database: {current(connection) or 'no version'}")
        print(f"code:     {head()}")
    elif args.command == "check":
        found = differences(engine)
        for difference in found:
            print(difference)
        if found:
            print(
                "the models differ from the migrated database; write a migration", file=sys.stderr
            )
            return 1
        print("models and migrations agree")
    elif args.command == "revision":
        print(new_revision(engine, args.message))
    return 0


if __name__ == "__main__":
    sys.exit(main())
