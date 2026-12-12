import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  catalogView,
  createSubagentControls,
  readNativeChildren,
  subagentHeader,
} from '../lib/ui-subagents.js';

test('native child catalog paginates ended children and deduplicates running rows', async () => {
  const calls = [];
  const manager = {
    readSubagents: async (id, input) => {
      calls.push(input);
      assert.equal(id, 'parent');
      return {
        running: [{ childSessionId: 'live', title: '光谱', status: 'running', startedAt: 10 }],
        ended: {
          items: [
            { childSessionId: input.endedCursor ? 'done-2' : 'done-1', title: '完成', status: 'success' },
          ],
          ...(input.endedCursor ? {} : { nextCursor: 'next' }),
        },
      };
    },
  };
  const children = await readNativeChildren(manager, 'parent');
  assert.equal(children.length, 3);
  assert.equal(calls.length, 2);
  assert.deepEqual(catalogView(children)[0], {
    id: 'live',
    createdAt: 10,
    mode: 'continuable',
    label: '光谱',
  });
});

test('child controls validate native parent ownership and use native messaging and cancellation', async () => {
  const calls = [];
  const manager = {
    get: async (id) => ({ id, taskType: 'subagent_child', parentSessionId: 'parent' }),
    readSubagentTranscript: async (parent, child) => {
      calls.push(['read', parent, child]);
    },
    sendSubagentMessage: async (parent, child, text, options) => {
      calls.push(['send', parent, child, text, options]);
      return { messageId: 'native-message' };
    },
    cancelSubagent: async (parent, child) => calls.push(['cancel', parent, child]),
  };
  const api = createSubagentControls(manager);
  assert.deepEqual(
    await api.prompt({
      requestId: 'request',
      childSessionId: 'child',
      content: [{ type: 'text', text: '检查峰位' }],
    }),
    { messageId: 'native-message' },
  );
  assert.deepEqual(await api.interruptByUser('child'), { accepted: true });
  assert.deepEqual(
    calls.filter((call) => call[0] === 'cancel'),
    [['cancel', 'parent', 'child']],
  );
  assert.equal(calls.find((call) => call[0] === 'send')[3], '检查峰位');
  manager.readSubagentTranscript = async () => {
    throw new Error('foreign child');
  };
  await assert.rejects(api.interruptByUser('foreign'), /foreign/);
});

test('archive activity reads the parent task owner without opening child runtimes', async () => {
  const ids = [];
  const api = createSubagentControls({
    get: async (id) => (id === 'child' ? { taskType: 'subagent_child', parentSessionId: 'parent' } : { id }),
    readSubagents: async (id) => {
      ids.push(id);
      return {
        running: [{ childSessionId: 'child', status: 'waiting', title: '测试' }],
        ended: { items: [] },
      };
    },
  });
  assert.equal((await api.activity('parent'))[0].parentId, 'parent');
  assert.deepEqual(ids, ['parent']);
  assert.equal((await api.activity('child'))[0].parentId, 'parent');
  assert.deepEqual(ids, ['parent', 'parent']);
  assert.deepEqual(subagentHeader({ parentSessionId: 'fork-parent', taskType: 'fork' }), {});
  assert.equal(subagentHeader({ parentSessionId: 'parent', taskType: 'subagent_child' }).origin, 'subagent');
});
