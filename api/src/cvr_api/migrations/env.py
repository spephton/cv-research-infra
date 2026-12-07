"""Alembic's entry point. Always run through cvr_api.migrate, which supplies the connection."""

from alembic import context
from cvr_api.db import Base
from cvr_api.migrate import context_options

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations with `cvr-api-migrate`, not with `alembic` directly")

context.configure(
    connection=connection, target_metadata=Base.metadata, **context_options(connection)
)
with context.begin_transaction():
    context.run_migrations()
