import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { KernelEventStore } from '../lib/kernel-events.js';

const event = (id, sessionId = 'one') => ({
  id,
  sessionId,
  type: 'assistant_message',
  timestamp: new Date('2026-12-11T00:00:00Z'),
  traceId: 'trace',
  sequenceNumber: 0,
  payload: { content: '材料测试 α' },
});

test('native kernel events survive close and reopen with ordered sequence and Unicode', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'studyui-kernel-events-'));
  const path = join(dir, 'events.sqlite3');
  let store = new KernelEventStore(path);
  try {
    const first = await store.append(event('a'));
    const second = await store.append(event('b'));
    assert.equal(first.sequenceNumber, 1);
    assert.equal(second.sequenceNumber, 2);
    assert.equal((await store.append(event('b'))).sequenceNumber, 2);
    store.close();
    store = new KernelEventStore(path);
    const restored = await store.getEventsAfter('one', 1);
    assert.equal(restored.length, 1);
    assert.equal(restored[0].payload.content, '材料测试 α');
    assert.ok(restored[0].timestamp instanceof Date);
    assert.equal(await store.getLatestSequenceNumber('one'), 2);
  } finally {
    store.close();
    await rm(dir, { recursive: true, force: true });
  }
});

test('session event reads, deletion and sequence numbers stay isolated', async () => {
  const store = new KernelEventStore(':memory:');
  try {
    await store.append(event('a', 'one'));
    await store.append(event('b', 'two'));
    await store.deleteSession('one');
    assert.deepEqual(await store.getEvents('one'), []);
    assert.equal((await store.getEvents('two'))[0].sequenceNumber, 1);
    assert.equal(store.read('two', { after: 0, limit: 1 }).length, 1);
    assert.throws(() => store.read('two', { limit: -1 }), /limit/);
  } finally {
    store.close();
  }
});

test('nested native dates survive duplicate append and cold recovery without converting ISO text', async () => {
  const store = new KernelEventStore(':memory:');
  try {
    const at = new Date('2026-12-11T01:02:03Z');
    const source = {
      ...event('date'),
      type: 'background_task_started',
      payload: {
        startedAt: at,
        nested: [{ endedAt: at }],
        instrumentTimestamp: at.toISOString(),
      },
    };
    await store.append(source);
    const repeated = await store.append(source);
    const saved = (await store.getEvents('one'))[0];
    for (const value of [repeated, saved]) {
      assert.equal(value.payload.startedAt.getTime(), at.getTime());
      assert.equal(value.payload.nested[0].endedAt.getTime(), at.getTime());
      assert.equal(value.payload.instrumentTimestamp, at.toISOString());
    }
  } finally {
    store.close();
  }
});

test('legacy background event dates recover only their known native contract fields', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'studyui-old-events-'));
  const path = join(dir, 'events.sqlite3');
  const { DatabaseSync } = await import('node:sqlite');
  const old = new DatabaseSync(path);
  const source = {
    ...event('legacy'),
    type: 'background_task_completed',
    payload: {
      startedAt: '2026-12-11T01:00:00Z',
      completedAt: '2026-12-11T02:00:00Z',
      content: '2026-12-11T02:00:00Z',
    },
  };
  old.exec(
    'CREATE TABLE kernel_events(session_id TEXT, sequence INTEGER, event_id TEXT, event_json TEXT, PRIMARY KEY(session_id,sequence), UNIQUE(session_id,event_id))',
  );
  old.prepare('INSERT INTO kernel_events VALUES(?,?,?,?)').run('one', 1, 'legacy', JSON.stringify(source));
  old.close();
  const store = new KernelEventStore(path);
  try {
    const restored = (await store.getEvents('one'))[0];
    assert(restored.payload.startedAt instanceof Date);
    assert(restored.payload.completedAt instanceof Date);
    assert.equal(restored.payload.content, '2026-12-11T02:00:00Z');
  } finally {
    store.close();
    await rm(dir, { recursive: true, force: true });
  }
});
