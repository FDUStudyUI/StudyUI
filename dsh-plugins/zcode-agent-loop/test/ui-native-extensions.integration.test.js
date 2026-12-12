import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Context, Service } from '@deepseek-ai/cordis';
import { Session, SessionStore, appendPluginRecord, SESSION_FORMAT_VERSION } from '@deepseek-ai/dsh-session';
import { SessionProjectionRegistry } from '@deepseek-ai/dsh-session-projection';
import { AgentRegistry } from '@deepseek-ai/dsh-agent';
import * as subagents from '../lib/ui-subagents.js';
import { ZcodeUiTools } from '../lib/ui-dynamic-tools.js';

test('real Cordis child projection, restricted caller and archive events use native task ownership', async (t) => {
  const calls = [],
    ctx = new Context();
  const manager = {
    get: async (id) =>
      id === 'child' ? { id, taskType: 'subagent_child', parentSessionId: 'parent' } : { id },
    readSubagents: async (id) => {
      calls.push(['read', id]);
      return {
        running: [{ childSessionId: 'child', status: 'running', title: '光谱核对', startedAt: 1 }],
        ended: { items: [] },
      };
    },
    readSubagentTranscript: async (parent, child) => {
      calls.push(['transcript', parent, child]);
    },
    sendSubagentMessage: async (parent, child, text) => {
      calls.push(['send', parent, child, text]);
      return { messageId: 'message-native' };
    },
    cancelSubagent: async (parent, child) => {
      calls.push(['cancel', parent, child]);
    },
  };
  class Kernel extends Service {
    constructor(context) {
      super(context, 'zcodeKernel');
      this.manager = manager;
    }
  }
  class Attachments extends Service {
    constructor(context) {
      super(context, 'attachments');
    }
  }
  t.after(() => ctx.fiber.dispose());
  await ctx.plugin(SessionStore);
  await ctx.plugin(SessionProjectionRegistry);
  await ctx.plugin(AgentRegistry);
  await ctx.plugin(Attachments);
  await ctx.plugin(Kernel);
  await ctx.plugin(subagents);
  const session = Session.create('child', undefined, {
    version: SESSION_FORMAT_VERSION,
    id: 'child',
    cwd: '/workspace',
    createdAt: 1,
    isSeeded: false,
    ...subagents.subagentHeader(await manager.get('child')),
  });
  const seq = appendPluginRecord(session, 'plugin:zcode/subagent-identity', { label: '光谱核对' });
  assert.deepEqual(ctx.sessionProjections.snapshot(session, ['subagent']).values.subagent, {
    mode: 'continuable',
    label: '光谱核对',
    seq,
  });
  await ctx.inject(['subagents'], async (caller) => {
    assert.deepEqual(
      await caller.subagents.prompt({
        requestId: 'followup',
        childSessionId: 'child',
        content: [{ type: 'text', text: '检查单位' }],
      }),
      { messageId: 'message-native' },
    );
    await caller.subagents.interruptByUser('child');
  });
  const activity = await ctx.waterfall('workspace/session-activity', { sessionId: 'child' }, () =>
    Promise.resolve([]),
  );
  assert.deepEqual(activity, [{ kind: 'subagent', items: [{ id: 'child', label: '光谱核对' }] }]);
  await ctx.parallel('workspace/session-stop', { sessionId: 'parent' });
  assert(calls.filter((call) => call[0] === 'read').every((call) => call[1] === 'parent'));
  assert.equal(calls.filter((call) => call[0] === 'cancel').length, 2);
});

test('dynamic tools retain native manager and agents across restricted Cordis caller scopes', async (t) => {
  const ctx = new Context(),
    registrations = [];
  let removed = 0;
  const manager = {
    registerDynamicTool: (entry) => {
      registrations.push(entry);
      return () => {
        removed++;
      };
    },
    dynamicToolSchemas: () => registrations.map((entry) => ({ name: entry.metadata.name })),
  };
  class Kernel extends Service {
    constructor(context) {
      super(context, 'zcodeKernel');
      this.manager = manager;
    }
  }
  await ctx.plugin(SessionStore);
  await ctx.plugin(SessionProjectionRegistry);
  await ctx.plugin(AgentRegistry);
  await ctx.plugin(Kernel);
  await ctx.plugin(ZcodeUiTools);
  t.after(() => ctx.fiber.dispose());
  const caller = await ctx.inject(['tools'], async (scope) => {
    scope.tools.register({
      name: 'MaterialCheck',
      description: 'Check a result',
      parameters: { type: 'object' },
      execute: async (args, exec) => ({ value: args.value, attached: Boolean(exec.agent) }),
      output: { render: (args, value) => [{ type: 'text', text: String(value.value) }] },
    });
    assert.deepEqual(scope.tools.schemas(), [{ name: 'MaterialCheck' }]);
  });
  assert.equal(registrations.length, 1);
  const result = await registrations[0].handler(
    { value: 5 },
    {
      sessionId: 'unattached',
      toolCallId: 'call',
      abortSignal: new AbortController().signal,
    },
  );
  assert.equal(result.value.value, 5);
  await caller.dispose();
  assert.equal(removed, 1);
});
