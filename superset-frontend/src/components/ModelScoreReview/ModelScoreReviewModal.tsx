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

import { useCallback, useEffect, useMemo, useState } from 'react';
import { SupersetClient } from '@superset-ui/core';
import { Alert } from '@apache-superset/core/components';
import { css, useTheme } from '@apache-superset/core/theme';
import { t } from '@apache-superset/core/translation';
import {
  Badge,
  Button,
  Descriptions,
  Divider,
  Form,
  FormItem,
  Icons,
  Input,
  Loading,
  Modal,
  Radio,
  RawAntdSelect,
  Space,
  Tag,
  Typography,
} from '@superset-ui/core/components';
import {
  DEFAULT_ROW_CONTEXT_COLUMNS,
  extractRowContexts,
  FeedbackStatusLookup,
  getOutcomeTagColor,
  getStatusTagColor,
  ModelScoreReviewChartConfig,
  ModelScoreReviewEffectiveConfig,
  ModelScoreReviewLookups,
  predictEvaluationOutcome,
  ReviewItemResult,
  SubmitReviewResponse,
} from './types';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

type Step = 'form' | 'confirm' | 'result';

interface ReviewFormValues {
  feedback_status: string;
  reason_category_code?: string;
  source_code?: string;
  notes?: string;
  case_reference?: string;
}

export interface ModelScoreReviewModalProps {
  visible?: boolean;
  open?: boolean;
  dashboardId?: number;
  chartId: number;
  selectedRows: Record<string, unknown>[];
  chartConfig?: ModelScoreReviewChartConfig;
  onClose: () => void;
  onRefreshChart?: () => void;
}

const FALLBACK_CONFIG: ModelScoreReviewEffectiveConfig = {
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
  row_context_columns: DEFAULT_ROW_CONTEXT_COLUMNS,
};

function extractClientErrorMessage(err: unknown, fallback: string): string {
  if (err && typeof err === 'object') {
    const errObj = err as {
      message?: string;
      statusText?: string;
      json?: { message?: unknown };
    };
    if (typeof errObj.json?.message === 'string' && errObj.json.message) {
      return errObj.json.message;
    }
    if (typeof errObj.message === 'string' && errObj.message) {
      return errObj.message;
    }
    if (typeof errObj.statusText === 'string' && errObj.statusText) {
      return errObj.statusText;
    }
  }
  return fallback;
}

function getStatusHelperText(
  status: FeedbackStatusLookup,
  isFlagged: boolean | null,
): string {
  const code = status.statusCode.toUpperCase();
  if (code === 'CONFIRMED_FRAUD') {
    if (isFlagged === true) {
      return t('Correctly flagged as fraudulent (True Positive)');
    }
    if (isFlagged === false) {
      return t('Missed fraud on an unflagged transaction (False Negative)');
    }
    return t('Transaction confirmed fraudulent');
  }
  if (code === 'NOT_FRAUD') {
    if (isFlagged === true) {
      return t('Legitimate transaction incorrectly flagged (False Positive)');
    }
    if (isFlagged === false) {
      return t('Legitimate transaction correctly unflagged (True Negative)');
    }
    return t('Transaction confirmed legitimate');
  }
  if (code === 'INCONCLUSIVE') {
    return t('Insufficient evidence for a final fraud verdict');
  }
  return status.displayName;
}

export default function ModelScoreReviewModal({
  visible,
  open,
  dashboardId,
  chartId,
  selectedRows,
  chartConfig,
  onClose,
  onRefreshChart,
}: ModelScoreReviewModalProps) {
  const isOpen = open ?? visible ?? false;
  const theme = useTheme();
  const [form] = Form.useForm<ReviewFormValues>();

  const [step, setStep] = useState<Step>('form');
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const [effectiveConfig, setEffectiveConfig] =
    useState<ModelScoreReviewEffectiveConfig>({
      ...FALLBACK_CONFIG,
      confirmation_code_column:
        chartConfig?.confirmation_code_column ||
        FALLBACK_CONFIG.confirmation_code_column,
    });
  const [lookups, setLookups] = useState<ModelScoreReviewLookups>({
    statuses: [],
    reason_categories: [],
    sources: [],
  });
  const [selectedStatus, setSelectedStatus] = useState<string>('');
  const [draftValues, setDraftValues] = useState<ReviewFormValues | null>(null);
  const [submitResponse, setSubmitResponse] =
    useState<SubmitReviewResponse | null>(null);

  const hydrateModal = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const configQuery = dashboardId
        ? `/api/v1/model-score-review/config?chart_id=${chartId}&dashboard_id=${dashboardId}`
        : `/api/v1/model-score-review/config?chart_id=${chartId}`;

      const [configResp, lookupsResp] = await Promise.all([
        SupersetClient.get({ endpoint: configQuery }),
        SupersetClient.get({ endpoint: '/api/v1/model-score-review/lookups' }),
      ]);

      const resolvedConfig =
        ((configResp.json as { result?: ModelScoreReviewEffectiveConfig })
          ?.result as ModelScoreReviewEffectiveConfig | undefined) ||
        FALLBACK_CONFIG;
      const resolvedLookups =
        ((lookupsResp.json as { result?: ModelScoreReviewLookups })
          ?.result as ModelScoreReviewLookups | undefined) || {
          statuses: [],
          reason_categories: [],
          sources: [],
        };

      setEffectiveConfig(resolvedConfig);
      setLookups(resolvedLookups);
      form.setFieldsValue({
        source_code: resolvedConfig.default_source_code || undefined,
      });
    } catch (err) {
      setLoadError(
        extractClientErrorMessage(
          err,
          t('Failed to load model score review options.'),
        ),
      );
    } finally {
      setLoading(false);
    }
  }, [chartId, dashboardId, form]);

  useEffect(() => {
    if (isOpen) {
      setStep('form');
      setSelectedStatus('');
      setDraftValues(null);
      setSubmitResponse(null);
      setSubmitError(null);
      form.resetFields();
      hydrateModal();
    }
  }, [isOpen, form, hydrateModal]);

  const { contexts, missingCodeCount } = useMemo(
    () =>
      extractRowContexts(
        selectedRows,
        effectiveConfig.confirmation_code_column,
        effectiveConfig.row_context_columns,
      ),
    [
      selectedRows,
      effectiveConfig.confirmation_code_column,
      effectiveConfig.row_context_columns,
    ],
  );

  const exceedsBatchLimit = contexts.length > effectiveConfig.max_batch_size;
  const reclassificationCount = useMemo(
    () => contexts.filter(c => c.isReclassification).length,
    [contexts],
  );
  const singleContext = contexts.length === 1 ? contexts[0] : null;

  const selectableStatuses = useMemo(
    () =>
      lookups.statuses.filter(status => {
        const code = status.statusCode.toUpperCase();
        if (code === 'UNREVIEWED' && !effectiveConfig.allow_unreviewed) {
          return false;
        }
        if (code === 'INCONCLUSIVE' && !effectiveConfig.allow_inconclusive) {
          return false;
        }
        return true;
      }),
    [
      lookups.statuses,
      effectiveConfig.allow_inconclusive,
      effectiveConfig.allow_unreviewed,
    ],
  );

  const selectedStatusObj = useMemo(
    () =>
      selectableStatuses.find(
        s => s.statusCode.toUpperCase() === selectedStatus.toUpperCase(),
      ),
    [selectableStatuses, selectedStatus],
  );

  const compatibleReasons = useMemo(
    () =>
      lookups.reason_categories.filter(reason => {
        if (!reason.appliesToStatusCode) return true;
        if (!selectedStatus) return false;
        return (
          reason.appliesToStatusCode.toUpperCase() ===
          selectedStatus.toUpperCase()
        );
      }),
    [lookups.reason_categories, selectedStatus],
  );

  const handleStatusChange = (nextStatus: string) => {
    setSelectedStatus(nextStatus);
    const currentReason = form.getFieldValue('reason_category_code') as
      | string
      | undefined;
    if (currentReason) {
      const stillValid = lookups.reason_categories.some(
        r =>
          r.categoryCode === currentReason &&
          (!r.appliesToStatusCode ||
            r.appliesToStatusCode.toUpperCase() === nextStatus.toUpperCase()),
      );
      if (!stillValid) {
        form.setFieldValue('reason_category_code', undefined);
      }
    }
  };

  const handleProceedToConfirm = async () => {
    try {
      const values = await form.validateFields();
      setDraftValues(values);
      setSubmitError(null);
      setStep('confirm');
    } catch {
      // Form field validation errors are displayed inline.
    }
  };

  const executeSubmit = async (
    targetContexts: typeof contexts,
    values: ReviewFormValues,
  ) => {
    setSubmitting(true);
    setSubmitError(null);
    try {
      const response = await SupersetClient.post({
        endpoint: '/api/v1/model-score-review/submit',
        jsonPayload: {
          dashboard_id: dashboardId ?? null,
          chart_id: chartId,
          items: targetContexts.map(ctx => ({
            confirmation_code: ctx.confirmationCode,
            is_reclassification: ctx.isReclassification,
          })),
          feedback_status: values.feedback_status,
          reason_category_code: values.reason_category_code || null,
          source_code: effectiveConfig.allow_source_selection
            ? values.source_code || effectiveConfig.default_source_code || null
            : effectiveConfig.default_source_code || null,
          notes: values.notes?.trim() || null,
          case_reference: effectiveConfig.show_case_reference
            ? values.case_reference?.trim() || null
            : null,
        },
      });

      const result = (response.json as { result?: SubmitReviewResponse })
        ?.result;
      if (!result) {
        throw new Error(t('Unexpected empty response from review endpoint.'));
      }
      setSubmitResponse(result);
      setStep('result');
    } catch (err) {
      setSubmitError(
        extractClientErrorMessage(
          err,
          t('Failed to submit model score review.'),
        ),
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmSubmit = async () => {
    if (!draftValues) return;
    await executeSubmit(contexts, draftValues);
  };

  const handleRetryFailed = async () => {
    if (!submitResponse || !draftValues) return;
    const retryCodes = new Set(
      submitResponse.results
        .filter(r => !r.success && r.retryable)
        .map(r => r.confirmation_code),
    );
    const retryContexts = contexts.filter(c =>
      retryCodes.has(c.confirmationCode),
    );
    if (retryContexts.length === 0) return;
    await executeSubmit(retryContexts, draftValues);
  };

  const handleDoneAndRefresh = () => {
    onRefreshChart?.();
    onClose();
  };

  const retryableFailures = useMemo(
    () =>
      submitResponse?.results.filter(r => !r.success && r.retryable) ?? [],
    [submitResponse],
  );

  const selectedReasonLabel = useMemo(() => {
    if (!draftValues?.reason_category_code) return null;
    return (
      lookups.reason_categories.find(
        r => r.categoryCode === draftValues.reason_category_code,
      )?.displayName || draftValues.reason_category_code
    );
  }, [draftValues, lookups.reason_categories]);

  const selectedSourceLabel = useMemo(() => {
    const code = effectiveConfig.allow_source_selection
      ? draftValues?.source_code || effectiveConfig.default_source_code
      : effectiveConfig.default_source_code;
    if (!code) return null;
    return (
      lookups.sources.find(s => s.sourceCode === code)?.displayName || code
    );
  }, [draftValues, effectiveConfig, lookups.sources]);

  const predictedOutcome = useMemo(
    () =>
      singleContext
        ? predictEvaluationOutcome(singleContext.isFlagged, selectedStatusObj)
        : null,
    [singleContext, selectedStatusObj],
  );

  const renderFooter = () => {
    if (step === 'form') {
      return [
        <Button key="cancel" buttonStyle="secondary" onClick={onClose}>
          {t('Cancel')}
        </Button>,
        <Button
          key="next"
          buttonStyle="primary"
          disabled={
            loading ||
            Boolean(loadError) ||
            contexts.length === 0 ||
            exceedsBatchLimit
          }
          onClick={handleProceedToConfirm}
          data-test="model-score-review-next-btn"
        >
          {t('Review & Confirm')}
        </Button>,
      ];
    }

    if (step === 'confirm') {
      return [
        <Button
          key="back"
          buttonStyle="secondary"
          disabled={submitting}
          onClick={() => setStep('form')}
        >
          {t('Back')}
        </Button>,
        <Button
          key="submit"
          buttonStyle="primary"
          loading={submitting}
          onClick={handleConfirmSubmit}
          data-test="model-score-review-submit-btn"
        >
          {t('Submit Review')}
        </Button>,
      ];
    }

    return [
      ...(retryableFailures.length > 0
        ? [
            <Button
              key="retry"
              buttonStyle="secondary"
              loading={submitting}
              onClick={handleRetryFailed}
            >
              {t('Retry Failed (%s)', retryableFailures.length)}
            </Button>,
          ]
        : []),
      <Button key="close" buttonStyle="secondary" onClick={onClose}>
        {t('Close')}
      </Button>,
      ...(onRefreshChart && (submitResponse?.succeeded ?? 0) > 0
        ? [
            <Button
              key="refresh"
              buttonStyle="primary"
              onClick={handleDoneAndRefresh}
              data-test="model-score-review-done-refresh-btn"
            >
              {t('Done & Refresh Chart')}
            </Button>,
          ]
        : []),
    ];
  };

  return (
    <Modal
      show={isOpen}
      onHide={onClose}
      width={660}
      destroyOnHidden
      title={
        <Space>
          <Icons.CheckCircleOutlined
            css={css`
              color: ${theme.colorPrimary};
            `}
          />
          <span>{t('Review Model Score')}</span>
          {contexts.length > 0 && (
            <Tag color="blue">
              {contexts.length === 1
                ? t('1 transaction')
                : t('%s transactions', contexts.length)}
            </Tag>
          )}
        </Space>
      }
      footer={renderFooter()}
    >
      {loading && (
        <div
          css={css`
            display: flex;
            flex-direction: column;
            align-items: center;
            padding: ${theme.sizeUnit * 8}px 0;
            gap: ${theme.sizeUnit * 3}px;
          `}
        >
          <Loading position="inline" />
          <Text type="secondary">{t('Loading review options...')}</Text>
        </div>
      )}

      {!loading && loadError && (
        <Alert
          type="error"
          showIcon
          message={t('Could not load model score review')}
          description={loadError}
          action={
            <Button buttonStyle="secondary" onClick={hydrateModal}>
              {t('Retry')}
            </Button>
          }
        />
      )}

      {!loading && !loadError && step === 'form' && (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {contexts.length === 0 && (
            <Alert
              type="error"
              showIcon
              message={t(
                'No confirmation codes found in the selected rows (configured column: "%s").',
                effectiveConfig.confirmation_code_column,
              )}
            />
          )}

          {missingCodeCount > 0 && contexts.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={t(
                '%s selected row(s) are missing "%s" and will be skipped.',
                missingCodeCount,
                effectiveConfig.confirmation_code_column,
              )}
            />
          )}

          {exceedsBatchLimit && (
            <Alert
              type="error"
              showIcon
              message={t(
                'You selected %s transactions, which exceeds the configured maximum of %s per submission.',
                contexts.length,
                effectiveConfig.max_batch_size,
              )}
            />
          )}

          {reclassificationCount > 0 && (
            <Alert
              type="info"
              showIcon
              message={
                reclassificationCount === 1
                  ? t(
                      'This transaction already has a recorded review status. Submitting will reclassify it and append a new audit history entry.',
                    )
                  : t(
                      '%s selected transactions already have recorded review statuses and will be reclassified.',
                      reclassificationCount,
                    )
              }
            />
          )}

          {singleContext && (
            <Descriptions
              size="small"
              bordered
              column={2}
              title={t('Transaction Context')}
            >
              <Descriptions.Item label={t('Confirmation Code')} span={2}>
                <Text code>{singleContext.confirmationCode}</Text>
              </Descriptions.Item>
              {singleContext.isFlagged !== null && (
                <Descriptions.Item label={t('Model Flag')}>
                  <Tag color={singleContext.isFlagged ? 'red' : 'green'}>
                    {singleContext.isFlagged ? t('Flagged') : t('Not Flagged')}
                  </Tag>
                </Descriptions.Item>
              )}
              {singleContext.riskTier && (
                <Descriptions.Item label={t('Risk Tier')}>
                  <Tag>{singleContext.riskTier}</Tag>
                </Descriptions.Item>
              )}
              {singleContext.decision && (
                <Descriptions.Item label={t('Model Decision')}>
                  {singleContext.decision}
                </Descriptions.Item>
              )}
              {singleContext.fraudProbability !== null && (
                <Descriptions.Item label={t('Fraud Probability')}>
                  {(singleContext.fraudProbability * 100).toFixed(2)}%
                </Descriptions.Item>
              )}
              {singleContext.primaryReasonCode && (
                <Descriptions.Item label={t('Primary Reason')} span={2}>
                  <Text code>{singleContext.primaryReasonCode}</Text>
                </Descriptions.Item>
              )}
              {singleContext.currentFeedbackStatus && (
                <Descriptions.Item label={t('Current Status')} span={2}>
                  <Tag
                    color={getStatusTagColor(
                      singleContext.currentFeedbackStatus,
                    )}
                  >
                    {singleContext.currentFeedbackStatus}
                  </Tag>
                </Descriptions.Item>
              )}
            </Descriptions>
          )}

          {contexts.length > 1 && (
            <div>
              <Text strong>
                {t('Selected Transactions (%s)', contexts.length)}
              </Text>
              <div
                css={css`
                  margin-top: ${theme.sizeUnit * 2}px;
                  max-height: 140px;
                  overflow-y: auto;
                  border: 1px solid ${theme.colorBorderSecondary};
                  border-radius: ${theme.borderRadius}px;
                  padding: ${theme.sizeUnit * 2}px ${theme.sizeUnit * 3}px;
                  background: ${theme.colorFillAlter};
                `}
              >
                <Space wrap size={[4, 6]}>
                  {contexts.map(ctx => (
                    <Tag key={ctx.confirmationCode}>
                      {ctx.confirmationCode}
                      {ctx.isReclassification ? ` (${t('reclassify')})` : ''}
                    </Tag>
                  ))}
                </Space>
              </div>
            </div>
          )}

          {contexts.length > 0 && !exceedsBatchLimit && (
            <Form form={form} layout="vertical">
              <FormItem
                name="feedback_status"
                label={t('Review Verdict')}
                rules={[
                  {
                    required: true,
                    message: t('Please select a review verdict.'),
                  },
                ]}
              >
                <Radio.Group
                  onChange={e => handleStatusChange(String(e.target.value))}
                  style={{ width: '100%' }}
                >
                  <Space direction="vertical" style={{ width: '100%' }}>
                    {selectableStatuses.map(status => (
                      <Radio key={status.statusCode} value={status.statusCode}>
                        <Space>
                          <Text strong>{status.displayName}</Text>
                          <Text type="secondary">
                            {getStatusHelperText(
                              status,
                              singleContext?.isFlagged ?? null,
                            )}
                          </Text>
                        </Space>
                      </Radio>
                    ))}
                  </Space>
                </Radio.Group>
              </FormItem>

              {predictedOutcome && (
                <div
                  css={css`
                    margin-bottom: ${theme.sizeUnit * 4}px;
                  `}
                >
                  <Text type="secondary">{t('Evaluation outcome: ')}</Text>
                  <Tag color={getOutcomeTagColor(predictedOutcome)}>
                    {predictedOutcome}
                  </Tag>
                </div>
              )}

              <FormItem
                name="reason_category_code"
                label={t('Reason Category')}
                rules={
                  effectiveConfig.require_reason_category
                    ? [
                        {
                          required: true,
                          message: t('Please select a reason category.'),
                        },
                      ]
                    : []
                }
              >
                <RawAntdSelect
                  allowClear={!effectiveConfig.require_reason_category}
                  disabled={!selectedStatus}
                  placeholder={
                    selectedStatus
                      ? t('Select a reason category')
                      : t('Select a review verdict first')
                  }
                  options={compatibleReasons.map(reason => ({
                    label: reason.displayName,
                    value: reason.categoryCode,
                  }))}
                  data-test="model-score-review-reason-select"
                />
              </FormItem>

              {effectiveConfig.allow_source_selection ? (
                <FormItem name="source_code" label={t('Feedback Source')}>
                  <RawAntdSelect
                    allowClear
                    placeholder={t('Select feedback source')}
                    options={lookups.sources.map(src => ({
                      label: src.displayName,
                      value: src.sourceCode,
                    }))}
                    data-test="model-score-review-source-select"
                  />
                </FormItem>
              ) : (
                effectiveConfig.default_source_code && (
                  <Paragraph>
                    <Text strong>{t('Feedback Source: ')}</Text>
                    <Tag>{effectiveConfig.default_source_code}</Tag>
                  </Paragraph>
                )
              )}

              <FormItem
                name="notes"
                label={t('Review Notes')}
                rules={[
                  ...(effectiveConfig.require_notes
                    ? [
                        {
                          required: true,
                          whitespace: true,
                          message: t('Review notes are required.'),
                        },
                      ]
                    : []),
                  {
                    max: 1000,
                    message: t('Review notes must not exceed 1000 characters.'),
                  },
                ]}
              >
                <TextArea
                  rows={3}
                  maxLength={1000}
                  showCount
                  placeholder={t(
                    'Summarize evidence or investigation notes for this review...',
                  )}
                  data-test="model-score-review-notes-input"
                />
              </FormItem>

              {effectiveConfig.show_case_reference && (
                <FormItem
                  name="case_reference"
                  label={t('Case / Ticket Reference (Optional)')}
                  rules={[
                    {
                      max: 64,
                      message: t(
                        'Case reference must not exceed 64 characters.',
                      ),
                    },
                  ]}
                >
                  <Input
                    maxLength={64}
                    placeholder={t('e.g. CASE-1001')}
                    data-test="model-score-review-case-input"
                  />
                </FormItem>
              )}
            </Form>
          )}
        </Space>
      )}

      {!loading && !loadError && step === 'confirm' && draftValues && (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {submitError && (
            <Alert type="error" showIcon message={submitError} />
          )}

          <Alert
            type="warning"
            showIcon
            message={t(
              'You are about to submit a model score review for %s transaction(s). This action is recorded in the immutable review audit trail.',
              contexts.length,
            )}
          />

          <Descriptions size="small" bordered column={1}>
            <Descriptions.Item label={t('Transactions')}>
              <Text strong>{contexts.length}</Text>
              {reclassificationCount > 0 && (
                <Tag color="blue" style={{ marginLeft: 8 }}>
                  {t('%s reclassification(s)', reclassificationCount)}
                </Tag>
              )}
            </Descriptions.Item>
            <Descriptions.Item label={t('Verdict')}>
              <Tag color={getStatusTagColor(draftValues.feedback_status)}>
                {selectedStatusObj?.displayName || draftValues.feedback_status}
              </Tag>
              {predictedOutcome && (
                <Tag color={getOutcomeTagColor(predictedOutcome)}>
                  {predictedOutcome}
                </Tag>
              )}
            </Descriptions.Item>
            {selectedReasonLabel && (
              <Descriptions.Item label={t('Reason Category')}>
                {selectedReasonLabel}
              </Descriptions.Item>
            )}
            {selectedSourceLabel && (
              <Descriptions.Item label={t('Feedback Source')}>
                {selectedSourceLabel}
              </Descriptions.Item>
            )}
            {draftValues.notes?.trim() && (
              <Descriptions.Item label={t('Notes')}>
                <Text>{draftValues.notes.trim()}</Text>
              </Descriptions.Item>
            )}
            {draftValues.case_reference?.trim() && (
              <Descriptions.Item label={t('Case Reference')}>
                <Text code>{draftValues.case_reference.trim()}</Text>
              </Descriptions.Item>
            )}
          </Descriptions>

          <Text type="secondary">
            {t(
              'Reviewer attribution will automatically be recorded under your signed-in Superset account email.',
            )}
          </Text>
        </Space>
      )}

      {!loading && !loadError && step === 'result' && submitResponse && (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {submitError && (
            <Alert type="error" showIcon message={submitError} />
          )}

          <Alert
            type={
              submitResponse.failed === 0
                ? 'success'
                : submitResponse.succeeded > 0
                  ? 'warning'
                  : 'error'
            }
            showIcon
            message={
              submitResponse.failed === 0
                ? t(
                    'All %s model score review(s) submitted successfully.',
                    submitResponse.succeeded,
                  )
                : t(
                    '%s of %s review(s) succeeded; %s failed.',
                    submitResponse.succeeded,
                    submitResponse.total_items,
                    submitResponse.failed,
                  )
            }
          />

          <Space size="large">
            <Badge
              count={submitResponse.succeeded}
              showZero
              color={theme.colorSuccess}
            >
              <Text style={{ paddingRight: 8 }}>{t('Succeeded')}</Text>
            </Badge>
            <Badge
              count={submitResponse.failed}
              showZero
              color={theme.colorError}
            >
              <Text style={{ paddingRight: 8 }}>{t('Failed')}</Text>
            </Badge>
          </Space>

          <Divider style={{ margin: `${theme.sizeUnit * 2}px 0` }} />

          <div
            css={css`
              max-height: 260px;
              overflow-y: auto;
            `}
          >
            {submitResponse.results.map((item: ReviewItemResult) => (
              <div
                key={item.confirmation_code}
                css={css`
                  display: flex;
                  align-items: flex-start;
                  justify-content: space-between;
                  padding: ${theme.sizeUnit * 2}px 0;
                  border-bottom: 1px solid ${theme.colorBorderSecondary};
                  gap: ${theme.sizeUnit * 2}px;
                `}
              >
                <div style={{ flex: 1 }}>
                  <Space wrap>
                    {item.success ? (
                      <Icons.CheckCircleOutlined
                        css={css`
                          color: ${theme.colorSuccess};
                        `}
                      />
                    ) : (
                      <Icons.CloseCircleOutlined
                        css={css`
                          color: ${theme.colorError};
                        `}
                      />
                    )}
                    <Text code>{item.confirmation_code}</Text>
                    {item.feedback?.feedbackStatusDisplayName && (
                      <Tag
                        color={getStatusTagColor(item.feedback.feedbackStatus)}
                      >
                        {item.feedback.feedbackStatusDisplayName}
                      </Tag>
                    )}
                    {item.feedback?.evaluationOutcome && (
                      <Tag
                        color={getOutcomeTagColor(
                          item.feedback.evaluationOutcome,
                        )}
                      >
                        {item.feedback.evaluationOutcome}
                      </Tag>
                    )}
                    {item.feedback?.rowVersion !== undefined &&
                      item.feedback?.rowVersion !== null && (
                        <Text type="secondary">
                          {t('v%s', item.feedback.rowVersion)}
                        </Text>
                      )}
                  </Space>
                  {item.error && (
                    <div style={{ marginTop: 4 }}>
                      <Text type="danger">{item.error}</Text>
                    </div>
                  )}
                </div>
                <Tag color={item.success ? 'green' : 'red'}>
                  {item.success ? t('Saved') : t('Failed')}
                </Tag>
              </div>
            ))}
          </div>
        </Space>
      )}
    </Modal>
  );
}
