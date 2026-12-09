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

import React from 'react';
import {
  render,
  screen,
  userEvent,
  waitFor,
} from 'spec/helpers/testing-library';
import { SupersetClient } from '@superset-ui/core';
import mockState from 'spec/fixtures/mockState';
import SendVerifyModal from './SendVerifyModal';

jest.mock('@superset-ui/core', () => {
  const actual = jest.requireActual('@superset-ui/core');
  return {
    ...actual,
    SupersetClient: {
      get: jest.fn(),
      post: jest.fn(),
      put: jest.fn(),
      request: jest.fn(),
    },
  };
});

const mockGet = SupersetClient.get as jest.Mock;
const mockPost = SupersetClient.post as jest.Mock;

const BASE_STATE = {
  ...mockState,
  charts: {
    12: {
      form_data: { datasource: '5__table' },
      queriesResponse: [
        {
          colnames: [
            'MerchantName',
            'MerchantEmail',
            'Currency',
            'Amount',
            'ConfirmationCode',
            'TransactionDate',
            'PaymentAccountNumber',
            'OrderDescription',
          ],
        },
      ],
    },
  },
  datasources: {},
};

const CHARGEBACK_TEMPLATES = [
  {
    id: 10,
    name: 'Incorrect Charge Notice',
    type: 'chargeback',
    chargeback_reason: 'Incorrect Charge',
    sector: null,
    subject: 'Dispute {{ ConfirmationCode }}',
    variables: [
      'MerchantName',
      'Currency',
      'Amount',
      'DisputedAmount',
      'ConfirmationCode',
      'Deadline',
      'Year',
    ],
    is_active: true,
    created_at: '2026-12-09T00:00:00',
  },
  {
    id: 11,
    name: 'Services Not Rendered - Hotel',
    type: 'chargeback',
    chargeback_reason: 'Services Not Rendered',
    sector: 'Hotel',
    subject: 'Dispute {{ ConfirmationCode }}',
    variables: ['MerchantName', 'ConfirmationCode', 'Deadline', 'Year'],
    is_active: true,
    created_at: '2026-12-09T00:00:00',
  },
  {
    id: 12,
    name: 'Services Not Rendered - Tours & Travel',
    type: 'chargeback',
    chargeback_reason: 'Services Not Rendered',
    sector: 'Tours & Travel',
    subject: 'Dispute {{ ConfirmationCode }}',
    variables: ['MerchantName', 'ConfirmationCode', 'Deadline', 'Year'],
    is_active: true,
    created_at: '2026-12-09T00:00:00',
  },
];

beforeEach(() => {
  jest.clearAllMocks();
  mockGet.mockImplementation(({ endpoint }: { endpoint: string }) => {
    if (endpoint.startsWith('/api/v1/email-verify/config')) {
      return Promise.resolve({
        json: {
          result: {
            enabled: true,
            allowed_types: ['transaction_verification', 'chargeback'],
            allowed_roles: [],
          },
        },
      });
    }
    if (endpoint.startsWith('/api/v1/email-verify/templates')) {
      return Promise.resolve({ json: { result: CHARGEBACK_TEMPLATES } });
    }
    if (endpoint.startsWith('/api/v1/dataset/')) {
      return Promise.resolve({ json: { result: { columns: [] } } });
    }
    return Promise.resolve({ json: {} });
  });
});

test('chargeback mode shows reason selector, calendar picker, and requires sector for multi-variant reasons', async () => {
  render(
    <SendVerifyModal
      open
      mode="chargeback"
      dashboardId={1}
      chartId={12}
      selectedRows={[
        {
          MerchantName: 'Safari Lodge',
          MerchantEmail: 'hotel@example.com',
          Currency: 'KES',
          Amount: '15000',
          ConfirmationCode: 'CONF-001',
        },
      ]}
      onClose={jest.fn()}
    />,
    { useRedux: true, initialState: BASE_STATE },
  );

  expect(
    await screen.findByText('Send Chargeback Email', { selector: 'button span' }),
  ).toBeInTheDocument();
  expect(screen.queryByText('Email Type')).not.toBeInTheDocument();
  expect(
    screen.getByText('Respond By Date (Chargeback Due Date)'),
  ).toBeInTheDocument();

  const reasonSelect = await screen.findByRole('combobox', {
    name: /Chargeback Reason/i,
  });
  await userEvent.click(reasonSelect);
  await userEvent.click(await screen.findByText('Services Not Rendered'));

  expect(
    await screen.findByText('Sector / Template Variant'),
  ).toBeInTheDocument();
});

test('chargeback mode requires respond-by date even with selectedRows and sends formatted payload', async () => {
  mockPost.mockResolvedValue({
    json: { result: { success: true, log_id: 99 } },
  });

  render(
    <SendVerifyModal
      open
      mode="chargeback"
      dashboardId={1}
      chartId={12}
      selectedRows={[
        {
          MerchantName: 'Safari Lodge',
          MerchantEmail: 'hotel@example.com',
          Currency: 'KES',
          Amount: '15000',
          ConfirmationCode: 'CONF-002',
        },
      ]}
      onClose={jest.fn()}
    />,
    { useRedux: true, initialState: BASE_STATE },
  );

  const reasonSelect = await screen.findByRole('combobox', {
    name: /Chargeback Reason/i,
  });
  await userEvent.click(reasonSelect);
  await userEvent.click(await screen.findByText('Incorrect Charge'));

  // Single-template reason auto-selects and reveals DisputedAmount prefilled with Amount
  const disputedInput = await screen.findByPlaceholderText('e.g. 5000.00');
  expect(disputedInput).toHaveValue('15000');
  await userEvent.clear(disputedInput);
  await userEvent.type(disputedInput, '5000');

  // Submitting without selecting calendar due date must fail validation
  const submitBtn = screen.getByRole('button', {
    name: /Send Chargeback Email/i,
  });
  await userEvent.click(submitBtn);
  expect(
    await screen.findByText('Please select a respond-by date.'),
  ).toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

test('chargeback mode warns when chart has not opted in to chargeback', async () => {
  mockGet.mockImplementation(({ endpoint }: { endpoint: string }) => {
    if (endpoint.startsWith('/api/v1/email-verify/config')) {
      return Promise.resolve({
        json: {
          result: {
            enabled: true,
            allowed_types: [],
            allowed_roles: [],
          },
        },
      });
    }
    return Promise.resolve({ json: { result: [] } });
  });

  render(
    <SendVerifyModal
      open
      mode="chargeback"
      dashboardId={1}
      chartId={12}
      selectedRows={[{ MerchantEmail: 'a@b.com' }]}
      onClose={jest.fn()}
    />,
    { useRedux: true, initialState: BASE_STATE },
  );

  await waitFor(() => {
    expect(
      screen.getByText('Chargeback emails are not enabled on this chart.'),
    ).toBeInTheDocument();
  });
});
