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
 * Email Verification & Chargeback Templates page
 * Route: /emailverify/templates/list/
 *
 * Accessible to users with can_manage_email_templates permission.
 * Shows all templates in a searchable table; allows creating, editing,
 * previewing, and toggling the status of each template.
 */

import React, { useState, useEffect, useCallback } from 'react';
import {
  AutoComplete,
  Badge,
  Button,
  Collapse,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Upload,
  message,
} from 'antd';
import {
  EditOutlined,
  EyeOutlined,
  PlusOutlined,
  SearchOutlined,
  UploadOutlined,
} from '@ant-design/icons';
import { DatePicker } from '@superset-ui/core/components';
import { SupersetClient } from '@superset-ui/core';
import { t } from '@apache-superset/core/translation';
import type { ColumnsType } from 'antd/es/table';
import dayjs, { type Dayjs } from 'dayjs';
import EmailHtmlPreview from 'src/components/EmailVerify/EmailHtmlPreview';
import {
  CHARGEBACK_TEMPLATE_VARIABLE_DOCS,
  EmailTemplate,
  SUGGESTED_CHARGEBACK_REASONS,
  SUGGESTED_CHARGEBACK_SECTORS,
  formatOrdinalDate,
  getTemplateTypeColor,
  getTemplateTypeShortLabel,
  isChargebackReasonVariable,
  isDeadlineVariable,
} from 'src/components/EmailVerify/constants';

const { Option } = Select;
const { TextArea } = Input;
const { TabPane } = Tabs;

// Variable regex — mirrors backend regex `r'\{\{\s*(\w+)\s*\}\}'`
const VAR_REGEX = /\{\{\s*(\w+)\s*\}\}/g;

function extractVariables(text: string): string[] {
  const vars: string[] = [];
  let match: RegExpExecArray | null;
  const re = new RegExp(VAR_REGEX.source, 'g');
  // eslint-disable-next-line no-cond-assign
  while ((match = re.exec(text)) !== null) {
    if (!vars.includes(match[1])) vars.push(match[1]);
  }
  return vars;
}

// ─────────────────────────────────────────────────────────────────────────────
// Upload / Edit modal
// ─────────────────────────────────────────────────────────────────────────────

interface TemplateModalProps {
  visible?: boolean;
  open?: boolean;
  editTemplate?: EmailTemplate | null;
  onClose: () => void;
  onSaved: () => void;
}

function TemplateModal({
  visible,
  open,
  editTemplate,
  onClose,
  onSaved,
}: TemplateModalProps) {
  const isOpen = open ?? visible ?? false;
  const [form] = Form.useForm();
  const selectedType = Form.useWatch('type', form) as string | undefined;
  const [detectedVars, setDetectedVars] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [htmlBody, setHtmlBody] = useState('');

  const recomputeDetectedVars = useCallback(
    (html: string) => {
      const subject = (form.getFieldValue('subject') as string) || '';
      const textBody = (form.getFieldValue('text_body') as string) || '';
      setDetectedVars(
        Array.from(
          new Set([
            ...extractVariables(html),
            ...extractVariables(subject),
            ...extractVariables(textBody),
          ]),
        ),
      );
    },
    [form],
  );

  useEffect(() => {
    if (isOpen) {
      form.resetFields();
      const initialHtml = editTemplate?.html_body || '';
      setHtmlBody(initialHtml);
      if (editTemplate) {
        form.setFieldsValue(editTemplate);
        setDetectedVars(editTemplate.variables || []);
      } else {
        setDetectedVars([]);
      }
    }
  }, [isOpen, editTemplate, form]);

  const updateHtmlBody = useCallback(
    (value: string) => {
      setHtmlBody(value);
      form.setFieldsValue({ html_body: value });
      form.validateFields(['html_body']).catch(() => {});
      recomputeDetectedVars(value);
    },
    [form, recomputeDetectedVars],
  );

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);
      const isChargeback = values.type === 'chargeback';
      const payload: Record<string, unknown> = {
        name: values.name,
        subject: values.subject,
        html_body: htmlBody,
        text_body: values.text_body ?? null,
        type: values.type,
        is_active: values.is_active !== false,
        chargeback_reason: isChargeback
          ? (values.chargeback_reason || '').trim()
          : undefined,
        sector: isChargeback
          ? (values.sector || '').trim() || undefined
          : undefined,
      };

      if (editTemplate) {
        await SupersetClient.put({
          endpoint: `/api/v1/email-verify/templates/${editTemplate.id}`,
          jsonPayload: payload,
        });
        message.success(t('Template updated successfully.'));
      } else {
        await SupersetClient.post({
          endpoint: '/api/v1/email-verify/templates',
          jsonPayload: payload,
        });
        message.success(t('Template created successfully.'));
      }
      onSaved();
      onClose();
    } catch (err: unknown) {
      const formErr = err as { errorFields?: unknown; message?: string };
      if (formErr?.errorFields) return;
      message.error(formErr?.message || t('Failed to save template.'));
    } finally {
      setSaving(false);
    }
  };

  const readFile = (file: File): Promise<string> =>
    new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = e => resolve((e.target?.result as string) || '');
      reader.onerror = reject;
      reader.readAsText(file);
    });

  const handleFileUpload = async (file: File) => {
    const content = await readFile(file);
    updateHtmlBody(content);
    return false;
  };

  return (
    <Modal
      title={editTemplate ? t('Edit Template') : t('Create Email Template')}
      open={isOpen}
      width={800}
      onCancel={onClose}
      footer={[
        <Button key="cancel" onClick={onClose}>
          {t('Cancel')}
        </Button>,
        <Button key="save" type="primary" loading={saving} onClick={handleSave}>
          {t('Save')}
        </Button>,
      ]}
    >
      <Form form={form} layout="vertical">
        <Form.Item
          name="name"
          label={t('Template Name')}
          rules={[{ required: true }]}
        >
          <Input placeholder={t('e.g. Services Not Rendered - Hotel')} />
        </Form.Item>

        <Form.Item name="type" label={t('Type')} rules={[{ required: true }]}>
          <Select placeholder={t('Select type')} id="template-type-select">
            <Option value="transaction_verification">
              {t('Transaction Verification')}
            </Option>
            <Option value="merchant_verification">
              {t('Merchant Verification')}
            </Option>
            <Option value="chargeback">{t('Chargeback')}</Option>
          </Select>
        </Form.Item>

        {selectedType === 'chargeback' && (
          <>
            <Form.Item
              name="chargeback_reason"
              label={t('Chargeback Reason')}
              rules={[
                {
                  required: true,
                  message: t('Chargeback reason is required.'),
                },
              ]}
              help={t(
                'Templates sharing the same reason are grouped together in the dashboard chargeback modal.',
              )}
            >
              <AutoComplete
                options={SUGGESTED_CHARGEBACK_REASONS.map(value => ({ value }))}
                filterOption={(inputValue, option) =>
                  Boolean(
                    option?.value
                      .toLowerCase()
                      .includes(inputValue.toLowerCase()),
                  )
                }
                placeholder={t('e.g. Services Not Rendered')}
                id="template-chargeback-reason-input"
              />
            </Form.Item>

            <Form.Item
              name="sector"
              label={t('Sector / Variant (optional)')}
              help={t(
                'Use when multiple templates share the same reason (e.g. Hotel, Tours & Travel, CNP OTA, 2nd Follow-Up).',
              )}
            >
              <AutoComplete
                allowClear
                options={SUGGESTED_CHARGEBACK_SECTORS.map(value => ({ value }))}
                filterOption={(inputValue, option) =>
                  Boolean(
                    option?.value
                      .toLowerCase()
                      .includes(inputValue.toLowerCase()),
                  )
                }
                placeholder={t('Optional, e.g. Hotel')}
                id="template-sector-input"
              />
            </Form.Item>

            <Collapse
              size="small"
              style={{ marginBottom: 16 }}
              items={[
                {
                  key: 'var-docs',
                  label: t('Available Template Variables & Logo CID'),
                  children: (
                    <div>
                      <div style={{ marginBottom: 8, fontSize: 12 }}>
                        {t(
                          'Use plain {{ VariableName }} placeholders. Inline logo image source: ',
                        )}
                        <code>cid:pesapal_logo</code>
                      </div>
                      <Space wrap size={[6, 6]}>
                        {CHARGEBACK_TEMPLATE_VARIABLE_DOCS.map(item => (
                          <Tooltip
                            key={item.variable}
                            title={item.description}
                          >
                            <Tag color="blue">{`{{ ${item.variable} }}`}</Tag>
                          </Tooltip>
                        ))}
                      </Space>
                    </div>
                  ),
                },
              ]}
            />
          </>
        )}

        <Form.Item
          name="subject"
          label={t('Subject Line')}
          rules={[{ required: true }]}
        >
          <Input
            placeholder={t('e.g. Action Required: {{ ConfirmationCode }}')}
            onChange={() => recomputeDetectedVars(htmlBody)}
          />
        </Form.Item>

        {/* Hidden form item drives validation; visible textarea updates it via updateHtmlBody */}
        <Form.Item
          name="html_body"
          label={t('HTML Body')}
          rules={[{ required: true, message: t("'html_body' is required") }]}
          style={{ marginBottom: 0 }}
        >
          <Input type="hidden" />
        </Form.Item>
        <div style={{ marginBottom: 24 }}>
          <Tabs defaultActiveKey="paste">
            <TabPane tab={t('Paste HTML')} key="paste">
              <TextArea
                rows={12}
                value={htmlBody}
                placeholder={t(
                  'Paste your HTML template here. Use {{ variable_name }} for variables.',
                )}
                onChange={e => updateHtmlBody(e.target.value)}
              />
            </TabPane>
            <TabPane tab={t('Upload File')} key="upload">
              <Upload
                accept=".html,.htm"
                beforeUpload={(file: File) => {
                  handleFileUpload(file);
                  return false;
                }}
                showUploadList={false}
              >
                <Button icon={<UploadOutlined />}>
                  {t('Upload HTML file')}
                </Button>
              </Upload>
              {htmlBody && (
                <p style={{ marginTop: 8, color: '#52c41a' }}>
                  ✓ {t('File loaded — HTML body is ready.')}
                </p>
              )}
            </TabPane>
          </Tabs>
        </div>

        <Form.Item name="text_body" label={t('Plain Text Fallback (optional)')}>
          <TextArea
            rows={4}
            placeholder={t('Plain text version of the email')}
            onChange={() => recomputeDetectedVars(htmlBody)}
          />
        </Form.Item>

        {detectedVars.length > 0 && (
          <Form.Item label={t('Detected Variables')}>
            <Space wrap>
              {detectedVars.map(v => (
                <Tag key={v} color="blue">
                  {`{{${v}}}`}
                </Tag>
              ))}
            </Space>
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Preview modal
// ─────────────────────────────────────────────────────────────────────────────

interface PreviewModalProps {
  visible?: boolean;
  open?: boolean;
  template: EmailTemplate | null;
  onClose: () => void;
}

function PreviewModal({ visible, open, template, onClose }: PreviewModalProps) {
  const isOpen = open ?? visible ?? false;
  const [varValues, setVarValues] = useState<Record<string, string>>({});
  const [deadlineDates, setDeadlineDates] = useState<Record<string, Dayjs | null>>(
    {},
  );
  const [renderedHtml, setRenderedHtml] = useState('');
  const [renderedSubject, setRenderedSubject] = useState('');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (isOpen && template) {
      const initVars: Record<string, string> = {};
      const initDates: Record<string, Dayjs | null> = {};
      const defaultDue = dayjs().add(7, 'day');

      (template.variables || []).forEach(v => {
        if (isDeadlineVariable(v)) {
          initDates[v] = defaultDue;
          initVars[v] =
            template.type === 'chargeback'
              ? formatOrdinalDate(defaultDue)
              : defaultDue.format('YYYY-MM-DD');
        } else if (
          isChargebackReasonVariable(v) &&
          template.chargeback_reason
        ) {
          initVars[v] = template.chargeback_reason;
        } else if (v === 'Year') {
          initVars[v] = new Date().getFullYear().toString();
        } else {
          initVars[v] = `[${v}]`;
        }
      });

      setVarValues(initVars);
      setDeadlineDates(initDates);
      setRenderedHtml('');
      setRenderedSubject('');
    }
  }, [isOpen, template]);

  const handlePreview = async () => {
    if (!template) return;
    setLoading(true);
    try {
      const resp = await SupersetClient.post({
        endpoint: `/api/v1/email-verify/templates/${template.id}/preview`,
        jsonPayload: { variables: varValues },
      });
      const data = resp.json as {
        result?: { html_body?: string; subject?: string };
      };
      setRenderedHtml(data?.result?.html_body || '');
      setRenderedSubject(data?.result?.subject || '');
    } catch {
      message.error(
        t('Preview failed. Check that all required variables are filled.'),
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal
      title={t('Preview: {{name}}', { name: template?.name })}
      open={isOpen}
      width={900}
      onCancel={onClose}
      footer={[
        <Button key="close" onClick={onClose}>
          {t('Close')}
        </Button>,
        <Button
          key="preview"
          type="primary"
          loading={loading}
          onClick={handlePreview}
        >
          {t('Render Preview')}
        </Button>,
      ]}
    >
      {template && (template.variables || []).length > 0 && (
        <Form layout="vertical" style={{ marginBottom: 16 }}>
          <p style={{ fontWeight: 600 }}>{t('Variables')}</p>
          {(template.variables || []).map(v => (
            <Form.Item key={v} label={`{{${v}}}`}>
              {isDeadlineVariable(v) ? (
                <DatePicker
                  style={{ width: '100%' }}
                  value={deadlineDates[v] ?? null}
                  onChange={date => {
                    setDeadlineDates(prev => ({ ...prev, [v]: date }));
                    setVarValues(prev => ({
                      ...prev,
                      [v]: date
                        ? template.type === 'chargeback'
                          ? formatOrdinalDate(date)
                          : date.format('YYYY-MM-DD')
                        : '',
                    }));
                  }}
                />
              ) : (
                <Input
                  value={varValues[v] || ''}
                  onChange={e =>
                    setVarValues(prev => ({ ...prev, [v]: e.target.value }))
                  }
                />
              )}
            </Form.Item>
          ))}
        </Form>
      )}

      {renderedHtml ? (
        <EmailHtmlPreview html={renderedHtml} subject={renderedSubject} />
      ) : (
        <p style={{ color: '#aaa' }}>
          {t('Click "Render Preview" to see the rendered template.')}
        </p>
      )}
    </Modal>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Main list page
// ─────────────────────────────────────────────────────────────────────────────

export default function EmailTemplateList() {
  const [templates, setTemplates] = useState<EmailTemplate[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState<string | undefined>(undefined);
  const [showModal, setShowModal] = useState(false);
  const [editTemplate, setEditTemplate] = useState<EmailTemplate | null>(null);
  const [previewTemplate, setPreviewTemplate] = useState<EmailTemplate | null>(
    null,
  );

  const fetchTemplates = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (typeFilter) params.set('type', typeFilter);
      const resp = await SupersetClient.get({
        endpoint: `/api/v1/email-verify/templates?${params.toString()}`,
      });
      const data = resp.json as { result?: EmailTemplate[] };
      setTemplates(data?.result || []);
    } catch {
      message.error(t('Failed to load templates.'));
    } finally {
      setLoading(false);
    }
  }, [typeFilter]);

  useEffect(() => {
    fetchTemplates();
  }, [fetchTemplates]);

  const toggleActive = async (id: number, active: boolean) => {
    try {
      await SupersetClient.request({
        method: 'PATCH',
        endpoint: `/api/v1/email-verify/templates/${id}`,
        jsonPayload: { is_active: active },
      });
      message.success(
        active ? t('Template enabled.') : t('Template disabled.'),
      );
      fetchTemplates();
    } catch {
      message.error(t('Failed to update template status.'));
    }
  };

  const filtered = templates.filter(tpl => {
    if (!search) return true;
    const q = search.toLowerCase();
    return (
      tpl.name.toLowerCase().includes(q) ||
      tpl.subject.toLowerCase().includes(q) ||
      (tpl.chargeback_reason || '').toLowerCase().includes(q) ||
      (tpl.sector || '').toLowerCase().includes(q)
    );
  });

  const columns: ColumnsType<EmailTemplate> = [
    {
      title: t('Name'),
      dataIndex: 'name',
      key: 'name',
      sorter: (a, b) => a.name.localeCompare(b.name),
    },
    {
      title: t('Type'),
      dataIndex: 'type',
      key: 'type',
      render: (type: string) => (
        <Tag color={getTemplateTypeColor(type)}>
          {getTemplateTypeShortLabel(type)}
        </Tag>
      ),
    },
    {
      title: t('Reason / Sector'),
      key: 'reason_sector',
      render: (_: unknown, record: EmailTemplate) =>
        record.chargeback_reason ? (
          <Space wrap size={[4, 4]}>
            <Tag color="orange">{record.chargeback_reason}</Tag>
            {record.sector && <Tag>{record.sector}</Tag>}
          </Space>
        ) : (
          '—'
        ),
    },
    {
      title: t('Subject'),
      dataIndex: 'subject',
      key: 'subject',
      ellipsis: true,
    },
    {
      title: t('Variables'),
      dataIndex: 'variables',
      key: 'variables',
      render: (vars: string[]) => (
        <Space wrap>
          {(vars || []).map(v => (
            <Tag key={v}>{`{{${v}}}`}</Tag>
          ))}
        </Space>
      ),
    },
    {
      title: t('Status'),
      dataIndex: 'is_active',
      key: 'is_active',
      render: (active: boolean, record: EmailTemplate) => (
        <Popconfirm
          title={
            active
              ? t('Disable this template?')
              : t('Enable this template?')
          }
          onConfirm={() => toggleActive(record.id, !active)}
        >
          <Switch
            checked={active}
            checkedChildren={t('Active')}
            unCheckedChildren={t('Inactive')}
          />
        </Popconfirm>
      ),
    },
    {
      title: t('Created'),
      dataIndex: 'created_at',
      key: 'created_at',
      render: (date: string) => new Date(date).toLocaleDateString(),
      sorter: (a, b) =>
        new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
    },
    {
      title: t('Actions'),
      key: 'actions',
      render: (_: unknown, record: EmailTemplate) => (
        <Space>
          <Tooltip title={t('Edit')}>
            <Button
              type="text"
              icon={<EditOutlined />}
              onClick={() => {
                setEditTemplate(record);
                setShowModal(true);
              }}
            />
          </Tooltip>
          <Tooltip title={t('Preview')}>
            <Button
              type="text"
              icon={<EyeOutlined />}
              onClick={() => setPreviewTemplate(record)}
            />
          </Tooltip>
        </Space>
      ),
    },
  ];

  return (
    <div style={{ padding: '24px' }}>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: 24,
        }}
      >
        <div>
          <h2 style={{ margin: 0 }}>
            {t('Email Verification & Chargeback Templates')}
          </h2>
          <p style={{ color: '#666', margin: '4px 0 0' }}>
            {t(
              'Manage HTML email templates for merchant verification and chargeback workflows.',
            )}
          </p>
        </div>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            setEditTemplate(null);
            setShowModal(true);
          }}
          id="create-email-template-btn"
        >
          {t('Create Template')}
        </Button>
      </div>

      <Space style={{ marginBottom: 16 }}>
        <Input
          prefix={<SearchOutlined />}
          placeholder={t('Search templates, reasons, or sectors...')}
          value={search}
          onChange={e => setSearch(e.target.value)}
          style={{ width: 280 }}
          id="email-template-search"
          allowClear
        />
        <Select
          allowClear
          placeholder={t('Filter by type')}
          style={{ width: 210 }}
          value={typeFilter}
          onChange={(v: string | undefined) => setTypeFilter(v)}
          id="email-template-type-filter"
        >
          <Option value="transaction_verification">
            {t('Transaction Verification')}
          </Option>
          <Option value="merchant_verification">
            {t('Merchant Verification')}
          </Option>
          <Option value="chargeback">{t('Chargeback')}</Option>
        </Select>
        <Badge count={filtered.length} showZero color="#108ee9" />
      </Space>

      <Table<EmailTemplate>
        rowKey="id"
        columns={columns}
        dataSource={filtered}
        loading={loading}
        pagination={{ pageSize: 20, showSizeChanger: true }}
      />

      <TemplateModal
        visible={showModal}
        editTemplate={editTemplate}
        onClose={() => setShowModal(false)}
        onSaved={fetchTemplates}
      />

      <PreviewModal
        visible={Boolean(previewTemplate)}
        template={previewTemplate}
        onClose={() => setPreviewTemplate(null)}
      />
    </div>
  );
}
