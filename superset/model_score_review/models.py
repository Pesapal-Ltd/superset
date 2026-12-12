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
"""ORM model for local Model Score Review audit logs."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from flask_appbuilder import Model
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy_utils import UUIDType

REVIEW_API_STATUSES = ("success", "failed")


def _utcnow_naive() -> datetime:
    """Return a naive UTC datetime matching Superset metastore timestamp columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ModelScoreReviewLog(Model):
    """Audit log recording every model score review submitted from Superset."""

    __tablename__ = "model_score_review_log"

    id = Column(Integer, primary_key=True)
    uuid = Column(
        UUIDType(binary=True),
        nullable=False,
        unique=True,
        default=uuid4,
    )

    # Superset origin context
    dashboard_id = Column(
        Integer, ForeignKey("dashboards.id", ondelete="SET NULL"), nullable=True
    )
    chart_id = Column(
        Integer, ForeignKey("slices.id", ondelete="SET NULL"), nullable=True
    )

    # Submitted review fields
    confirmation_code = Column(String(64), nullable=False, index=True)
    feedback_status = Column(String(20), nullable=False, index=True)
    evaluation_outcome = Column(String(20), nullable=True, index=True)
    reason_category_code = Column(String(64), nullable=True)
    source_code = Column(String(32), nullable=True)
    notes = Column(Text, nullable=True)
    case_reference = Column(String(64), nullable=True)

    # Snapshot returned by the feedback API
    is_flagged = Column(Boolean, nullable=True)
    risk_tier = Column(String(64), nullable=True)
    model_version = Column(String(64), nullable=True)
    row_version = Column(Integer, nullable=True)

    # Delivery outcome
    api_status = Column(String(20), nullable=False, default="success", index=True)
    http_status = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)

    # Reviewer attribution
    reviewed_by_fk = Column(
        Integer, ForeignKey("ab_user.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by_email = Column(String(256), nullable=False)
    submitted_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)

    def __repr__(self) -> str:
        return (
            f"ModelScoreReviewLog<{self.id}:{self.confirmation_code}:"
            f"{self.feedback_status}:{self.api_status}>"
        )
