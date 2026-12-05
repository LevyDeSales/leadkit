"""Vínculo de compra e adoção drenada do piso4 para o novo papel persistido."""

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
    op.execute("""
        UPDATE deployment_contract SET minimum_contract = GREATEST(minimum_contract, 4),
        phase = 'blocked', epoch = NULL, evidence = '{}'::jsonb, attested_at = NULL
        WHERE id = 1
    """)


def downgrade():
    raise RuntimeError("downgrade destrutivo não é suportado; preserve o vínculo com o pedido")
