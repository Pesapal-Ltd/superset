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

import { render, screen, userEvent, waitFor } from 'spec/helpers/testing-library';
import { SupersetClient } from '@superset-ui/core';
import ModelScoreReviewModal from './ModelScoreReviewModal';
import {
  extractRowContexts,
  predictEvaluationOutcome,
  type ModelScoreReviewEffectiveConfig,
  type ModelScoreReviewLookups,
} from './types';

const MOCK_CONFIG: ModelScoreReviewEffectiveConfig = {
  enabled: true,
  confirmation_code_column: 'ConfirmationCode',
  allowed_roles: [],
  global_allowed_roles: [],
  default_source_code: 'RISK_REVIEW',
  allow_source_selection: true,
  require_reason_category: true,
  require_notes: false,
  show_case_reference: true,
  allow_inconclusive: true,
  allow_unreviewed: false,
  max_batch_size: 100,
  row_context_columns: {
    is_flagged: ['isFlagged'],
    risk_tier: ['riskTier'],
    feedback_status: ['feedbackStatus'],
  },
};

const MOCK_LOOKUPS: ModelScoreReviewLookups = {
  statuses: [
    {
      statusId: 0,
      statusCode: 'UNREVIEWED',
      displayName: 'Unreviewed',
      terminalLabel: false,
      isFraudLabel: null,
    },
    {
      statusId: 1,
      statusCode: 'CONFIRMED_FRAUD',
      displayName: 'Confirmed Fraud',
      terminalLabel: true,
      isFraudLabel: true,
    },
    {
      statusId: 2,
      statusCode: 'NOT_FRAUD',
      displayName: 'Not Fraud',
      terminalLabel: true,
      isFraudLabel: false,
    },
    {
      statusId: 3,
      statusCode: 'INCONCLUSIVE',
      displayName: 'Inconclusive',
      terminalLabel: false,
      isFraudLabel: null,
    },
  ],
  reason_categories: [
    {
      categoryCode: 'STOLEN_CARD',
      displayName: 'Stolen Card',
      appliesToStatusCode: 'CONFIRMED_FRAUD',
    },
    {
      categoryCode: 'VERIFIED_CUSTOMER',
      displayName: 'Verified Customer',
      appliesToStatusCode: 'NOT_FRAUD',
    },
    {
      categoryCode: 'OTHER',
      displayName: 'Other',
      appliesToStatusCode: null,
    },
  ],
  sources: [
    { sourceCode: 'RISK_REVIEW', displayName: 'Risk Team Review' },
    { sourceCode: 'CUSTOMER_VERIFICATION', displayName: 'Customer Verification' },
  ],
};

function mockHydrationCalls(
  configOverride: Partial<ModelScoreReviewEffectiveConfig> = {},
) {
  return jest.spyOn(SupersetClient, 'get').mockImplementation(({ endpoint }) => {
    if (endpoint.startsWith('/api/v1/model-score-review/config')) {
      return Promise.resolve({
        json: { result: { ...MOCK_CONFIG, ...configOverride } },
      } as never);
    }
    if (endpoint.startsWith('/api/v1/model-score-review/lookups')) {
      return Promise.resolve({
        json: { result: MOCK_LOOKUPS },
      } as never);
    }
    return Promise.reject(new Error(`Unexpected GET ${endpoint}`));
  });
}

afterEach(() => {
  jest.restoreAllMocks();
});

test('extractRowContexts deduplicates codes, counts missing, and flags reclassifications', () => {
  const { contexts, missingCodeCount } = extractRowContexts(
    [
      { ConfirmationCode: 'CONF-1', isFlagged: true, feedbackStatus: 'UNREVIEWED' },
      { ConfirmationCode: 'CONF-1', isFlagged: true },
      { ConfirmationCode: 'CONF-2', isFlagged: false, feedbackStatus: 'NOT_FRAUD' },
      { OtherColumn: 'NO-CODE' },
    ],
    'ConfirmationCode',
  );

  expect(missingCodeCount).toBe(1);
  expect(contexts).toHaveLength(2);
  expect(contexts[0].confirmationCode).toBe('CONF-1');
  expect(contexts[0].isFlagged).toBe(true);
  expect(contexts[0].isReclassification).toBe(false);
  expect(contexts[1].confirmationCode).toBe('CONF-2');
  expect(contexts[1].isReclassification).toBe(true);
});

test('predictEvaluationOutcome maps confusion matrix outcomes accurately', () => {
  const fraud = MOCK_LOOKUPS.statuses[1];
  const notFraud = MOCK_LOOKUPS.statuses[2];
  const inconclusive = MOCK_LOOKUPS.statuses[3];

  expect(predictEvaluationOutcome(true, fraud)).toBe('TP');
  expect(predictEvaluationOutcome(true, notFraud)).toBe('FP');
  expect(predictEvaluationOutcome(false, fraud)).toBe('FN');
  expect(predictEvaluationOutcome(false, notFraud)).toBe('TN');
  expect(predictEvaluationOutcome(true, inconclusive)).toBe('UNLABELED');
  expect(predictEvaluationOutcome(null, fraud)).toBeNull();
});

test('loads dynamic lookups, displays row context, and submits single review without client identity fields', async () => {
  mockHydrationCalls({ require_reason_category: false });
  const postSpy = jest.spyOn(SupersetClient, 'post').mockResolvedValue({
    json: {
      result: {
        total_items: 1,
        succeeded: 1,
        failed: 0,
        results: [
          {
            confirmation_code: 'CONF-20261210-001',
            success: true,
            error: null,
            retryable: false,
            feedback: {
              confirmationCode: 'CONF-20261210-001',
              feedbackStatus: 'CONFIRMED_FRAUD',
              feedbackStatusDisplayName: 'Confirmed Fraud',
              evaluationOutcome: 'TP',
              rowVersion: 0,
            },
          },
        ],
      },
    },
  } as never);

  const onClose = jest.fn();
  const onRefreshChart = jest.fn();

  render(
    <ModelScoreReviewModal
      open
      dashboardId={12}
      chartId={34}
      selectedRows={[
        {
          ConfirmationCode: 'CONF-20261210-001',
          isFlagged: true,
          riskTier: 'HIGH',
          feedbackStatus: 'UNREVIEWED',
        },
      ]}
      onClose={onClose}
      onRefreshChart={onRefreshChart}
    />,
    { useRedux: true },
  );

  await screen.findByText('CONF-20261210-001');
  expect(screen.getByText('Flagged')).toBeInTheDocument();
  expect(screen.queryByText('Unreviewed')).not.toBeInTheDocument();

  await userEvent.click(screen.getByLabelText(/Confirmed Fraud/i));
  expect(screen.getByText('TP')).toBeInTheDocument();

  await userEvent.type(
    screen.getByTestId('model-score-review-notes-input'),
    'Verified unauthorized transaction.',
  );
  await userEvent.click(screen.getByTestId('model-score-review-next-btn'));
  await screen.findByText(/immutable review audit trail/i);

  await userEvent.click(screen.getByTestId('model-score-review-submit-btn'));

  await waitFor(() => expect(postSpy).toHaveBeenCalledTimes(1));
  const postArg = postSpy.mock.calls[0][0];
  expect(postArg.endpoint).toBe('/api/v1/model-score-review/submit');
  expect(postArg.jsonPayload).toEqual({
    dashboard_id: 12,
    chart_id: 34,
    items: [
      {
        confirmation_code: 'CONF-20261210-001',
        is_reclassification: false,
      },
    ],
    feedback_status: 'CONFIRMED_FRAUD',
    reason_category_code: null,
    source_code: 'RISK_REVIEW',
    notes: 'Verified unauthorized transaction.',
    case_reference: null,
  });
  expect(postArg.jsonPayload).not.toHaveProperty('reviewedBy');

  await screen.findByText(/submitted successfully/i);
  await userEvent.click(
    screen.getByTestId('model-score-review-done-refresh-btn'),
  );
  expect(onRefreshChart).toHaveBeenCalledTimes(1);
  expect(onClose).toHaveBeenCalledTimes(1);
});

test('shows reclassification banner when row already has a non-UNREVIEWED status', async () => {
  mockHydrationCalls();

  render(
    <ModelScoreReviewModal
      open
      dashboardId={12}
      chartId={34}
      selectedRows={[
        {
          ConfirmationCode: 'CONF-20261210-002',
          isFlagged: true,
          feedbackStatus: 'CONFIRMED_FRAUD',
        },
      ]}
      onClose={jest.fn()}
    />,
    { useRedux: true },
  );

  await screen.findByText(/already has a recorded review status/i);
});
