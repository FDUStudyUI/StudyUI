import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createKernelUiPersistence } from '../lib/ui-persistence.js';

const source = [
  {
    id: 'start',
    sessionId: 'a',
    turnId: 'turn-1',
    sequenceNumber: 1,
    timestamp: new Date(100),
    type: 'turn_started',
    payload: { input: '材料复核', turnNumber: 1 },
  },
  {
    id: 'answer',
    sessionId: 'a',
    turnId: 'turn-1',
    sequenceNumber: 2,
    timestamp: new Date(200),
    type: 'assistant_message',
    payload: { content: '完成' },
  },
  {
    id: 'done',
    sessionId: 'a',
    turnId: 'turn-1',
    sequenceNumber: 3,
    timestamp: new Date(300),
    type: 'turn_complete',
    payload: { resultType: 'success' },
  },
];
function fixture() {
  const manager = {
    async get(id) {
      if (id !== 'a') throw Object.assign(new Error('missing'), { code: 'SESSION_NOT_FOUND' });
      return {
        id,
        cwd: '/workspace',
        title: '材料',
        createdAt: 1,
        updatedAt: 2,
        model: { providerId: 'test', modelId: 'model' },
      };
    },
    async list() {
      return [await this.get('a')];
    },
    async readEvents(id, { after = 0, limit = 1000 } = {}) {
      return source.filter((e) => e.sequenceNumber > after).slice(0, limit);
    },
    async latestEventSequence() {
      return source.length;
    },
  };
  const Session = {
    create(id, seed, header) {
      const events = [{ seq: 0, type: 'session/end-seed', data: {}, time: header.createdAt }];
      return {
        header,
        append(type, data, options = {}) {
          const event = { seq: events.length, type, data, time: 999, ...options };
          events.push(event);
          return event;
        },
        eventAt: (seq) => events[seq],
        get seq() {
          return events.length;
        },
      };
    },
  };
  return createKernelUiPersistence({ manager, Session, formatVersion: 4 });
}

test('cold history is projected from native events with stable time, slices and metadata', async () => {
  const persistence = fixture();
  const listed = await persistence.list();
  assert.equal(listed[0].header.cwd, '/workspace');
  assert.equal(listed[0].header.id, 'a');
  const handle = await persistence.open('a', 'read');
  const all = await handle.read();
  assert.equal(all.events.find((e) => e.type === 'session/title').data.title, '材料');
  assert.deepEqual(all.events.find((e) => e.type === 'model/selection').data, {
    provider: 'test',
    model: 'model',
  });
  assert(all.events.some((e) => e.type === 'user/message' && e.data.content[0].text === '材料复核'));
  assert(all.events.some((e) => e.type === 'assistant/message' && e.data.message.content[0].text === '完成'));
  assert.deepEqual((await handle.read()).events, all.events);
  assert.equal(all.events.find((e) => e.type === 'assistant/message').time, 200);
  assert.deepEqual((await handle.read(1, 2)).events, all.events.slice(1, 3));
  assert.equal(all.eventState, 'detached');
  assert.equal(await persistence.stat('missing'), undefined);
  await handle.close();
  await assert.rejects(handle.read(), /closed/);
});

test('UI persistence cannot become a second writer', async () => {
  const persistence = fixture();
  const handle = await persistence.open('a', 'read');
  await assert.rejects(persistence.create({ id: 'new' }), /ZCode/);
  await assert.rejects(persistence.open('a', 'write'), /ZCode/);
  await assert.rejects(handle.append([]), /read/);
  await assert.rejects(handle.flush(), /read/);
  await assert.rejects(handle.read(-1), /offset/);
  await persistence.flush();
  await handle.close();
});
