"""Care instructions become free text: stored option codes turn into their wording

Revision ID: b3d8f1a2c6e4
Revises: a7c4e2f91b03
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = 'b3d8f1a2c6e4'
down_revision = 'a7c4e2f91b03'
branch_labels = None
depends_on = None

# The option list as it stood (seeds/option_lists.yml, care_instructions)
WORDING = {
    "hand_wash_cold_dry_flat": "Hand wash cold. Dry flat.",
    "hand_wash_cold_line_dry": "Hand wash cold. Line dry.",
    "machine_wash_cold_delicate": "Machine wash cold, delicate. Dry flat.",
}


def upgrade() -> None:
    bind = op.get_bind()
    if "product_value" not in sa.inspect(bind).get_table_names():
        return
    for code, text in WORDING.items():
        bind.execute(sa.text("UPDATE product_value SET value_text = :text WHERE attribute_code = 'care_instructions' "
                             "AND value_text = :code"), {"text": text, "code": code})


def downgrade() -> None:
    bind = op.get_bind()
    for code, text in WORDING.items():
        bind.execute(sa.text("UPDATE product_value SET value_text = :code WHERE attribute_code = 'care_instructions' "
                             "AND value_text = :text"), {"text": text, "code": code})
