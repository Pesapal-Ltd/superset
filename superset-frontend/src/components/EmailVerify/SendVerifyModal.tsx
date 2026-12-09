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

/**
 * SendVerifyModal
 *
 * A modal invoked from a chart's action menu that allows an authorized user to
 * send either merchant/transaction verification emails or chargeback emails:
 *   1. Select a template (or in chargeback mode: Chargeback Reason, optional
 *      Sector variant, and a required Respond By Date calendar picker)
 *   2. Review or enter any non-auto-mapped variables (e.g. DisputedAmount, note)
 *   3. Optionally preview the rendered email in a sandboxed iframe
 *   4. Submit via POST /api/v1/email-verify/send
 */

import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  Button,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Spin,
  Tag,
  message,
  Checkbox,
} from 'antd';
import {
  ExclamationCircleOutlined,
  EyeOutlined,
  MailOutlined,
} from '@ant-design/icons';
import { Alert } from '@apache-superset/core/components';
import { DatePicker } from '@superset-ui/core/components';
import { useSelector } from 'react-redux';
import { SupersetClient } from '@superset-ui/core';
import { t } from '@apache-superset/core/translation';
import dayjs, { type Dayjs } from 'dayjs';
import { RootState } from 'src/dashboard/types';
import EmailHtmlPreview from './EmailHtmlPreview';
import {
  EmailSendMode,
  EmailTemplate,
  EmailVerifyConfig,
  formatOrdinalDate,
  getTemplateTypeColor,
  getTemplateTypeLabel,
  isChargebackReasonVariable,
  isDeadlineVariable,
  isDisputedAmountVariable,
  normalizeColumnHint,
} from './constants';

const { Option } = Select;
const { TextArea } = Input;

type RowRecord = Record<string, unknown>;
type FormValueMap = Record<string, unknown>;

interface SendVerifyModalProps {
  /** Whether the modal is open */
  visible?: boolean;
  open?: boolean;
  /** Workflow mode: verification (default) or chargeback */
  mode?: EmailSendMode;
  /** Dashboard context — used to load the email_verify_config */
  dashboardId?: number;
  /** Chart context */
  chartId?: number;
  /** Pre-fill the recipient email from a selected row */
  defaultRecipient?: string;
  /** Pre-fill the merchant ID from a selected row */
  defaultMerchantId?: string;
  /** Selected rows for dashboard chart actions */
  selectedRows?: RowRecord[];
  /** Called when the modal is closed */
  onClose: () => void;
}

interface PreviewState {
  subject: string;
  html_body: string;
}

function parseEmailList(raw: unknown): string[] {
  if (typeof raw !== 'string') return [];
  return raw
    .split(/[,;]/)
    .map(entry => entry.trim())
    .filter(Boolean);
}

function isDayjsLike(value: unknown): value is Dayjs {
  return (
    Boolean(value) &&
    typeof value === 'object' &&
    typeof (value as Dayjs).format === 'function'
  );
}

function findRowValue(
  row: RowRecord,
  key: string,
): { found: boolean; value: unknown } {
  if (Object.prototype.hasOwnProperty.call(row, key)) {
    return { found: true, value: row[key] };
  }
  const lowerKey = key.toLowerCase();
  const matchedKey = Object.keys(row).find(k => k.toLowerCase() === lowerKey);
  if (matchedKey) {
    return { found: true, value: row[matchedKey] };
  }
  return { found: false, value: undefined };
}

function resolveVariablesForRow(
  template: EmailTemplate,
  formValues: FormValueMap,
  row: RowRecord | undefined,
  mode: EmailSendMode,
  selectedReason: string | undefined,
  columnOptions: string[],
): Record<string, string> {
  const resolved: Record<string, string> = {};
  const isChargeback = mode === 'chargeback';
  const columnSet = new Set(columnOptions);

  (template.variables || []).forEach(varName => {
    const rawFormVal = formValues[`var_${varName}`];

    if (varName === 'Year') {
      resolved[varName] = new Date().getFullYear().toString();
      return;
    }

    if (isDeadlineVariable(varName)) {
      if (isChargeback) {
        const due = formValues.chargeback_deadline;
        resolved[varName] = isDayjsLike(due) ? formatOrdinalDate(due) : '';
      } else {
        const val = Array.isArray(rawFormVal) ? rawFormVal[0] : rawFormVal;
        resolved[varName] = isDayjsLike(val)
          ? val.format('YYYY-MM-DD')
          : String(val || '');
      }
      return;
    }

    if (isChargeback && isChargebackReasonVariable(varName)) {
      resolved[varName] = selectedReason || template.chargeback_reason || '';
      return;
    }

    if (varName === 'note') {
      const val = Array.isArray(rawFormVal) ? rawFormVal[0] : rawFormVal;
      resolved[varName] = val ? String(val) : '';
      return;
    }

    if (row) {
      const candidate = Array.isArray(rawFormVal)
        ? rawFormVal[0]
        : rawFormVal;
      if (
        isDisputedAmountVariable(varName) &&
        typeof candidate === 'string' &&
        candidate.trim() !== '' &&
        !findRowValue(row, candidate).found &&
        !columnSet.has(candidate)
      ) {
        resolved[varName] = candidate.trim();
        return;
      }

      const key =
        typeof candidate === 'string' && candidate.trim() !== ''
          ? candidate.trim()
          : varName;

      const rowMatch = findRowValue(row, key);
      if (rowMatch.found && rowMatch.value !== undefined && rowMatch.value !== null) {
        resolved[varName] = String(rowMatch.value);
      } else if (
        typeof candidate === 'string' &&
        candidate.trim() !== '' &&
        !columnSet.has(candidate)
      ) {
        // Preserve manually typed literal values in bulk mode
        resolved[varName] = candidate;
      } else {
        resolved[varName] = '';
      }
      return;
    }

    const singleVal = Array.isArray(rawFormVal) ? rawFormVal[0] : rawFormVal;
    resolved[varName] =
      singleVal !== undefined && singleVal !== null ? String(singleVal) : '';
  });

  return resolved;
}

export default function SendVerifyModal({
  visible,
  open,
  mode = 'verification',
  dashboardId,
  chartId,
  defaultRecipient,
  defaultMerchantId,
  selectedRows = [],
  onClose,
}: SendVerifyModalProps) {
  const isOpen = open ?? visible ?? false;
  const isChargeback = mode === 'chargeback';
  const [form] = Form.useForm();
  const isBulk = selectedRows && selectedRows.length > 0;

  const [config, setConfig] = useState<EmailVerifyConfig | null>(null);
  const [configLoading, setConfigLoading] = useState(false);
  const [showCc, setShowCc] = useState(false);
  const [showBcc, setShowBcc] = useState(false);

  const [templates, setTemplates] = useState<EmailTemplate[]>([]);
  const [templatesLoading, setTemplatesLoading] = useState(false);

  const [selectedType, setSelectedType] = useState<string | undefined>(
    undefined,
  );
  const [selectedReason, setSelectedReason] = useState<string | undefined>(
    undefined,
  );
  const [selectedTemplate, setSelectedTemplate] =
    useState<EmailTemplate | null>(null);

  const [sending, setSending] = useState(false);
  const [sendResult, setSendResult] = useState<{
    success: boolean;
    error?: string;
  } | null>(null);

  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewData, setPreviewData] = useState<PreviewState | null>(null);

  // Access chart columns from Redux
  const chart = useSelector(
    (state: RootState) => state.charts[chartId || 0],
  );
  const datasourceIdKey = chart?.form_data?.datasource as string | undefined;
  const datasource = useSelector((state: RootState) =>
    datasourceIdKey ? state.datasources[datasourceIdKey] : undefined,
  );

  const [datasetColumns, setDatasetColumns] = useState<string[]>([]);
  const fetchedDatasourceRef = useRef<string | null>(null);

  useEffect(() => {
    if (datasource?.columns) {
      setDatasetColumns(
        datasource.columns.map((c: { column_name: string }) => c.column_name).sort(),
      );
    } else if (
      datasourceIdKey &&
      fetchedDatasourceRef.current !== datasourceIdKey
    ) {
      const [id, type] = datasourceIdKey.split('__');
      if (type === 'table') {
        fetchedDatasourceRef.current = datasourceIdKey;
        SupersetClient.get({ endpoint: `/api/v1/dataset/${id}` })
          .then(({ json }) => {
            const cols = (
              (json.result?.columns as Array<{ column_name: string }>) || []
            )
              .map(c => c.column_name)
              .sort();
            setDatasetColumns(cols);
          })
          .catch(() => {
            // Query columns still remain available from chart queriesResponse
          });
      }
    }
  }, [datasource, datasourceIdKey]);

  const columnOptions = useMemo(() => {
    const queryCols =
      (chart?.queriesResponse?.[0]?.colnames as string[] | undefined) || [];
    return Array.from(new Set([...datasetColumns, ...queryCols])).sort();
  }, [datasetColumns, chart?.queriesResponse]);

  const applyTemplateDefaults = useCallback(
    (tpl: EmailTemplate | null, reasonOverride?: string) => {
      if (!tpl) return;
      const newValues: FormValueMap = {};
      tpl.variables.forEach(v => {
        if (v === 'Year') {
          newValues[`var_${v}`] = new Date().getFullYear().toString();
        } else if (isDeadlineVariable(v)) {
          // Leave empty so the user picks a due date explicitly
        } else if (isChargeback && isChargebackReasonVariable(v)) {
          newValues[`var_${v}`] =
            reasonOverride ?? selectedReason ?? tpl.chargeback_reason ?? '';
        } else if (isDisputedAmountVariable(v)) {
          const matchedCol =
            columnOptions.find(
              col => col.toLowerCase() === v.toLowerCase(),
            ) ||
            columnOptions.find(col => col.toLowerCase() === 'amount');

          if (selectedRows.length === 1) {
            const singleRow = selectedRows[0];
            const initialAmt =
              (matchedCol && singleRow[matchedCol] !== undefined
                ? singleRow[matchedCol]
                : singleRow.DisputedAmount ?? singleRow.Amount) ?? '';
            newValues[`var_${v}`] = String(initialAmt);
          } else if (matchedCol) {
            newValues[`var_${v}`] = [matchedCol];
          }
        } else {
          const matchedCol = columnOptions.find(
            col => col.toLowerCase() === v.toLowerCase(),
          );
          if (matchedCol) {
            newValues[`var_${v}`] = [matchedCol];
          }
        }
      });
      form.setFieldsValue(newValues);
    },
    [columnOptions, form, isChargeback, selectedReason, selectedRows],
  );

  // Load dashboard/chart config on open
  useEffect(() => {
    if (!isOpen) return;

    form.resetFields();
    setSendResult(null);
    setPreviewData(null);
    setSelectedType(undefined);
    setSelectedReason(undefined);
    setSelectedTemplate(null);
    setShowCc(false);
    setShowBcc(false);

    if (!isBulk && defaultRecipient) {
      form.setFieldsValue({ recipient_email: defaultRecipient });
    }
    if (!isBulk && defaultMerchantId) {
      form.setFieldsValue({ merchant_id: defaultMerchantId });
    }

    const loadConfig = async () => {
      setConfigLoading(true);
      try {
        const params = new URLSearchParams();
        if (chartId) params.set('chart_id', String(chartId));
        else if (dashboardId) params.set('dashboard_id', String(dashboardId));

        const resp = await SupersetClient.get({
          endpoint: `/api/v1/email-verify/config?${params.toString()}`,
        });
        const resultConfig =
          ((resp.json as { result?: EmailVerifyConfig })?.result) || null;
        setConfig(resultConfig);
      } catch {
        message.error(t('Could not load email configuration.'));
      } finally {
        setConfigLoading(false);
      }
    };

    loadConfig();
  }, [
    isOpen,
    mode,
    dashboardId,
    chartId,
    defaultRecipient,
    defaultMerchantId,
    isBulk,
    form,
  ]);

  const isChargebackAllowedOnChart = Boolean(
    config?.allowed_types?.includes('chargeback'),
  );

  // Load templates when feature is enabled
  useEffect(() => {
    if (!isOpen || !config?.enabled) return;
    if (isChargeback && !isChargebackAllowedOnChart) {
      setTemplates([]);
      return;
    }

    const loadTemplates = async () => {
      setTemplatesLoading(true);
      try {
        const params = new URLSearchParams();
        params.set('active_only', 'true');
        if (isChargeback) {
          params.set('type', 'chargeback');
        } else if (selectedType) {
          params.set('type', selectedType);
        }

        const resp = await SupersetClient.get({
          endpoint: `/api/v1/email-verify/templates?${params.toString()}`,
        });
        let results =
          ((resp.json as { result?: EmailTemplate[] })?.result) || [];

        if (isChargeback) {
          results = results.filter(tpl => tpl.type === 'chargeback');
        } else {
          results = results.filter(tpl => tpl.type !== 'chargeback');
          if (config.allowed_types?.length) {
            results = results.filter(tpl =>
              config.allowed_types!.includes(tpl.type),
            );
          }
        }
        setTemplates(results);
      } catch {
        message.error(t('Could not load email templates.'));
      } finally {
        setTemplatesLoading(false);
      }
    };

    loadTemplates();
  }, [
    isOpen,
    config,
    isChargeback,
    isChargebackAllowedOnChart,
    selectedType,
  ]);

  // Chargeback reason & sector options derived from DB templates
  const chargebackReasons = useMemo(() => {
    if (!isChargeback) return [];
    const reasons = templates
      .map(tpl => (tpl.chargeback_reason || '').trim())
      .filter(Boolean);
    return Array.from(new Set(reasons)).sort((a, b) => a.localeCompare(b));
  }, [isChargeback, templates]);

  const templatesForSelectedReason = useMemo(() => {
    if (!isChargeback || !selectedReason) return [];
    return templates.filter(
      tpl => (tpl.chargeback_reason || '').trim() === selectedReason,
    );
  }, [isChargeback, selectedReason, templates]);

  const handleReasonChange = (reason: string) => {
    const previousVars = (selectedTemplate?.variables || []).map(
      v => `var_${v}`,
    );
    form.resetFields(['sector_template_id', ...previousVars]);
    setSelectedReason(reason);

    const matching = templates.filter(
      tpl => (tpl.chargeback_reason || '').trim() === reason,
    );
    if (matching.length === 1) {
      setSelectedTemplate(matching[0]);
      applyTemplateDefaults(matching[0], reason);
      return;
    }

    const sectorCol = normalizeColumnHint(config?.sector_column);
    const firstRowSector =
      sectorCol && selectedRows[0]?.[sectorCol]
        ? String(selectedRows[0][sectorCol]).trim().toLowerCase()
        : '';

    if (firstRowSector) {
      const sectorMatch = matching.find(
        tpl => (tpl.sector || '').trim().toLowerCase() === firstRowSector,
      );
      if (sectorMatch) {
        form.setFieldsValue({ sector_template_id: sectorMatch.id });
        setSelectedTemplate(sectorMatch);
        applyTemplateDefaults(sectorMatch, reason);
        return;
      }
    }

    setSelectedTemplate(null);
  };

  const handleSectorTemplateChange = (templateId: number) => {
    const previousVars = (selectedTemplate?.variables || []).map(
      v => `var_${v}`,
    );
    form.resetFields(previousVars);
    const tpl =
      templatesForSelectedReason.find(item => item.id === templateId) || null;
    setSelectedTemplate(tpl);
    applyTemplateDefaults(tpl);
  };

  // Preview
  const handlePreview = async () => {
    if (!selectedTemplate) return;
    try {
      const validateList = isChargeback ? ['chargeback_deadline'] : [];
      const values = (await form.validateFields(validateList)) as FormValueMap;
      const allValues = form.getFieldsValue(true) as FormValueMap;
      const mergedValues = { ...allValues, ...values };
      const sampleRow = isBulk ? selectedRows[0] : undefined;
      const previewVars = resolveVariablesForRow(
        selectedTemplate,
        mergedValues,
        sampleRow,
        mode,
        selectedReason,
        columnOptions,
      );

      setPreviewLoading(true);
      const resp = await SupersetClient.post({
        endpoint: `/api/v1/email-verify/templates/${selectedTemplate.id}/preview`,
        jsonPayload: { variables: previewVars },
      });
      const result = (resp.json as { result?: PreviewState })?.result;
      if (result) {
        setPreviewData(result);
      }
    } catch (err: unknown) {
      const formErr = err as { errorFields?: unknown };
      if (formErr?.errorFields) return;
      message.error(
        t('Preview failed. Check that required fields are filled.'),
      );
    } finally {
      setPreviewLoading(false);
    }
  };

  // Send
  const handleSend = async () => {
    if (!selectedTemplate) return;
    try {
      const values = (await form.validateFields()) as FormValueMap;
      setSending(true);
      setSendResult(null);

      const ccEmails = parseEmailList(values.additional_recipients);
      const bccEmails = parseEmailList(values.bcc_recipients);
      const dueDate = values.chargeback_deadline;
      const responseDeadlineIso =
        isChargeback && isDayjsLike(dueDate)
          ? dueDate.format('YYYY-MM-DD')
          : undefined;
      const chargebackReasonPayload = isChargeback
        ? selectedReason || selectedTemplate.chargeback_reason || undefined
        : undefined;

      const recipientColHint =
        normalizeColumnHint(config?.recipient_column) || 'MerchantEmail';
      const merchantIdColHint =
        normalizeColumnHint(config?.merchant_id_column) || 'MerchantName';

      if (isBulk) {
        let successCount = 0;
        let failCount = 0;
        let skipCount = 0;

        for (const row of selectedRows) {
          const emails: unknown[] = [];
          const targets = (values.recipient_targets as string[]) || ['merchant'];
          if (targets.includes('merchant')) {
            const merchantEmail = row[recipientColHint] ?? row.MerchantEmail;
            if (merchantEmail) emails.push(merchantEmail);
          }
          if (targets.includes('customer') && row.CustomerEmail) {
            emails.push(row.CustomerEmail);
          }

          const uniqueEmails = Array.from(
            new Set(emails.map(e => String(e || '').trim())),
          ).filter(Boolean);
          if (uniqueEmails.length === 0) {
            failCount += 1;
            continue;
          }

          const merchantIdRaw = row[merchantIdColHint] ?? row.MerchantName ?? '';
          const payload: Record<string, unknown> = {
            template_id: selectedTemplate.id,
            recipient_email: uniqueEmails.join(','),
            merchant_id: String(merchantIdRaw),
            variables: resolveVariablesForRow(
              selectedTemplate,
              values,
              row,
              mode,
              selectedReason,
              columnOptions,
            ),
            cc: ccEmails.join(','),
            bcc: bccEmails.join(','),
          };
          if (dashboardId) payload.dashboard_id = dashboardId;
          if (chartId) payload.chart_id = chartId;
          if (chargebackReasonPayload) {
            payload.chargeback_reason = chargebackReasonPayload;
          }
          if (responseDeadlineIso) {
            payload.response_deadline = responseDeadlineIso;
          }

          try {
            const resp = await SupersetClient.post({
              endpoint: '/api/v1/email-verify/send',
              jsonPayload: payload,
            });
            const data = resp.json as { result?: { success?: boolean } };
            if (data?.result?.success === false) {
              failCount += 1;
            } else {
              successCount += 1;
            }
          } catch (err: unknown) {
            const httpErr = err as { status?: number; statusCode?: number };
            if (httpErr?.status === 409 || httpErr?.statusCode === 409) {
              skipCount += 1;
            } else {
              failCount += 1;
            }
          }
        }

        const parts: string[] = [];
        if (successCount > 0) parts.push(t('%s sent', successCount));
        if (skipCount > 0) {
          parts.push(t('%s skipped (already sent)', skipCount));
        }
        if (failCount > 0) parts.push(t('%s failed', failCount));

        setSendResult({
          success: failCount === 0,
          error:
            failCount > 0
              ? t('%s. Contact Admin for failed emails.', parts.join(', '))
              : skipCount > 0
                ? t('%s. Duplicate sends are not allowed.', parts.join(', '))
                : undefined,
        });

        if (failCount === 0 && skipCount === 0) {
          message.success(
            isChargeback
              ? t('Successfully sent all chargeback emails!')
              : t('Successfully sent all emails in bulk!'),
          );
        } else if (failCount === 0 && skipCount > 0) {
          message.warning(
            t(
              '%s sent, %s skipped (already sent for those codes).',
              successCount,
              skipCount,
            ),
          );
        }
      } else {
        const payload: Record<string, unknown> = {
          template_id: selectedTemplate.id,
          recipient_email: values.recipient_email,
          merchant_id: values.merchant_id,
          variables: resolveVariablesForRow(
            selectedTemplate,
            values,
            undefined,
            mode,
            selectedReason,
            columnOptions,
          ),
          cc: ccEmails.join(','),
          bcc: bccEmails.join(','),
        };
        if (dashboardId) payload.dashboard_id = dashboardId;
        if (chartId) payload.chart_id = chartId;
        if (chargebackReasonPayload) {
          payload.chargeback_reason = chargebackReasonPayload;
        }
        if (responseDeadlineIso) {
          payload.response_deadline = responseDeadlineIso;
        }

        const resp = await SupersetClient.post({
          endpoint: '/api/v1/email-verify/send',
          jsonPayload: payload,
        });
        const data = resp.json as {
          result?: { success?: boolean; error?: string };
        };
        const ok = Boolean(data?.result?.success);
        setSendResult({ success: ok, error: data?.result?.error });

        if (ok) {
          message.success(
            isChargeback
              ? t('Chargeback email sent successfully!')
              : t('Verification email sent successfully!'),
          );
        }
      }
    } catch (err: unknown) {
      const formErr = err as { errorFields?: unknown; message?: string };
      if (formErr?.errorFields) return;
      message.error(
        formErr?.message ||
          (isChargeback
            ? t('Failed to send chargeback email(s).')
            : t('Failed to send verification email(s).')),
      );
    } finally {
      setSending(false);
    }
  };

  // Verification mode derived options
  const filteredVerificationTemplates = selectedType
    ? templates.filter(tpl => tpl.type === selectedType)
    : templates;

  const allowedVerificationTypes = useMemo(() => {
    const configured = (config?.allowed_types || []).filter(
      type => type !== 'chargeback',
    );
    return configured.length
      ? configured
      : ['transaction_verification', 'merchant_verification'];
  }, [config?.allowed_types]);

  if (!configLoading && config && !config.enabled) {
    return null;
  }

  return (
    <>
      <Modal
        title={
          <Space>
            {isChargeback ? <ExclamationCircleOutlined /> : <MailOutlined />}
            {isChargeback
              ? t('Send Chargeback Email')
              : t('Send Verification Email')}
          </Space>
        }
        open={isOpen}
        width={640}
        onCancel={onClose}
        footer={[
          <Button key="cancel" onClick={onClose}>
            {t('Cancel')}
          </Button>,
          <Button
            key="preview"
            icon={<EyeOutlined />}
            loading={previewLoading}
            onClick={handlePreview}
            disabled={!selectedTemplate}
            id="send-verify-preview-btn"
          >
            {t('Preview Email')}
          </Button>,
          <Button
            key="send"
            type="primary"
            icon={
              isChargeback ? <ExclamationCircleOutlined /> : <MailOutlined />
            }
            loading={sending}
            onClick={handleSend}
            disabled={!selectedTemplate}
            id="send-verify-submit-btn"
          >
            {isChargeback ? t('Send Chargeback Email') : t('Send Email')}
          </Button>,
        ]}
      >
        {configLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}>
            <Spin tip={t('Loading configuration...')} />
          </div>
        ) : (
          <Form form={form} layout="vertical">
            {isChargeback && !isChargebackAllowedOnChart && (
              <Alert
                type="warning"
                showIcon
                message={t('Chargeback emails are not enabled on this chart.')}
                description={t(
                  'An administrator must select "Chargeback" under Allowed Templates in Chart Properties.',
                )}
                style={{ marginBottom: 16 }}
              />
            )}

            {isBulk ? (
              <Alert
                message={
                  isChargeback
                    ? t('Chargeback Recipients')
                    : t('Bulk Sending Active')
                }
                description={t(
                  `Emails will be sent for ${selectedRows.length} selected row(s). Use the checkboxes below to choose which recipients to include.`,
                )}
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
              />
            ) : (
              <>
                <Form.Item
                  name="recipient_email"
                  label={t('Recipient Email')}
                  rules={[
                    {
                      required: true,
                      message: t('Recipient email is required.'),
                    },
                    {
                      type: 'email',
                      message: t('Please enter a valid email address.'),
                    },
                  ]}
                >
                  <Input
                    prefix={<MailOutlined />}
                    placeholder="merchant@example.com"
                    id="send-verify-recipient"
                  />
                </Form.Item>

                <Form.Item
                  name="merchant_id"
                  label={t('Merchant ID (optional)')}
                >
                  <Input
                    placeholder={t('e.g. MERCHANT-001')}
                    id="send-verify-merchant-id"
                  />
                </Form.Item>
              </>
            )}

            {isBulk && (
              <Form.Item
                name="recipient_targets"
                label={t('Send To')}
                initialValue={['merchant']}
                rules={[
                  {
                    required: true,
                    message: t('Please select at least one recipient type.'),
                  },
                ]}
              >
                <Checkbox.Group
                  options={[
                    { label: t('Merchant Email'), value: 'merchant' },
                    { label: t('Customer Email'), value: 'customer' },
                  ]}
                />
              </Form.Item>
            )}

            {/* CC / BCC toggle links */}
            <div style={{ marginBottom: 12, display: 'flex', gap: 16 }}>
              {!showCc && (
                <a
                  onClick={() => setShowCc(true)}
                  style={{ fontSize: 13 }}
                  id="send-verify-add-cc"
                >
                  <MailOutlined style={{ marginRight: 4 }} />
                  {t('Add CC Recipients')}
                </a>
              )}
              {!showBcc && (
                <a
                  onClick={() => setShowBcc(true)}
                  style={{ fontSize: 13 }}
                  id="send-verify-add-bcc"
                >
                  <MailOutlined style={{ marginRight: 4 }} />
                  {t('Add BCC Recipients')}
                </a>
              )}
            </div>

            {showCc && (
              <Form.Item
                name="additional_recipients"
                label={t('CC')}
                help={t('Separate multiple addresses with commas or semicolons.')}
              >
                <Input.TextArea
                  rows={2}
                  placeholder={t('e.g. omollo@example.com; kang@example.com')}
                  id="send-verify-cc"
                />
              </Form.Item>
            )}

            {showBcc && (
              <Form.Item
                name="bcc_recipients"
                label={t('BCC')}
                help={t('Separate multiple addresses with commas or semicolons.')}
              >
                <Input.TextArea
                  rows={2}
                  placeholder={t('e.g. compliance@example.com')}
                  id="send-verify-bcc"
                />
              </Form.Item>
            )}

            {isChargeback ? (
              <>
                {!templatesLoading &&
                  isChargebackAllowedOnChart &&
                  templates.length === 0 && (
                    <Alert
                      type="warning"
                      showIcon
                      message={t('No active chargeback templates found')}
                      description={t(
                        'Create and activate chargeback templates under Manage → Email Verification Templates before sending.',
                      )}
                      style={{ marginBottom: 16 }}
                    />
                  )}

                <Form.Item
                  name="chargeback_reason"
                  label={t('Chargeback Reason')}
                  rules={[
                    {
                      required: true,
                      message: t('Please select a chargeback reason.'),
                    },
                  ]}
                >
                  {templatesLoading ? (
                    <Spin size="small" />
                  ) : (
                    <Select
                      showSearch
                      placeholder={t('Select chargeback reason...')}
                      onChange={handleReasonChange}
                      optionFilterProp="children"
                      id="send-chargeback-reason-select"
                    >
                      {chargebackReasons.map(reason => (
                        <Option key={reason} value={reason}>
                          {reason}
                        </Option>
                      ))}
                    </Select>
                  )}
                </Form.Item>

                {selectedReason && templatesForSelectedReason.length > 1 && (
                  <Form.Item
                    name="sector_template_id"
                    label={t('Sector / Template Variant')}
                    rules={[
                      {
                        required: true,
                        message: t(
                          'Please select a sector or template variant.',
                        ),
                      },
                    ]}
                  >
                    <Select
                      placeholder={t('Choose sector / variant...')}
                      onChange={handleSectorTemplateChange}
                      id="send-chargeback-sector-select"
                    >
                      {templatesForSelectedReason.map(tpl => {
                        const sectorLabel = tpl.sector
                          ? `${tpl.sector} (${tpl.name})`
                          : tpl.name;
                        return (
                          <Option key={tpl.id} value={tpl.id}>
                            {sectorLabel}
                          </Option>
                        );
                      })}
                    </Select>
                  </Form.Item>
                )}

                <Form.Item
                  name="chargeback_deadline"
                  label={t('Respond By Date (Chargeback Due Date)')}
                  rules={[
                    {
                      required: true,
                      message: t('Please select a respond-by date.'),
                    },
                  ]}
                  help={t(
                    'Select the deadline by which the merchant must respond.',
                  )}
                >
                  <DatePicker
                    id="send-chargeback-deadline-picker"
                    style={{ width: '100%' }}
                    format="D MMMM YYYY"
                    disabledDate={current =>
                      Boolean(current && current.isBefore(dayjs().startOf('day')))
                    }
                  />
                </Form.Item>
              </>
            ) : (
              <>
                <Form.Item label={t('Email Type')}>
                  <Select
                    allowClear
                    placeholder={t('Filter by type')}
                    value={selectedType}
                    onChange={(type: string | undefined) => {
                      form.resetFields(
                        (selectedTemplate?.variables || []).map(
                          v => `var_${v}`,
                        ),
                      );
                      setSelectedType(type);
                      setSelectedTemplate(null);
                    }}
                    id="send-verify-type-select"
                  >
                    {allowedVerificationTypes.map(type => (
                      <Option key={type} value={type}>
                        {getTemplateTypeLabel(type)}
                      </Option>
                    ))}
                  </Select>
                </Form.Item>

                <Form.Item
                  label={t('Select Template')}
                  rules={[
                    {
                      required: true,
                      message: t('Please select a template.'),
                    },
                  ]}
                >
                  {templatesLoading ? (
                    <Spin size="small" />
                  ) : (
                    <Select
                      placeholder={t('Choose a template...')}
                      value={selectedTemplate?.id}
                      onChange={(id: number) => {
                        form.resetFields(
                          (selectedTemplate?.variables || []).map(
                            v => `var_${v}`,
                          ),
                        );
                        const tpl =
                          filteredVerificationTemplates.find(
                            item => item.id === id,
                          ) || null;
                        setSelectedTemplate(tpl);
                        applyTemplateDefaults(tpl);
                      }}
                      id="send-verify-template-select"
                    >
                      {filteredVerificationTemplates.map(tpl => (
                        <Option key={tpl.id} value={tpl.id}>
                          {tpl.name}
                          <Tag
                            color={getTemplateTypeColor(tpl.type)}
                            style={{ marginLeft: 8 }}
                          >
                            {getTemplateTypeLabel(tpl.type)}
                          </Tag>
                        </Option>
                      ))}
                    </Select>
                  )}
                </Form.Item>
              </>
            )}

            {selectedTemplate &&
              (selectedTemplate.variables || []).some(v => {
                if (v === 'Year') return false;
                if (
                  isChargeback &&
                  (isDeadlineVariable(v) || isChargebackReasonVariable(v))
                ) {
                  return false;
                }
                if (isDeadlineVariable(v) || v === 'note' || isDisputedAmountVariable(v)) {
                  return true;
                }
                return !columnOptions.some(
                  col => col.toLowerCase() === v.toLowerCase(),
                );
              }) && (
                <Alert
                  message={t('Manual Input Required')}
                  description={t(
                    'Variables that matched dataset columns were automatically mapped and are hidden from this list to keep it simple.',
                  )}
                  type="info"
                  showIcon
                  style={{ marginBottom: 16 }}
                />
              )}

            {selectedTemplate && (
              <>
                <div
                  style={{
                    background: '#f9f9f9',
                    padding: '8px 12px',
                    borderRadius: 4,
                    marginBottom: 16,
                    fontSize: 13,
                  }}
                >
                  <strong>{t('Template:')}</strong> {selectedTemplate.name}
                  {selectedTemplate.sector && (
                    <Tag color="volcano" style={{ marginLeft: 8 }}>
                      {selectedTemplate.sector}
                    </Tag>
                  )}
                  <div style={{ marginTop: 4 }}>
                    <strong>{t('Subject:')}</strong> {selectedTemplate.subject}
                  </div>
                </div>

                {(selectedTemplate.variables || []).length > 0 && (
                  <>
                    {(selectedTemplate.variables || []).map(v => {
                      if (v === 'Year') return null;
                      if (
                        isChargeback &&
                        (isDeadlineVariable(v) || isChargebackReasonVariable(v))
                      ) {
                        return null;
                      }

                      if (
                        !isDeadlineVariable(v) &&
                        v !== 'note' &&
                        !isDisputedAmountVariable(v)
                      ) {
                        const isAutoMapped = columnOptions.some(
                          col => col.toLowerCase() === v.toLowerCase(),
                        );
                        if (isAutoMapped) return null;
                      }

                      let component: React.ReactNode = (
                        <Select
                          mode="tags"
                          placeholder={
                            isBulk
                              ? t(`Default: Col '${v}'`)
                              : t(`Enter value or col for ${v}`)
                          }
                        >
                          {columnOptions.map(col => (
                            <Option key={col} value={col}>
                              {col}
                            </Option>
                          ))}
                        </Select>
                      );

                      let label: React.ReactNode = <Tag>{`{{${v}}}`}</Tag>;
                      let rules: Array<Record<string, unknown>> = [
                        {
                          required: !isBulk && v !== 'note',
                          message: t(
                            `Value or column for {{${v}}} is required.`,
                          ),
                        },
                      ];

                      if (isDeadlineVariable(v)) {
                        label = (
                          <span>
                            <Tag>{`{{${v}}}`}</Tag> {t('Deadline Date')}
                          </span>
                        );
                        component = <DatePicker style={{ width: '100%' }} />;
                        rules = [
                          {
                            required: true,
                            message: t('Deadline date is required.'),
                          },
                        ];
                      } else if (isDisputedAmountVariable(v)) {
                        label = (
                          <span>
                            <Tag>{`{{${v}}}`}</Tag>{' '}
                            {t('Disputed Amount (partial or full)')}
                          </span>
                        );
                        if (!isBulk || selectedRows.length === 1) {
                          component = (
                            <Input
                              id={`send-verify-var-${v}`}
                              placeholder={t('e.g. 5000.00')}
                            />
                          );
                          rules = [
                            {
                              required: true,
                              message: t('Disputed amount is required.'),
                            },
                          ];
                        }
                      } else if (v === 'note') {
                        label = (
                          <span>
                            <Tag>{`{{${v}}}`}</Tag> {t('Note from Risk Team')}
                          </span>
                        );
                        component = (
                          <TextArea
                            rows={3}
                            placeholder={t(
                              'Optional: Add a comment for the merchant...',
                            )}
                          />
                        );
                        rules = [];
                      }

                      return (
                        <Form.Item
                          key={v}
                          name={`var_${v}`}
                          label={label}
                          rules={rules}
                        >
                          {component}
                        </Form.Item>
                      );
                    })}
                  </>
                )}
              </>
            )}

            {sendResult && (
              <Alert
                type={sendResult.success ? 'success' : 'error'}
                message={
                  sendResult.success
                    ? t('Email sent successfully!')
                    : t('Email delivery failed.')
                }
                description={sendResult.error}
                showIcon
                style={{ marginTop: 16 }}
              />
            )}
          </Form>
        )}
      </Modal>

      <Modal
        title={t('Rendered Email Preview')}
        open={Boolean(previewData)}
        width={760}
        onCancel={() => setPreviewData(null)}
        footer={[
          <Button key="close" onClick={() => setPreviewData(null)}>
            {t('Close')}
          </Button>,
        ]}
      >
        {previewData && (
          <EmailHtmlPreview
            html={previewData.html_body}
            subject={previewData.subject}
            height={500}
          />
        )}
      </Modal>
    </>
  );
}
