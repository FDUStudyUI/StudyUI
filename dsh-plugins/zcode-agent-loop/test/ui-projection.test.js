import assert from 'node:assert/strict';
import test from 'node:test';
import { KernelUiProjection } from '../lib/ui-projection.js';

function event(sequenceNumber, type, payload, turnId = 'turn-1') {
  return {
    id: `event-${sequenceNumber}`,
    sessionId: 'session-1',
    turnId,
    sequenceNumber,
    timestamp: '2026-12-11T08:00:00Z',
    type,
    payload,
  };
}
function fixture() {
  const records = [],
    frames = [];
  const projection = new KernelUiProjection({
    append: (type, data, options) => {
      records.push({ type, data, ...options });
      return records.length - 1;
    },
    stream: (frame) => frames.push(frame),
    model: { provider: 'actual-provider', model: 'actual-model' },
  });
  return { projection, records, frames };
}

test('native successful tools publish durable turn-scoped deliverables, never failed outputs', () => {
  const { projection, records } = fixture();
  const events = [
    event(1, 'turn_started', { input: 'plot' }),
    event(2, 'tool_call_scheduled', {
      toolCallId: 'plot',
      toolName: 'mcp__studyui__run_workflow',
      input: {},
    }),
    event(3, 'tool_call_result', {
      toolCallId: 'plot',
      result: {
        success: true,
        content: JSON.stringify({
          artifacts: [
            { path: '/workspace/curve.png', name: '应力应变' },
            { path: '/workspace/report.html' },
            { path: '/workspace/curve.png' },
            { path: 'https://example.test/not-a-file' },
          ],
        }),
      },
    }),
    event(4, 'turn_complete', { resultType: 'success' }),
    event(5, 'turn_started', { input: 'edit' }, 'turn-2'),
    event(
      6,
      'tool_call_scheduled',
      { toolCallId: 'edit', toolName: 'Write', input: { file_path: '/workspace/code.py' } },
      'turn-2',
    ),
    event(7, 'tool_call_result', { toolCallId: 'edit', result: { success: false } }, 'turn-2'),
  ];
  events.forEach((e) => projection.accept(e));
  const cards = records.filter((e) => e.type === 'deliverables/presented');
  assert.equal(cards.length, 1);
  assert.equal(cards[0].data.turn, 1);
  assert.deepEqual(
    cards[0].data.files.map((f) => f.path),
    ['/workspace/curve.png', '/workspace/report.html'],
  );
  const restored = fixture();
  events.forEach((e) => restored.projection.accept(e));
  assert.deepEqual(restored.records, records);
});

test('native zero-based turn numbers produce distinct browser turns', () => {
  const { projection, records } = fixture();
  projection.accept(event(1, 'turn_started', { turnNumber: 0, input: 'first' }, 'first'));
  projection.accept(event(2, 'turn_complete', { resultType: 'success' }, 'first'));
  projection.accept(event(3, 'turn_started', { turnNumber: 1, input: 'second' }, 'second'));
  projection.accept(event(4, 'turn_complete', { resultType: 'success' }, 'second'));
  assert.deepEqual(
    records.filter((e) => e.type === 'turn/start').map((e) => e.data.turn),
    [1, 2],
  );
  assert.deepEqual(
    records.filter((e) => e.type === 'turn/end').map((e) => e.data.turn),
    [1, 2],
  );
});

test('native queued input edits and removal rebuild browser inbox and request receipts', () => {
  const { projection, records } = fixture();
  projection.accept(
    event(1, 'turn_steer_queued', {
      pendingInputId: 'q1',
      inputId: 'rpc1',
      input: 'first',
      delivery: 'queue',
    }),
  );
  projection.accept(
    event(2, 'turn_steer_queued', {
      pendingInputId: 'q1',
      inputId: 'rpc1',
      input: 'edited',
      delivery: 'queue',
    }),
  );
  projection.accept(event(3, 'turn_steer_discarded', { pendingInputIds: ['q1'], reason: 'user_removed' }));
  const changes = records.filter((e) => e.type === 'agent/inbox/spliced');
  assert.equal(changes.length, 3);
  assert.equal(changes[0].data.inserted[0].source.rpcId, 'rpc1');
  assert.equal(changes[1].data.inserted[0].content[0].text, 'edited');
  assert.equal(changes[1].data.removedCount, 1);
  assert.equal(changes[2].data.outcome, 'canceled');
  assert.equal(changes[2].data.removedCount, 1);
});

test('projects native settings, titles and input correlation IDs', () => {
  const { projection, records } = fixture();
  projection.accept(event(1, 'session_created', { mode: 'build', planEnabled: true }));
  projection.accept(event(2, 'session_mode_changed', { mode: 'yolo', planEnabled: false }));
  projection.accept(event(3, 'session_title_updated', { title: '材料实验' }));
  projection.accept(event(4, 'turn_started', { input: '开始', inputId: 'request-id', turnNumber: 1 }));
  assert.deepEqual(
    records.filter((e) => e.type === 'permission/preset').map((e) => e.data.preset),
    ['build', 'yolo'],
  );
  assert.deepEqual(
    records.filter((e) => e.type === 'plan/mode').map((e) => e.data.active),
    [true, false],
  );
  assert.equal(records.find((e) => e.type === 'session/title').data.title, '材料实验');
  assert.equal(records.find((e) => e.type === 'user/message').data.source.rpcId, 'request-id');
});

test('native fork transcript prefix keeps reasoning, tool input/output and continues at the next turn', () => {
  const { projection, records } = fixture();
  const history = [
    { id: 'inherited-user', role: 'user', content: '原始问题' },
    {
      id: 'inherited-agent',
      role: 'agent',
      content: '已计算',
      parts: [
        { type: 'thought', text: '核对单位' },
        { type: 'text', text: '已计算' },
        {
          type: 'tool',
          toolCallId: 'old-tool',
          toolName: 'Read',
          input: { path: 'sample.csv' },
          output: '200000',
          status: 'completed',
        },
      ],
    },
  ];
  projection.acceptInherited(history);
  projection.acceptInherited(history);
  projection.accept(event(1, 'turn_started', { input: '继续', turnNumber: 2 }, 'new-turn'));
  assert.equal(records.filter((e) => e.type === 'user/message').length, 2);
  assert.equal(records.find((e) => e.type === 'tool/call').data.callId, 'old-tool');
  assert.equal(records.find((e) => e.type === 'tool/result').data.message.content[0].text, '200000');
  assert(
    records
      .find((e) => e.type === 'assistant/message')
      .data.message.content.some((block) => block.type === 'reasoning'),
  );
  assert.deepEqual(
    records.filter((e) => e.type === 'turn/start').map((e) => e.data.turn),
    [1, 2],
  );
});

test('rebuilds the same multi-turn conversation from durable kernel events', () => {
  const raw = [
    event(1, 'turn_started', { turnNumber: 1, input: '样品 A' }),
    event(2, 'model_request', { providerId: 'actual-provider', modelId: 'actual-model' }),
    event(3, 'model_complete', { content: '已记录', usage: { inputTokens: 5, outputTokens: 2 } }),
    event(4, 'turn_complete', { resultType: 'success' }),
    event(5, 'turn_started', { turnNumber: 2, input: '继续分析' }, 'turn-2'),
    event(6, 'model_complete', { content: '样品 A 的结果' }, 'turn-2'),
    event(7, 'turn_complete', { resultType: 'success' }, 'turn-2'),
  ];
  const live = fixture(),
    replay = fixture();
  raw.forEach((e) => live.projection.accept(e));
  raw.forEach((e) => replay.projection.accept(e));
  assert.deepEqual(live.records, replay.records);
  assert.equal(live.records.filter((e) => e.type === 'user/message').length, 2);
  assert.deepEqual(
    live.records.filter((e) => e.type === 'turn/end').map((e) => e.data.turn),
    [1, 2],
  );
  assert.equal(
    live.records.find((e) => e.type === 'assistant/message').data.message.source.provider,
    'actual-provider',
  );
});

test('streams actual reasoning and text separately and commits them once', () => {
  const { projection, records, frames } = fixture();
  [
    event(1, 'turn_started', { turnNumber: 1, input: '计算' }),
    event(2, 'model_streaming', { kind: 'reasoning_delta', delta: '检查单位' }),
    event(3, 'model_streaming', { kind: 'text_delta', delta: '结果为 ' }),
    event(4, 'model_streaming', { kind: 'text_delta', delta: '200 GPa' }),
    event(5, 'model_complete', { content: '结果为 200 GPa' }),
    event(6, 'turn_complete', { resultType: 'success' }),
  ].forEach((e) => projection.accept(e));
  const messages = records.filter((e) => e.type === 'assistant/message');
  assert.equal(messages.length, 1);
  assert.deepEqual(messages[0].data.message.content, [
    { type: 'reasoning', text: '检查单位' },
    { type: 'text', text: '结果为 200 GPa' },
  ]);
  assert.deepEqual(
    frames.filter((f) => f.type === 'chunk').map((f) => f.chunk.type),
    ['reasoning-delta', 'text-delta', 'text-delta'],
  );
  assert.equal(frames.at(-1).outcome.kind, 'committed');
});

test('keeps tool identities, input, result and failure visible', () => {
  const { projection, records } = fixture();
  [
    event(1, 'turn_started', { turnNumber: 1, input: '分析' }),
    event(2, 'tool_call_scheduled', {
      toolCallId: 'call-1',
      toolName: 'studyui_analyze',
      input: { column: 'stress' },
    }),
    event(3, 'tool_call_started', { toolCallId: 'call-1', toolName: 'studyui_analyze' }),
    event(4, 'tool_call_result', { toolCallId: 'call-1', result: { content: '200 GPa', success: true } }),
    event(5, 'tool_call_scheduled', {
      toolCallId: 'call-2',
      toolName: 'read_file',
      input: { path: 'missing.csv' },
    }),
    event(6, 'tool_call_error', {
      toolCallId: 'call-2',
      error: { message: 'File not found', code: 'ENOENT' },
    }),
    event(7, 'turn_error', { error: { message: 'Cannot finish', code: 'RUN_FAILED' } }),
  ].forEach((e) => projection.accept(e));
  const calls = records.filter((e) => e.type === 'tool/call');
  assert.equal(calls.length, 2);
  assert.equal(calls[0].data.arguments, '{"column":"stress"}');
  const results = records.filter((e) => e.type === 'tool/result');
  assert.equal(results[0].data.message.toolCallId, 'call-1');
  assert.equal(results[1].data.message.isError, true);
  assert.equal(records.at(-1).data.reason.kind, 'error');
});

test('cancellation preserves the delivered prefix and settles once', () => {
  const { projection, records } = fixture();
  const end = event(4, 'turn_complete', { resultType: 'cancelled' });
  [
    event(1, 'turn_started', { turnNumber: 1, input: '任务' }),
    event(2, 'model_streaming', { kind: 'text_delta', delta: '部分输出' }),
    event(3, 'cancel', {}),
    end,
    end,
  ].forEach((e) => projection.accept(e));
  assert.equal(records.filter((e) => e.type === 'turn/end').length, 1);
  assert.equal(records.find((e) => e.type === 'assistant/message').data.interrupted, true);
  assert.equal(records.at(-1).data.reason.kind, 'aborted');
});

test('does not render auxiliary title generation as assistant answers', () => {
  const { projection, records } = fixture();
  projection.accept(event(1, 'model_complete', { querySource: 'session_title', content: 'A short title' }));
  assert.equal(records.length, 0);
});

test('discards duplicate events and does not generate a successful terminal state from an error', () => {
  const { projection, records } = fixture();
  const start = event(1, 'turn_started', { turnNumber: 1, input: 'x' });
  projection.accept(start);
  projection.accept(start);
  projection.accept(event(2, 'turn_error', { error: { message: 'Offline', code: 'NETWORK' } }));
  projection.accept(event(3, 'turn_complete', { resultType: 'success' }));
  const ends = records.filter((e) => e.type === 'turn/end');
  assert.equal(ends.length, 1);
  assert.equal(ends[0].data.reason.kind, 'error');
});
