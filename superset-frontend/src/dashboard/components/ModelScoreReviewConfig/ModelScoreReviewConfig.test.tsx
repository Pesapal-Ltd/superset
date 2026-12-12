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
import ModelScoreReviewConfigPanel from '.';

afterEach(() => {
  jest.restoreAllMocks();
});

test('loads existing chart config and saves updated settings via PUT', async () => {
  jest.spyOn(SupersetClient, 'get').mockImplementation(({ endpoint }) => {
    if (endpoint === '/api/v1/model-score-review/config?chart_id=77') {
      return Promise.resolve({
        json: {
          result: {
            enabled: false,
            confirmation_code_column: 'ConfirmationCode',
            allowed_roles: [],
          },
        },
      } as never);
    }
    if (endpoint === '/api/v1/security/roles/?q=(page_size:100)') {
      return Promise.resolve({
        json: {
          result: [{ name: 'Admin' }, { name: 'RiskAnalyst' }],
        },
      } as never);
    }
    return Promise.reject(new Error(`Unexpected GET ${endpoint}`));
  });

  const requestSpy = jest
    .spyOn(SupersetClient, 'request')
    .mockResolvedValue({ json: { result: { saved: true } } } as never);
  const onSaved = jest.fn();

  render(<ModelScoreReviewConfigPanel chartId={77} onSaved={onSaved} />, {
    useRedux: true,
  });

  const toggle = await screen.findByRole('switch');
  await userEvent.click(toggle);

  const codeInput = await screen.findByTestId(
    'model-score-review-code-col-input',
  );
  await userEvent.clear(codeInput);
  await userEvent.type(codeInput, 'TxnConfirmationCode');

  await userEvent.click(
    screen.getByTestId('model-score-review-config-save-btn'),
  );

  await waitFor(() => expect(requestSpy).toHaveBeenCalledTimes(1));
  expect(requestSpy).toHaveBeenCalledWith({
    method: 'PUT',
    endpoint: '/api/v1/model-score-review/config/chart/77',
    jsonPayload: {
      enabled: true,
      confirmation_code_column: 'TxnConfirmationCode',
      allowed_roles: [],
    },
  });
  expect(onSaved).toHaveBeenCalledWith({
    enabled: true,
    confirmation_code_column: 'TxnConfirmationCode',
    allowed_roles: [],
  });
});
