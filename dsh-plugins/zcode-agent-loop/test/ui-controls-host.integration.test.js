import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { test } from 'node:test';
import { mountUiControls } from '../lib/ui-controls.js';
import { mountUiJobs } from '../lib/ui-jobs.js';
import { mountUiSchedule } from '../lib/ui-schedule.js';
import { contextProjectionDefinitions, CONTEXT_RECORD, nativeContextRecord } from '../lib/ui-context.js';

test(
  'controls mount on real Cordis services and update actual DSH display projections',
  {
    skip: !process.env.STUDYUI_UI_MODULE_ROOT,
  },
  async (t) => {
    const require = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
    const load = (name) => import(pathToFileURL(require.resolve(name)).href);
    const [cordis, protocol, { z }, { SessionProjectionRegistry }, { Session }] = await Promise.all([
      load('@deepseek-ai/cordis'),
      load('@deepseek-ai/dsh-typert-protocol'),
      load('zod'),
      load('@deepseek-ai/dsh-session-projection'),
      load('@deepseek-ai/dsh-session'),
    ]);
    const ctx = new cordis.Context();
    t.after(() => ctx.fiber.dispose());
    const commands = new Map();
    const state = { mode: 'edit', planEnabled: true };
    ctx.provide('zcodeKernel', {
      manager: {
        getControls: async () => ({ ...state }),
        setMode: async (_id, mode) => {
          state.mode = mode;
        },
        setPlanEnabled: async (_id, value) => {
          state.planEnabled = value;
        },
      },
    });
    ctx.provide('commands', {
      register(def) {
        commands.set(def.name, def);
        return () => commands.delete(def.name);
      },
    });
    ctx.provide('agents', { list: () => [] });
    await ctx.plugin(SessionProjectionRegistry).await();
    await mountUiControls(ctx, { ...cordis, ...protocol, z });
    await new Promise((resolve) => setImmediate(resolve));
    assert.deepEqual(
      protocol.remoteMethods(ctx.permissionPresets).map((item) => item.method),
      ['catalog'],
    );
    assert.equal(ctx.permissionPresets.catalog().options.length, 4);
    const session = Session.create('11111111-1111-4111-8111-111111111111');
    const agent = { id: session.id, session };
    await ctx.parallel('agent/created', { agent });
    assert.equal(ctx.sessionProjections.stateOf(session, 'permissions').currentValue, 'edit');
    assert.equal(ctx.sessionProjections.stateOf(session, 'plan').active, true);
    assert.equal((await commands.get('permission').handler({ agent, rawInput: 'build' })).kind, 'success');
    assert.equal(ctx.sessionProjections.stateOf(session, 'permissions').currentValue, 'build');
    assert.equal(ctx.sessionProjections.stateOf(session, 'plan').active, true);
  },
);

test(
  'real host context projections count cache once and update after native compaction',
  {
    skip: !process.env.STUDYUI_UI_MODULE_ROOT,
  },
  async (t) => {
    const require = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
    const load = (name) => import(pathToFileURL(require.resolve(name)).href);
    const [cordis, { z }, { SessionProjectionRegistry }, { Session, appendPluginRecord }] = await Promise.all(
      [
        load('@deepseek-ai/cordis'),
        load('zod'),
        load('@deepseek-ai/dsh-session-projection'),
        load('@deepseek-ai/dsh-session'),
      ],
    );
    const ctx = new cordis.Context();
    t.after(() => ctx.fiber.dispose());
    await ctx.plugin(SessionProjectionRegistry).await();
    for (const definition of contextProjectionDefinitions(z))
      await ctx.sessionProjections.register(definition);
    const session = Session.create('22222222-2222-4222-8222-222222222222');
    appendPluginRecord(
      session,
      CONTEXT_RECORD,
      nativeContextRecord({
        id: 'request1',
        type: 'model_complete',
        payload: {
          contextWindow: 10000,
          usage: {
            inputTokens: 1000,
            cacheReadTokens: 600,
            cacheWriteTokens: 100,
            outputTokens: 200,
            reasoningTokens: 100,
          },
          contextUsageBreakdown: [
            { source: 'system_prompt', chars: 800 },
            { source: 'messages', chars: 1600 },
          ],
        },
      }),
    );
    assert.deepEqual(ctx.sessionProjections.stateOf(session, 'tokenUsage'), {
      uncachedInputTokens: 300,
      cacheReadTokens: 600,
      cacheWriteTokens: 100,
      outputTokens: 200,
    });
    assert.equal(ctx.sessionProjections.stateOf(session, 'contextPressure').pressureTokens, 1000);
    assert.equal(ctx.sessionProjections.stateOf(session, 'contextPressure').projectedTokens, 1200);
    assert.equal(ctx.sessionProjections.stateOf(session, 'contextBreakdown').messageTokens, 400);
    appendPluginRecord(
      session,
      CONTEXT_RECORD,
      nativeContextRecord({
        id: 'compact',
        type: 'compact_completed',
        payload: { status: 'completed', truePostCompactTokenCount: 350 },
      }),
    );
    assert.equal(ctx.sessionProjections.stateOf(session, 'contextPressure').projectedTokens, 350);
    assert.equal(ctx.sessionProjections.stateOf(session, 'tokenUsage').outputTokens, 200);
  },
);

test(
  'jobs and schedule retain the actual WebUI Remote namespaces and methods',
  {
    skip: !process.env.STUDYUI_UI_MODULE_ROOT,
  },
  async (t) => {
    const require = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
    const load = (name) => import(pathToFileURL(require.resolve(name)).href);
    const [cordis, protocol] = await Promise.all([
      load('@deepseek-ai/cordis'),
      load('@deepseek-ai/dsh-typert-protocol'),
    ]);
    const ctx = new cordis.Context();
    t.after(() => ctx.fiber.dispose());
    const rows = [
      { id: 'a', status: 'active' },
      { id: 'b', status: 'paused' },
    ];
    let attached, stopped;
    const schedule = {
      catalog: async () => rows,
      create: async (input) => input,
      start() {},
      sessionActivity: async (id) => (id === 's' ? [{ id: 'schedule-1', label: 'native task' }] : []),
      stopSessionTasks: async (id) => {
        stopped = id;
      },
    };
    ctx.provide('zcodeKernel', { manager: { listJobs: async () => [] }, schedule });
    ctx.provide('agentLoop', {
      ensureAttached: async (id) => {
        attached = id;
        return {};
      },
    });
    mountUiJobs(ctx, protocol);
    mountUiSchedule(ctx, protocol);
    await new Promise((resolve) => setImmediate(resolve));
    assert.deepEqual(
      protocol
        .remoteMethods(ctx.job)
        .map((item) => item.method)
        .sort(),
      ['follow', 'kill', 'list'],
    );
    assert.equal(protocol.remoteMethods(ctx.job).find((item) => item.method === 'list').mode, 'stream');
    assert.equal(protocol.remoteMethods(ctx.job).find((item) => item.method === 'follow').mode, 'stream');
    assert.deepEqual(
      protocol
        .remoteMethods(ctx.schedule)
        .map((item) => item.method)
        .sort(),
      ['catalog', 'create', 'deleteInactive', 'deliveryLimits', 'edit', 'history', 'list', 'run', 'view'],
    );
    assert.equal((await ctx.schedule.list({ active: true })).items[0].id, 'a');
    assert.equal((await ctx.schedule.list({ active: false })).items[0].id, 'b');
    await schedule.prepareSession('s');
    assert.equal(attached, 's');
    const active = await ctx.waterfall('workspace/session-activity', { sessionId: 's' }, async () => []);
    assert.deepEqual(active, [{ kind: 'schedule', items: [{ id: 'schedule-1', label: 'native task' }] }]);
    await ctx.parallel('workspace/session-stop', { sessionId: 's' });
    assert.equal(stopped, 's');
  },
);
