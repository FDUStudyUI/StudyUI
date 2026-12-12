import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { test } from 'node:test';
import { Context, Service } from '@deepseek-ai/cordis';
import { Session, SessionStore, SESSION_FORMAT_VERSION, appendPluginRecord } from '@deepseek-ai/dsh-session';
import { SessionProjectionRegistry } from '@deepseek-ai/dsh-session-projection';
import { AgentRegistry } from '@deepseek-ai/dsh-agent';
import { createKernelManager } from '../lib/kernel-manager.js';
import { catalogView, createSubagentControls, readNativeChildren } from '../lib/ui-subagents.js';
import { createKernelUiPersistence } from '../lib/ui-persistence.js';
import * as subagentUi from '../lib/ui-subagents.js';
import { createChildObservers } from '../lib/ui-subagent-observer.js';

test(
  'native child sessions are visible and accept follow-up through the original parent task owner',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST,
    timeout: 120000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-native-children-'));
    let manager,
      ui,
      observers,
      count = 0;
    const server = createServer(async (req, res) => {
      let raw = '';
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      const message =
        ++count === 1
          ? {
              role: 'assistant',
              content: null,
              tool_calls: [
                {
                  id: 'child-launch',
                  type: 'function',
                  function: {
                    name: 'Agent',
                    arguments: JSON.stringify({
                      description: '材料方法核对',
                      prompt: 'Reply CHILD_RESULT only.',
                      subagent_type: 'general-purpose',
                    }),
                  },
                },
              ],
            }
          : { role: 'assistant', content: 'CHILD_RESULT' };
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
      await observers?.close();
      await ui?.fiber.dispose();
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
    manager = await createKernelManager({
      manifestPath: process.env.STUDYUI_ZCODE_MANIFEST,
      storageRoot: join(root, 'state'),
      models: [model],
      runtimeConfig: {
        modelStreaming: 'off',
        toolSearch: { mode: 'off' },
        subagents: { builtInModelInheritParent: ['general-purpose'] },
      },
    });
    await manager.create({ id: 'parent', cwd: root, model, mode: 'build' });
    await (
      await manager.send('parent', 'Delegate one child task')
    ).completion;
    let children = [];
    for (let index = 0; index < 100; index++) {
      children = await readNativeChildren(manager, 'parent');
      if (
        children.length &&
        children.every((child) => ['success', 'failed', 'cancelled'].includes(child.status))
      )
        break;
      await delay(50);
    }
    assert.equal(children.length, 1);
    const child = children[0];
    assert.equal(child.status, 'success');
    assert.equal(catalogView(children)[0].mode, 'continuable');
    const history = await manager.readSubagentTranscript('parent', child.childSessionId);
    assert.match(JSON.stringify(history), /CHILD_RESULT/);
    const persistence = createKernelUiPersistence({
      manager,
      Session,
      formatVersion: SESSION_FORMAT_VERSION,
      appendPluginRecord,
    });
    const childHandle = await persistence.open(child.childSessionId, 'read');
    assert.equal(childHandle.header.origin, 'subagent');
    assert.equal(childHandle.header.parentSession, 'parent');
    const childEvents = (await childHandle.read()).events;
    assert(
      childEvents.some(
        (event) =>
          event.type === 'plugin:zcode/subagent-identity' && event.seq >= childHandle.inheritedEventCount,
      ),
    );
    assert(
      childEvents.some(
        (event) => event.type === 'assistant/message' && JSON.stringify(event.data).includes('CHILD_RESULT'),
      ),
    );
    await childHandle.close();
    await assert.rejects(manager.readSubagentTranscript('parent', 'foreign'), /belong/);
    ui = new Context();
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
    await ui.plugin(SessionStore);
    await ui.plugin(SessionProjectionRegistry);
    await ui.plugin(AgentRegistry);
    await ui.plugin(Kernel);
    await ui.plugin(Attachments);
    await ui.plugin(subagentUi);
    observers = createChildObservers(ui);
    await observers.watch('parent');
    const display = ui.agents.get(child.childSessionId);
    assert.equal(display.session.header.origin, 'subagent');
    assert.equal(display.status, 'idle');
    const states = [],
      liveMessages = [];
    ui.on(
      'agent/status',
      ({ agent, status }) => {
        if (agent.id === child.childSessionId) states.push(status);
      },
      { global: true },
    );
    ui.on(
      'session/event',
      (session, event) => {
        if (session.id === child.childSessionId && event.type === 'assistant/message')
          liveMessages.push(event);
      },
      { global: true },
    );
    const api = createSubagentControls(manager);
    const receipt = await api.prompt({
      requestId: 'human-followup',
      childSessionId: child.childSessionId,
      content: [{ type: 'text', text: 'Recheck the elastic-modulus method.' }],
    });
    assert.equal(typeof receipt.messageId, 'string');
    assert(receipt.messageId.length > 0);
    for (let index = 0; index < 100 && (!liveMessages.length || display.status !== 'idle'); index++)
      await delay(30);
    assert(liveMessages.some((event) => JSON.stringify(event.data).includes('CHILD_RESULT')));
    assert(states.includes('running'));
    assert.equal(states.at(-1), 'idle');
    const archived = new Set(['parent']);
    const disposeGuard = manager.setAdmissionGuard((id) => {
      if (archived.has(id)) throw new Error('Session is archived');
    });
    await assert.rejects(
      api.prompt({
        requestId: 'archived-parent',
        childSessionId: child.childSessionId,
        content: [{ type: 'text', text: 'must not execute' }],
      }),
      /archived/,
    );
    archived.delete('parent');
    archived.add(child.childSessionId);
    await assert.rejects(
      api.prompt({
        requestId: 'archived-child',
        childSessionId: child.childSessionId,
        content: [{ type: 'text', text: 'must not execute' }],
      }),
      /archived/,
    );
    disposeGuard();
    await api.interruptByUser(child.childSessionId);
  },
);
