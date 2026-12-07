"""SkyPilot's own database and role. Needs a real Postgres, so it runs in CI
and wherever CVR_TEST_POSTGRES_URL is set."""

import os

import pytest
from cvr_api.provision import MachinesWouldBeLostError, provision
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

POSTGRES_URL = os.environ.get("CVR_TEST_POSTGRES_URL")
IN_CI = bool(os.environ.get("CI"))
pytestmark = pytest.mark.skipif(
    not POSTGRES_URL and not IN_CI, reason="CVR_TEST_POSTGRES_URL is not set"
)

ROLE = "cvr_test_skypilot"
DATABASE = "cvr_test_skypilot_db"


def connects(url) -> bool:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except OperationalError:
        return False
    finally:
        engine.dispose()


@pytest.fixture
def admin_url():
    if not POSTGRES_URL:
        pytest.fail("CI must set CVR_TEST_POSTGRES_URL so provisioning is tested on Postgres")
    url = make_url(POSTGRES_URL)

    def clean():
        engine = create_engine(url, isolation_level="AUTOCOMMIT")
        with engine.connect() as connection:
            connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))
            connection.execute(text(f"DROP ROLE IF EXISTS {ROLE}"))
            connection.execute(text("DROP TABLE IF EXISTS public.clusters"))
            connection.execute(text(f'GRANT CONNECT ON DATABASE "{url.database}" TO PUBLIC'))
        engine.dispose()

    clean()
    yield url
    clean()


def target(admin_url, password="first-password"):
    return admin_url.set(username=ROLE, password=password, database=DATABASE)


def test_the_new_role_can_use_its_own_database_and_create_tables_there(admin_url):
    provision(admin_url, target(admin_url))

    engine = create_engine(target(admin_url))
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE clusters (name VARCHAR(64) PRIMARY KEY)"))
    engine.dispose()


def test_the_new_role_cannot_connect_to_the_platform_database(admin_url):
    provision(admin_url, target(admin_url))

    assert not connects(target(admin_url).set(database=admin_url.database))
    assert connects(admin_url)


def test_running_it_again_keeps_the_data_and_applies_a_changed_password(admin_url):
    provision(admin_url, target(admin_url))
    engine = create_engine(target(admin_url))
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE clusters (name VARCHAR(64) PRIMARY KEY)"))
        connection.execute(text("INSERT INTO clusters VALUES ('kept')"))
    engine.dispose()

    provision(admin_url, target(admin_url, password="second-password"))

    assert not connects(target(admin_url, password="first-password"))
    engine = create_engine(target(admin_url, password="second-password"))
    with engine.connect() as connection:
        assert connection.execute(text("SELECT name FROM clusters")).scalar_one() == "kept"
    engine.dispose()


def test_it_refuses_to_reuse_the_platform_database_or_role(admin_url):
    with pytest.raises(ValueError, match="must differ"):
        provision(admin_url, admin_url.set(username=ROLE, password="x"))
    with pytest.raises(ValueError, match="must differ"):
        provision(admin_url, admin_url.set(database=DATABASE))


def record_a_machine(admin_url):
    engine = create_engine(admin_url)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE clusters (name VARCHAR(64) PRIMARY KEY)"))
        connection.execute(text("INSERT INTO clusters VALUES ('cvr-job-1')"))
    engine.dispose()


def test_it_refuses_to_move_skypilot_while_it_has_machines_on_record(admin_url):
    record_a_machine(admin_url)

    with pytest.raises(MachinesWouldBeLostError, match="1 machine"):
        provision(admin_url, target(admin_url))

    assert not connects(target(admin_url))


def test_it_moves_skypilot_once_its_old_records_are_empty(admin_url):
    record_a_machine(admin_url)
    engine = create_engine(admin_url)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM clusters"))
    engine.dispose()

    provision(admin_url, target(admin_url))

    assert connects(target(admin_url))


def test_old_records_do_not_matter_once_skypilot_has_its_own_database(admin_url):
    provision(admin_url, target(admin_url))
    record_a_machine(admin_url)

    provision(admin_url, target(admin_url))
