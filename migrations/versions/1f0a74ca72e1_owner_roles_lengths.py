"""Роли организаций и длина кабеля внутри зданий."""

from alembic import op
import sqlalchemy as sa

revision = "1f0a74ca72e1"
down_revision = "fa8c69150702"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("organization", sa.Column("owns_cables", sa.Boolean(), nullable=False, server_default="1"))
    op.add_column("organization", sa.Column("owns_poles", sa.Boolean(), nullable=False, server_default="0"))
    op.execute("UPDATE organization SET owns_poles = 1 WHERE id IN (SELECT owner_id FROM pole)")
    op.execute("""
        UPDATE organization SET owns_cables = 0
        WHERE owns_poles = 1 AND id NOT IN (SELECT owner_id FROM cable)
    """)
    op.add_column("cross", sa.Column("internal_lengths", sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table("cross") as batch:
        batch.drop_column("internal_lengths")
    with op.batch_alter_table("organization") as batch:
        batch.drop_column("owns_poles")
        batch.drop_column("owns_cables")
