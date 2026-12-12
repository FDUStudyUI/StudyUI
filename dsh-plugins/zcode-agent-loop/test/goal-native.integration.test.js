import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createKernelManager } from '../lib/kernel-manager.js';
import { createUiGoals, goalView, nativeGoalRecord } from '../lib/ui-goal.js';

test(
  'real ZCode goal controls preserve native targets, budgets and event replay across restart',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST,
    timeout: 60000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-goal-'));
    let manager;
    t.after(async () => {
      await manager?.close();
      await rm(root, { recursive: true, force: true });
    });
    const open = () =>
      createKernelManager({
        manifestPath: process.env.STUDYUI_ZCODE_MANIFEST,
        storageRoot: join(root, 'state'),
      });
    manager = await open();
    await manager.create({ id: 'native-goal', cwd: root, mode: 'build' });
    const original = await manager.setTarget('native-goal', {
      objective: 'Check materials',
      status: 'paused',
      tokenBudget: 1200,
    });
    const agent = { id: 'native-goal' },
      controls = createUiGoals(manager);
    const edited = await controls.edit(agent, goalView(original), {
      objective: 'Check three materials',
      tokenBudget: 2400,
    });
    assert.equal(edited.phase, 'paused');
    assert.equal(edited.tokenBudget, 2400);
    await manager.close();
    manager = await open();
    await manager.resume('native-goal');
    const target = await manager.readTarget('native-goal');
    assert.equal(target.objective, 'Check three materials');
    assert.equal(target.tokenBudget, 2400);
    const events = await manager.readEvents('native-goal');
    const last = events.map(nativeGoalRecord).filter(Boolean).at(-1);
    assert.equal(last.target.targetID, target.targetID);
    assert.equal(goalView(last.target).revision, goalView(target).revision);
    assert.equal(last.target.status, target.status);
    assert.equal(last.target.tokenBudget, target.tokenBudget);
    const resumed = createUiGoals(manager);
    const complete = await resumed.complete(agent, goalView(target));
    assert.equal(complete.phase, 'complete');
    await resumed.clear(agent, complete);
    assert.equal(await manager.readTarget('native-goal'), null);
  },
);

test(
  'real goal starts a native model turn and stops at its native token budget',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST,
    timeout: 60000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-goal-run-'));
    const server = createServer(async (req, res) => {
      let raw = '';
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      const base = { id: 'goal-fixture', created: Math.floor(Date.now() / 1000), model: body.model };
      const usage = { prompt_tokens: 20, completion_tokens: 5, total_tokens: 25 };
      if (body.stream) {
        res.writeHead(200, { 'content-type': 'text/event-stream' });
        res.write(
          `data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta: { role: 'assistant', content: 'Goal turn executed.' }, finish_reason: null }] })}\n\n`,
        );
        res.write(
          `data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }], usage })}\n\n`,
        );
        res.end('data: [DONE]\n\n');
      } else {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(
          JSON.stringify({
            ...base,
            object: 'chat.completion',
            choices: [
              { index: 0, message: { role: 'assistant', content: 'Goal fixture' }, finish_reason: 'stop' },
            ],
            usage,
          }),
        );
      }
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    let manager;
    t.after(async () => {
      await manager?.close();
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
      await rm(root, { recursive: true, force: true });
    });
    const model = {
      providerId: 'test',
      modelId: 'goal-fixture',
      apiFormat: 'openai-chat-completions',
      apiKey: 'test-only',
      baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
      contextWindow: 128000,
    };
    manager = await createKernelManager({
      manifestPath: process.env.STUDYUI_ZCODE_MANIFEST,
      storageRoot: join(root, 'state'),
      models: [model],
      env: {
        NO_PROXY: '127.0.0.1,localhost',
        no_proxy: '127.0.0.1,localhost',
        ZCODE_HTTP_PROXY: '',
        HTTP_PROXY: '',
        HTTPS_PROXY: '',
        ALL_PROXY: '',
      },
    });
    await manager.create({ id: 'goal-run', cwd: root, mode: 'build', model });
    const events = [],
      pending = [],
      errors = [];
    manager.events('goal-run', (event) => events.push(event));
    const agent = {
      id: 'goal-run',
      track(operation) {
        const promise = Promise.resolve().then(operation);
        pending.push(promise);
        return promise;
      },
    };
    const controls = createUiGoals(manager, { onError: (error) => errors.push(error) });
    await controls.create(agent, { objective: 'Check one material result', tokenBudget: 1 });
    await Promise.all(pending);
    const target = await manager.readTarget('goal-run');
    assert.equal(target.status, 'budget_limited');
    assert(target.tokensUsed >= 1);
    assert(events.some((event) => event.type === 'turn_started'));
    assert(events.some((event) => event.type === 'model_complete'));
    assert.equal((await controls.get(agent)).phase, 'blocked');
    assert.equal(errors.length, 0);
  },
);
