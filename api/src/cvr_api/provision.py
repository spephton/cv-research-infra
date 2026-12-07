"""Gives SkyPilot a database and a role of its own on our Postgres instance.

SkyPilot keeps its own tables and migrates them on its own schedule. In a
database of its own, under a role that cannot connect to ours, it cannot touch
our tables and we cannot touch its.

``cvr-api-provision-skypilot-db`` runs before SkyPilot starts. It is safe to run
every time: it creates what is missing and resets the role's password to the one
in SkyPilot's connection address, so that address is the single place it is set.
"""

import logging
import os
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, make_url

log = logging.getLogger(__name__)


class MachinesWouldBeLostError(RuntimeError):
    """SkyPilot has machines on record where it keeps its tables now."""


def _quote(connection: Connection, name: str) -> str:
    return connection.dialect.identifier_preparer.quote(name)


def _literal(value: str) -> str:
    # Role passwords cannot be bound parameters in CREATE/ALTER ROLE.
    return "'" + value.replace("'", "''") + "'"


def _refuse_if_machines_recorded(connection: Connection) -> None:
    """Stop before SkyPilot is moved away from records of machines that still exist.

    SkyPilot used to keep its tables in the platform's database. It starts empty in
    its new one, which is harmless when it has no machines and loses track of rented
    ones when it does. So the move waits until SkyPilot's old ``clusters`` table is empty.
    """
    if connection.execute(text("SELECT to_regclass('public.clusters')")).scalar() is None:
        return
    count = connection.execute(text("SELECT count(*) FROM public.clusters")).scalar_one()
    if count:
        raise MachinesWouldBeLostError(
            f"SkyPilot has {count} machine(s) on record in the platform's database. Moving "
            "it to a new, empty database now would lose track of them. Wait until no "
            "jobs are running, then deploy again."
        )


def provision(admin_url: str | URL, target_url: str | URL) -> None:
    """Make the database and role named in ``target_url`` exist, using ``admin_url``."""
    admin = make_url(admin_url)
    target = make_url(target_url)
    role, password, database = target.username, target.password, target.database
    if not (role and password and database):
        raise ValueError("SkyPilot's database address must name a user, a password and a database")
    if role == admin.username or database == admin.database:
        raise ValueError("SkyPilot's database and role must differ from the platform's own")

    # CREATE DATABASE cannot run inside a transaction.
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            quoted_role = _quote(connection, role)
            quoted_database = _quote(connection, database)
            ours = _quote(connection, admin.database or "postgres")

            exists = connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": role}
            ).first()
            verb = "ALTER" if exists else "CREATE"
            connection.execute(
                text(f"{verb} ROLE {quoted_role} LOGIN PASSWORD {_literal(password)}")
            )
            if not exists:
                log.info("created role %s", role)

            if not connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": database}
            ).first():
                _refuse_if_machines_recorded(connection)
                # A managed Postgres admin is not a superuser: it must be a member
                # of a role to make that role the owner of something.
                connection.execute(text(f"GRANT {quoted_role} TO CURRENT_USER"))
                connection.execute(text(f"CREATE DATABASE {quoted_database} OWNER {quoted_role}"))
                log.info("created database %s", database)

            # By default any role may connect to any database. Close both doors.
            connection.execute(text(f"REVOKE CONNECT ON DATABASE {ours} FROM PUBLIC"))
            connection.execute(text(f"REVOKE CONNECT ON DATABASE {quoted_database} FROM PUBLIC"))
    finally:
        engine.dispose()


def main() -> int:
    from .config import get_settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    target = os.environ.get("SKYPILOT_DB_CONNECTION_URI")
    if not target:
        log.info("SKYPILOT_DB_CONNECTION_URI is not set; nothing to do")
        return 0
    admin = make_url(get_settings().database_url)
    if admin.get_backend_name() != "postgresql":
        log.info("the platform database is not Postgres; nothing to do")
        return 0
    # SkyPilot's address has no driver in it; connect with the one we ship.
    provision(admin, make_url(target).set(drivername=admin.drivername))
    log.info("SkyPilot's database is ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
