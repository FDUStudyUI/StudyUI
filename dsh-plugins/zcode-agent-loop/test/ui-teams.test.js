import assert from 'node:assert/strict';
import test from 'node:test';
import { z } from 'zod';
import {
  nativeTodoResult,
  teamProjectionDefinition,
  createTeamControls,
  TEAM_RECORD,
  TODO_RECORD,
} from '../lib/ui-teams.js';
import { KernelUiProjection } from '../lib/ui-projection.js';

test('the task board projects actual native todos without invented ownership or dependency data', () => {
  const definition = teamProjectionDefinition(z);
  const todos = [{ content: '拟合弹性模量', status: 'in_progress', priority: 'high' }];
  let state = definition.apply(definition.init(), { type: TEAM_RECORD, data: { enabled: false, todos } });
  assert.equal(state.enabled, false);
  assert.equal(state.tasks[0].subject, todos[0].content);
  assert.equal(state.tasks[0].ownerId, undefined);
  assert.deepEqual(state.tasks[0].blockedBy, []);
  state = definition.apply(state, {
    type: TODO_RECORD,
    data: { todos: [{ ...todos[0], status: 'completed' }] },
  });
  assert.equal(state.enabled, false);
  assert.equal(state.tasks[0].status, 'completed');
  assert.deepEqual(definition.wire.viewSchema.parse(state), state);
  assert.equal(nativeTodoResult('artifact truncated'), undefined);
  assert.equal(
    nativeTodoResult({ todos: [{ content: 'invalid', status: 'guess', priority: 'high' }] }),
    undefined,
  );
});

test('only successful TodoWrite results update the native task board', () => {
  const records = [];
  const projection = new KernelUiProjection({ append: () => 1, record: (...args) => records.push(args) });
  let seq = 0;
  const accept = (type, payload) =>
    projection.accept({ id: `e${++seq}`, sessionId: 's', turnId: 't', type, payload, timestamp: new Date() });
  accept('turn_started', { input: 'tasks' });
  accept('tool_call_scheduled', { toolCallId: 'todo', toolName: 'TodoWrite', input: {} });
  accept('tool_call_result', {
    toolCallId: 'todo',
    result: {
      success: true,
      content: JSON.stringify({ todos: [{ content: '检查方法', status: 'pending', priority: 'medium' }] }),
    },
  });
  assert.equal(records.filter(([type]) => type === TODO_RECORD).length, 1);
  accept('tool_call_scheduled', { toolCallId: 'failed', toolName: 'TodoWrite', input: {} });
  accept('tool_call_error', { toolCallId: 'failed', error: { message: 'rejected' } });
  assert.equal(records.filter(([type]) => type === TODO_RECORD).length, 1);
});

test('team controls await the real configuration change and surface busy errors', async () => {
  const values = [],
    calls = [];
  const agent = { id: 's', refresh: async () => calls.push('refresh') };
  const controls = createTeamControls(
    {
      async setTeamEnabled(id, enabled) {
        calls.push([id, enabled]);
        if (enabled) throw new Error('busy');
        return { enabled, todos: [] };
      },
    },
    (agent, value) => values.push(value),
  );
  await controls.setEnabled(agent, false);
  assert.deepEqual(calls, [['s', false], 'refresh']);
  assert.equal(values[0].enabled, false);
  await assert.rejects(controls.setEnabled(agent, true), /busy/);
  assert.equal(values.length, 1);
});
