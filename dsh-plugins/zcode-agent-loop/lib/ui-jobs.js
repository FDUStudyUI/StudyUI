import { setTimeout as delay } from 'node:timers/promises';
import { expose } from './ui-controls.js';

export const name = 'zcode-ui-jobs';
export const inject = ['zcodeKernel'];

const terminal = new Set(['completed', 'failed', 'timed_out', 'cancelled', 'spawn_error', 'lost']);
const timestamp = (value) => (value ? new Date(value).getTime() : undefined);

export function jobView(task, sessionId) {
  const status =
    task.cancelRequestedAt && !terminal.has(task.status)
      ? 'stopping'
      : task.status === 'cancelled'
        ? 'killed'
        : task.status === 'completed'
          ? 'completed'
          : terminal.has(task.status)
            ? 'failed'
            : 'running';
  const total =
    task.outputBytes ?? task.stdoutBytes ?? Buffer.byteLength(task.outputTail ?? task.stdoutTail ?? '');
  const tailBytes = Buffer.byteLength(task.outputTail ?? task.stdoutTail ?? '');
  return {
    id: task.taskId,
    kind: task.taskKind || 'bash',
    label: task.description || task.command || task.toolName || task.taskId,
    owner: sessionId,
    status,
    startedAt: timestamp(task.startedAt) ?? 0,
    ...(task.completedAt ? { finishedAt: timestamp(task.completedAt) } : {}),
    ...(task.blockedReason ? { detail: task.blockedReason } : {}),
    output: {
      total,
      earliest: task.outputTruncated ? Math.max(0, total - tailBytes) : 0,
      ...(task.outputPath ? { spillPaths: [task.outputPath] } : {}),
    },
  };
}

export function createUiJobs(
  manager,
  { pollMs = 250, notFound = (id) => new Error(`Job not found: ${id}`) } = {},
) {
  async function get(sessionId, jobId) {
    const task = (await manager.listJobs(sessionId)).find((item) => item.taskId === jobId);
    if (!task) throw notFound(jobId, sessionId);
    return task;
  }
  async function pause(signal) {
    try {
      await delay(pollMs, undefined, { signal });
      return true;
    } catch (error) {
      if (signal?.aborted) return false;
      throw error;
    }
  }
  return {
    async *list({ sessionId }, signal) {
      let previous;
      while (!signal?.aborted) {
        const jobs = (await manager.listJobs(sessionId)).map((task) => jobView(task, sessionId));
        const signature = JSON.stringify(jobs);
        if (signature !== previous) {
          previous = signature;
          yield { type: 'rows', jobs };
        }
        if (!(await pause(signal))) return;
      }
    },
    async *follow({ sessionId, jobId, from = 0 }, signal) {
      if (!sessionId) throw new TypeError('sessionId is required to read a ZCode job');
      if (!Number.isSafeInteger(from) || from < 0)
        throw new TypeError('from must be a non-negative byte offset');
      let cursor = from;
      let task = await get(sessionId, jobId);
      yield { type: 'opened', job: jobView(task, sessionId), from };
      let priorStatus;
      while (!signal?.aborted) {
        const snapshot = await manager.readJob(sessionId, jobId);
        if (snapshot.kind === 'output') {
          const bytes = Buffer.from(snapshot.output);
          const reported = task.outputBytes ?? task.stdoutBytes;
          const end = Math.max(reported ?? 0, bytes.length);
          const start = snapshot.truncated ? Math.max(0, end - bytes.length) : 0;
          if (end > cursor) {
            const gap = cursor < start;
            const text = bytes.subarray(Math.max(0, cursor - start)).toString('utf8');
            cursor = end;
            yield {
              type: 'output',
              chunks: [{ at: Date.now(), text, channel: 'log', ...(gap ? { gapBefore: true } : {}) }],
              next: cursor,
              ...(gap ? { lossy: true } : {}),
            };
          }
        }
        const view = jobView(task, sessionId);
        if (view.status !== priorStatus) {
          priorStatus = view.status;
          yield { type: 'status', job: view };
        }
        if (terminal.has(task.status)) return;
        if (!(await pause(signal))) return;
        task = await get(sessionId, jobId);
      }
    },
    async kill({ sessionId, jobId }) {
      const task = await get(sessionId, jobId);
      if (terminal.has(task.status)) return { outcome: 'already-finished' };
      const result = await manager.cancelJob(sessionId, jobId);
      if (result.cancelled) return { outcome: 'requested' };
      if (terminal.has(result.status)) return { outcome: 'already-finished' };
      throw new Error(result.reason || 'ZCode could not cancel this background task');
    },
  };
}

export function mountUiJobs(ctx, { TypertRemoteService, Remote, RemoteError }, options = {}) {
  const api = createUiJobs(ctx.zcodeKernel.manager, {
    ...options,
    notFound: (jobId, sessionId) =>
      new RemoteError('job/not-found', 'Background task not found', { jobId, sessionId }),
  });
  class Jobs extends TypertRemoteService {
    constructor(context) {
      super(context, 'job');
    }
    list(request, signal) {
      return api.list(request, signal);
    }
    follow(request, signal) {
      return api.follow(request, signal);
    }
    kill(request) {
      return api.kill(request);
    }
  }
  for (const method of ['list', 'follow', 'kill'])
    expose(Remote, Jobs, method, method === 'kill' ? {} : { mode: 'stream' });
  ctx.plugin(Jobs);
  mountJobArchiveAdmission(ctx, ctx.zcodeKernel.manager);
}

export function mountJobArchiveAdmission(ctx, manager) {
  const active = async (sessionId) => {
    try {
      return (await manager.listJobs(sessionId)).filter((task) => !terminal.has(task.status));
    } catch (error) {
      if (error.code === 'SESSION_NOT_FOUND') return [];
      throw error;
    }
  };
  ctx.on('workspace/session-activity', async ({ sessionId }, next) => {
    const jobs = await active(sessionId),
      rest = await next();
    return jobs.length
      ? [
          {
            kind: 'job',
            items: jobs.map((task) => ({ id: task.taskId, label: jobView(task, sessionId).label })),
          },
          ...rest,
        ]
      : rest;
  });
  ctx.on('workspace/session-stop', async ({ sessionId }) => {
    const results = await Promise.allSettled(
      (await active(sessionId)).map((task) => manager.cancelJob(sessionId, task.taskId)),
    );
    const errors = results.filter((result) => result.status === 'rejected').map((result) => result.reason);
    if (errors.length) throw new AggregateError(errors, 'Some native background jobs could not be cancelled');
  });
}

export async function apply(ctx) {
  mountUiJobs(ctx, await import('@deepseek-ai/dsh-typert-protocol'));
}
