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
"""Unit tests for ModelScoreReviewRestApi security metadata and handlers."""
from __future__ import annotations

from superset.model_score_review.api import (
    ModelScoreReviewRestApi,
    ModelScoreReviewView,
)
from superset.security.manager import SupersetSecurityManager


def test_api_keeps_csrf_enabled_and_uses_explicit_rbac_mappings() -> None:
    assert getattr(ModelScoreReviewRestApi, "csrf_exempt", False) is False
    assert ModelScoreReviewRestApi.class_permission_name == "ModelScoreReview"
    assert ModelScoreReviewView.class_permission_name == "ModelScoreReviewView"
    assert ModelScoreReviewRestApi.method_permission_name == {
        "get_config": "read",
        "get_lookups": "read",
        "save_chart_config": "configure",
        "submit": "submit",
        "list_logs": "read_logs",
    }


def test_view_menus_are_admin_only_by_default() -> None:
    assert "ModelScoreReview" in SupersetSecurityManager.ADMIN_ONLY_VIEW_MENUS
    assert "ModelScoreReviewView" in SupersetSecurityManager.ADMIN_ONLY_VIEW_MENUS
    assert "Model Score Review Log" in SupersetSecurityManager.ADMIN_ONLY_VIEW_MENUS
