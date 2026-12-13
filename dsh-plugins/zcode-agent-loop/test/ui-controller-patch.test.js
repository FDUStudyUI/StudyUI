import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { join, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { patchController, UI_VERSION } from '../../../scripts/patch_webui_async.mjs';
import { Session } from '@deepseek-ai/dsh-session';

async function patchedController(t) {
  const source = await readFile(
    fileURLToPath(import.meta.resolve('@deepseek-ai/dsh-api-session-controller')),
    'utf8',
  );
  const root = await mkdtemp(join(dirname(fileURLToPath(import.meta.url)), '.controller-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const path = join(root, 'index.mjs');
  await writeFile(path, patchController(source, UI_VERSION) + '\nexport { SessionCommandController };');
  return { Controller: (await import(pathToFileURL(path).href)).SessionCommandController, source };
}

test('pinned controller patch is idempotent and refuses package drift', async (t) => {
  const { source } = await patchedController(t);
  const patched = patchController(source, UI_VERSION);
  assert.equal(patchController(patched, UI_VERSION), patched);
  const previous = patched
    .replace('admission v2', 'admission v1')
    .replace('\n\t\t\t\t\t\tparentSession: request.sessionId,', '');
  assert.equal(patchController(previous, UI_VERSION), patched);
  assert.throws(() => patchController(source, 'next'), /version/);
  assert.throws(
    () => patchController(source.replace('agent.followup(message);', 'changed();'), UI_VERSION),
    /contract/,
  );
});

test('actual WebUI controller rejects asynchronous kernel admission before committing upload receipts', async (t) => {
  const { Controller } = await patchedController(t);
  const session = Session.create('11111111-1111-4111-8111-111111111111');
  const agent = {
    id: session.id,
    session,
    followup: async () => {
      throw new Error('native queue closed');
    },
  };
  let committed = false;
  const context = {
    agents: { get: () => agent },
    attachments: { admitPromptContent: async (content) => content },
    fileUploads: {
      bindPrompt: () => ({
        commit() {
          committed = true;
        },
        [Symbol.dispose]() {},
      }),
    },
  };
  const commands = Object.create(Controller.prototype);
  Object.assign(commands, { ctx: context, promptReceipts: new WeakMap(), resolveAgent: async () => agent });
  await assert.rejects(
    commands.prompt(
      {
        sessionId: session.id,
        requestId: 'browser-1',
        mode: 'queue',
        content: [{ type: 'text', text: '材料分析' }],
      },
      { kind: 'user', rpcId: 'browser-1' },
    ),
    /prompt rejected/,
  );
  assert.equal(committed, false);
  agent.followup = async () => ({ kind: 'started_turn', completion: new Promise(() => {}) });
  assert.deepEqual(
    await commands.prompt(
      {
        sessionId: session.id,
        requestId: 'browser-2',
        mode: 'queue',
        content: [{ type: 'text', text: '材料分析' }],
      },
      { kind: 'user', rpcId: 'browser-2' },
    ),
    { accepted: true },
  );
  assert.equal(committed, true);
});

test('retry and cancel buttons await native admission and cancellation errors', async (t) => {
  const { Controller } = await patchedController(t);
  const session = Session.create('11111111-1111-4111-8111-111111111111');
  const agent = {
    id: session.id,
    session,
    inbox: { nextTurn: [], nextStep: [] },
    runMaintenance: (fn) => fn(),
    followup: async () => {
      throw new Error('continuation rejected');
    },
    cancel: async () => {
      throw new Error('cancellation failed');
    },
  };
  const commands = Object.create(Controller.prototype);
  Object.assign(commands, {
    ctx: { agents: { get: () => agent } },
    promptReceipts: new WeakMap(),
    resolveAgent: async () => agent,
    continuation: { stateOf: () => ({ ending: { kind: 'error' } }) },
  });
  await assert.rejects(
    commands.prompt(
      { sessionId: session.id, requestId: 'retry-1', mode: 'queue', content: [] },
      { kind: 'retry', rpcId: 'retry-1' },
    ),
    /continuation was not accepted/,
  );
  await assert.rejects(commands.cancel({ sessionId: session.id }), /cancellation failed/);
});
