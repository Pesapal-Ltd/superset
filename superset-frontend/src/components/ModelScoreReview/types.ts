/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements.  See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership.  The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License.  You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing,
 * software distributed under the License is distributed on an
 * "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
 * KIND, either express or implied.  See the License for the
 * specific language governing permissions and limitations
 * under the License.
 */

export type EvaluationOutcome = 'TP' | 'FP' | 'FN' | 'TN' | 'UNLABELED';

export interface ModelScoreReviewChartConfig {
  enabled: boolean;
  allowed_roles?: string[];
  confirmation_code_column?: string;
}

export interface ModelScoreReviewEffectiveConfig {
  enabled: boolean;
  confirmation_code_column: string;
  allowed_roles: string[];
  global_allowed_roles: string[];
  default_source_code: string;
  allow_source_selection: boolean;
  require_reason_category: boolean;
  require_notes: boolean;
  show_case_reference: boolean;
  allow_inconclusive: boolean;
  allow_unreviewed: boolean;
  max_batch_size: number;
  row_context_columns: Record<string, string[]>;
}

export interface FeedbackStatusLookup {
  statusId?: number;
  statusCode: string;
  displayName: string;
  terminalLabel?: boolean;
  isFraudLabel?: boolean | null;
}

export interface ReasonCategoryLookup {
  categoryCode: string;
  displayName: string;
  appliesToStatusCode?: string | null;
}

export interface FeedbackSourceLookup {
  sourceCode: string;
  displayName: string;
}

export interface ModelScoreReviewLookups {
  statuses: FeedbackStatusLookup[];
  reason_categories: ReasonCategoryLookup[];
  sources: FeedbackSourceLookup[];
}

export interface ExtractedRowContext {
  confirmationCode: string;
  isFlagged: boolean | null;
  riskTier: string | null;
  decision: string | null;
  fraudProbability: number | null;
  primaryReasonCode: string | null;
  modelVersion: string | null;
  currentFeedbackStatus: string | null;
  isReclassification: boolean;
}

export interface FeedbackApiResponse {
  confirmationCode: string;
  transactionId?: string | null;
  transactionDate?: string | null;
  merchantId?: string | null;
  amountInUsd?: number | null;
  isFlagged?: boolean | null;
  riskTier?: string | null;
  decision?: string | null;
  fraudProbability?: number | null;
  anomalyScore?: number | null;
  primaryReasonCode?: string | null;
  modelVersion?: string | null;
  feedbackStatus: string;
  feedbackStatusDisplayName?: string | null;
  evaluationOutcome?: EvaluationOutcome | string | null;
  reasonCategoryCode?: string | null;
  reasonCategoryDisplayName?: string | null;
  sourceCode?: string | null;
  sourceDisplayName?: string | null;
  notes?: string | null;
  caseReference?: string | null;
  reviewedBy?: string | null;
  reviewerDisplayName?: string | null;
  submittedByUsername?: string | null;
  reviewedAtUtc?: string | null;
  rowVersion?: number | null;
}

export interface ReviewItemResult {
  confirmation_code: string;
  success: boolean;
  error: string | null;
  retryable: boolean;
  feedback: FeedbackApiResponse | null;
}

export interface SubmitReviewResponse {
  total_items: number;
  succeeded: number;
  failed: number;
  results: ReviewItemResult[];
}

export interface ModelScoreReviewLogEntry {
  uuid: string;
  dashboard_id: number | null;
  chart_id: number | null;
  confirmation_code: string;
  feedback_status: string;
  evaluation_outcome: string | null;
  reason_category_code: string | null;
  source_code: string | null;
  notes: string | null;
  case_reference: string | null;
  is_flagged: boolean | null;
  risk_tier: string | null;
  model_version: string | null;
  row_version: number | null;
  api_status: 'success' | 'failed';
  http_status: number | null;
  error_message: string | null;
  reviewed_by_email: string;
  reviewed_by: string;
  submitted_at: string | null;
}

export const DEFAULT_ROW_CONTEXT_COLUMNS: Record<string, string[]> = {
  is_flagged: ['isFlagged', 'is_flagged', 'IsFlagged', 'flagged'],
  risk_tier: ['riskTier', 'risk_tier', 'RiskTier'],
  decision: ['decision', 'Decision'],
  fraud_probability: [
    'fraudProbability',
    'fraud_probability',
    'FraudProbability',
  ],
  primary_reason_code: [
    'primaryReasonCode',
    'primary_reason_code',
    'PrimaryReasonCode',
  ],
  model_version: ['modelVersion', 'model_version', 'ModelVersion'],
  feedback_status: [
    'feedbackStatus',
    'feedback_status',
    'FeedbackStatus',
    'feedbackStatusDisplayName',
  ],
};

function findRowField(
  row: Record<string, unknown>,
  candidates: string[],
): unknown {
  const loweredMap = new Map<string, unknown>();
  Object.entries(row).forEach(([key, val]) => {
    loweredMap.set(key.toLowerCase(), val);
  });
  for (const name of candidates) {
    if (name in row && row[name] !== undefined && row[name] !== null) {
      return row[name];
    }
    const lowerVal = loweredMap.get(name.toLowerCase());
    if (lowerVal !== undefined && lowerVal !== null) {
      return lowerVal;
    }
  }
  return undefined;
}

function parseNullableBoolean(value: unknown): boolean | null {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'number') {
    if (value === 1) return true;
    if (value === 0) return false;
  }
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (['true', '1', 'yes', 'flagged'].includes(normalized)) return true;
    if (['false', '0', 'no', 'unflagged'].includes(normalized)) return false;
  }
  return null;
}

function parseNullableNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function parseNullableString(value: unknown): string | null {
  if (typeof value === 'string') {
    const trimmed = value.trim();
    return trimmed || null;
  }
  if (typeof value === 'number') {
    return String(value);
  }
  return null;
}

/**
 * Extract deduplicated confirmation codes and any score/status context already
 * present on the selected table rows.
 */
export function extractRowContexts(
  selectedRows: Record<string, unknown>[],
  codeColumn: string,
  contextColumns: Record<string, string[]> = DEFAULT_ROW_CONTEXT_COLUMNS,
): { contexts: ExtractedRowContext[]; missingCodeCount: number } {
  const seen = new Set<string>();
  const contexts: ExtractedRowContext[] = [];
  let missingCodeCount = 0;

  selectedRows.forEach(row => {
    const rawCode = findRowField(row, [codeColumn]);
    const code = parseNullableString(rawCode);
    if (!code) {
      missingCodeCount += 1;
      return;
    }
    if (seen.has(code)) {
      return;
    }
    seen.add(code);

    const currentStatus = parseNullableString(
      findRowField(row, contextColumns.feedback_status || []),
    );
    const normalizedStatus = currentStatus?.toUpperCase() ?? null;
    const isReclassification = Boolean(
      normalizedStatus && normalizedStatus !== 'UNREVIEWED',
    );

    contexts.push({
      confirmationCode: code,
      isFlagged: parseNullableBoolean(
        findRowField(row, contextColumns.is_flagged || []),
      ),
      riskTier: parseNullableString(
        findRowField(row, contextColumns.risk_tier || []),
      ),
      decision: parseNullableString(
        findRowField(row, contextColumns.decision || []),
      ),
      fraudProbability: parseNullableNumber(
        findRowField(row, contextColumns.fraud_probability || []),
      ),
      primaryReasonCode: parseNullableString(
        findRowField(row, contextColumns.primary_reason_code || []),
      ),
      modelVersion: parseNullableString(
        findRowField(row, contextColumns.model_version || []),
      ),
      currentFeedbackStatus: currentStatus,
      isReclassification,
    });
  });

  return { contexts, missingCodeCount };
}

/**
 * Compute confusion-matrix outcome from model isFlagged and feedback status.
 */
export function predictEvaluationOutcome(
  isFlagged: boolean | null,
  status: FeedbackStatusLookup | undefined,
): EvaluationOutcome | null {
  if (!status) return null;
  if (status.isFraudLabel === null || status.isFraudLabel === undefined) {
    return 'UNLABELED';
  }
  if (isFlagged === null) return null;
  if (isFlagged && status.isFraudLabel) return 'TP';
  if (isFlagged && !status.isFraudLabel) return 'FP';
  if (!isFlagged && status.isFraudLabel) return 'FN';
  return 'TN';
}

export function getOutcomeTagColor(outcome: string | null | undefined): string {
  switch ((outcome || '').toUpperCase()) {
    case 'TP':
      return 'green';
    case 'TN':
      return 'cyan';
    case 'FP':
      return 'orange';
    case 'FN':
      return 'red';
    default:
      return 'default';
  }
}

export function getStatusTagColor(status: string | null | undefined): string {
  switch ((status || '').toUpperCase()) {
    case 'CONFIRMED_FRAUD':
      return 'red';
    case 'NOT_FRAUD':
      return 'green';
    case 'INCONCLUSIVE':
      return 'gold';
    default:
      return 'default';
  }
}
