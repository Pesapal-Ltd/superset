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
 * ModelScoreReviewConfigPanel
 *
 * Minimal chart-level configuration section inside the Chart Properties modal.
 * Persists to Slice.params["model_score_review_config"] via:
 *   PUT /api/v1/model-score-review/config/chart/<id>
 */

import { useEffect, useState } from 'react';
import { SupersetClient } from '@superset-ui/core';
import { Alert } from '@apache-superset/core/components';
import { css, useTheme } from '@apache-superset/core/theme';
import { t } from '@apache-superset/core/translation';
import {
  Button,
  Divider,
  Form,
  FormItem,
  Icons,
  Input,
  RawAntdSelect,
  Space,
  Switch,
  Typography,
} from '@superset-ui/core/components';
import { useToasts } from 'src/components/MessageToasts/withToasts';
import type {
  ModelScoreReviewChartConfig,
  ModelScoreReviewEffectiveConfig,
} from 'src/components/ModelScoreReview/types';

const { Text, Paragraph } = Typography;

interface ModelScoreReviewConfigPanelProps {
  chartId: number;
  onSaved?: (config: ModelScoreReviewChartConfig) => void;
}

interface ConfigFormValues {
  enabled: boolean;
  confirmation_code_column: string;
  allowed_roles: string[];
}

interface SecurityRoleRecord {
  name: string;
}

export default function ModelScoreReviewConfigPanel({
  chartId,
  onSaved,
}: ModelScoreReviewConfigPanelProps) {
  const theme = useTheme();
  const { addSuccessToast, addDangerToast } = useToasts();
  const [form] = Form.useForm<ConfigFormValues>();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [roles, setRoles] = useState<string[]>([]);
  const [enabled, setEnabled] = useState(false);

  useEffect(() => {
    if (!chartId) return;

    const loadAll = async () => {
      setLoading(true);
      try {
        const [configResp, rolesResp] = await Promise.all([
          SupersetClient.get({
            endpoint: `/api/v1/model-score-review/config?chart_id=${chartId}`,
          }),
          SupersetClient.get({
            endpoint: '/api/v1/security/roles/?q=(page_size:100)',
          }),
        ]);

        const existing = (
          configResp.json as { result?: ModelScoreReviewEffectiveConfig }
        )?.result;

        const isEnabled = Boolean(existing?.enabled);
        form.setFieldsValue({
          enabled: isEnabled,
          confirmation_code_column:
            existing?.confirmation_code_column || 'ConfirmationCode',
          allowed_roles: existing?.allowed_roles || [],
        });
        setEnabled(isEnabled);

        const roleList =
          (rolesResp.json as { result?: SecurityRoleRecord[] })?.result || [];
        setRoles(roleList.map(r => r.name));
      } catch {
        addDangerToast(t('Could not load model score review configuration.'));
      } finally {
        setLoading(false);
      }
    };

    loadAll();
  }, [chartId, form, addDangerToast]);

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);

      const payload: ModelScoreReviewChartConfig = {
        enabled: Boolean(values.enabled),
        confirmation_code_column:
          values.confirmation_code_column?.trim() || 'ConfirmationCode',
        allowed_roles: values.allowed_roles || [],
      };

      await SupersetClient.request({
        method: 'PUT',
        endpoint: `/api/v1/model-score-review/config/chart/${chartId}`,
        jsonPayload: payload,
      });

      addSuccessToast(t('Model score review settings saved.'));
      onSaved?.(payload);
    } catch {
      addDangerToast(t('Failed to save model score review settings.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      css={css`
        padding: ${theme.sizeUnit * 2}px 0;
      `}
    >
      <Space
        align="start"
        css={css`
          margin-bottom: ${theme.sizeUnit * 4}px;
        `}
      >
        <Icons.CheckCircleOutlined
          css={css`
            font-size: ${theme.fontSizeLG}px;
            color: ${theme.colorPrimary};
          `}
        />
        <div>
          <Text strong>{t('Model Score Review')}</Text>
          <br />
          <Text type="secondary">
            {t(
              'Allow authorized analysts to confirm flagged transactions and submit review feedback from this table chart.',
            )}
          </Text>
        </div>
      </Space>

      <Form
        form={form}
        layout="vertical"
        onValuesChange={changedValues => {
          if (changedValues.enabled !== undefined) {
            setEnabled(Boolean(changedValues.enabled));
          }
        }}
      >
        <FormItem
          name="enabled"
          valuePropName="checked"
          label={t('Enable Model Score Review')}
        >
          <Switch
            disabled={loading || saving}
            checkedChildren={t('Enabled')}
            unCheckedChildren={t('Disabled')}
          />
        </FormItem>

        {!enabled && (
          <Alert
            type="info"
            showIcon
            message={t(
              'Model score review is disabled on this chart. Enable the toggle above to expose "Review Model Score" in the chart action menu when rows are selected.',
            )}
            style={{ marginBottom: theme.sizeUnit * 4 }}
          />
        )}

        {enabled && (
          <>
            <Divider orientation="left" plain>
              {t('Transaction Identification')}
            </Divider>

            <FormItem
              name="confirmation_code_column"
              label={t('Confirmation Code Column')}
              tooltip={t(
                'The column name in this table chart that contains the transaction confirmation code.',
              )}
              rules={[
                {
                  required: true,
                  whitespace: true,
                  message: t('Please specify the confirmation code column.'),
                },
              ]}
            >
              <Input
                disabled={loading || saving}
                placeholder="ConfirmationCode"
                data-test="model-score-review-code-col-input"
              />
            </FormItem>

            <Divider orientation="left" plain>
              {t('Access Control')}
            </Divider>

            <Paragraph type="secondary">
              {t(
                'Optionally restrict which roles can submit model score reviews from this chart. API settings, lookup sources, and field rules are managed in server configuration.',
              )}
            </Paragraph>

            <FormItem name="allowed_roles" label={t('Allowed Roles')}>
              <RawAntdSelect
                mode="multiple"
                allowClear
                loading={loading}
                disabled={loading || saving}
                placeholder={t('All roles with model score review permission')}
                options={roles.map(role => ({ label: role, value: role }))}
                data-test="model-score-review-roles-select"
              />
            </FormItem>
          </>
        )}
      </Form>

      <div
        css={css`
          margin-top: ${theme.sizeUnit * 4}px;
          text-align: right;
        `}
      >
        <Button
          buttonStyle="primary"
          loading={saving}
          disabled={loading || saving}
          onClick={handleSave}
          data-test="model-score-review-config-save-btn"
        >
          {t('Save Model Score Review Settings')}
        </Button>
      </div>
    </div>
  );
}
