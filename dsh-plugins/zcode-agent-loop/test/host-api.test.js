import test from 'node:test';
import assert from 'node:assert/strict';
import { Readable } from 'node:stream';
import { mkdtemp, readFile, mkdir, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createKernelHandler } from '../lib/host-api.js';

function fixture(manager, admitted = false, config = {}) {
  const handler = createKernelHandler(
    {
      zcodeKernel: { manager, config },
      get(name) {
        return this[name];
      },
      workspaceRegistry: { resolveByPath: async () => ({ id: 'shared-workspace' }) },
      connection: { admit: () => (admitted ? { identity: 'browser' } : { rejection: 401 }) },
    },
    'test-token',
  );
  return async (url, { method = 'GET', token, body } = {}) => {
    const request = Readable.from(body ? [Buffer.from(JSON.stringify(body))] : []);
    Object.assign(request, { url, method, headers: token ? { authorization: `Bearer ${token}` } : {} });
    let code, payload;
    await handler(request, {
      writeHead(status) {
        code = status;
      },
      end(text) {
        payload = JSON.parse(text);
      },
    });
    return { code, body: payload };
  };
}

test('only the explicit health endpoint is public', async () => {
  const request = fixture({});
  const health = await request('/studyui/api/health');
  assert.equal(health.code, 200);
  assert.equal(health.body.status, 'ok');
  assert.equal(health.body.engine, 'zcode');
  assert.equal(health.body.services.workspaceRegistry, true);
  for (const path of ['/studyui/kernel/models', '/studyui/kernel/sessions/s/context']) {
    assert.equal((await request(path)).code, 401);
    assert.equal((await request(path, { token: 'wrong' })).code, 401);
  }
});

test('context is resolved from the actual kernel session', async () => {
  const request = fixture({ get: async (id) => ({ id, cwd: '/real/project', mode: 'build' }) });
  const result = await request('/studyui/kernel/sessions/session-1/context', { token: 'test-token' });
  assert.equal(result.body.session_id, 'session-1');
  assert.equal(result.body.cwd, '/real/project');
  assert.equal(result.body.project_id, 'shared-workspace');
  assert.equal(result.body.permission_mode, 'build');
});

test('a browser admission cannot access internal authorization or evaluation', async () => {
  const request = fixture(
    { models: () => [{ providerId: 'deepseek', modelId: 'model', hasApiKey: true }] },
    true,
  );
  assert.equal((await request('/studyui/kernel/models')).code, 200);
  assert.equal((await request('/studyui/kernel/authorize', { method: 'POST', body: {} })).code, 401);
  assert.equal((await request('/studyui/kernel/evaluate', { method: 'POST', body: {} })).code, 401);
});

test('approval retry consumes only its exact resolved request once', async () => {
  let approve,
    calls = 0;
  const request = fixture({
    authorize: async () => {
      calls++;
      await new Promise((resolve) => {
        approve = resolve;
      });
    },
  });
  const body = {
    session_id: 's',
    action: 'file.write',
    resource: { path: '/a', type: 'file' },
    parameters: {},
  };
  const send = (value) =>
    request('/studyui/kernel/authorize', { method: 'POST', token: 'test-token', body: value });
  assert.equal((await send(body)).body.decision, 'approval_required');
  assert.equal((await send(body)).body.decision, 'approval_required');
  assert.equal(calls, 1);
  approve();
  assert.equal((await send({ ...body, resource: { type: 'file', path: '/a' } })).body.decision, 'allow');
  assert.equal((await send(body)).body.decision, 'approval_required');
  assert.equal(calls, 2);
  approve();
});

test('native denial remains denial and is never converted into success', async () => {
  const request = fixture({
    authorize: async () => {
      throw new Error('Native permission denied');
    },
  });
  const result = await request('/studyui/kernel/authorize', {
    method: 'POST',
    token: 'test-token',
    body: { session_id: 's', action: 'file.write' },
  });
  assert.equal(result.body.decision, 'deny');
  assert.match(result.body.reason, /denied/);
});

test('cancelling one authorization aborts only its own native request and checks session ownership', async () => {
  const signals = [];
  const request = fixture({
    authorize: async (_id, _body, { signal }) => {
      signals.push(signal);
      await new Promise((_, reject) =>
        signal.addEventListener('abort', () => reject(signal.reason), { once: true }),
      );
    },
  });
  const send = (body) => request('/studyui/kernel/authorize', { method: 'POST', token: 'test-token', body });
  const first = await send({ session_id: 's', action: 'file.write', resource: { path: '/a' } });
  await send({ session_id: 's', action: 'file.write', resource: { path: '/b' } });
  const cancel = { cancel: true, approval_id: first.body.approval_id, session_id: 'other' };
  assert.equal((await send(cancel)).code, 404);
  assert.equal(signals[0].aborted, false);
  assert.deepEqual((await send({ ...cancel, session_id: 's' })).body, { cancelled: true });
  assert.equal(signals[0].aborted, true);
  assert.equal(signals[1].aborted, false);
  assert.equal((await send({ ...cancel, session_id: 's' })).code, 404);
});

test('model save preserves blank secrets and keeps the runtime unchanged if persistence fails', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'studyui-models-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const original = {
    providerId: 'test',
    modelId: 'a',
    apiKey: 'private-test-key',
    baseUrl: 'http://localhost:1234',
  };
  let registered = [original];
  const config = { models: registered, modelsConfigPath: join(root, 'models.json') };
  const request = fixture(
    {
      configureModels: async (models) => {
        registered = models;
      },
    },
    true,
    config,
  );
  const saved = await request('/studyui/kernel/models', {
    method: 'PUT',
    body: { models: [{ ...original, apiKey: '', name: 'Renamed' }] },
  });
  assert.equal(saved.code, 200);
  assert.equal(registered[0].apiKey, original.apiKey);
  assert.equal(JSON.parse(await readFile(config.modelsConfigPath, 'utf8')).models[0].name, 'Renamed');
  if (process.platform !== 'win32') assert.equal((await stat(config.modelsConfigPath)).mode & 0o777, 0o600);
  const previous = registered;
  config.modelsConfigPath = join(root, 'directory');
  await mkdir(config.modelsConfigPath);
  const failed = await request('/studyui/kernel/models', {
    method: 'PUT',
    body: { models: [{ ...original, name: 'Must not apply' }] },
  });
  assert.notEqual(failed.code, 200);
  assert.deepEqual(registered, previous);
  assert.deepEqual(config.models, previous);
});
