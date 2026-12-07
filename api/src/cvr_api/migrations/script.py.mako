"""${message}

Keep this safe to roll back from: the previous release must still work on the
schema this leaves behind. Add columns as nullable or with a server default, and
drop or rename only in a later release, once nothing running uses the old shape.
"""

import sqlalchemy as sa
from alembic import op
${imports if imports else ""}
revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = None
depends_on = None


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
