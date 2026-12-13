import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { patchController, UI_VERSION } from '../../../scripts/patch_webui_async.mjs';
import { randomUUID } from 'node:crypto';
import { Context, Service } from '@deepseek-ai/cordis';
import { buildForkSeed } from '@deepseek-ai/dsh-session/fork';
import { Session, SessionStore, SESSION_FORMAT_VERSION } from '@deepseek-ai/dsh-session';
import { SessionProjectionRegistry } from '@deepseek-ai/dsh-session-projection';
import { AgentRegistry } from '@deepseek-ai/dsh-agent';
import { LlmRuntime } from '@deepseek-ai/dsh-llm';
import { LocalAttachmentStore } from '@deepseek-ai/dsh-attachment-local';
import { createKernelUiPersistence } from '../lib/ui-persistence.js';
import sharp from 'sharp';
import * as questionsPlugin from '../lib/ui-user-questions.js';
import { createKernelManager } from '../lib/kernel-manager.js';
import { ZcodeUiAgents, KernelDefaultModel, KernelSessionTitle } from '../lib/index.js';
import { createWireHarness, loadUiModule } from './remote-wire-helpers.js';
import { expose } from '../lib/ui-controls.js';

const manifestPath = process.env.STUDYUI_ZCODE_MANIFEST;
const integration = {
  skip: manifestPath ? false : 'Set STUDYUI_ZCODE_MANIFEST for real Cordis/native core acceptance',
  timeout: 120000,
};

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), 'studyui-real-ui-'));
  let reply = (body) => '真实内核回复';
  const server = createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    const text = await reply(body);
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    const tool = typeof text === 'object' && text.tool;
    const delta = tool
      ? {
          tool_calls: [
            {
              index: 0,
              id: 'question-call',
              type: 'function',
              function: { name: tool.name, arguments: JSON.stringify(tool.input) },
            },
          ],
        }
      : { role: 'assistant', content: text };
    for (const [part, finish_reason] of [
      [delta, null],
      [{}, tool ? 'tool_calls' : 'stop'],
    ]) {
      res.write(
        `data: ${JSON.stringify({
          id: 'ui-fixture',
          object: 'chat.completion.chunk',
          created: 1,
          model: body.model,
          choices: [{ index: 0, delta: part, finish_reason }],
        })}\n\n`,
      );
    }
    res.end('data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const requests = [];
  const models = [
    {
      providerId: 'fixture',
      modelId: 'scientist',
      apiKey: 'local-test-only',
      inputFormat: { supportsImage: true },
      baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
      apiFormat: 'openai-chat-completions',
    },
  ];
  const listenerErrors = [];
  const manager = await createKernelManager({
    manifestPath,
    storageRoot: join(root, 'state'),
    models,
    onListenerError: (error) => listenerErrors.push(error),
    env: {
      NO_PROXY: '127.0.0.1,localhost',
      no_proxy: '127.0.0.1,localhost',
      HTTP_PROXY: '',
      HTTPS_PROXY: '',
      ALL_PROXY: '',
      ZCODE_HTTP_PROXY: '',
    },
  });
  const ctx = new Context();
  class KernelHost extends Service {
    constructor(context) {
      super(context, 'zcodeKernel');
      this.manager = manager;
      this.config = { models };
    }
  }
  await ctx.plugin(SessionStore);
  await ctx.plugin(SessionProjectionRegistry);
  await ctx.plugin(AgentRegistry);
  await ctx.plugin(LlmRuntime);
  await ctx.plugin(LocalAttachmentStore, { dshHome: join(root, 'ui-cache') });
  await ctx.plugin(KernelHost);
  await ctx.plugin(KernelDefaultModel);
  await ctx.plugin(ZcodeUiAgents);
  await ctx.plugin(KernelSessionTitle);
  await ctx.plugin(questionsPlugin);
  t.after(async () => {
    try {
      await ctx.fiber.dispose();
      await manager.close();
      assert.deepEqual(listenerErrors, []);
    } finally {
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
      await rm(root, { recursive: true, force: true });
    }
  });
  return {
    ctx,
    manager,
    root,
    requests,
    listenerErrors,
    reply: (fn) => {
      reply = (body) => {
        requests.push(body);
        return fn(body);
      };
    },
  };
}

const prompt = (text) => ({
  id: randomUUID(),
  source: { kind: 'user', rpcId: randomUUID() },
  content: [{ type: 'text', text }],
});

test(
  'real Cordis factory creates, streams, titles, forks and resumes native sessions',
  integration,
  async (t) => {
    const { ctx, manager, root } = await fixture(t);
    let setup = false,
      committed = false;
    const handle = await ctx.agents.create({
      sessionId: randomUUID(),
      meta: { cwd: root },
      setup: async () => {
        setup = true;
        return {
          commit: async () => {
            committed = true;
          },
        };
      },
    });
    const { agent } = handle;
    assert.deepEqual(
      ctx.sessionProjections.snapshot(agent.session, ['modelSelection']).values.modelSelection,
      { lastUsed: null, next: { provider: 'fixture', model: 'scientist', reasoningEffort: 'none' } },
    );
    assert(setup && committed);
    const frames = [];
    ctx.on('agent/assistant-stream', ({ frame }) => frames.push(frame), { global: true });
    const admission = await agent.followup(prompt('分析材料'));
    assert.equal(admission.kind, 'started_turn');
    await agent.whenIdle();
    assert(
      agent.session
        .snapshotEvents()
        .some(
          (e) =>
            e.type === 'assistant/message' && e.data.message.content.some((p) => p.text === '真实内核回复'),
        ),
    );
    assert(frames.some((frame) => frame.type === 'chunk'));
    assert.equal(
      ctx.sessionProjections.snapshot(agent.session, ['modelSelection']).values.modelSelection.next.model,
      'scientist',
    );
    const title = await ctx.sessionTitle.rename(agent.session, '拉伸实验');
    assert.equal(title.title, '拉伸实验');
    assert.equal((await manager.get(agent.id)).title, '拉伸实验');
    const child = await ctx.agents.create({
      sessionId: randomUUID(),
      meta: { cwd: root, parentSession: agent.id },
      seed: agent.session.snapshotEvents(),
    });
    assert(child.agent.session.snapshotEvents().some((e) => e.type === 'assistant/message'));
    const firstId = agent.id;
    await handle.dispose();
    assert.equal(ctx.agents.get(firstId), undefined);
    const restored = await ctx.agentLoop.ensureAttached(firstId);
    assert.equal(restored.session.snapshotEvents().filter((e) => e.type === 'assistant/message').length, 1);
    assert.equal(ctx.sessionTitle.get(restored.session).title, '拉伸实验');
    assert.equal(
      ctx.sessionProjections.snapshot(restored.session, ['modelSelection']).values.modelSelection.next.model,
      'scientist',
    );
    assert.equal(await ctx.agentLoop.ensureAttached(firstId), restored);
    await child.dispose();
  },
);

test(
  'restricted WebUI caller can use factory and titles without private kernel injection',
  integration,
  async (t) => {
    const f = await fixture(t);
    let id;
    const caller = await f.ctx.inject(['agents', 'sessionTitle', 'agentDefaultModel'], async (requestCtx) => {
      const handle = await requestCtx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
      id = handle.agent.id;
      assert.equal(requestCtx.agentDefaultModel.currentSelection().provider, 'fixture');
      await requestCtx.sessionTitle.rename(handle.agent.session, '来自真实调用范围');
    });
    assert.equal((await f.manager.get(id)).title, '来自真实调用范围');
    await caller.dispose();
    assert.equal(f.ctx.agents.get(id), undefined);
  },
);

test(
  'factory setup failure cleans up publication while preserving native session recovery',
  integration,
  async (t) => {
    const { ctx, manager, root } = await fixture(t);
    const id = randomUUID();
    await assert.rejects(
      ctx.agents.create({
        sessionId: id,
        meta: { cwd: root },
        setup: async () => {
          throw new Error('setup failed');
        },
      }),
      /setup failed/,
    );
    assert.equal(ctx.agents.get(id), undefined);
    assert.equal((await manager.get(id)).id, id);
    const recovered = await ctx.agentLoop.ensureAttached(id);
    assert.equal(recovered.id, id);
  },
);

test(
  'real native queue edit and cancel are reflected in the live browser projection',
  integration,
  async (t) => {
    const f = await fixture(t);
    let requestStarted;
    const started = new Promise((resolve) => {
      requestStarted = resolve;
    });
    f.reply(async () => {
      requestStarted();
      return new Promise(() => {});
    });
    const { agent } = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await agent.followup(prompt('first'));
    await started;
    const queued = await agent.followup(prompt('second'));
    assert.equal(queued.kind, 'queued');
    assert.equal(agent.inbox.nextTurn[0].content[0].text, 'second');
    await agent.inbox.replace(queued.pendingInputId, prompt('edited second'));
    assert.equal(agent.inbox.nextTurn[0].content[0].text, 'edited second');
    await agent.inbox.remove(queued.pendingInputId);
    assert.equal(agent.inbox.nextTurn.length, 0);
    await agent.cancel({ kind: 'user' });
    await agent.whenIdle();
    assert.equal(agent.status, 'idle');
    assert.equal(agent.lastError, undefined);
    const changes = agent.session.snapshotEvents().filter((e) => e.type === 'agent/inbox/spliced');
    assert(changes.some((e) => e.data.inserted[0]?.content[0]?.text === 'edited second'));
  },
);

test(
  'uploaded image and CSV reach native input and rebuild browser previews after resume and fork',
  integration,
  async (t) => {
    const f = await fixture(t);
    f.reply(() => '附件已收到');
    const png = await sharp({ create: { width: 8, height: 8, channels: 3, background: '#4080a0' } })
      .png()
      .toBuffer();
    const image = await f.ctx.attachments.saveImage({
      data: png,
      mediaType: 'image/png',
      name: 'microscope.png',
    });
    const file = await f.ctx.attachments.saveFile({
      data: Buffer.from('strain,stress\n0.001,200\n'),
      name: 'tensile.csv',
    });
    const handle = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await handle.agent.followup({
      ...prompt('分析图像和CSV'),
      content: [
        { type: 'text', text: '分析图像和CSV' },
        { type: 'image', attachment: image },
        { type: 'file', attachment: file },
      ],
    });
    await handle.agent.whenIdle();
    assert.equal(handle.agent.lastError, undefined);
    const native = (await f.manager.readEvents(handle.agent.id)).find((e) => e.type === 'turn_started');
    assert.equal(native.payload.attachments.length, 2);
    assert.deepEqual(f.listenerErrors, []);
    const previews = (session) =>
      session.snapshotEvents().find((e) => e.type === 'user/message').data.content;
    assert.equal(previews(handle.agent.session).filter((p) => p.type === 'image').length, 1);
    assert.equal(
      previews(handle.agent.session).find((p) => p.type === 'file').attachment.name,
      'tensile.csv',
    );
    assert(JSON.stringify(f.requests).includes('image_url'));
    await rm(f.ctx.attachments.imageHostPath(image));
    const persistence = createKernelUiPersistence({
      manager: f.manager,
      Session,
      formatVersion: SESSION_FORMAT_VERSION,
      attachmentStore: f.ctx.attachments,
    });
    const cold = await persistence.open(handle.agent.id, 'read');
    const view = (await cold.read()).events.find((e) => e.type === 'user/message').data.content;
    assert.equal(view.find((p) => p.type === 'image').attachment.attachmentId, image.attachmentId);
    const child = await f.ctx.agents.create({
      sessionId: randomUUID(),
      meta: { cwd: f.root, parentSession: handle.agent.id },
      seed: handle.agent.session.snapshotEvents(),
    });
    assert.equal(
      previews(child.agent.session).find((p) => p.type === 'image').attachment.attachmentId,
      image.attachmentId,
    );
    await child.dispose();
    await cold.close();
    await handle.dispose();
  },
);

test('live WebUI approval decisions settle the native permission broker', integration, async (t) => {
  const f = await fixture(t);
  const { agent } = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
  let decision = 'allowed-once';
  const questions = [];
  f.ctx.on(
    'approval/request',
    async (request) => {
      questions.push(request);
      return decision;
    },
    { global: true },
  );
  const request = {
    action: 'file.write',
    resource: { type: 'file', path: join(f.root, 'result.csv') },
    parameters: {},
  };
  assert.equal((await f.manager.authorize(agent.id, request)).allowed, true);
  assert.equal(questions.length, 1);
  assert(questions[0].toolName);
  decision = 'denied';
  await assert.rejects(
    f.manager.authorize(agent.id, {
      ...request,
      resource: { type: 'file', path: join(f.root, 'another.csv') },
    }),
    /denied/i,
  );
  await agent.whenIdle();
  assert.deepEqual(await f.manager.pendingPermissions(agent.id), []);
});

test('cancel closes outstanding WebUI approval and rejects an external operation', integration, async (t) => {
  const f = await fixture(t);
  const { agent } = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
  let shown;
  const visible = new Promise((resolve) => {
    shown = resolve;
  });
  f.ctx.on(
    'approval/request',
    (request) => {
      shown();
      return new Promise((resolve) => {
        request.signal.addEventListener('abort', () => resolve('unavailable'), { once: true });
      });
    },
    { global: true },
  );
  const pending = f.manager.authorize(agent.id, {
    action: 'file.write',
    resource: { type: 'file', path: join(f.root, 'pending.csv') },
  });
  const rejected = assert.rejects(pending, /cancel/i);
  await visible;
  await agent.cancel({ kind: 'user' });
  await rejected;
  await agent.whenIdle();
});

test(
  'native AskUserQuestion uses choices and returns human answers through the native tool result',
  integration,
  async (t) => {
    const f = await fixture(t);
    let requestCount = 0,
      cards = 0,
      permissionCards = 0;
    f.reply(() =>
      ++requestCount === 1
        ? {
            tool: {
              name: 'AskUserQuestion',
              input: {
                questions: [
                  {
                    question: '采用哪种拉伸标准？',
                    header: '标准',
                    multiSelect: false,
                    options: [
                      { label: 'ISO', description: '国际标准' },
                      { label: 'ASTM', description: '美国标准' },
                    ],
                  },
                ],
              },
            },
          }
        : '按 ISO 继续分析',
    );
    f.ctx.on(
      'user-questions/request',
      async (request) => {
        cards++;
        assert.equal(request.questions[0].question, '采用哪种拉伸标准？');
        return { answers: [{ id: request.questions[0].id, selected: ['ISO'] }] };
      },
      { global: true },
    );
    f.ctx.on(
      'approval/request',
      async () => {
        permissionCards++;
        return 'denied';
      },
      { global: true },
    );
    const { agent } = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await agent.followup(prompt('确定拉伸标准'));
    await agent.whenIdle();
    assert.equal(agent.lastError, undefined);
    assert.equal(cards, 1);
    assert.equal(permissionCards, 0);
    const resolved = (await f.manager.readEvents(agent.id)).find((e) => e.type === 'permission_resolved');
    assert.equal(resolved.payload.modifiedInput.answers['采用哪种拉伸标准？'], 'ISO');
    assert(JSON.stringify(f.requests[1]).includes('ISO'));
    const view = f.ctx.sessionProjections.snapshot(agent.session, ['userQuestions']).values.userQuestions;
    assert.equal(view.active.length, 0);
    assert.equal(view.settled[0].answers[0].custom, 'ISO');
  },
);

test(
  'two browser turns retain independent identities and native timestamps after resume',
  integration,
  async (t) => {
    const f = await fixture(t);
    const handle = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await handle.agent.followup(prompt('first'));
    await handle.agent.whenIdle();
    await handle.agent.followup(prompt('second'));
    await handle.agent.whenIdle();
    const native = (await f.manager.readEvents(handle.agent.id)).filter((e) =>
      ['turn_started', 'turn_complete'].includes(e.type),
    );
    assert.deepEqual(
      handle.agent.session
        .snapshotEvents()
        .filter((e) => e.type === 'turn/end')
        .map((e) => e.data.turn),
      [1, 2],
    );
    const id = handle.agent.id;
    await handle.dispose();
    const restored = await f.ctx.agentLoop.ensureAttached(id);
    const turns = restored.session
      .snapshotEvents()
      .filter((e) => ['turn/start', 'turn/end'].includes(e.type));
    assert.deepEqual(
      turns.map((e) => e.data.turn),
      [1, 1, 2, 2],
    );
    assert.deepEqual(
      turns.map((e) => e.time),
      native.map((e) => new Date(e.timestamp).getTime()),
    );
    await restored.followup(prompt('third'));
    await restored.whenIdle();
    assert.deepEqual(
      restored.session
        .snapshotEvents()
        .filter((e) => e.type === 'turn/end')
        .map((e) => e.data.turn),
      [1, 2, 3],
    );
  },
);

test('browser fork cuts the selected completed turn including an inherited turn', integration, async (t) => {
  const f = await fixture(t);
  const parent = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
  for (const text of ['first', 'second']) {
    await parent.agent.followup(prompt(text));
    await parent.agent.whenIdle();
  }
  const forkFirst = async (agent) => {
    const events = agent.session.snapshotEvents();
    const cut = events.find((e) => e.type === 'turn/end' && e.data.turn === 1).seq;
    return f.ctx.agents.create({
      sessionId: randomUUID(),
      meta: { cwd: f.root, parentSession: agent.id },
      seed: buildForkSeed(events, cut),
      inheritedEventCount: cut + 1,
    });
  };
  const child = await forkFirst(parent.agent);
  assert.deepEqual(
    child.agent.session
      .snapshotEvents()
      .filter((e) => e.type === 'user/message')
      .map((e) => e.data.content[0].text),
    ['first'],
  );
  await child.agent.followup(prompt('child continuation'));
  await child.agent.whenIdle();
  const grandchild = await forkFirst(child.agent);
  assert.deepEqual(
    grandchild.agent.session
      .snapshotEvents()
      .filter((e) => e.type === 'user/message')
      .map((e) => e.data.content[0].text),
    ['first'],
  );
  const beforeFirstReply = parent.agent.session.snapshotEvents().find((e) => e.type === 'user/message').seq;
  await assert.rejects(
    f.ctx.agents.create({
      sessionId: randomUUID(),
      meta: { cwd: f.root, parentSession: parent.agent.id },
      seed: buildForkSeed(parent.agent.session.snapshotEvents(), beforeFirstReply),
      inheritedEventCount: beforeFirstReply + 1,
    }),
    /completed turn/,
  );
});

test(
  'browser retry after cancellation delegates an empty continuation to native admission',
  integration,
  async (t) => {
    const f = await fixture(t);
    let reached;
    const request = new Promise((resolve) => {
      reached = resolve;
    });
    f.reply(async () => {
      reached();
      return new Promise(() => {});
    });
    const { agent } = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await agent.followup(prompt('original material question'));
    await request;
    await agent.cancel({ kind: 'user' });
    await agent.whenIdle();
    f.reply(() => 'recovered');
    const retry = await agent.followup({
      id: randomUUID(),
      source: { kind: 'retry', rpcId: randomUUID() },
      content: [],
    });
    assert.equal(retry.kind, 'started_turn');
    await agent.whenIdle();
    assert.equal(agent.lastError, undefined);
    assert(
      agent.session
        .snapshotEvents()
        .some(
          (e) => e.type === 'assistant/message' && e.data.message.content.some((c) => c.text === 'recovered'),
        ),
    );
    assert(JSON.stringify(f.requests.at(-1)).includes('original material question'));
  },
);

test(
  'actual patched WebUI fork command keeps parent identity and uses native history',
  integration,
  async (t) => {
    const f = await fixture(t);
    const parent = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await parent.agent.followup(prompt('history from original'));
    await parent.agent.whenIdle();
    const code = await readFile(
      fileURLToPath(import.meta.resolve('@deepseek-ai/dsh-api-session-controller')),
      'utf8',
    );
    const folder = await mkdtemp(join(dirname(fileURLToPath(import.meta.url)), '.controller-'));
    t.after(() => rm(folder, { recursive: true, force: true }));
    const entry = join(folder, 'index.mjs');
    await writeFile(entry, patchController(code, UI_VERSION) + '\nexport { SessionCommandController };');
    const { SessionCommandController, SessionController } = await import(pathToFileURL(entry).href);
    const commands = Object.create(SessionCommandController.prototype);
    Object.assign(commands, {
      ctx: {
        agents: f.ctx.agents,
        sessionQuery: {
          observeSession: async () => ({
            header: parent.agent.session.header,
            events: parent.agent.session.snapshotEvents(),
            [Symbol.dispose]() {},
          }),
        },
        agentDefaultModel: f.ctx.agentDefaultModel,
      },
      agents: {
        presetForObservation: () => undefined,
        composeAgent: async () => ({}),
        create: (args) => f.ctx.agents.create(args),
      },
      forkWorkspace: async () => undefined,
    });
    let forked;
    if (process.env.STUDYUI_UI_MODULE_ROOT) {
      const wire = await createWireHarness(t, { ctx: f.ctx, agents: (id) => f.ctx.agents.get(id) });
      const { TypertRemoteService, Remote } = await loadUiModule('@deepseek-ai/dsh-typert-protocol');
      class ForkSurface extends TypertRemoteService {
        constructor(context) {
          super(context, 'sessionController', { namespace: 'session' });
          this.commands = commands;
        }
      }
      // Mount the actual patched controller method, not a hand-written endpoint.
      ForkSurface.prototype.fork = SessionController.prototype.fork;
      expose(Remote, ForkSurface, 'fork');
      await f.ctx.plugin(ForkSurface).await();
      const client = (await loadUiModule('@deepseek-ai/dsh-api-session-controller/remote')).TYPERT_REMOTE
        .methods['session/fork'];
      const args = client
        .input({ strict: true })
        .create()
        .parse({ request: { sessionId: parent.agent.id } });
      forked = client.result.create().parse(await wire.invoke('session', 'fork', args));
    } else forked = await commands.fork({ sessionId: parent.agent.id });
    const { sessionId } = forked;
    const child = f.ctx.agents.get(sessionId);
    assert.equal((await f.manager.get(sessionId)).parentSessionId, parent.agent.id);
    assert.equal(
      child.session.snapshotEvents().filter((e) => e.type === 'user/message')[0].data.content[0].text,
      'history from original',
    );
  },
);

test(
  'archival cancels the native turn and queue and blocks new admission until restored',
  integration,
  async (t) => {
    const f = await fixture(t);
    const archived = [];
    class Workspaces extends Service {
      constructor(context) {
        super(context, 'workspaceRegistry');
        this.archivedSessionIds = archived;
      }
    }
    await f.ctx.plugin(Workspaces);
    let reached;
    const request = new Promise((resolve) => {
      reached = resolve;
    });
    f.reply(async () => {
      reached();
      return new Promise(() => {});
    });
    const { agent } = await f.ctx.agents.create({ sessionId: randomUUID(), meta: { cwd: f.root } });
    await agent.followup(prompt('running'));
    await request;
    await agent.followup(prompt('queued'));
    archived.push(agent.id);
    await f.ctx.parallel('workspace/session-archived', { sessionId: agent.id });
    await agent.whenIdle();
    assert.equal((await f.manager.queue(agent.id)).length, 0);
    assert.equal(agent.status, 'idle');
    await assert.rejects(f.manager.send(agent.id, { text: 'must not execute' }), /archived/);
    archived.splice(0);
    f.reply(() => 'restored');
    const result = await agent.followup(prompt('resume after restore'));
    await agent.whenIdle();
    assert.equal(result.kind, 'started_turn');
  },
);
