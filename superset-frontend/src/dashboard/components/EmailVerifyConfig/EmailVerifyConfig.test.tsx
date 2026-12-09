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
import EmailVerifyConfigPanel from './index';

jest.mock('@superset-ui/core', () => {
  const actual = jest.requireActual('@superset-ui/core');
  return {
    ...actual,
    SupersetClient: {
      get: jest.fn(),
      request: jest.fn(),
    },
  };
});

const mockGet = SupersetClient.get as jest.Mock;
const mockRequest = SupersetClient.request as jest.Mock;

test('EmailVerifyConfigPanel renders Chargeback opt-in option and sector column hint', async () => {
  mockGet.mockImplementation(({ endpoint }: { endpoint: string }) => {
    if (endpoint.startsWith('/api/v1/email-verify/config')) {
      return Promise.resolve({
        json: {
          result: {
            enabled: true,
            allowed_types: ['chargeback'],
            allowed_roles: ['Admin'],
            sector_column: 'merchant_sector',
          },
        },
      });
    }
    return Promise.resolve({ json: { result: [{ name: 'Admin' }] } });
  });
  mockRequest.mockResolvedValue({ json: { result: { saved: true } } });

  render(
    <EmailVerifyConfigPanel
      chartId={7}
      columnOptions={['merchant_email', 'merchant_sector']}
    />,
  );

  expect(await screen.findByText('Chargeback')).toBeInTheDocument();
  expect(screen.getByText('Sector Column (optional)')).toBeInTheDocument();

  await userEvent.click(
    screen.getByRole('button', { name: 'Save Email Settings' }),
  );

  await waitFor(() => {
    expect(mockRequest).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'PUT',
        endpoint: '/api/v1/email-verify/config/chart/7',
        jsonPayload: expect.objectContaining({
          enabled: true,
          allowed_types: ['chargeback'],
          sector_column: 'merchant_sector',
        }),
      }),
    );
  });
});
