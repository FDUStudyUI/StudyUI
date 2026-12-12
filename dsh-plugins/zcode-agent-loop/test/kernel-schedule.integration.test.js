import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { test } from 'node:test';
import { loadKernelSdk } from '../lib/kernel-manager.js';
import { createKernelSchedule } from '../lib/kernel-schedule.js';
import { fixtureTiming } from './schedule-timing.test.js';
import { createWireHarness, loadUiModule } from './remote-wire-helpers.js';
import { mountUiSchedule } from '../lib/ui-schedule.js';

const available = !!process.env.STUDYUI_ZCODE_MANIFEST && !!process.env.STUDYUI_UI_MODULE_ROOT;
async function fixture(t, send) {
  const storageRoot = await mkdtemp(join(tmpdir(), 'studyui-native-schedule-'));
  const calls = [],
    sessions = new Map(),
    listeners = new Set(),
    events = [];
  const manager = {
    async get(id) {
      if (!sessions.has(id)) throw Object.assign(new Error('missing'), { code: 'SESSION_NOT_FOUND' });
      return sessions.get(id);
    },
    async create(input) {
      const row = { ...input, id: input.id || `session-${sessions.size + 1}` };
      sessions.set(row.id, row);
      return row;
    },
    events(_id, listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    readEvents: async () => events,
    async send(id, prompt, options) {
      calls.push({ id, prompt, options });
      const admission = send
        ? await send(id, prompt, options)
        : {
            kind: 'started_turn',
            completion: Promise.resolve({
              response: 'ok',
              events: [{ type: 'turn_complete', payload: { resultType: 'success' } }],
            }),
          };
      if (admission.kind === 'started_turn') {
        const event = {
          id: `event-${calls.length}`,
          sessionId: id,
          type: 'turn_started',
          payload: { inputId: options.inputId, messageId: `message-${calls.length}` },
        };
        events.push(event);
        for (const listener of listeners) listener(event);
      }
      return admission;
    },
  };
  const options = {
    sdk: await loadKernelSdk(process.env.STUDYUI_ZCODE_MANIFEST),
    storageRoot,
    cwd: tmpdir(),
    timing: fixtureTiming(),
    manager,
  };
  let host = await createKernelSchedule(options);
  t.after(async () => {
    await host.close();
    await rm(storageRoot, { recursive: true, force: true });
  });
  return {
    get host() {
      return host;
    },
    calls,
    manager,
    async reopen() {
      await host.close();
      host = await createKernelSchedule(options);
      return host;
    },
  };
}
async function waitFor(predicate) {
  for (let n = 0; n < 100; n++) {
    if (await predicate()) return;
    await delay(10);
  }
  throw new Error('Native schedule did not settle');
}

test(
  'schedule browser wire controls preserve one-shot and Cron zones across SQLite restart',
  { skip: !available },
  async (t) => {
    const f = await fixture(t);
    const wire = await createWireHarness(t);
    const protocol = await loadUiModule('@deepseek-ai/dsh-typert-protocol');
    const { default: schema } = await loadUiModule('@deepseek-ai/dsh-schedule/remote');
    wire.ctx.provide('zcodeKernel', { schedule: f.host });
    wire.ctx.provide('agentLoop', { ensureAttached: async () => {} });
    mountUiSchedule(wire.ctx, protocol);
    await new Promise((resolve) => setImmediate(resolve));
    const invoke = async (method, args = {}) => {
      const descriptor = schema.methods[`schedule/${method}`];
      const input = descriptor.input().create().parse(args);
      const result = await wire.invoke('schedule', method, input);
      return descriptor.result.create().parse(result);
    };
    assert.equal((await invoke('deliveryLimits')).newSessionIntervalSeconds, 1);
    const once = await invoke('create', {
      request: {
        title: 'Shanghai once',
        prompt: 'Check data',
        timing: {
          kind: 'rrule',
          rrule: 'DTSTART;TZID=Asia/Shanghai:20300101T192600\nRRULE:FREQ=DAILY;COUNT=1',
        },
      },
    });
    assert.equal(once.scheduledAt, '2030-01-01T11:26:00.000Z');
    assert.equal((await invoke('list', { request: { limit: 50, offset: 0 } })).total, 1);
    assert.equal((await invoke('catalog'))[0].id, once.id);
    assert.equal((await invoke('view', { request: { id: once.id } })).scheduledAt, once.scheduledAt);
    await invoke('history', { request: { id: once.id, limit: 50 } });
    assert.equal((await invoke('run', { request: { id: once.id } })).id, once.id);
    await waitFor(() => f.calls.length === 1);
    await waitFor(async () => !(await f.host.view({ id: once.id })).executionActive);
    assert.equal((await invoke('deleteInactive')).deleted, 0);
    const cron = await invoke('create', {
      request: {
        title: 'Shanghai cron',
        prompt: 'Check data',
        timing: {
          kind: 'cron',
          cron: { expression: '26 19 * * *', time_zone: 'Asia/Shanghai' },
        },
      },
    });
    assert.equal(cron.timeZone, 'Asia/Shanghai');
    await invoke('edit', {
      request: { id: cron.id, action: 'update', patch: { active: false }, expectedUpdatedAt: cron.updatedAt },
    });
    const rebuilt = await f.reopen();
    const restored = await rebuilt.catalog();
    assert.equal(restored.find((row) => row.id === once.id).scheduledAt, once.scheduledAt);
    assert.equal(restored.find((row) => row.id === cron.id).timeZone, 'Asia/Shanghai');
  },
);

test(
  'native SQLite timer dispatches once, persists history and restores the UI rule',
  { skip: !available },
  async (t) => {
    const f = await fixture(t);
    const item = await f.host.create({
      title: '一次检查',
      prompt: '检查材料数据',
      timing: { kind: 'after', after_seconds: 0.05 },
    });
    await delay(70);
    await f.host.tick();
    await waitFor(async () => (await f.host.repo.listRuns(item.id))[0]?.outcome === 'succeeded');
    await f.host.tick();
    assert.equal(f.calls.length, 1);
    assert.equal(f.calls[0].options.automationId, item.id);
    assert.equal((await f.host.view({ id: item.id })).status, 'ended');
    assert.equal((await f.host.history({ id: item.id, limit: 10 })).records.length, 1);
    assert.equal((await f.host.history({ id: item.id })).records[0].messageId, 'message-1');
    await f.reopen();
    assert.equal((await f.host.view({ id: item.id })).kind, 'after');
    assert.equal((await f.host.view({ id: item.id })).target.kind, 'session');
    assert.equal((await f.host.history({ id: item.id })).records[0].messageId, 'message-1');
  },
);

test(
  'native CronList describes custom UI rules truthfully and changing its rule retains the session target',
  { skip: !available },
  async (t) => {
    const f = await fixture(t);
    await f.manager.create({ id: 'specific-session', cwd: tmpdir() });
    const item = await f.host.create({
      title: '秒级任务',
      prompt: 'run',
      timing: { kind: 'every', every_seconds: 90 },
      target: { kind: 'session', sessionId: 'specific-session' },
    });
    const listed = (await f.host.port.list()).find((row) => row.automationId === item.id);
    assert.match(listed.cronExpr, /WebUI rule:.*everySeconds.*90/);
    await f.host.port.update({ id: item.id, cron: '0 * * * *' });
    assert.equal((await f.host.view({ id: item.id })).target.sessionId, 'specific-session');
    assert.equal((await f.host.view({ id: item.id })).kind, 'cron');
    assert.equal(
      (await f.host.port.list()).find((row) => row.automationId === item.id).cronExpr,
      '0 * * * *',
    );
  },
);

test(
  'manual run does not advance scheduled time and increments native count once',
  { skip: !available },
  async (t) => {
    const f = await fixture(t);
    const item = await f.host.create({
      title: '周期分析',
      prompt: 'run',
      timing: { kind: 'every', every_seconds: 600 },
    });
    const before = (await f.host.repo.get(item.id)).nextRunAt;
    await f.host.run({ id: item.id });
    await waitFor(async () => (await f.host.repo.listRuns(item.id))[0]?.outcome === 'succeeded');
    const record = await f.host.repo.get(item.id);
    assert.equal(record.nextRunAt, before);
    assert.equal(record.runCount, 1);
    assert.equal((await f.host.history({ id: item.id })).records.length, 1);
  },
);

test(
  'pause, edit conflict, delete and rejected admissions retain truthful native state',
  { skip: !available },
  async (t) => {
    const f = await fixture(t, () => ({ kind: 'rejected', reason: 'busy' }));
    const item = await f.host.create({
      title: '任务',
      prompt: 'run',
      timing: { kind: 'after', after_seconds: 0.05 },
    });
    const paused = await f.host.edit({ id: item.id, action: 'update', patch: { active: false } });
    assert.equal(paused.status, 'paused');
    assert.equal(
      (
        await f.host.edit({
          id: item.id,
          action: 'update',
          expectedUpdatedAt: '1999-01-01T00:00:00.000Z',
          patch: { title: 'stale' },
        })
      ).code,
      'schedule_conflict',
    );
    await f.host.run({ id: item.id });
    await waitFor(async () => (await f.host.repo.listRuns(item.id))[0]?.outcome === 'failed');
    assert.equal((await f.host.history({ id: item.id })).records.length, 0);
    assert.equal((await f.host.repo.get(item.id)).runCount, 0);
    assert.deepEqual(await f.host.deleteInactive(), { deleted: 1 });
    assert.equal((await f.host.view({ id: item.id })).code, 'schedule_not_found');
  },
);

test(
  'native manual claim prevents duplicate clicks and shutdown aborts the real admission signal',
  { skip: !available },
  async (t) => {
    let aborted = false;
    const f = await fixture(t, (_id, _prompt, { abortSignal }) => ({
      kind: 'started_turn',
      completion: new Promise((resolve, reject) =>
        abortSignal.addEventListener(
          'abort',
          () => {
            aborted = true;
            reject(Object.assign(new Error('cancelled'), { code: 'TURN_CANCELLED' }));
          },
          { once: true },
        ),
      ),
    }));
    const item = await f.host.create({
      title: '长任务',
      prompt: 'run',
      timing: { kind: 'every', every_seconds: 600 },
    });
    await f.host.run({ id: item.id });
    await waitFor(() => f.calls.length === 1);
    assert.equal((await f.host.run({ id: item.id })).code, 'schedule_execution_pending');
    await f.reopen();
    assert.equal(aborted, true);
    assert.equal((await f.host.repo.listRuns(item.id))[0].outcome, 'stopped');
  },
);

test(
  'LLM Cron port uses native AutomationService and binds the owning session',
  { skip: !available },
  async (t) => {
    const f = await fixture(t);
    const session = await f.manager.create({ cwd: tmpdir(), id: 'owner' });
    const item = await f.host.port.create(
      { title: '10分钟后分析', prompt: 'run', delayMinutes: 10 },
      { sessionId: session.id },
    );
    const stored = await f.host.repo.get(item.automationId);
    assert.equal(stored.targetTaskId, session.id);
    assert.equal(stored.recurring, false);
    assert.ok(stored.nextRunAt > Date.now() + 590000);
    assert.equal(await f.host.port.pause({ id: item.automationId }), true);
    assert.equal((await f.host.port.list())[0].lifecycleStatus, 'paused');
    assert.equal(await f.host.port.delete({ id: item.automationId }), true);
  },
);

test('resolved native completion with error result remains failed', { skip: !available }, async (t) => {
  const f = await fixture(t, () => ({
    kind: 'started_turn',
    completion: Promise.resolve({
      events: [{ type: 'turn_complete', payload: { resultType: 'error_max_tool_calls' } }],
    }),
  }));
  const item = await f.host.create({
    title: '限制错误',
    prompt: 'run',
    timing: { kind: 'every', every_seconds: 600 },
  });
  await f.host.run({ id: item.id });
  await waitFor(async () => (await f.host.repo.listRuns(item.id))[0]?.outcome === 'failed');
  assert.match((await f.host.repo.listRuns(item.id))[0].error, /error_max_tool_calls/);
});

test(
  'archiving a session pauses its future tasks and aborts a currently dispatched native run',
  { skip: !available },
  async (t) => {
    let aborted = false;
    const f = await fixture(t, (_id, _prompt, { abortSignal }) => ({
      kind: 'started_turn',
      completion: new Promise((_resolve, reject) =>
        abortSignal.addEventListener(
          'abort',
          () => {
            aborted = true;
            reject(Object.assign(new Error('archived'), { code: 'TURN_CANCELLED' }));
          },
          { once: true },
        ),
      ),
    }));
    await f.manager.create({ id: 'owner', cwd: tmpdir() });
    await f.manager.create({ id: 'other', cwd: tmpdir() });
    const task = await f.host.create({
      title: 'owned',
      prompt: 'run',
      timing: { kind: 'every', every_seconds: 600 },
      target: { kind: 'session', sessionId: 'owner' },
    });
    const other = await f.host.create({
      title: 'other',
      prompt: 'run',
      timing: { kind: 'every', every_seconds: 600 },
      target: { kind: 'session', sessionId: 'other' },
    });
    assert.deepEqual(
      (await f.host.sessionActivity('owner')).map((item) => item.id),
      [task.id],
    );
    await f.host.run({ id: task.id });
    await waitFor(() => f.calls.length === 1);
    await f.host.stopSessionTasks('owner');
    assert.equal(aborted, true);
    assert.equal((await f.host.repo.get(task.id)).lifecycleStatus, 'paused');
    assert.equal((await f.host.repo.get(other.id)).lifecycleStatus, 'active');
    assert.equal((await f.host.repo.listRuns(task.id))[0].outcome, 'stopped');
    assert.deepEqual(await f.host.sessionActivity('owner'), []);
  },
);
