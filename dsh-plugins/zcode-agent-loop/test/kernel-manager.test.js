import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { createKernelManager } from '../lib/kernel-manager.js';

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'studyui-kernel-manager-'));
  const rows = new Map();
  const calls = [];
  const brokers = [];
  const store = {
    async getSession(id) {
      return rows.get(id) ?? null;
    },
    async listSessions() {
      return [...rows.values()].filter((r) => !r.time.deleted);
    },
    async sessionEntries() {
      return [];
    },
    async softDeleteSession(id) {
      rows.get(id).time.deleted = Date.now();
    },
    close() {
      calls.push(['store.close']);
    },
  };
  const sdk = {
    createManualPermissionBroker({ onRequest }) {
      const broker = {
        onRequest,
        resolvePermission: (id, decision) => {
          calls.push(['approve', id, decision]);
          return id === 'request-1';
        },
        listPendingRequests: () => [],
      };
      brokers.push(broker);
      return broker;
    },
    async createZCodeApp(options) {
      calls.push(['open', options]);
      const id = options.sessionId;
      const app = {
        sessionId: id,
        runtime: {
          async ensureSessionPersistedForExternalActivity() {
            rows.set(id, {
              id,
              directory: options.runtimeConfig.workingDirectory,
              title: 'Untitled',
              time: { created: 1, updated: 2 },
            });
            const event = await options.eventStore.append({
              id: `${id}-created`,
              sessionId: id,
              type: 'session_created',
              timestamp: new Date(),
              payload: {},
              traceId: 'trace',
            });
            await options.eventSink.onSessionEvent(event);
          },
          getProjection: async () => ({ status: 'idle', pendingSteerInputs: [{ pendingInputId: 'q1' }] }),
          getSessionModelSelection: () => ({ providerId: 'test', modelId: 'model' }),
          stopActiveForegroundExecution: async (options) => {
            calls.push(['cancel', options]);
            return { kind: 'stopped' };
          },
          getToolRegistry: () => ({
            get: (name) => (name === 'mcp__studyui__run_material_node' ? { metadata: { name } } : undefined),
          }),
          getToolExecutor: () => ({
            authorizeAppTool: async (call, entry, options) => {
              calls.push(['authorize', call, entry, options]);
              return call.input;
            },
          }),
        },
        async resume() {
          calls.push(['resume', id]);
        },
        async sendInput(input, options) {
          calls.push(['send', input, options]);
          return { kind: 'started_turn', completion: Promise.resolve('done') };
        },
        async setCustomSessionTitle({ title }) {
          rows.get(id).title = title;
        },
        async close() {
          calls.push(['close', id]);
        },
        getMode: () => 'default',
        loadSessionTranscript: async () => ({ messages: [{ role: 'user', content: 'existing' }] }),
        setMode: async (mode) => {
          calls.push(['mode', mode]);
          return mode;
        },
        setModel: async (model) => {
          calls.push(['model', model]);
          return model;
        },
        setThoughtLevel: async (level) => level,
        removeQueueItem: async (...args) => {
          calls.push(['queue.remove', ...args]);
          return true;
        },
        editQueueItem: async (...args) => {
          calls.push(['queue.edit', ...args]);
          return { kind: 'edited' };
        },
        reorderQueueItem: async (...args) => {
          calls.push(['queue.reorder', ...args]);
          return true;
        },
        setQueueAutoDrain: async (...args) => {
          calls.push(['queue.drain', ...args]);
        },
        steerTurn: async (...args) => {
          calls.push(['steer', ...args]);
          return { accepted: true };
        },
      };
      return app;
    },
  };
  return { root, calls, store, sdk, rows, brokers };
}

test('child attachment previews use the persisted child part and parent reader without opening a second runtime', async (t) => {
  const f = fixture(t),
    original = f.sdk.createZCodeApp;
  f.sdk.createZCodeApp = async (options) => ({
    ...(await original(options)),
    readSubagentTranscript: async (child) => {
      assert.equal(child, 'child');
    },
    readPromptAttachment: async (input) => {
      f.calls.push(['readAttachment', options.sessionId, input]);
      return { bytes: new Uint8Array([1, 2]), mediaType: input.mime };
    },
  });
  f.store.messageWithParts = async (input) =>
    input.messageID === 'message'
      ? {
          parts: [
            {
              type: 'file',
              url: '/source/changed.png',
              mime: 'image/png',
              metadata: { artifactUri: 'zcode-artifact://immutable-child-image' },
            },
          ],
        }
      : undefined;
  const manager = await createKernelManager({
    sdk: f.sdk,
    sessionStore: f.store,
    storageRoot: f.root,
    providerRegistry: {},
  });
  t.after(async () => {
    await manager.close();
    rmSync(f.root, { recursive: true, force: true });
  });
  await manager.create({ id: 'parent', cwd: f.root });
  f.rows.set('child', {
    id: 'child',
    parentID: 'parent',
    taskType: 'subagent_child',
    directory: f.root,
    time: { created: 1, updated: 2 },
  });
  await manager.readPromptAttachment('child', {
    messageId: 'message',
    attachmentIndex: 0,
    ref: '/untrusted-input.png',
    mime: 'image/jpeg',
    maxBytes: 200,
  });
  assert.deepEqual(
    f.calls.find((call) => call[0] === 'readAttachment'),
    [
      'readAttachment',
      'parent',
      { ref: 'zcode-artifact://immutable-child-image', mime: 'image/png', maxBytes: 200 },
    ],
  );
  assert.deepEqual(
    f.calls.filter((call) => call[0] === 'open').map((call) => call[1].sessionId),
    ['parent'],
  );
  await assert.rejects(
    manager.readPromptAttachment('child', { messageId: 'missing', attachmentIndex: 0 }),
    /no persisted/,
  );
});

test('runtime settings apply to future native apps without changing an active app', async (t) => {
  const f = fixture(t);
  const manager = await createKernelManager({
    sdk: f.sdk,
    sessionStore: f.store,
    storageRoot: f.root,
    providerRegistry: {},
    runtimeConfig: { maxTurns: 8, subagents: { enabled: true } },
  });
  t.after(async () => {
    await manager.close();
    rmSync(f.root, { recursive: true, force: true });
  });
  await manager.create({ id: 'old', cwd: f.root });
  const result = manager.configureRuntime({
    maxTurns: 12,
    bashTimeoutPolicy: { defaultTimeoutMs: 5000, maxTimeoutMs: 10000 },
  });
  assert.deepEqual(result.activeSessionIds, ['old']);
  await manager.create({ id: 'new', cwd: f.root });
  const opened = f.calls.filter((call) => call[0] === 'open').map((call) => call[1].runtimeConfig);
  assert.equal(opened[0].maxTurns, 8);
  assert.equal(opened[1].maxTurns, 12);
  assert.equal(opened[1].subagents.enabled, true);
  assert.equal(opened[1].bashTimeoutPolicy.maxTimeoutMs, 10000);
  const copy = manager.runtimeConfig();
  copy.subagents.enabled = false;
  assert.equal(manager.runtimeConfig().subagents.enabled, true);
});

test('one kernel app per session, real event journal and native metadata', async (t) => {
  const f = fixture(t);
  const manager = await createKernelManager({
    sdk: f.sdk,
    sessionStore: f.store,
    storageRoot: f.root,
    providerRegistry: {},
  });
  t.after(async () => {
    await manager.close();
    rmSync(f.root, { recursive: true, force: true });
  });
  const seen = [];
  manager.events('a', (event) => seen.push(event));
  await manager.create({ id: 'a', cwd: f.root, title: '材料分析' });
  await Promise.all([manager.resume('a'), manager.resume('a')]);
  assert.equal(f.calls.filter((c) => c[0] === 'open').length, 1);
  assert.equal((await manager.get('a')).title, '材料分析');
  assert.equal((await manager.get('a')).cwd, f.root);
  assert.equal((await manager.list()).length, 1);
  assert.equal((await manager.readEvents('a'))[0].type, 'session_created');
  assert.equal(seen.length, 1);
  assert.deepEqual(await manager.history('a'), { messages: [{ role: 'user', content: 'existing' }] });
  await assert.rejects(manager.create({ id: 'a', cwd: f.root }), /already exists/);
});

test('admission, permissions, cancellation and queue are delegated to core', async (t) => {
  const f = fixture(t);
  const manager = await createKernelManager({
    sdk: f.sdk,
    sessionStore: f.store,
    storageRoot: f.root,
    providerRegistry: {},
  });
  t.after(async () => {
    await manager.close();
    rmSync(f.root, { recursive: true, force: true });
  });
  await manager.create({ id: 'a', cwd: f.root });
  const admission = await manager.send('a', '输入', { queueDelivery: 'queue' });
  assert.equal(await admission.completion, 'done');
  assert.deepEqual(
    f.calls.find((c) => c[0] === 'send'),
    ['send', '输入', { queueDelivery: 'queue' }],
  );
  assert.equal((await manager.cancel('a')).kind, 'stopped');
  assert.equal(await manager.approve('a', 'request-1', { decision: 'deny' }), true);
  await assert.rejects(manager.approve('a', 'request-1', { decision: 'maybe' }), /decision/);
  assert.equal(await manager.approve('a', 'missing', { decision: 'allow' }), false);
  assert.deepEqual(await manager.queue('a'), [{ pendingInputId: 'q1' }]);
  await manager.removeQueueItem('a', 'q1');
  await manager.editQueueItem('a', 'q1', '新任务');
  await manager.reorderQueueItem('a', 'q1', null);
  await manager.setQueueAutoDrain('a', false);
  assert(f.calls.some((c) => c[0] === 'queue.remove'));
  await manager.rename('a', 'new title');
  await manager.delete('a');
  assert.equal((await manager.list()).length, 0);
  await assert.rejects(manager.resume('a'), /not found/);
  // Native transcript/event retention is unaffected by a normal soft-delete.
  assert.equal((await manager.readEvents('a')).length, 1);
});

test('cold resume uses persisted cwd and does not override persisted mode or model', async (t) => {
  const f = fixture(t);
  f.rows.set('old', { id: 'old', directory: f.root, title: 'saved', time: { created: 10, updated: 11 } });
  const manager = await createKernelManager({
    sdk: f.sdk,
    sessionStore: f.store,
    storageRoot: f.root,
    providerRegistry: {},
  });
  t.after(async () => {
    await manager.close();
    rmSync(f.root, { recursive: true, force: true });
  });
  await Promise.all([manager.resume('old'), manager.resume('old')]);
  const options = f.calls.find((c) => c[0] === 'open')[1];
  assert.equal(options.resume, true);
  assert.equal(options.runtimeConfig.workingDirectory, f.root);
  assert.equal(options.runtimeConfig.mode, undefined);
  assert.equal(options.runtimeConfig.modelSelection, undefined);
  assert.equal(f.calls.filter((c) => c[0] === 'resume').length, 1);
  await manager.close();
  await assert.rejects(manager.send('old', 'later'), /closed/);
});

test('application authorization uses the native executor and stdio MCP receives the session identity', async (t) => {
  const f = fixture(t);
  const manager = await createKernelManager({
    sdk: f.sdk,
    sessionStore: f.store,
    storageRoot: f.root,
    providerRegistry: {},
    env: { STUDYUI_KERNEL_URL: 'http://localhost:4567', STUDYUI_KERNEL_TOKEN: 'fixture-only' },
    mcpServers: { materials: { type: 'stdio', command: 'python3', env: { EXISTING: 'yes' } } },
  });
  t.after(async () => {
    await manager.close();
    rmSync(f.root, { recursive: true, force: true });
  });
  await manager.create({ id: 'a', cwd: f.root });
  const config = f.calls.find((c) => c[0] === 'open')[1].runtimeConfig.mcp.servers.materials;
  assert.equal(config.env.STUDYUI_KERNEL_SESSION_ID, 'a');
  assert.equal(config.env.STUDYUI_KERNEL_URL, 'http://localhost:4567');
  assert.equal(config.env.EXISTING, 'yes');
  await manager.authorize('a', {
    action: 'file.write',
    resource: { path: '/data/results.csv' },
    parameters: {},
  });
  const authorization = f.calls.find((c) => c[0] === 'authorize');
  assert.equal(authorization[2].metadata.name, 'studyui_file_write');
  assert.equal(authorization[2].metadata.needsApproval, true);
  await manager.authorize('a', {
    tool_name: 'mcp__studyui__run_material_node',
    parameters: { node_id: 'a' },
  });
  await assert.rejects(manager.authorize('a', { action: 'invented' }), /Unknown application operation/);
  await assert.rejects(manager.authorize('a', { tool_name: 'missing' }), /Unknown kernel tool/);
});
