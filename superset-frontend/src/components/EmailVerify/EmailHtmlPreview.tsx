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
import { t } from '@apache-superset/core/translation';
import { useTheme } from '@apache-superset/core/theme';

export interface EmailHtmlPreviewProps {
  html: string;
  subject?: string;
  height?: number;
}

/**
 * Renders email HTML inside a strictly sandboxed iframe (sandbox="") so scripts,
 * same-origin access, and external CSS leakage cannot affect the host app.
 */
export default function EmailHtmlPreview({
  html,
  subject,
  height = 460,
}: EmailHtmlPreviewProps) {
  const theme = useTheme();

  return (
    <div>
      {subject && (
        <div
          style={{
            padding: `${theme.sizeUnit * 2}px ${theme.sizeUnit * 3}px`,
            marginBottom: theme.sizeUnit * 2,
            backgroundColor: theme.colorFillAlter,
            border: `1px solid ${theme.colorBorderSecondary}`,
            borderRadius: theme.borderRadius,
            fontSize: theme.fontSizeSM,
          }}
        >
          <strong>{t('Subject:')}</strong> {subject}
        </div>
      )}
      <iframe
        title={t('Email preview')}
        sandbox=""
        srcDoc={html}
        data-test="email-html-preview-iframe"
        style={{
          width: '100%',
          height,
          border: `1px solid ${theme.colorBorderSecondary}`,
          borderRadius: theme.borderRadius,
          backgroundColor: theme.colorBgContainer,
        }}
      />
    </div>
  );
}
