# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.
"""add_chargeback_fields_to_email_verify

Revision ID: b2c3d4e5f6a0
Revises: a1b2c3d4e5f9
Create Date: 2026-12-09 13:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "b2c3d4e5f6a0"
down_revision = "a1b2c3d4e5f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("email_verification_template") as batch_op:
        batch_op.add_column(
            sa.Column("chargeback_reason", sa.String(255), nullable=True)
        )
        batch_op.add_column(sa.Column("sector", sa.String(100), nullable=True))
        batch_op.create_index(
            "ix_ev_tpl_chargeback_reason", ["chargeback_reason"], unique=False
        )

    with op.batch_alter_table("email_verification_log") as batch_op:
        batch_op.add_column(
            sa.Column("chargeback_reason", sa.String(255), nullable=True)
        )
        batch_op.add_column(sa.Column("response_deadline", sa.Date(), nullable=True))
        batch_op.create_index(
            "ix_ev_log_chargeback_reason", ["chargeback_reason"], unique=False
        )
        batch_op.create_index(
            "ix_ev_log_response_deadline", ["response_deadline"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("email_verification_log") as batch_op:
        batch_op.drop_index("ix_ev_log_response_deadline")
        batch_op.drop_index("ix_ev_log_chargeback_reason")
        batch_op.drop_column("response_deadline")
        batch_op.drop_column("chargeback_reason")

    with op.batch_alter_table("email_verification_template") as batch_op:
        batch_op.drop_index("ix_ev_tpl_chargeback_reason")
        batch_op.drop_column("sector")
        batch_op.drop_column("chargeback_reason")
