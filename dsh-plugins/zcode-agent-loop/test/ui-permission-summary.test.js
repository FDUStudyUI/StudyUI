import test from 'node:test';
import assert from 'node:assert/strict';
import { permissionSummary } from '../lib/ui-permission-summary.js';

test('approval displays the exact operation and selected resource without unrelated secrets', () => {
  const display = permissionSummary({
    toolName: 'studyui_file_write',
    reason: 'Native approval is required',
    input: {
      action: 'file.write',
      resource: { type: 'file', path: '/research/result.csv' },
      parameters: { api_key: 'must-not-appear', content: 'private-data' },
    },
  });
  assert.match(display, /写入文件/);
  assert.match(display, /result.csv/);
  assert.match(display, /Native approval/);
  assert(!display.includes('must-not-appear'));
  assert(!display.includes('private-data'));
});

test('MCP workflow approvals distinguish resources and shell summaries omit inline arguments', () => {
  assert.match(
    permissionSummary({ toolName: 'mcp__studyui__run_workflow', input: { workflow_id: 'tensile-20' } }),
    /tensile-20/,
  );
  const display = permissionSummary({
    toolName: 'Bash',
    input: { command: 'python script.py --api-key secret-value' },
  });
  assert.match(display, /python/);
  assert(!display.includes('secret-value'));
});
