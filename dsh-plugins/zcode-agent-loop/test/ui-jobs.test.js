import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createUiJobs, jobView, mountJobArchiveAdmission } from '../lib/ui-jobs.js';

test('archive checks native live jobs and requests every cancellation even if one fails', async () => {
  const handlers = new Map(),
    cancelled = [];
  mountJobArchiveAdmission(
    { on: (name, callback) => handlers.set(name, callback) },
    {
      listJobs: async () => [
        { taskId: 'a', status: 'running', command: 'sleep' },
        { taskId: 'b', status: 'running' },
        { taskId: 'done', status: 'completed' },
      ],
      async cancelJob(session, id) {
        cancelled.push([session, id]);
        if (id === 'a') throw new Error('already ended');
        return { cancelled: true };
      },
    },
  );
  const activities = await handlers.get('workspace/session-activity')({ sessionId: 's' }, async () => [
    { kind: 'turn', items: [] },
  ]);
  assert.deepEqual(
    activities.map((item) => item.kind),
    ['job', 'turn'],
  );
  assert.deepEqual(
    activities[0].items.map((item) => item.id),
    ['a', 'b'],
  );
  await assert.rejects(handlers.get('workspace/session-stop')({ sessionId: 's' }), AggregateError);
  assert.deepEqual(cancelled, [
    ['s', 'a'],
    ['s', 'b'],
  ]);
});

test('native cancellation remains stopping until its terminal event', () => {
  assert.equal(
    jobView({ taskId: 'a', status: 'running', cancelRequestedAt: new Date() }, 's').status,
    'stopping',
  );
  assert.equal(jobView({ taskId: 'a', status: 'cancelled' }, 's').status, 'killed');
  assert.equal(jobView({ taskId: 'a', status: 'timed_out' }, 's').status, 'failed');
});

test('kill reports native cancellation request without inventing a completed outcome', async () => {
  const api = createUiJobs({
    listJobs: async () => [{ taskId: 'a', status: 'running' }],
    cancelJob: async () => ({ cancelled: true, status: 'running' }),
  });
  assert.deepEqual(await api.kill({ sessionId: 's', jobId: 'a' }), { outcome: 'requested' });
});

test('follow emits retained UTF8 output and an explicit gap for a truncated prefix', async () => {
  const api = createUiJobs({
    listJobs: async () => [{ taskId: 'a', status: 'completed', outputBytes: 10 }],
    readJob: async () => ({ kind: 'output', output: '最后', truncated: true }),
  });
  const frames = [];
  for await (const frame of api.follow({ sessionId: 's', jobId: 'a', from: 0 })) frames.push(frame);
  assert.equal(frames[1].chunks[0].text, '最后');
  assert.equal(frames[1].chunks[0].gapBefore, true);
  assert.equal(frames[1].next, 10);
  assert.equal(frames[2].job.status, 'completed');
});

test('list observes native changes and cancels its polling wait', async () => {
  let status = 'running';
  const api = createUiJobs({ listJobs: async () => [{ taskId: 'a', status }] }, { pollMs: 1 });
  const controller = new AbortController();
  const stream = api.list({ sessionId: 's' }, controller.signal);
  assert.equal((await stream.next()).value.jobs[0].status, 'running');
  status = 'completed';
  assert.equal((await stream.next()).value.jobs[0].status, 'completed');
  controller.abort();
  assert.equal((await stream.next()).done, true);
});
