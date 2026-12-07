"""The schema is whatever the migrations build, and it must match the models.

These run on SQLite always, and also on Postgres when CVR_TEST_POSTGRES_URL is set
(CI sets it), because the deployment is Postgres and the two differ in their types.
"""

import ast
import os
from collections import defaultdict
from pathlib import Path

import pytest
from cvr_api import migrate
from cvr_api.app import create_app
from cvr_api.config import Settings
from cvr_api.db import Base, make_engine
from sqlalchemy import inspect, text

POSTGRES_URL = os.environ.get("CVR_TEST_POSTGRES_URL")
IN_CI = bool(os.environ.get("CI"))
VERSIONS = Path(migrate.__file__).parent / "migrations" / "versions"


def read_migrations() -> list[tuple[str, str, str | None]]:
    """(file name, revision, down_revision) of every migration file, read from its source.

    Read directly rather than through Alembic, which keeps only one of two files that
    claim the same revision.
    """
    found = []
    for path in sorted(VERSIONS.glob("*.py")):
        values = {}
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name) and target.id in ("revision", "down_revision"):
                    values[target.id] = ast.literal_eval(node.value)
        found.append((path.name, values.get("revision"), values.get("down_revision")))
    return found


def our_tables(engine) -> set[str]:
    return {name for name in inspect(engine).get_table_names() if name.startswith("cvr_")}


def drop_everything(engine) -> None:
    with engine.begin() as connection:
        for name in [*our_tables(engine), "clusters"]:
            connection.execute(text(f'DROP TABLE IF EXISTS "{name}" CASCADE'))


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgres",
            marks=pytest.mark.skipif(
                not POSTGRES_URL and not IN_CI, reason="CVR_TEST_POSTGRES_URL is not set"
            ),
        ),
    ]
)
def database_url(request, tmp_path):
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path / 'migrations.db'}"
        return
    if not POSTGRES_URL:
        pytest.fail("CI must set CVR_TEST_POSTGRES_URL so migrations are tested on Postgres")
    engine = make_engine(POSTGRES_URL)
    drop_everything(engine)
    yield POSTGRES_URL
    drop_everything(engine)
    engine.dispose()


@pytest.fixture
def engine(database_url):
    engine = make_engine(database_url)
    yield engine
    engine.dispose()


def test_the_migrations_form_one_numbered_chain():
    """Two branches that each add a migration both give it the next number.

    Each passes CI alone; together Alembic refuses every command. Branch protection
    makes the second branch take in the first before it merges, and this says why.
    """
    migrations = read_migrations()
    claimed = defaultdict(list)
    for name, revision, _ in migrations:
        claimed[revision].append(name)
    clashes = {revision: names for revision, names in claimed.items() if len(names) > 1}
    assert not clashes, (
        f"more than one migration has the same revision: {clashes}. "
        "Renumber yours to follow the newest migration on main, in its file name, "
        "`revision` and `down_revision`."
    )

    previous = None
    for number, (name, revision, down_revision) in enumerate(migrations, start=1):
        assert revision == f"{number:04d}", f"{name}: expected revision {number:04d}"
        assert name.startswith(f"{revision}_"), f"{name}: file name must start {revision}_"
        assert down_revision == previous, f"{name}: down_revision must be {previous!r}"
        previous = revision


def test_migrating_an_empty_database_gives_exactly_the_schema_the_models_describe(engine):
    migrate.upgrade(engine)

    assert migrate.differences(engine) == []
    assert our_tables(engine) == {*Base.metadata.tables, migrate.VERSION_TABLE}


def test_every_migration_can_be_undone_and_applied_again(engine):
    migrate.upgrade(engine)
    migrate.downgrade(engine, "base")
    assert our_tables(engine) == {migrate.VERSION_TABLE}

    migrate.upgrade(engine)
    assert migrate.differences(engine) == []


def test_a_database_from_before_migrations_is_adopted_without_losing_rows(engine):
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO cvr_tokens (id, owner, name, token_hash, created_at, revoked) "
                "VALUES ('t1', 'someone', 'laptop', 'hash', '2026-12-05 00:00:00', false)"
            )
        )

    migrate.upgrade(engine)

    with engine.connect() as connection:
        assert migrate.current(connection) == migrate.head()
        assert connection.execute(text("SELECT name FROM cvr_tokens")).scalar_one() == "laptop"
    assert migrate.differences(engine) == []


def test_tables_that_are_not_ours_are_left_alone_and_not_reported(engine):
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE clusters (name VARCHAR(64) PRIMARY KEY)"))

    migrate.upgrade(engine)
    assert migrate.differences(engine) == []

    migrate.downgrade(engine, "base")
    assert inspect(engine).has_table("clusters")


def test_a_model_change_without_a_migration_is_reported(engine):
    migrate.upgrade(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE cvr_events"))

    assert migrate.differences(engine) != []


def test_the_api_refuses_to_start_on_a_database_that_is_behind(database_url, tmp_path):
    settings = Settings(database_url=database_url, run_reconciler=False, artifact_dir=tmp_path)

    with pytest.raises(migrate.SchemaBehindError, match="cvr-api-migrate upgrade"):
        create_app(settings)


def test_the_api_starts_on_a_database_newer_than_its_code(engine, database_url, tmp_path):
    """The state after rolling the code back one release: the schema is ahead of it."""
    migrate.upgrade(engine)
    with engine.begin() as connection:
        connection.execute(text(f"UPDATE {migrate.VERSION_TABLE} SET version_num = '9999'"))
    settings = Settings(database_url=database_url, run_reconciler=False, artifact_dir=tmp_path)

    create_app(settings)


def test_upgrading_a_database_newer_than_the_code_changes_nothing(engine):
    """A rolled-back release runs its migration step first; that step must not fail."""
    migrate.upgrade(engine)
    with engine.begin() as connection:
        connection.execute(text(f"UPDATE {migrate.VERSION_TABLE} SET version_num = '9999'"))

    migrate.upgrade(engine)

    with engine.connect() as connection:
        assert migrate.current(connection) == "9999"
    assert migrate.differences(engine) == []
