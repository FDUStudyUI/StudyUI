/** Browser child-session views and controls over native ZCode ownership. */
import { expose } from './ui-controls.js';

export const name = 'zcode-subagents';
export const inject = ['zcodeKernel', 'sessionProjections', 'agents', 'sessions', 'attachments'];

export function subagentHeader(info) {
  return info.taskType === 'subagent_child' && info.parentSessionId
    ? { origin: 'subagent', parentSession: info.parentSessionId, delegationDepth: 1 }
    : {};
}

export async function readNativeChildren(manager, parentId) {
  const children = new Map();
  let cursor;
  do {
    const page = await manager.readSubagents(parentId, {
      endedLimit: 100,
      ...(cursor ? { endedCursor: cursor } : {}),
    });
    for (const child of [...page.running, ...page.ended.items]) children.set(child.childSessionId, child);
    cursor = page.ended.nextCursor;
  } while (cursor);
  return [...children.values()];
}

export function catalogView(children) {
  return children.map((child) => ({
    id: child.childSessionId,
    createdAt: child.startedAt || 0,
    mode: 'continuable',
    label: child.title || child.subagentType,
  }));
}

export function subagentProjectionDefinitions(z) {
  const identity = z
    .object({ mode: z.literal('continuable'), label: z.string(), seq: z.number().int().nonnegative() })
    .nullable();
  const catalog = z.array(
    z.object({ id: z.string(), createdAt: z.number(), mode: z.literal('continuable'), label: z.string() }),
  );
  const timing = z.object({
    settledMs: z.number(),
    active: z.object({ since: z.number(), through: z.number() }).optional(),
    lastTurnCompleted: z.boolean().optional(),
  });
  return [
    {
      key: 'subagent',
      stateVersion: 1,
      stateSchema: identity,
      init: () => null,
      apply: (state, event) =>
        event.type === 'plugin:zcode/subagent-identity'
          ? { mode: 'continuable', label: event.data.label, seq: event.seq }
          : state,
      wire: { viewSchema: identity, view: (state) => state },
    },
    {
      key: 'subagentCatalog',
      stateVersion: 1,
      stateSchema: catalog,
      init: () => [],
      apply: (state, event) => (event.type === 'plugin:zcode/subagents' ? event.data.catalog : state),
      wire: { viewSchema: catalog, view: (state) => state },
    },
    {
      key: 'subagentTiming',
      stateVersion: 1,
      stateSchema: timing,
      init: () => ({ settledMs: 0 }),
      apply(state, event) {
        if (event.type === 'turn/start')
          return { ...state, active: { since: event.time, through: event.time } };
        if (!state.active) return state;
        if (event.type === 'turn/end')
          return {
            settledMs: state.settledMs + Math.max(0, event.time - state.active.since),
            lastTurnCompleted: event.data.reason?.kind === 'completed',
          };
        return { ...state, active: { ...state.active, through: Math.max(state.active.through, event.time) } };
      },
      wire: { viewSchema: timing, view: (state) => state },
    },
  ];
}

export function createSubagentControls(manager) {
  async function parentOf(childId) {
    const child = await manager.get(childId);
    if (child.taskType !== 'subagent_child' || !child.parentSessionId)
      throw new Error('This session is not a native subagent');
    await manager.readSubagentTranscript(child.parentSessionId, childId);
    return child.parentSessionId;
  }
  return {
    async prompt(request, signal) {
      signal?.throwIfAborted();
      if (!request.content?.length || request.content.some((part) => part.type !== 'text')) {
        throw new TypeError(
          'Subagent follow-ups currently require text; send instrument files in the parent session',
        );
      }
      const parent = await parentOf(request.childSessionId);
      const delivery = await manager.sendSubagentMessage(
        parent,
        request.childSessionId,
        request.content.map((part) => part.text).join('\n'),
        { signal, requestId: request.requestId },
      );
      return { messageId: delivery.messageId };
    },
    async interruptByUser(childId) {
      await manager.cancelSubagent(await parentOf(childId), childId);
      return { accepted: true };
    },
    async activity(parentId) {
      // The native task owner cancels its descendants. Never open a second app for a live child.
      const info = await manager.get(parentId);
      const ownerId = info.taskType === 'subagent_child' ? info.parentSessionId : parentId;
      return (await readNativeChildren(manager, ownerId))
        .filter((child) => ownerId === parentId || child.childSessionId === parentId)
        .filter((child) => ['running', 'waiting', 'blocked'].includes(child.status))
        .map((child) => ({ parentId: ownerId, ...child }));
    },
  };
}

export async function apply(ctx) {
  const { TypertRemoteService, Remote } = await import('@deepseek-ai/dsh-typert-protocol');
  const { z } = await import('zod');
  const { installChildObservers } = await import('./ui-subagent-observer.js');
  const manager = ctx.zcodeKernel.manager,
    api = createSubagentControls(manager);
  for (const definition of subagentProjectionDefinitions(z))
    await ctx.sessionProjections.register(definition);
  class Subagents extends TypertRemoteService {
    constructor(context) {
      super(context, 'subagents');
    }
    prompt(request, signal) {
      return api.prompt(request, signal);
    }
    interruptByUser(childId) {
      return api.interruptByUser(childId);
    }
  }
  expose(Remote, Subagents, 'prompt', { resources: { session: (request) => request.childSessionId } });
  expose(Remote, Subagents, 'interruptByUser', { resources: { session: (childId) => childId } });
  ctx.plugin(Subagents);
  ctx.on('workspace/session-activity', async (request, next) => {
    const active = await api.activity(request.sessionId);
    return [
      ...(active.length
        ? [
            {
              kind: 'subagent',
              items: active.map((child) => ({ id: child.childSessionId, label: child.title })),
            },
          ]
        : []),
      ...(await next()),
    ];
  });
  ctx.on('workspace/session-stop', async (request) => {
    for (const child of (await api.activity(request.sessionId)).reverse())
      await manager.cancelSubagent(child.parentId, child.childSessionId);
  });
  await installChildObservers(ctx);
}
