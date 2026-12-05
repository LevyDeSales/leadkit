"""Guarda o vínculo factual de um convite verificado com a submissão."""

import sqlalchemy as sa
from alembic import op

revision = "0021_purchase_reference"
down_revision = "0020_draft_test_commands"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f("ck_api_keys_role"), "api_keys", type_="check")
    op.create_check_constraint(
        op.f("ck_api_keys_role"), "api_keys", "role IN ('leitura', 'total', 'convite_compra')"
    )
    op.add_column("submissions", sa.Column("purchase_account_id", sa.BigInteger))
    op.add_column("submissions", sa.Column("purchase_order_id", sa.BigInteger))
    op.create_unique_constraint(
        "uq_submissions_form_purchase",
        "submissions",
        ["form_slug", "purchase_account_id", "purchase_order_id"],
    )
    op.create_check_constraint(
        op.f("ck_submissions_purchase_reference"),
        "submissions",
        "(purchase_account_id IS NULL AND purchase_order_id IS NULL) OR "
        "(purchase_account_id IS NOT NULL AND purchase_order_id IS NOT NULL "
        "AND purchase_account_id > 0 AND purchase_order_id > 0)",
    )


def downgrade():
    raise RuntimeError("downgrade destrutivo não é suportado; preserve o vínculo com o pedido")
