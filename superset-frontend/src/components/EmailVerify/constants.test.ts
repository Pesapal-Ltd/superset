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

import dayjs from 'dayjs';
import {
  formatOrdinalDate,
  getTemplateTypeColor,
  getTemplateTypeLabel,
  isChargebackReasonVariable,
  isDeadlineVariable,
  isDisputedAmountVariable,
  normalizeColumnHint,
} from './constants';

test('formatOrdinalDate formats ordinal suffixes accurately', () => {
  expect(formatOrdinalDate(dayjs('2026-01-01'))).toBe('1st January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-02'))).toBe('2nd January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-03'))).toBe('3rd January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-07'))).toBe('7th January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-11'))).toBe('11th January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-12'))).toBe('12th January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-13'))).toBe('13th January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-21'))).toBe('21st January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-22'))).toBe('22nd January 2026');
  expect(formatOrdinalDate(dayjs('2026-01-23'))).toBe('23rd January 2026');
});

test('variable classifiers match case-insensitively', () => {
  expect(isDeadlineVariable('Deadline')).toBe(true);
  expect(isDeadlineVariable('responseDeadline')).toBe(true);
  expect(isDeadlineVariable('DueDate')).toBe(true);
  expect(isDeadlineVariable('Amount')).toBe(false);

  expect(isChargebackReasonVariable('ChargebackReason')).toBe(true);
  expect(isDisputedAmountVariable('DisputedAmount')).toBe(true);
});

test('normalizeColumnHint handles string and array values', () => {
  expect(normalizeColumnHint('MerchantEmail')).toBe('MerchantEmail');
  expect(normalizeColumnHint(['  sector_col  '])).toBe('sector_col');
  expect(normalizeColumnHint([])).toBeUndefined();
  expect(normalizeColumnHint('')).toBeUndefined();
});

test('template type helpers return metadata for chargeback', () => {
  expect(getTemplateTypeLabel('chargeback')).toBe('Chargeback');
  expect(getTemplateTypeColor('chargeback')).toBe('volcano');
  expect(getTemplateTypeLabel('unknown_type')).toBe('unknown_type');
});
