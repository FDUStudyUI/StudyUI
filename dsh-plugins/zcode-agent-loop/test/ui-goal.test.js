import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import {
  createUiGoals,
  goalView,
  goalCommand,
  nativeGoalRecord,
  goalProjectionDefinition,
  mountUiGoals,
  GOAL_RECORD,
} from '../lib/ui-goal.js';

function fixture() {
  let target = null,
    ticks = 1,
    continued = 0;
  const listeners = new Set(),
    published = [],
    errors = [];
  const manager = {
    readTarget: async () => target,
    get: async () => ({ model: { modelId: 'configured' }, status: 'idle', mode: 'build' }),
    async setTarget(inputId, input) {
      assert.equal(inputId, 's');
      target = {
        sessionID: 's',
        targetID: target?.targetID || 'target-1',
        objective: input.objective,
        summaryTitle: null,
        status: input.status,
        tokenBudget: input.tokenBudget ?? null,
        tokensUsed: target?.tokensUsed || 0,
        timeUsedSeconds: 0,
        time: { created: target?.time.created || ticks, updated: ++ticks },
      };
      return target;
    },
    async updateTargetStatus(_id, status) {
      target = { ...target, status, time: { ...target.time, updated: ++ticks } };
      return target;
    },
    async clearTarget() {
      target = null;
      return true;
    },
    events(_id, listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    async continueActiveTarget() {
      continued++;
      for (const listener of listeners) listener({ type: 'turn_started' });
      return null;
    },
  };
  const controls = createUiGoals(manager, {
    publish: (_agent, value) => published.push(value),
    onError: (error) => errors.push(error),
  });
  return {
    manager,
    controls,
    agent: { id: 's' },
    published,
    errors,
    count: () => continued,
    current: () => target,
  };
}

test('goal controls persist native state, reject stale browser edits and keep token budgets distinct from rounds', async () => {
  const f = fixture();
  const created = await f.controls.create(f.agent, { objective: 'Compare samples', tokenBudget: 1000 });
  assert.equal(f.count(), 1);
  assert.equal(created.phase, 'active');
  assert.equal(created.tokenBudget, 1000);
  assert.equal(created.maxGoalRounds, undefined);
  const count = f.published.length;
  await f.controls.get(f.agent);
  await f.controls.get(f.agent);
  assert.equal(
    f.published.length,
    count,
    'reading activation must not append and retrigger projection reads',
  );
  const paused = await f.controls.pause(f.agent, created);
  assert.equal(paused.phase, 'paused');
  await assert.rejects(f.controls.edit(f.agent, created, { objective: 'Stale overwrite' }), {
    code: 'GOAL_STALE_REF',
  });
  const edited = await f.controls.edit(f.agent, paused, { objective: 'Compare three samples' });
  assert.equal(edited.tokenBudget, 1000);
  assert.equal(edited.phase, 'paused');
  const resumed = await f.controls.resume(f.agent, edited);
  assert.equal(f.count(), 2);
  assert.equal(resumed.phase, 'active');
  const complete = await f.controls.complete(f.agent, resumed);
  await assert.rejects(f.controls.resume(f.agent, complete), { code: 'GOAL_ALREADY_COMPLETE' });
  await f.controls.clear(f.agent, complete);
  assert.equal(await f.controls.get(f.agent), undefined);
  await assert.rejects(f.controls.create(f.agent, { objective: 'x', maxGoalRounds: 10 }), {
    code: 'GOAL_INVALID_BUDGET',
  });
});

test('native goal token budget and busy/model failures are visible without creating an unexecutable target', async () => {
  const f = fixture();
  f.manager.get = async () => ({ status: 'idle', mode: 'build' });
  await assert.rejects(f.controls.create(f.agent, { objective: 'x' }), { code: 'GOAL_MODEL_REQUIRED' });
  assert.equal(f.current(), null);
  f.manager.get = async () => ({ status: 'running', model: { modelId: 'm' } });
  await assert.rejects(f.controls.create(f.agent, { objective: 'x' }), { code: 'GOAL_SESSION_BUSY' });
  f.manager.get = async () => ({ status: 'idle', model: { modelId: 'm' } });
  const created = await f.controls.create(f.agent, { objective: 'x', tokenBudget: 5 });
  f.current().tokensUsed = 5;
  await assert.rejects(f.controls.resume(f.agent, created), { code: 'GOAL_BUDGET_LIMITED' });
  const view = goalView({ ...f.current(), status: 'budget_limited' });
  assert.equal(view.phase, 'blocked');
  assert.equal(view.blockedReason.code, 'token-budget');
});

test('goal starts return after native admission and continue observing completion failures', async () => {
  const f = fixture();
  let fail;
  const finish = new Promise((_resolve, reject) => {
    fail = reject;
  });
  const original = f.manager.continueActiveTarget;
  f.manager.continueActiveTarget = async () => {
    await original();
    await finish;
  };
  const created = await f.controls.create(f.agent, { objective: 'Long task' });
  assert.equal(created.phase, 'active');
  fail(new Error('native connection lost'));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(f.errors.length, 1);
  assert.equal(f.errors[0].message, 'native connection lost');
});

test('goal command reports budget changes without pretending a round cap exists', async () => {
  const f = fixture(),
    command = goalCommand(f.controls);
  assert.equal((await command.handler({ agent: f.agent, rawInput: 'Compare materials' })).kind, 'success');
  const budget = await command.handler({ agent: f.agent, rawInput: 'budget 2000' });
  assert.match(budget.text, /0 \/ 2000/);
  assert.equal((await command.handler({ agent: f.agent, rawInput: 'budget invalid' })).kind, 'error');
  const removed = await command.handler({ agent: f.agent, rawInput: 'budget none' });
  assert.match(removed.text, /未设预算/);
});

test(
  'goal service mounts the original seven Remote methods and cold-replays the native target projection',
  {
    skip: !process.env.STUDYUI_UI_MODULE_ROOT,
  },
  async (t) => {
    const require = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
    const load = (name) => import(pathToFileURL(require.resolve(name)).href);
    const [cordis, protocol, { z }, { SessionProjectionRegistry }, sessionModule] = await Promise.all([
      load('@deepseek-ai/cordis'),
      load('@deepseek-ai/dsh-typert-protocol'),
      load('zod'),
      load('@deepseek-ai/dsh-session-projection'),
      load('@deepseek-ai/dsh-session'),
    ]);
    const f = fixture(),
      ctx = new cordis.Context();
    t.after(() => ctx.fiber.dispose());
    ctx.provide('zcodeKernel', { manager: f.manager });
    ctx.provide('agentLoop', { ensureAttached: async () => {} });
    ctx.provide('commands', { register: () => () => {} });
    await ctx.plugin(SessionProjectionRegistry).await();
    await mountUiGoals(ctx, { ...protocol, ...sessionModule, z });
    assert.deepEqual(
      protocol
        .remoteMethods(ctx.goals)
        .map((method) => method.method)
        .sort(),
      ['clear', 'complete', 'create', 'edit', 'get', 'pause', 'resume'],
    );
    const session = sessionModule.Session.create('s'),
      agent = { id: 's', session };
    await ctx.goals.create(agent, { objective: 'Native goal', tokenBudget: 100 });
    const target = f.current();
    assert.equal(ctx.sessionProjections.stateOf(session, 'goal').goal.objective, 'Native goal');
    const definition = goalProjectionDefinition(z);
    const cold = definition.apply(null, {
      type: GOAL_RECORD,
      data: nativeGoalRecord({ type: 'target_changed', payload: { target } }),
    });
    assert.deepEqual(definition.stateSchema.parse(cold), ctx.sessionProjections.stateOf(session, 'goal'));
    assert.equal(definition.apply(cold, { type: GOAL_RECORD, data: { target: null } }), null);
  },
);
