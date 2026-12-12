import { KernelUiProjection } from './ui-projection.js';
import { createUiAttachmentResolver } from './ui-attachments.js';
import { catalogView, readNativeChildren, subagentHeader } from './ui-subagents.js';

/** Materialize an in-memory browser view with original native timestamps. */
export async function createKernelUiSnapshot({
  id,
  header,
  manager,
  Session,
  appendPluginRecord,
  attachmentStore,
  options,
}) {
  const attachments = attachmentStore ? createUiAttachmentResolver(manager, attachmentStore) : null;
  const info = await manager.get(id);
  const child = info.taskType === 'subagent_child' && info.parentSessionId;
  if (child) await manager.readSubagentTranscript(info.parentSessionId, id);
  // A standalone Session validates display events without entering ctx.sessions or enabling a writer.
  const session = Session.create(id, undefined, header);
  const events = [];
  for (let i = 0; i < session.seq; i++) events.push({ ...session.eventAt(i), time: header.createdAt });
  let time = header.createdAt;
  const projection = new KernelUiProjection({
    model: { provider: info.model?.providerId, model: info.model?.modelId },
    record(type, data) {
      if (!appendPluginRecord) return;
      const seq = appendPluginRecord(session, type, data);
      events.push({ ...session.eventAt(seq), time });
    },
    append(type, data, ...opts) {
      const event = session.append(type, data, ...opts);
      events.push({ ...event, time });
      return event.seq;
    },
  });
  // Empty/forked sessions may have metadata without a matching event in this log.
  if (info.title)
    projection.write('session/title', { title: info.title, messageSeqs: [], source: { kind: 'user' } });
  if (info.model?.modelId)
    projection.write('model/selection', {
      provider: info.model.providerId,
      model: info.model.modelId,
      ...(info.model.options?.reasoningLevel ? { reasoningEffort: info.model.options.reasoningLevel } : {}),
    });
  if (child && appendPluginRecord)
    projection.record('plugin:zcode/subagent-identity', { label: info.title || 'Subagent' });
  if (!child && manager.inheritedHistory) {
    const history = await manager.inheritedHistory(id);
    projection.acceptInherited(attachments ? await attachments.history(id, history) : history, (message) => {
      time = message.time ?? header.createdAt;
    });
  }
  let after = 0;
  for (;;) {
    options?.signal?.throwIfAborted();
    const batch = await manager.readEvents(id, { after, limit: 1000 });
    for (const event of batch) {
      time = new Date(event.timestamp).getTime();
      projection.accept(attachments ? await attachments.event(event) : event);
    }
    if (batch.length < 1000) break;
    after = batch.at(-1).sequenceNumber;
  }
  if (
    manager.readSubagents &&
    appendPluginRecord &&
    events.some((event) => event.type === 'tool/call' && event.data?.name === 'Agent')
  ) {
    projection.record('plugin:zcode/subagents', {
      catalog: catalogView(await readNativeChildren(manager, id)),
    });
  }
  if (manager.readTeam && appendPluginRecord)
    projection.record('plugin:zcode/team', await manager.readTeam(id));
  return { events, projection };
}

/** Read-only DSH persistence view. Every read is rebuilt from ZCode's durable events. */
export function createKernelUiPersistence({
  manager,
  Session,
  appendPluginRecord,
  formatVersion,
  errors = {},
  attachmentStore,
}) {
  function fail(type, id, operation) {
    if (errors[type]) return new errors[type](id, operation);
    return Object.assign(new Error(`${id}: ${operation ?? type}`), { name: type });
  }
  const headerFor = (info) => ({
    version: formatVersion,
    id: info.id,
    cwd: info.cwd,
    createdAt: info.createdAt,
    isSeeded: false,
    ...(info.parentSessionId ? { parentSession: info.parentSessionId } : {}),
    ...subagentHeader(info),
  });
  async function revisionFor(info) {
    const team = manager.readTeam ? `:${(await manager.readTeam(info.id)).enabled}` : '';
    return `zcode:${info.updatedAt}:${await manager.latestEventSequence(info.id)}${team}`;
  }
  async function snapshot(id, options) {
    options?.signal?.throwIfAborted();
    let info;
    try {
      info = await manager.get(id);
    } catch (error) {
      if (error.code === 'SESSION_NOT_FOUND') return undefined;
      throw error;
    }
    return {
      header: headerFor(info),
      revision: await revisionFor(info),
      formatStatus: 'current',
    };
  }
  return {
    identity: Symbol('zcodeUiPersistence'),
    async create(header) {
      throw fail('SessionReadOnlyError', header.id, 'ZCode owns session creation');
    },
    async open(id, access, options) {
      if (access !== 'read') throw fail('SessionReadOnlyError', id, 'ZCode owns session writes');
      const state = await snapshot(id, options);
      if (!state) throw fail('SessionPersistenceNotFoundError', id, 'not found');
      let closed = false;
      function assertOpen(operation) {
        if (closed) throw fail('SessionHandleClosedError', id, `${operation} on closed handle`);
      }
      const handle = {
        id,
        header: state.header,
        inheritedEventCount: 0,
        access: 'read',
        async read(offset = 0, length, readOptions) {
          assertOpen('read');
          if (!Number.isSafeInteger(offset) || offset < 0) throw new RangeError('offset must be nonnegative');
          if (length !== undefined && (!Number.isSafeInteger(length) || length < 0))
            throw new RangeError('length must be nonnegative');
          const { events } = await createKernelUiSnapshot({
            id,
            header: state.header,
            manager,
            Session,
            appendPluginRecord,
            attachmentStore,
            options: readOptions,
          });
          return {
            eventState: 'detached',
            events: structuredClone(events.slice(offset, length === undefined ? undefined : offset + length)),
          };
        },
        async append() {
          assertOpen('append');
          throw fail('SessionReadOnlyError', id, 'append on read handle');
        },
        async flush() {
          assertOpen('flush');
          throw fail('SessionReadOnlyError', id, 'flush on read handle');
        },
        async close() {
          closed = true;
        },
        async [Symbol.asyncDispose]() {
          await handle.close();
        },
      };
      return handle;
    },
    async flush() {}, // No write handles or buffered conversation state exist in this adapter.
    stat: snapshot,
    async list(options) {
      options?.signal?.throwIfAborted();
      const rows = await manager.list();
      return Promise.all(
        rows.map(async (info) => ({
          header: headerFor(info),
          revision: await revisionFor(info),
          formatStatus: 'current',
        })),
      );
    },
  };
}

export const name = 'zcode-ui-persistence';
export const inject = ['zcodeKernel', 'attachments'];

export async function apply(ctx) {
  const persistence = await import('@deepseek-ai/dsh-session-persistence');
  const { Session, SESSION_FORMAT_VERSION, appendPluginRecord } = await import('@deepseek-ai/dsh-session');
  class KernelUiPersistenceService extends persistence.SessionPersistence {
    constructor(context) {
      super(context);
      const adapter = createKernelUiPersistence({
        manager: context.zcodeKernel.manager,
        Session,
        appendPluginRecord,
        formatVersion: SESSION_FORMAT_VERSION,
        errors: persistence,
        attachmentStore: context.attachments,
      });
      for (const key of ['create', 'open', 'flush', 'stat', 'list']) this[key] = adapter[key];
    }
  }
  ctx.plugin(KernelUiPersistenceService);
}
