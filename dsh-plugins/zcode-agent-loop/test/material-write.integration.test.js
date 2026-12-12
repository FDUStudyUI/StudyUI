import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, readFile, access } from 'node:fs/promises';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createKernelManager } from '../lib/kernel-manager.js';
import { createKernelHandler } from '../lib/host-api.js';

const sourceRoot = fileURLToPath(new URL('../../../materials-quality/src', import.meta.url));

test(
  'real model and Python material write ask once for the exact file; denial writes no file',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST || !process.env.STUDYUI_PYTHON,
    timeout: 120000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-material-write-'));
    const approvals = [];
    let manager,
      sequence = 0,
      deny = false;
    const modelServer = createServer(async (req, res) => {
      let body = '';
      for await (const part of req) body += part;
      const input = JSON.parse(body);
      const message =
        ++sequence % 2 === 1
          ? {
              role: 'assistant',
              content: null,
              tool_calls: [
                {
                  id: `write-${sequence}`,
                  type: 'function',
                  function: {
                    name: 'mcp__studyui__load_demo_dataset',
                    arguments: JSON.stringify({
                      dataset_id: 'ti64_tensile',
                      directory: join(root, deny ? 'denied' : 'allowed'),
                    }),
                  },
                },
              ],
            }
          : { role: 'assistant', content: 'Operation finished' };
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          id: 'fixture',
          model: input.model,
          object: 'chat.completion',
          created: 1,
          choices: [{ index: 0, message, finish_reason: message.tool_calls ? 'tool_calls' : 'stop' }],
          usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 },
        }),
      );
    });
    const host = { manager: null };
    let gatewayHandler;
    const gateway = createServer((req, res) => gatewayHandler(req, res));
    modelServer.listen(0, '127.0.0.1');
    gateway.listen(0, '127.0.0.1');
    await Promise.all([once(modelServer, 'listening'), once(gateway, 'listening')]);
    t.after(async () => {
      await manager?.close();
      for (const server of [modelServer, gateway]) {
        server.closeAllConnections();
        await new Promise((resolve) => server.close(resolve));
      }
      await rm(root, { recursive: true, force: true });
    });
    const model = {
      providerId: 'fixture',
      modelId: 'fixture',
      apiKey: 'fixture-local',
      apiFormat: 'openai-chat-completions',
      baseUrl: `http://127.0.0.1:${modelServer.address().port}/v1`,
    };
    manager = await createKernelManager({
      manifestPath: process.env.STUDYUI_ZCODE_MANIFEST,
      storageRoot: join(root, 'state'),
      models: [model],
      runtimeConfig: { modelStreaming: 'off', toolSearch: { mode: 'off' } },
      env: {
        STUDYUI_KERNEL_URL: `http://127.0.0.1:${gateway.address().port}`,
        STUDYUI_KERNEL_TOKEN: 'test-only-token',
      },
      mcpServers: {
        studyui: {
          type: 'stdio',
          command: process.env.STUDYUI_PYTHON,
          args: ['-m', 'materials_quality.agent.mcp_server'],
          env: { PYTHONPATH: sourceRoot, MPLBACKEND: 'Agg' },
        },
      },
      onPermissionRequest: (request) => {
        approvals.push(request);
        setTimeout(() => {
          void manager.approve('write-test', request.requestId, { decision: deny ? 'deny' : 'allow' });
        }, 100);
      },
    });
    host.manager = manager;
    gatewayHandler = createKernelHandler(
      {
        zcodeKernel: host,
        get(name) {
          return this[name];
        },
        workspaceRegistry: { resolveByPath: async () => ({ id: 'project-fixture' }) },
      },
      'test-only-token',
    );
    await manager.create({ id: 'write-test', cwd: root, mode: 'build', model });
    await (
      await manager.send('write-test', 'Load data')
    ).completion;
    assert.equal(
      approvals.length,
      1,
      JSON.stringify(
        (await manager.readEvents('write-test'))
          .filter((e) => e.type === 'tool_call_result')
          .map((e) => e.payload.result),
      ),
    );
    assert.equal(approvals[0].toolName, 'studyui_file_write');
    assert.match(approvals[0].input.resource.path, /allowed/);
    assert((await readFile(approvals[0].input.resource.path)).length > 100);
    deny = true;
    await (
      await manager.send('write-test', 'Load into the second directory')
    ).completion;
    assert.equal(approvals.length, 2);
    assert.equal(approvals[1].toolName, 'studyui_file_write');
    assert.match(approvals[1].input.resource.path, /denied/);
    await assert.rejects(access(approvals[1].input.resource.path), { code: 'ENOENT' });
    assert.deepEqual(await manager.pendingPermissions('write-test'), []);
  },
);
