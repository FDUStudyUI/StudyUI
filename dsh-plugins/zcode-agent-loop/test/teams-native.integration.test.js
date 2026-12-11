import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import test from 'node:test';
import { createKernelManager } from '../lib/kernel-manager.js';
import { Context } from '@deepseek-ai/cordis';
import { Session, appendPluginRecord } from '@deepseek-ai/dsh-session';
import { SessionProjectionRegistry } from '@deepseek-ai/dsh-session-projection';
import { remoteMethods } from '@deepseek-ai/dsh-typert-protocol';
import * as teams from '../lib/ui-teams.js';
import { createKernelUiPersistence } from '../lib/ui-persistence.js';

test(
  'native delegation toggle preserves transcript and todos across reopening and cold restore',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST,
    timeout: 120000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-native-teams-'));
    let manager,
      count = 0,
      hold,
      entered;
    const requests = [];
    const todos = [{ content: '复核材料参数', status: 'in_progress', priority: 'high' }];
    const server = createServer(async (req, res) => {
      let raw = '';
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      requests.push(body);
      if (hold) {
        entered();
        await hold;
      }
      const message =
        ++count === 1
          ? {
              role: 'assistant',
              content: null,
              tool_calls: [
                {
                  id: 'todo-write',
                  type: 'function',
                  function: { name: 'TodoWrite', arguments: JSON.stringify({ todos }) },
                },
              ],
            }
          : { role: 'assistant', content: 'NATIVE_TEAM_TEST_OK' };
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          id: 'fixture',
          model: body.model,
          object: 'chat.completion',
          created: 1,
          choices: [{ index: 0, message, finish_reason: message.tool_calls ? 'tool_calls' : 'stop' }],
          usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 },
        }),
      );
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    t.after(async () => {
      await manager?.close();
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
      await rm(root, { recursive: true, force: true });
    });
    const model = {
      providerId: 'fixture',
      modelId: 'fixture',
      apiFormat: 'openai-chat-completions',
      apiKey: 'fixture-local',
      baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
    };
    const config = {
      manifestPath: process.env.STUDYUI_ZCODE_MANIFEST,
      storageRoot: join(root, 'state'),
      models: [model],
      runtimeConfig: { modelStreaming: 'off', toolSearch: { mode: 'off' } },
    };
    manager = await createKernelManager(config);
    await manager.create({ id: 'parent', cwd: root, model, mode: 'build' });
    await (
      await manager.send('parent', 'Set the native task board')
    ).completion;
    assert.deepEqual((await manager.readTeam('parent')).todos, todos);
    const before = await manager.history('parent');
    await manager.setTeamEnabled('parent', false);
    assert.equal((await manager.readTeam('parent')).enabled, false);
    assert.deepEqual(await manager.history('parent'), before);
    await (
      await manager.send('parent', 'A second task without delegation')
    ).completion;
    assert(
      !requests.at(-1).tools.some((tool) => tool.function.name === 'Agent'),
      'disabled native delegation must not offer Agent',
    );
    assert.deepEqual((await manager.readTeam('parent')).todos, todos);
    await manager.close();
    manager = await createKernelManager(config);
    assert.equal((await manager.readTeam('parent')).enabled, false);
    await manager.resume('parent');
    assert.deepEqual((await manager.readTeam('parent')).todos, todos);
    await manager.setTeamEnabled('parent', true);
    await (
      await manager.send('parent', 'Continue with delegation enabled')
    ).completion;
    assert(requests.at(-1).tools.some((tool) => tool.function.name === 'Agent'));
    assert.equal((await manager.history('parent')).filter((message) => message.role === 'user').length, 3);

    const ctx = new Context();
    t.after(() => ctx.fiber.dispose());
    ctx.provide('zcodeKernel', { manager });
    ctx.provide('commands', { register: () => () => {} });
    await ctx.plugin(SessionProjectionRegistry).await();
    await ctx.plugin(teams).await();
    const session = Session.create('parent');
    const agent = { id: 'parent', session, refresh: async () => {} };
    const persistence = createKernelUiPersistence({ manager, Session, appendPluginRecord, formatVersion: 4 });
    const previousRevision = (await persistence.stat('parent')).revision;
    assert.deepEqual(
      remoteMethods(ctx.agentTeams).map((method) => method.method),
      ['setEnabled'],
    );
    await ctx.agentTeams.setEnabled(agent, false);
    assert.notEqual((await persistence.stat('parent')).revision, previousRevision);
    const view = ctx.sessionProjections.stateOf(session, 'agentTeam');
    assert.equal(view.enabled, false);
    assert.equal(view.tasks[0].subject, todos[0].content);
    appendPluginRecord(session, teams.TODO_RECORD, { todos: [{ ...todos[0], status: 'completed' }] });
    assert.equal(ctx.sessionProjections.stateOf(session, 'agentTeam').tasks[0].status, 'completed');

    let release;
    const requested = new Promise((resolve) => {
      entered = resolve;
    });
    hold = new Promise((resolve) => {
      release = resolve;
    });
    const admission = await manager.send('parent', 'Keep this real native turn pending');
    await requested;
    try {
      await assert.rejects(ctx.agentTeams.setEnabled(agent, true), (error) => error.code === 'SESSION_BUSY');
      assert.equal((await manager.readTeam('parent')).enabled, false);
    } finally {
      release();
      hold = undefined;
    }
    await admission.completion;
  },
);
