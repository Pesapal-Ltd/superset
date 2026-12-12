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
 * Model Score Review Audit Log page
 * Route: /model-score-review/logs/
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { SupersetClient } from '@superset-ui/core';
import { css, useTheme } from '@apache-superset/core/theme';
import { t } from '@apache-superset/core/translation';
import {
  Button,
  Descriptions,
  Icons,
  Input,
  RawAntdSelect,
  Space,
  Table,
  TableSize,
  Tag,
  Typography,
  type ColumnsType,
} from '@superset-ui/core/components';
import { useToasts } from 'src/components/MessageToasts/withToasts';
import {
  getOutcomeTagColor,
  getStatusTagColor,
  type ModelScoreReviewLogEntry,
} from 'src/components/ModelScoreReview/types';

const { Text, Title } = Typography;

interface AuditLogApiResponse {
  result: ModelScoreReviewLogEntry[];
  count: number;
  page: number;
  page_size: number;
}

function ExpandedReviewRow({ record }: { record: ModelScoreReviewLogEntry }) {
  const theme = useTheme();
  return (
    <div
      css={css`
        padding: ${theme.sizeUnit * 2}px ${theme.sizeUnit * 4}px;
      `}
    >
      <Descriptions size="small" column={2} bordered>
        <Descriptions.Item label={t('Review UUID')} span={2}>
          <Text code copyable>
            {record.uuid}
          </Text>
        </Descriptions.Item>
        <Descriptions.Item label={t('Confirmation Code')}>
          <Text code copyable>
            {record.confirmation_code}
          </Text>
        </Descriptions.Item>
        <Descriptions.Item label={t('Feedback Status')}>
          <Tag color={getStatusTagColor(record.feedback_status)}>
            {record.feedback_status}
          </Tag>
        </Descriptions.Item>
        <Descriptions.Item label={t('Evaluation Outcome')}>
          {record.evaluation_outcome ? (
            <Tag color={getOutcomeTagColor(record.evaluation_outcome)}>
              {record.evaluation_outcome}
            </Tag>
          ) : (
            '—'
          )}
        </Descriptions.Item>
        <Descriptions.Item label={t('Delivery Status')}>
          <Tag color={record.api_status === 'success' ? 'green' : 'red'}>
            {record.api_status.toUpperCase()}
          </Tag>
        </Descriptions.Item>
        <Descriptions.Item label={t('Reason Category')}>
          {record.reason_category_code ?? '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('Feedback Source')}>
          {record.source_code ?? '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('Case Reference')}>
          {record.case_reference ? (
            <Text code>{record.case_reference}</Text>
          ) : (
            '—'
          )}
        </Descriptions.Item>
        <Descriptions.Item label={t('Model Version')}>
          {record.model_version ?? '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('Risk Tier')}>
          {record.risk_tier ?? '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('Model Flag')}>
          {record.is_flagged === null
            ? '—'
            : record.is_flagged
              ? t('Flagged')
              : t('Not Flagged')}
        </Descriptions.Item>
        <Descriptions.Item label={t('Dashboard / Chart')}>
          {`${record.dashboard_id ?? '—'} / ${record.chart_id ?? '—'}`}
        </Descriptions.Item>
        <Descriptions.Item label={t('Reviewer')}>
          {`${record.reviewed_by} (${record.reviewed_by_email})`}
        </Descriptions.Item>
        {record.notes && (
          <Descriptions.Item label={t('Notes')} span={2}>
            <Text>{record.notes}</Text>
          </Descriptions.Item>
        )}
        {record.error_message && (
          <Descriptions.Item label={t('Error Details')} span={2}>
            <Text type="danger">{record.error_message}</Text>
          </Descriptions.Item>
        )}
      </Descriptions>
    </div>
  );
}

export default function ModelScoreReviewAuditLog() {
  const theme = useTheme();
  const { addDangerToast } = useToasts();

  const [logs, setLogs] = useState<ModelScoreReviewLogEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(25);
  const [loading, setLoading] = useState(false);

  const [codeFilter, setCodeFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState<string | undefined>();
  const [outcomeFilter, setOutcomeFilter] = useState<string | undefined>();
  const [apiStatusFilter, setApiStatusFilter] = useState<string | undefined>();

  const fetchLogs = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      params.set('page', String(page));
      params.set('page_size', String(pageSize));
      if (codeFilter.trim()) {
        params.set('confirmation_code', codeFilter.trim());
      }
      if (statusFilter) {
        params.set('feedback_status', statusFilter);
      }
      if (outcomeFilter) {
        params.set('evaluation_outcome', outcomeFilter);
      }
      if (apiStatusFilter) {
        params.set('api_status', apiStatusFilter);
      }

      const resp = await SupersetClient.get({
        endpoint: `/api/v1/model-score-review/logs?${params.toString()}`,
      });
      const data = resp.json as AuditLogApiResponse;
      setLogs(data.result || []);
      setTotal(data.count || 0);
    } catch {
      addDangerToast(t('Failed to load model score review audit logs.'));
    } finally {
      setLoading(false);
    }
  }, [
    page,
    pageSize,
    codeFilter,
    statusFilter,
    outcomeFilter,
    apiStatusFilter,
    addDangerToast,
  ]);

  useEffect(() => {
    fetchLogs();
  }, [fetchLogs]);

  const columns: ColumnsType<ModelScoreReviewLogEntry> = useMemo(
    () => [
      {
        title: t('Submitted At'),
        dataIndex: 'submitted_at',
        key: 'submitted_at',
        width: 180,
        render: (val: string | null) =>
          val ? new Date(val).toLocaleString() : '—',
      },
      {
        title: t('Confirmation Code'),
        dataIndex: 'confirmation_code',
        key: 'confirmation_code',
        render: (val: string) => <Text code>{val}</Text>,
      },
      {
        title: t('Verdict'),
        dataIndex: 'feedback_status',
        key: 'feedback_status',
        render: (val: string) => (
          <Tag color={getStatusTagColor(val)}>{val}</Tag>
        ),
      },
      {
        title: t('Outcome'),
        dataIndex: 'evaluation_outcome',
        key: 'evaluation_outcome',
        render: (val: string | null) =>
          val ? <Tag color={getOutcomeTagColor(val)}>{val}</Tag> : '—',
      },
      {
        title: t('Reason Category'),
        dataIndex: 'reason_category_code',
        key: 'reason_category_code',
        render: (val: string | null) => val ?? '—',
      },
      {
        title: t('Reviewer'),
        dataIndex: 'reviewed_by',
        key: 'reviewed_by',
      },
      {
        title: t('Status'),
        dataIndex: 'api_status',
        key: 'api_status',
        render: (val: 'success' | 'failed') => (
          <Tag color={val === 'success' ? 'green' : 'red'}>
            {val.toUpperCase()}
          </Tag>
        ),
      },
    ],
    [],
  );

  return (
    <div
      css={css`
        padding: ${theme.sizeUnit * 6}px;
      `}
    >
      <div
        css={css`
          display: flex;
          justify-content: space-between;
          align-items: center;
          margin-bottom: ${theme.sizeUnit * 4}px;
        `}
      >
        <Title level={4} style={{ margin: 0 }}>
          {t('Model Score Review Audit Log')}
        </Title>
        <Button
          buttonStyle="secondary"
          onClick={fetchLogs}
          loading={loading}
          icon={<Icons.ReloadOutlined />}
        >
          {t('Refresh')}
        </Button>
      </div>

      <Space
        wrap
        css={css`
          margin-bottom: ${theme.sizeUnit * 4}px;
        `}
      >
        <Input
          placeholder={t('Filter by Confirmation Code')}
          prefix={<Icons.SearchOutlined />}
          value={codeFilter}
          onChange={e => {
            setPage(0);
            setCodeFilter(e.target.value);
          }}
          allowClear
          style={{ width: 240 }}
        />
        <RawAntdSelect
          allowClear
          placeholder={t('Verdict')}
          value={statusFilter}
          onChange={val => {
            setPage(0);
            setStatusFilter(val as string | undefined);
          }}
          style={{ width: 180 }}
          options={[
            { label: t('Confirmed Fraud'), value: 'CONFIRMED_FRAUD' },
            { label: t('Not Fraud'), value: 'NOT_FRAUD' },
            { label: t('Inconclusive'), value: 'INCONCLUSIVE' },
          ]}
        />
        <RawAntdSelect
          allowClear
          placeholder={t('Outcome')}
          value={outcomeFilter}
          onChange={val => {
            setPage(0);
            setOutcomeFilter(val as string | undefined);
          }}
          style={{ width: 150 }}
          options={[
            { label: 'TP', value: 'TP' },
            { label: 'FP', value: 'FP' },
            { label: 'FN', value: 'FN' },
            { label: 'TN', value: 'TN' },
            { label: 'UNLABELED', value: 'UNLABELED' },
          ]}
        />
        <RawAntdSelect
          allowClear
          placeholder={t('Delivery Status')}
          value={apiStatusFilter}
          onChange={val => {
            setPage(0);
            setApiStatusFilter(val as string | undefined);
          }}
          style={{ width: 150 }}
          options={[
            { label: t('Success'), value: 'success' },
            { label: t('Failed'), value: 'failed' },
          ]}
        />
      </Space>

      <Table<ModelScoreReviewLogEntry>
        data={logs}
        columns={columns}
        rowKey="uuid"
        loading={loading}
        size={TableSize.Middle}
        recordCount={total}
        defaultPageSize={pageSize}
        pagination={{
          current: page + 1,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: ['10', '25', '50', '100'],
        }}
        expandable={{
          expandedRowRender: record => <ExpandedReviewRow record={record} />,
        }}
        onChange={pagination => {
          const nextPage = Math.max(0, (pagination.current || 1) - 1);
          const nextSize = pagination.pageSize || pageSize;
          setPage(nextPage);
          setPageSize(nextSize);
        }}
      />
    </div>
  );
}
