import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Readable } from 'node:stream';
import { test } from 'node:test';
import { createMcpControls, createMcpHandler, validateServers } from '../lib/ui-mcp.js';

test('MCP form validates transport fields and preserves separate argv entries', () => {
  const servers = validateServers({
    lab: { type: 'stdio', command: 'python3', args: ['-m', 'server', 'a b'], env: { NAME: 'x' } },
  });
  assert.equal(servers.lab.args[2], 'a b');
  assert.throws(() => validateServers({ lab: { type: 'stdio', command: '' } }));
  assert.throws(() => validateServers({ lab: { type: 'http', url: 'file:///etc/passwd' } }));
  assert.throws(() => validateServers({ lab: { type: 'stdio', command: 'python', args: 'one string' } }));
});

test('saved MCP configuration affects future apps and keeps built-in environment out of user file', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'studyui-mcp-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const configs = [];
  const controls = await createMcpControls({
    manager: {
      configureMcpServers: async (value) => {
        configs.push(value);
        return { requiresNewSession: true, activeSessionIds: ['live'] };
      },
      list: async () => [],
    },
    sdk: {},
    defaults: { studyui: { type: 'stdio', command: 'python', env: { PRIVATE_RUNTIME: 'internal' } } },
    configPath: join(dir, 'servers.json'),
  });
  const result = await controls.save({ lab: { type: 'http', url: 'http://localhost:1234/mcp' } });
  assert.equal(result.requiresNewSession, true);
  assert.equal(configs.at(-1).studyui.env.PRIVATE_RUNTIME, 'internal');
  assert.equal((await readFile(join(dir, 'servers.json'), 'utf8')).includes('PRIVATE_RUNTIME'), false);
  await assert.rejects(controls.save({ studyui: { type: 'stdio', command: 'other' } }));
});

test('probe always closes its native adapter on failed connection', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'studyui-mcp-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  let closed = false;
  const controls = await createMcpControls({
    manager: { configureMcpServers: async () => {} },
    configPath: join(dir, 'servers.json'),
    sdk: {
      createMcpAdapter: () => ({
        connectServer: async () => {
          throw new Error('no connection');
        },
        close: async () => {
          closed = true;
        },
      }),
    },
  });
  await assert.rejects(controls.probe('test', { type: 'stdio', command: 'missing' }), /no connection/);
  assert.equal(closed, true);
});

test('unauthenticated MCP configuration requests never reach native controls', async () => {
  const handler = createMcpHandler(
    { connection: { admit: () => ({ rejection: true }) } },
    { config: () => assert.fail('unauthorized access') },
  );
  const req = Readable.from([]);
  req.method = 'GET';
  req.url = '/studyui/mcp/config';
  let status, data;
  await handler(req, {
    writeHead: (code) => {
      status = code;
    },
    end: (text) => {
      data = JSON.parse(text);
    },
  });
  assert.equal(status, 401);
  assert.equal(data.error, 'Unauthorized');
});
