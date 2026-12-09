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

import { t } from '@apache-superset/core/translation';
import type { Dayjs } from 'dayjs';

export type EmailTemplateType =
  | 'transaction_verification'
  | 'merchant_verification'
  | 'chargeback';

export type EmailSendMode = 'verification' | 'chargeback';

export interface EmailTemplate {
  id: number;
  name: string;
  type: EmailTemplateType | string;
  subject: string;
  html_body?: string;
  text_body?: string | null;
  variables: string[];
  chargeback_reason?: string | null;
  sector?: string | null;
  is_active: boolean;
  created_at: string;
}

export interface EmailVerifyConfig {
  enabled: boolean;
  allowed_types?: string[];
  allowed_roles?: string[];
  recipient_column?: string | string[];
  merchant_id_column?: string | string[];
  sector_column?: string | string[];
  from_address?: string;
  notify_mode?: string;
}

export interface EmailAuditLogEntry {
  id: number;
  template_id: number;
  template_name: string | null;
  template_type: string | null;
  sent_by_fk: number;
  sent_by_name: string | null;
  recipient_email: string;
  merchant_id: string | null;
  dashboard_id: number | null;
  chart_id: number | null;
  payload_snapshot: Record<string, string>;
  status: 'sent' | 'failed';
  error_message: string | null;
  sent_at: string;
  confirmation_code: string | null;
  cc_address: string;
  bcc_address: string;
  zoho_ticket_id?: string;
  chargeback_reason: string | null;
  response_deadline: string | null;
}

export interface TemplateTypeMeta {
  label: string;
  shortLabel: string;
  color: string;
}

export const TEMPLATE_TYPE_META: Record<EmailTemplateType, TemplateTypeMeta> = {
  transaction_verification: {
    label: t('Transaction Verification'),
    shortLabel: t('Transaction'),
    color: 'gold',
  },
  merchant_verification: {
    label: t('Merchant Verification'),
    shortLabel: t('Merchant'),
    color: 'geekblue',
  },
  chargeback: {
    label: t('Chargeback'),
    shortLabel: t('Chargeback'),
    color: 'volcano',
  },
};

export function getTemplateTypeLabel(type: string): string {
  const meta = TEMPLATE_TYPE_META[type as EmailTemplateType];
  return meta ? meta.label : type;
}

export function getTemplateTypeShortLabel(type: string): string {
  const meta = TEMPLATE_TYPE_META[type as EmailTemplateType];
  return meta ? meta.shortLabel : type;
}

export function getTemplateTypeColor(type: string): string {
  const meta = TEMPLATE_TYPE_META[type as EmailTemplateType];
  return meta ? meta.color : 'default';
}

export const SUGGESTED_CHARGEBACK_REASONS: readonly string[] = [
  'Incorrect Charge',
  'Duplicate Processing',
  'Paid via Other Means',
  'Services Not Rendered',
  'Credit Not Processed',
  'Services Not As Described',
  'Fraud',
  'Cardmember Does Not Recognize the Transaction',
];

export const SUGGESTED_CHARGEBACK_SECTORS: readonly string[] = [
  'General',
  'Hotel',
  'Service',
  'Tours & Travel',
  'CNP OTA',
  'Airline Ticketing Agency',
  'OTA',
  'Others',
  'POS CNP',
  '2nd Follow-Up',
];

export const CHARGEBACK_TEMPLATE_VARIABLE_DOCS: ReadonlyArray<{
  variable: string;
  description: string;
}> = [
  { variable: 'MerchantName', description: t('Auto-mapped from dataset column') },
  { variable: 'MerchantEmail', description: t('Auto-mapped from dataset column') },
  { variable: 'Currency', description: t('Auto-mapped from dataset column') },
  { variable: 'Amount', description: t('Auto-mapped from dataset column') },
  { variable: 'ConfirmationCode', description: t('Auto-mapped (used for dedup)') },
  { variable: 'TransactionDate', description: t('Auto-mapped from dataset column') },
  { variable: 'PaymentAccountNumber', description: t('Auto-mapped card/account number') },
  { variable: 'OrderDescription', description: t('Auto-mapped from dataset column') },
  { variable: 'Year', description: t('Auto-filled with current year') },
  { variable: 'Deadline', description: t('Calendar due date (ordinal format)') },
  { variable: 'ChargebackReason', description: t('Selected chargeback reason') },
  { variable: 'DisputedAmount', description: t('Partial or full disputed amount') },
  { variable: 'note', description: t('Optional note from Risk Team') },
];

const DEADLINE_VAR_NAMES = new Set(['deadline', 'responsedeadline', 'duedate']);

export function isDeadlineVariable(name: string): boolean {
  return DEADLINE_VAR_NAMES.has(name.toLowerCase());
}

export function isChargebackReasonVariable(name: string): boolean {
  return name.toLowerCase() === 'chargebackreason';
}

export function isDisputedAmountVariable(name: string): boolean {
  return name.toLowerCase() === 'disputedamount';
}

const MONTH_NAMES = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

function getOrdinalSuffix(day: number): string {
  const mod100 = day % 100;
  if (mod100 >= 11 && mod100 <= 13) {
    return 'th';
  }
  switch (day % 10) {
    case 1:
      return 'st';
    case 2:
      return 'nd';
    case 3:
      return 'rd';
    default:
      return 'th';
  }
}

/**
 * Formats a Dayjs date using ordinal day notation (e.g. "7th January 2026").
 */
export function formatOrdinalDate(date: Dayjs): string {
  const day = date.date();
  const month = MONTH_NAMES[date.month()] || '';
  const year = date.year();
  return `${day}${getOrdinalSuffix(day)} ${month} ${year}`;
}

export function normalizeColumnHint(
  hint?: string | string[],
): string | undefined {
  if (!hint) return undefined;
  const raw = Array.isArray(hint) ? hint[0] : hint;
  const trimmed = typeof raw === 'string' ? raw.trim() : '';
  return trimmed || undefined;
}
