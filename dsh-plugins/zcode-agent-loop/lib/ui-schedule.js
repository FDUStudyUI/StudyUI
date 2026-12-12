import { expose } from './ui-controls.js';

export const name = 'zcode-ui-schedule';
export const inject = ['zcodeKernel', 'agentLoop'];

export function mountUiSchedule(ctx, { TypertRemoteService, Remote, RemoteError }) {
  const host = ctx.zcodeKernel.schedule;
  host.prepareSession = (sessionId) => ctx.agentLoop.ensureAttached(sessionId);
  ctx.on('workspace/session-activity', async ({ sessionId }, next) => {
    const active = await host.sessionActivity(sessionId),
      rest = await next();
    return active.length ? [{ kind: 'schedule', items: active }, ...rest] : rest;
  });
  ctx.on('workspace/session-stop', ({ sessionId }) => host.stopSessionTasks(sessionId));
  const input = async (action) => {
    try {
      return await action();
    } catch (error) {
      throw new RemoteError('schedule/input-invalid', error.message, { code: error.code || 'invalid_rule' });
    }
  };
  class Schedule extends TypertRemoteService {
    constructor(context) {
      super(context, 'schedule');
    }
    deliveryLimits() {
      return { newSessionIntervalSeconds: 1 };
    }
    create(request, signal) {
      signal?.throwIfAborted();
      return input(() => host.create(request));
    }
    async list(request) {
      const { active, limit = 100, offset = 0 } = request || {};
      if (!Number.isInteger(limit) || limit < 1 || limit > 500 || !Number.isInteger(offset) || offset < 0)
        throw new RemoteError('schedule/input-invalid', 'Invalid page size', { code: 'invalid_rule' });
      const all = (await host.catalog()).filter(
        (item) => active === undefined || (item.status === 'active') === active,
      );
      const items = all.slice(offset, offset + limit);
      return { items, shown: items.length, total: all.length, limit, offset };
    }
    catalog() {
      return host.catalog();
    }
    view(request) {
      return host.view(request);
    }
    history(request) {
      return input(() => host.history(request));
    }
    run(request, signal) {
      signal?.throwIfAborted();
      return input(() => host.run(request));
    }
    edit(request, signal) {
      signal?.throwIfAborted();
      return input(() => host.edit(request));
    }
    deleteInactive() {
      return host.deleteInactive();
    }
  }
  for (const method of [
    'deliveryLimits',
    'create',
    'list',
    'catalog',
    'view',
    'history',
    'run',
    'edit',
    'deleteInactive',
  ])
    expose(Remote, Schedule, method);
  ctx.plugin(Schedule);
  host.start();
}

export async function apply(ctx) {
  mountUiSchedule(ctx, await import('@deepseek-ai/dsh-typert-protocol'));
}
