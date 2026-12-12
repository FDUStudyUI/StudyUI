/** Live child views only. The parent native task continues to own all execution. */
import { agentEvents } from '@deepseek-ai/dsh-agent';
import { Session, SESSION_FORMAT_VERSION, appendPluginRecord } from '@deepseek-ai/dsh-session';
import { createScope } from '@deepseek-ai/dsh-scope';
import { createKernelUiSnapshot } from './ui-persistence.js';
import { createUiAttachmentResolver } from './ui-attachments.js';
import { readNativeChildren, subagentHeader } from './ui-subagents.js';

export function createChildObservers(ctx) {
  const manager = ctx.zcodeKernel.manager,
    sessions = ctx.sessions,
    agents = ctx.agents;
  const attachments = ctx.attachments;
  const parents = new Map(),
    children = new Map();
  let closed = false;
  async function attachChild(parentId, child) {
    const id = child.childSessionId;
    if (children.has(id)) {
      const display = await children.get(id);
      display.update(child.status);
      return display;
    }
    const mounting = (async () => {
      let view,
        detachSession,
        detachAgent,
        chain = Promise.resolve();
      const pending = [],
        detachEvents = manager.events(id, (event) => {
          if (!view) {
            pending.push(event);
            return;
          }
          return accept(event);
        });
      const resolver = createUiAttachmentResolver(manager, attachments);
      const waiters = new Set();
      function update(status) {
        const next = ['running', 'waiting', 'blocked'].includes(status) ? 'running' : 'idle';
        if (next !== view.status) {
          view.status = next;
          view.dispatch.emit('agent/status', { status: next });
        }
        if (next === 'idle')
          for (const settle of [...waiters]) {
            waiters.delete(settle);
            settle();
          }
      }
      async function accept(event) {
        const next = chain.then(async () => {
          if (closed) return;
          view.projection.accept(await resolver.event(event));
          const status =
            event.type === 'turn_started'
              ? 'running'
              : ['turn_complete', 'turn_error'].includes(event.type)
                ? 'idle'
                : view.status;
          update(status);
        });
        chain = next.catch((error) => {
          ctx.logger.error(error);
        });
        return next;
      }
      try {
        const info = await manager.get(id);
        const header = {
          version: SESSION_FORMAT_VERSION,
          id,
          cwd: info.cwd,
          createdAt: info.createdAt,
          isSeeded: false,
          ...subagentHeader(info),
        };
        const snapshot = await createKernelUiSnapshot({
          id,
          header,
          manager,
          Session,
          appendPluginRecord,
          attachmentStore: attachments,
        });
        const session = sessions.prepare(id, { seed: snapshot.events, meta: header });
        view = {
          id,
          session,
          status: ['running', 'waiting', 'blocked'].includes(child.status) ? 'running' : 'idle',
          inbox: { nextTurn: [], nextStep: [] },
          projection: snapshot.projection,
          model: { current: () => ({ provider: info.model?.providerId, model: info.model?.modelId }) },
          cancel: () => manager.cancelSubagent(parentId, id),
          whenIdle: () =>
            view.status === 'idle' ? Promise.resolve() : new Promise((resolve) => waiters.add(resolve)),
        };
        view.scope = createScope(ctx, view);
        view.ctx = view.scope.ctx;
        view.dispatch = agentEvents(ctx, view);
        Object.assign(view.projection, {
          append: (...args) => session.append(...args).seq,
          record: (type, data) => appendPluginRecord(session, type, data),
          stream: (frame) => view.dispatch.emit('agent/assistant-stream', { frame }),
          // ZCode mirrors interaction requests to the parent's original broker.
          signal: () => {},
        });
        detachSession = sessions.enter(session);
        sessions.announce(session);
        detachAgent = agents.enter(view);
        await agents.announce(view, 'startup');
        for (const event of pending) await accept(event);
        const dispose = async () => {
          detachEvents();
          await chain;
          detachAgent?.();
          detachSession?.();
          for (const settle of waiters) settle();
          waiters.clear();
          await view.scope.dispose();
        };
        dispose.update = update;
        return dispose;
      } catch (error) {
        detachEvents();
        detachAgent?.();
        detachSession?.();
        await view?.scope?.dispose();
        throw error;
      }
    })();
    children.set(id, mounting);
    try {
      return await mounting;
    } catch (error) {
      children.delete(id);
      throw error;
    }
  }
  async function refresh(parentId) {
    for (const child of await readNativeChildren(manager, parentId)) await attachChild(parentId, child);
  }
  return {
    async watch(parentId) {
      if (parents.has(parentId)) return;
      parents.set(
        parentId,
        manager.events(parentId, (event) => {
          if (
            /subagent|background_task/.test(event.type) ||
            (event.type === 'tool_call_result' && ['Agent', 'SendMessage'].includes(event.payload.toolName))
          )
            return refresh(parentId);
        }),
      );
      await refresh(parentId);
    },
    async close() {
      closed = true;
      for (const detach of parents.values()) detach();
      parents.clear();
      for (const mounting of children.values()) await (await mounting)();
      children.clear();
    },
  };
}

export async function installChildObservers(ctx) {
  const observers = createChildObservers(ctx);
  ctx.effect(() => () => observers.close(), 'zcode.child-display-observers');
  ctx.on(
    'agent/created',
    ({ agent }) => {
      if (agent.session.header.origin !== 'subagent') return observers.watch(agent.id);
    },
    { global: true },
  );
  for (const agent of ctx.agents.list()) {
    if (agent.session.header.origin !== 'subagent') await observers.watch(agent.id);
  }
}
