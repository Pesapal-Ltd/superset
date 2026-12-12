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

import { render, screen, userEvent } from 'spec/helpers/testing-library';
import { VizType } from '@superset-ui/core';
import mockState from 'spec/fixtures/mockState';
import SliceHeaderControls, { SliceHeaderControlsProps } from '.';

jest.mock('src/utils/cachedSupersetGet');
jest.mock('src/utils/downloadAsImage', () =>
  jest.fn(() => jest.fn().mockResolvedValue(undefined)),
);
jest.mock('src/utils/downloadAsPdf', () =>
  jest.fn(() => jest.fn().mockResolvedValue(undefined)),
);
jest.mock('src/components/ModelScoreReview/ModelScoreReviewModal', () => () => null);

const SLICE_ID = 412;

function buildProps(enabled: boolean): SliceHeaderControlsProps {
  return {
    addDangerToast: jest.fn(),
    addSuccessToast: jest.fn(),
    addWarningToast: jest.fn(),
    exploreChart: jest.fn(),
    exportCSV: jest.fn(),
    exportFullCSV: jest.fn(),
    exportXLSX: jest.fn(),
    exportFullXLSX: jest.fn(),
    exportPivotExcel: jest.fn(),
    forceRefresh: jest.fn(),
    handleToggleFullSize: jest.fn(),
    toggleExpandSlice: jest.fn(),
    logEvent: jest.fn(),
    slice: {
      slice_id: SLICE_ID,
      slice_url: '/explore/?form_data=%7B%22slice_id%22%3A%20412%7D',
      slice_name: 'Scored Transactions',
      slice_description: '',
      form_data: {
        datasource: '58__table',
        slice_id: SLICE_ID,
        viz_type: VizType.Table,
      },
      viz_type: VizType.Table,
      datasource: '58__table',
      description: '',
      description_markeddown: '',
      modified: '',
      changed_on: 1617143411523,
      editors: [],
    },
    isCached: [false],
    isExpanded: false,
    cachedDttm: [''],
    updatedDttm: 1617213803803,
    supersetCanExplore: false,
    supersetCanDownload: false,
    componentId: 'CHART-REVIEW',
    dashboardId: 26,
    isFullSize: false,
    chartStatus: 'rendered',
    showControls: true,
    supersetCanShare: false,
    formData: {
      slice_id: SLICE_ID,
      datasource: '58__table',
      viz_type: VizType.Table,
      model_score_review_enabled: enabled,
      model_score_review_config: {
        enabled,
        confirmation_code_column: 'ConfirmationCode',
      },
    } as unknown as SliceHeaderControlsProps['formData'],
    exploreUrl: '/explore',
  } as SliceHeaderControlsProps;
}

test('shows Review Model Score menu item when enabled and rows are selected', async () => {
  render(<SliceHeaderControls {...buildProps(true)} />, {
    useRedux: true,
    useRouter: true,
    initialState: {
      ...mockState,
      dataMask: {
        [SLICE_ID]: {
          customState: {
            selectedRows: [{ ConfirmationCode: 'CONF-1' }],
          },
        },
      },
    },
  });

  await userEvent.click(screen.getByRole('button', { name: 'More Options' }));
  expect(screen.getByText('Review Model Score')).toBeInTheDocument();
});

test('hides Review Model Score menu item when no rows are selected', async () => {
  render(<SliceHeaderControls {...buildProps(true)} />, {
    useRedux: true,
    useRouter: true,
    initialState: {
      ...mockState,
      dataMask: {
        [SLICE_ID]: {
          customState: {
            selectedRows: [],
          },
        },
      },
    },
  });

  await userEvent.click(screen.getByRole('button', { name: 'More Options' }));
  expect(screen.queryByText('Review Model Score')).not.toBeInTheDocument();
});

test('hides Review Model Score menu item when disabled', async () => {
  render(<SliceHeaderControls {...buildProps(false)} />, {
    useRedux: true,
    useRouter: true,
    initialState: {
      ...mockState,
      dataMask: {
        [SLICE_ID]: {
          customState: {
            selectedRows: [{ ConfirmationCode: 'CONF-1' }],
          },
        },
      },
    },
  });

  await userEvent.click(screen.getByRole('button', { name: 'More Options' }));
  expect(screen.queryByText('Review Model Score')).not.toBeInTheDocument();
});
