import test from 'node:test';
import assert from 'node:assert/strict';
import { Context } from '@deepseek-ai/cordis';
import { Session } from '@deepseek-ai/dsh-session';
import { KernelUiAgent } from '../lib/ui-agent.js';

async function fixture(t) {
  const ctx = new Context();
  const session = Session.create('11111111-1111-4111-8111-111111111111');
  const record = {
    id: session.id,
    cwd: '/research',
    status: 'idle',
    model: { providerId: 'actual-provider', modelId: 'actual-model' },
  };
  const listeners = new Set(),
    events = [],
    calls = [];
  const manager = {
    get: async () => ({ ...record }),
    queue: async () => [],
    inheritedHistory: async () => [],
    readEvents: async () => events,
    pendingPermissions: async () => [],
    events(_id, listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    cancel: async () => {
      calls.push('cancel');
    },
    clearQueueItems: async () => {
      calls.push('clear');
    },
    setModel: async (_id, model) => {
      record.model = model;
    },
    setThoughtLevel: async () => {},
  };
  const agent = new KernelUiAgent(ctx, manager, session, record);
  await agent.attach();
  t.after(async () => {
    await agent.dispose();
    await ctx.fiber.dispose();
  });
  function emit(type, payload) {
    const event = {
      id: `e${events.length}`,
      sessionId: session.id,
      turnId: 'turn-1',
      sequenceNumber: events.length + 1,
      timestamp: new Date(),
      type,
      payload,
    };
    events.push(event);
    for (const listener of listeners) listener(event);
  }
  return { ctx, agent, session, manager, record, calls, emit };
}

test('actual DSH session receives streamed native events and real provider identity', async (t) => {
  const f = await fixture(t);
  const frames = [];
  f.ctx.on('agent/assistant-stream', ({ frame }) => frames.push(frame), { global: true });
  f.emit('turn_started', { turnNumber: 1, input: '材料分析', inputId: 'browser-request' });
  f.emit('model_request', { providerId: 'actual-provider', modelId: 'actual-model' });
  f.emit('model_streaming', { kind: 'text_delta', delta: '分析结果' });
  f.emit('model_complete', { content: '分析结果' });
  f.emit('turn_complete', { resultType: 'success' });
  await f.agent.whenIdle();
  const log = f.session.snapshotEvents();
  assert.equal(log.find((e) => e.type === 'user/message').data.source.rpcId, 'browser-request');
  assert.equal(
    log.find((e) => e.type === 'assistant/message').data.message.source.provider,
    'actual-provider',
  );
  assert.equal(frames.at(-1).outcome.kind, 'committed');
  assert.equal(typeof frames.at(-1).outcome.seq, 'number');
});

test('prompt admission is delegated once with stable browser request identity', async (t) => {
  const f = await fixture(t);
  f.manager.send = async (id, input, options) => {
    f.calls.push({ id, input, options });
    return { kind: 'started_turn', completion: Promise.resolve({ response: 'ok' }) };
  };
  await f.agent.followup({
    id: 'message-id',
    source: { kind: 'user', rpcId: 'request-id' },
    content: [{ type: 'text', text: 'run' }],
  });
  assert.equal(f.calls.length, 1);
  assert.deepEqual(f.calls[0].input, { text: 'run' });
  assert.equal(f.calls[0].options.inputId, 'request-id');
  assert.equal(f.calls[0].options.queueDelivery, 'queue');
});

test('real Session validates native output cards and preserves their turn membership', async (t) => {
  const f = await fixture(t);
  f.emit('turn_started', { input: 'plot' });
  f.emit('tool_call_scheduled', { toolCallId: 'plot', toolName: 'mcp__studyui__run_workflow', input: {} });
  f.emit('tool_call_result', {
    toolCallId: 'plot',
    result: { success: true, content: JSON.stringify({ artifacts: [{ path: '/research/plot.png' }] }) },
  });
  f.emit('turn_complete', { resultType: 'success' });
  await f.agent.whenIdle();
  const cards = f.session.snapshotEvents().filter((e) => e.type === 'deliverables/presented');
  assert.equal(cards.length, 1);
  assert.equal(cards[0].data.turn, 1);
  assert.equal(cards[0].surfaceOp, undefined);
  assert.deepEqual(cards[0].data.files, [{ path: '/research/plot.png', description: '' }]);
});

test('native cancellation settles admission without a host unhandled rejection', async (t) => {
  const f = await fixture(t);
  f.manager.send = async () => ({
    kind: 'started_turn',
    completion: Promise.reject(Object.assign(new Error('cancelled'), { code: 'TURN_CANCELLED' })),
  });
  await f.agent.followup({ id: 'm', source: { kind: 'user' }, content: [{ type: 'text', text: 'run' }] });
  assert.equal(f.agent.lastError, undefined);
  await f.agent.cancel({ kind: 'user' });
  assert.deepEqual(f.calls, ['clear', 'cancel']);
});

test('missing model fails before admitting or queueing a prompt', async (t) => {
  const f = await fixture(t);
  f.agent.record.model = null;
  assert.throws(() => f.agent.followup({ content: [] }), /模型/);
  assert.equal(f.agent.pending.size, 0);
});

test('admission returns while native completion is still running', async (t) => {
  const f = await fixture(t);
  let finish;
  const completion = new Promise((resolve) => {
    finish = resolve;
  });
  f.manager.send = async () => ({ kind: 'started_turn', completion });
  const accepted = f.agent.followup({ id: 'm', content: [{ type: 'text', text: 'run' }] });
  const result = await Promise.race([
    accepted,
    new Promise((resolve) => setTimeout(() => resolve('late'), 100)),
  ]);
  finish({ response: 'done' });
  assert.notEqual(result, 'late');
  assert.equal(result.kind, 'started_turn');
  await f.agent.whenIdle();
});

test('kernel rejected admission rejects instead of acknowledging the prompt', async (t) => {
  const f = await fixture(t);
  f.manager.send = async () => ({ kind: 'rejected', reason: 'session_busy' });
  await assert.rejects(f.agent.followup({ id: 'm', content: [] }), /session_busy/);
});

test('async queue changes wait for kernel persistence and expose failure', async (t) => {
  const f = await fixture(t);
  f.agent.queueItems = [{ pendingInputId: 'queued', input: 'old' }];
  f.manager.editQueueItem = async () => {
    throw new Error('queue is locked');
  };
  await assert.rejects(
    f.agent.inbox.replace('queued', { content: [{ type: 'text', text: 'new' }] }),
    /locked/,
  );
});

test('native thought selection is exposed to the model picker', async (t) => {
  const f = await fixture(t);
  f.agent.record.model.options = { reasoningLevel: 'high' };
  assert.equal(f.agent.model.current().reasoningEffort, 'high');
});
