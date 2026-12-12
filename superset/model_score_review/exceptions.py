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
"""Typed domain exceptions for model score review."""
from __future__ import annotations


class ModelScoreReviewError(Exception):
    """Base exception for model score review operations."""

    status_code: int = 500
    error_code: str = "MODEL_SCORE_REVIEW_ERROR"
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        if retryable is not None:
            self.retryable = retryable


class FeatureDisabledError(ModelScoreReviewError):
    """Raised when the feature is disabled globally or on the target chart."""

    status_code = 403
    error_code = "FEATURE_DISABLED"


class PermissionDeniedError(ModelScoreReviewError):
    """Raised when the caller lacks permission or role access."""

    status_code = 403
    error_code = "PERMISSION_DENIED"


class ResourceNotFoundError(ModelScoreReviewError):
    """Raised when a referenced chart or dashboard does not exist."""

    status_code = 404
    error_code = "RESOURCE_NOT_FOUND"


class ReviewValidationError(ModelScoreReviewError):
    """Raised when request input fails validation or lookup compatibility checks."""

    status_code = 400
    error_code = "VALIDATION_ERROR"


class RateLimitExceededError(ModelScoreReviewError):
    """Raised when the user exceeds the configured review submission rate limit."""

    status_code = 429
    error_code = "RATE_LIMIT_EXCEEDED"
    retryable = True


class ConfigurationError(ModelScoreReviewError):
    """Raised when required server-side configuration is missing or invalid."""

    status_code = 503
    error_code = "CONFIGURATION_ERROR"


class UpstreamAuthError(ModelScoreReviewError):
    """Raised when authentication against the external feedback API fails."""

    status_code = 502
    error_code = "UPSTREAM_AUTH_ERROR"


class UpstreamNotFoundError(ModelScoreReviewError):
    """Raised when the external feedback API reports a missing transaction."""

    status_code = 404
    error_code = "UPSTREAM_NOT_FOUND"


class UpstreamValidationError(ModelScoreReviewError):
    """Raised when the external feedback API rejects input with 400/422."""

    status_code = 400
    error_code = "UPSTREAM_VALIDATION_ERROR"


class UpstreamConflictError(ModelScoreReviewError):
    """Raised when the external feedback API returns 409 Conflict."""

    status_code = 409
    error_code = "UPSTREAM_CONFLICT"
    retryable = True


class UpstreamServiceError(ModelScoreReviewError):
    """Raised when the external feedback API encounters a 5xx or transport failure."""

    status_code = 502
    error_code = "UPSTREAM_SERVICE_ERROR"
    retryable = True
