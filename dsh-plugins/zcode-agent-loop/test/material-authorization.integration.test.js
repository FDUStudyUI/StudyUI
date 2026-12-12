import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { test } from 'node:test';
import { createKernelManager, loadKernelSdk } from '../lib/kernel-manager.js';
import { materialToolPermission } from '../lib/material-mcp-permissions.js';

const sourceRoot = fileURLToPath(new URL('../../../materials-quality/src', import.meta.url));

test(
  'native confirmation delegation admits material dispatcher while concrete file write still needs approval',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST || !process.env.STUDYUI_PYTHON,
    timeout: 120000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-material-auth-'));
    let manager;
    t.after(async () => {
      await manager?.close();
      await rm(root, { recursive: true, force: true });
    });
    manager = await createKernelManager({
      manifestPath: process.env.STUDYUI_ZCODE_MANIFEST,
      runtimeConfig: { toolSearch: { mode: 'off' } },
      storageRoot: join(root, 'state'),
      mcpServers: {
        studyui: {
          type: 'stdio',
          command: process.env.STUDYUI_PYTHON,
          args: ['-m', 'materials_quality.agent.mcp_server'],
          env: { PYTHONPATH: sourceRoot, MPLBACKEND: 'Agg' },
        },
      },
    });
    await manager.create({ id: 'material-auth', cwd: root, mode: 'build' });
    const connection = await manager.connectMcpServer('material-auth', 'studyui');
    assert.equal(connection.status, 'connected', JSON.stringify(connection));
    // Native MCP handlers are materialized lazily at turn preparation. This checks
    // the real native permission service directly with the same honest metadata.
    manager.registerDynamicTool(
      materialToolPermission({
        metadata: {
          name: 'mcp__studyui__load_demo_dataset',
          readOnly: false,
          destructive: false,
          needsApproval: true,
          riskLevel: 'medium',
          sideEffectScope: 'network',
          mcpPresentation: { serverName: 'studyui', toolName: 'load_demo_dataset' },
        },
        inputSchema: { type: 'object' },
        permission: {
          permission: 'mcp',
          needsApproval: true,
          riskLevel: 'medium',
          sideEffectScope: 'network',
        },
        handler: async () => {
          throw new Error('Authorization test must not execute a replacement handler');
        },
      }),
      { sessionId: 'material-auth' },
    );
    const admission = await manager.authorize('material-auth', {
      tool_name: 'mcp__studyui__load_demo_dataset',
      parameters: { dataset_id: 'ti64_tensile' },
    });
    assert.equal(admission.allowed, true);
    assert.equal((await manager.pendingPermissions('material-auth')).length, 0);
    const write = manager.authorize('material-auth', {
      action: 'file.write',
      resource: { path: join(root, 'demo.csv') },
      parameters: {},
    });
    // Attach the rejection assertion before denying, so no unhandled-rejection interval exists.
    const denied = assert.rejects(write, /denied|reject|permission/i);
    let pending = [];
    for (let index = 0; index < 100 && !pending.length; index++) {
      pending = await manager.pendingPermissions('material-auth');
      if (!pending.length) await delay(20);
    }
    assert.equal(pending.length, 1);
    await manager.approve('material-auth', pending[0].requestId, { decision: 'deny' });
    await denied;
    const controller = new AbortController();
    const cancelled = manager.authorize(
      'material-auth',
      {
        action: 'file.write',
        resource: { path: join(root, 'cancelled.csv') },
        parameters: {},
      },
      { signal: controller.signal },
    );
    const interrupted = assert.rejects(cancelled, /cancel|abort/i);
    for (let index = 0; index < 100; index++) {
      if ((await manager.pendingPermissions('material-auth')).length) break;
      await delay(20);
    }
    assert.equal((await manager.pendingPermissions('material-auth')).length, 1);
    controller.abort(new Error('Authorization request cancelled'));
    await interrupted;
    assert.equal((await manager.pendingPermissions('material-auth')).length, 0);
  },
);

test(
  'a real native model turn reads the real Python MCP catalog without asking for side effects',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST || !process.env.STUDYUI_PYTHON,
    timeout: 120000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-real-material-catalog-'));
    let manager,
      app,
      count = 0;
    const approvals = [];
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
                  id: 'catalog-call',
                  type: 'function',
                  function: { name: 'mcp__studyui__list_material_tasks', arguments: '{}' },
                },
              ],
            }
          : { role: 'assistant', content: '材料任务目录已读取' };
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
    const sdk = await loadKernelSdk(process.env.STUDYUI_ZCODE_MANIFEST);
    const model = {
      providerId: 'fixture',
      modelId: 'fixture',
      apiFormat: 'openai-chat-completions',
      apiKey: 'fixture-local',
      baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
    };
    manager = await createKernelManager({
      sdk: {
        ...sdk,
        createZCodeApp: async (options) => {
          app = await sdk.createZCodeApp(options);
          return app;
        },
      },
      storageRoot: join(root, 'state'),
      models: [model],
      runtimeConfig: { toolSearch: { mode: 'off' }, modelStreaming: 'off' },
      onPermissionRequest: (request) => {
        approvals.push(request);
        queueMicrotask(() => manager.approve('catalog', request.requestId, { decision: 'allow' }));
      },
      mcpServers: {
        studyui: {
          type: 'stdio',
          command: process.env.STUDYUI_PYTHON,
          args: ['-m', 'materials_quality.agent.mcp_server'],
          env: { PYTHONPATH: sourceRoot, MPLBACKEND: 'Agg' },
        },
      },
    });
    await manager.create({ id: 'catalog', cwd: root, model, mode: 'build' });
    const admission = await manager.send('catalog', 'Read material task catalog');
    await admission.completion;
    const entry = app.runtime.getToolRegistry().get('mcp__studyui__list_material_tasks');
    assert(entry, 'Real Python MCP entry must be materialized');
    assert.equal(entry.metadata.readOnly, true, JSON.stringify(entry.metadata));
    assert.equal(
      approvals.length,
      0,
      JSON.stringify(approvals.map((request) => ({ tool: request.toolName, reason: request.reason }))),
    );
    const result = (await manager.readEvents('catalog')).find(
      (event) => event.type === 'tool_call_result' && event.payload.toolCallId === 'catalog-call',
    );
    assert.match(JSON.stringify(result?.payload), /mechanics/);
  },
);
