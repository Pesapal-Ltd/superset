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
"""add model_score_review_log table

Revision ID: c3d4e5f6a7b1
Revises: b2c3d4e5f6a0
Create Date: 2026-12-11 17:00:00.000000

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy_utils import UUIDType

# revision identifiers, used by Alembic.
revision = "c3d4e5f6a7b1"
down_revision = "b2c3d4e5f6a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_score_review_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("uuid", UUIDType(binary=True), nullable=False),
        sa.Column("dashboard_id", sa.Integer(), nullable=True),
        sa.Column("chart_id", sa.Integer(), nullable=True),
        sa.Column("confirmation_code", sa.String(length=64), nullable=False),
        sa.Column("feedback_status", sa.String(length=20), nullable=False),
        sa.Column("evaluation_outcome", sa.String(length=20), nullable=True),
        sa.Column("reason_category_code", sa.String(length=64), nullable=True),
        sa.Column("source_code", sa.String(length=32), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("case_reference", sa.String(length=64), nullable=True),
        sa.Column("is_flagged", sa.Boolean(), nullable=True),
        sa.Column("risk_tier", sa.String(length=64), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=True),
        sa.Column(
            "api_status",
            sa.String(length=20),
            nullable=False,
            server_default="success",
        ),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("reviewed_by_fk", sa.Integer(), nullable=True),
        sa.Column("reviewed_by_email", sa.String(length=256), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dashboard_id"],
            ["dashboards.id"],
            name="fk_model_score_review_log_dashboard",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["chart_id"],
            ["slices.id"],
            name="fk_model_score_review_log_chart",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_fk"],
            ["ab_user.id"],
            name="fk_model_score_review_log_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("uuid", name="uq_model_score_review_log_uuid"),
    )
    op.create_index(
        "ix_model_score_review_log_confirmation_code",
        "model_score_review_log",
        ["confirmation_code"],
        unique=False,
    )
    op.create_index(
        "ix_model_score_review_log_feedback_status",
        "model_score_review_log",
        ["feedback_status"],
        unique=False,
    )
    op.create_index(
        "ix_model_score_review_log_evaluation_outcome",
        "model_score_review_log",
        ["evaluation_outcome"],
        unique=False,
    )
    op.create_index(
        "ix_model_score_review_log_api_status",
        "model_score_review_log",
        ["api_status"],
        unique=False,
    )
    op.create_index(
        "ix_model_score_review_log_submitted_at",
        "model_score_review_log",
        ["submitted_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_model_score_review_log_submitted_at",
        table_name="model_score_review_log",
    )
    op.drop_index(
        "ix_model_score_review_log_api_status",
        table_name="model_score_review_log",
    )
    op.drop_index(
        "ix_model_score_review_log_evaluation_outcome",
        table_name="model_score_review_log",
    )
    op.drop_index(
        "ix_model_score_review_log_feedback_status",
        table_name="model_score_review_log",
    )
    op.drop_index(
        "ix_model_score_review_log_confirmation_code",
        table_name="model_score_review_log",
    )
    op.drop_table("model_score_review_log")
