import assert from 'node:assert/strict';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Readable } from 'node:stream';
import { test } from 'node:test';
import {
  validateRuntimeSettings,
  nativeRuntimeSettings,
  createRuntimeSettings,
  runtimeSettingsHandler,
} from '../lib/ui-runtime-settings.js';

test('execution form maps actual native units and rejects invalid boundaries', () => {
  const value = validateRuntimeSettings({
    maxTurns: 12,
    toolConcurrency: 3,
    defaultShellTimeoutSeconds: 10,
    maxShellTimeoutSeconds: 40,
    streamingToolExecution: 'readOnly',
    targetCompletionVerification: 'on',
  });
  assert.deepEqual(nativeRuntimeSettings(value), {
    maxTurns: 12,
    toolConcurrency: { maxConcurrency: 3 },
    bashTimeoutPolicy: { defaultTimeoutMs: 10000, maxTimeoutMs: 40000 },
    streamingToolExecution: 'readOnly',
    targetCompletionVerification: { enabled: true },
  });
  assert.throws(() => validateRuntimeSettings({ maxTurns: 0 }), /正整数/);
  assert.throws(
    () => validateRuntimeSettings({ defaultShellTimeoutSeconds: 200, maxShellTimeoutSeconds: 100 }),
    /最大超时/,
  );
  assert.throws(() => validateRuntimeSettings({ unknown: true }), /不支持/);
  assert.equal(nativeRuntimeSettings(validateRuntimeSettings({})).maxTurns, undefined);
});

test('native runtime preferences persist and new apps receive them while active apps stay untouched', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'studyui-runtime-settings-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  let configured = { subagents: { enabled: true }, maxTurns: 8 };
  const manager = {
    runtimeConfig: () => structuredClone(configured),
    configureRuntime(patch) {
      configured = { ...configured, ...patch };
      return { requiresNewSession: true, activeSessionIds: ['active'] };
    },
  };
  const configPath = join(root, 'settings.json');
  const settings = await createRuntimeSettings({ manager, configPath });
  assert.equal(settings.get().settings.maxTurns, 8);
  const result = await settings.save({ maxTurns: 20, toolConcurrency: 2 });
  assert.equal(result.requiresNewSession, true);
  assert.deepEqual(result.activeSessionIds, ['active']);
  assert.equal(configured.subagents.enabled, true);
  assert.equal(configured.toolConcurrency.maxConcurrency, 2);
  assert.equal(JSON.parse(await readFile(configPath, 'utf8')).maxTurns, 20);
  const reopened = await createRuntimeSettings({ manager, configPath });
  assert.equal(reopened.get().settings.maxTurns, 20);
  await reopened.save({ maxTurns: null });
  assert.equal(configured.maxTurns, undefined);
});

test('execution settings endpoint requires host authentication before reads or writes', async () => {
  let saved = false,
    status,
    body;
  const handler = runtimeSettingsHandler(
    { connection: { admit: () => ({ rejection: 'unauthorized' }) } },
    {
      save() {
        saved = true;
      },
      get() {
        throw new Error('must not read');
      },
    },
  );
  const req = Readable.from([Buffer.from('{}')]);
  req.method = 'PUT';
  await handler(req, {
    writeHead(code) {
      status = code;
    },
    end(value) {
      body = JSON.parse(value);
    },
  });
  assert.equal(status, 401);
  assert.equal(saved, false);
  assert.equal(body.error, 'Unauthorized');
});
