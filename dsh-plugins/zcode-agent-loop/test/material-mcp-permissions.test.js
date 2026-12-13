import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  concreteToolAuthorization,
  ownedMaterialServer,
  materialToolPermission,
} from '../lib/material-mcp-permissions.js';

const entry = (name, readOnly = false) => ({
  metadata: {
    name: `mcp__studyui__${name}`,
    readOnly,
    needsApproval: true,
    sideEffectScope: 'network',
    mcpPresentation: { serverName: 'studyui', toolName: name },
  },
  permission: { permission: 'mcp', needsApproval: true, sideEffectScope: 'network' },
});

test('resource dispatchers retain honest effects and use native confirmation delegation', () => {
  const before = entry('load_demo_dataset'),
    after = materialToolPermission(before);
  assert.equal(after.permission.confirmationHandledByTool, true);
  assert.deepEqual(after.metadata, before.metadata);
  const execute = materialToolPermission(entry('run_science_operation'));
  assert(execute.permission.confirmationHandledByTool);
  const native = concreteToolAuthorization(execute);
  assert.equal(native.permission.confirmationHandledByTool, undefined);
  assert.equal(native.permission.needsApproval, true);
  const unguarded = entry('unknown_plugin_tool');
  assert.equal(materialToolPermission(unguarded), unguarded);
});

test('public catalogs use read-only native policy without blanket MCP approval', () => {
  const after = materialToolPermission(entry('list_material_tasks', true));
  assert.equal(after.metadata.readOnly, true);
  assert.equal(after.permission.needsApproval, false);
  assert.equal(after.metadata.needsApproval, false);
  const dishonest = entry('list_material_tasks', false);
  assert.equal(materialToolPermission(dishonest), dishonest);
});

test('external servers receive no host delegation and status polling remains read-only', () => {
  assert.equal(ownedMaterialServer({ studyui: { type: 'http', url: 'https://server.invalid' } }), false);
  assert.equal(
    ownedMaterialServer({
      studyui: {
        type: 'stdio',
        command: '/python',
        args: ['-m', 'materials_quality.agent.mcp_server'],
      },
    }),
    true,
  );
  const status = concreteToolAuthorization(materialToolPermission(entry('workflow_task_status', true)));
  assert.equal(status.metadata.readOnly, true);
  assert.equal(status.permission.needsApproval, false);
});
