import { createHash, randomUUID } from 'node:crypto';
import { readFile, mkdir } from 'node:fs/promises';
import { resolve, dirname, join, isAbsolute } from 'node:path';
import { pathToFileURL } from 'node:url';
import { KernelEventStore } from './kernel-events.js';
import { NativeDynamicTools } from './native-dynamic-tools.js';
import { createKernelProviderRegistry, completeModelSelection } from './kernel-models.js';
import { applicationAuthorizationEntry } from './kernel-authorization.js';
import {
  concreteToolAuthorization,
  materialToolPermission,
  ownedMaterialServer,
} from './material-mcp-permissions.js';

/** Load the pinned core-only SDK built by scripts/setup_zcode.py. No CLI process is started. */
export async function loadKernelSdk(manifestPath) {
  if (!manifestPath) throw new Error('ZCode kernel manifest is required; run scripts/setup_zcode.py');
  const manifest = JSON.parse(await readFile(manifestPath, 'utf8'));
  if (!manifest.entry) throw new Error('ZCode kernel manifest is missing entry');
  const entry = resolve(dirname(manifestPath), manifest.entry);
  if (manifest.entrySha256) {
    const actual = createHash('sha256')
      .update(await readFile(entry))
      .digest('hex');
    if (actual !== manifest.entrySha256) throw new Error('ZCode kernel bundle checksum mismatch');
  }
  const sdk = await import(pathToFileURL(entry).href);
  if (sdk.STUDYUI_KERNEL_ADAPTER_VERSION !== 1) {
    throw new Error(
      'ZCode kernel adapter version mismatch; rebuild with scripts/setup_zcode.py before starting StudyUI',
    );
  }
  return sdk;
}

/**
 * Host resource manager for the official ZCodeApp. The kernel owns admission, tools,
 * permission decisions, context and messages; this class adds no execution loop.
 *
 * events(id, listener) delivers native SessionEvent objects (Date timestamps).
 * send(id, PromptInput, SendInputOptions) returns the native admission result; a
 * started_turn contains completion: Promise<TurnResult>. readEvents is cursor-based
 * replay from the injected native event store. history returns loadSessionTranscript.
 * sdk/sessionStore/providerRegistry injection is intended for integration hosts/tests.
 */
export async function createKernelManager(options = {}) {
  const sdk = options.sdk ?? (await loadKernelSdk(options.manifestPath));
  const root = resolve(options.storageRoot ?? 'runtime/zcode/storage');
  await mkdir(root, { recursive: true });
  const sessionStore =
    options.sessionStore ?? (await sdk.openStartupSqliteSessionStore({ dbPath: join(root, 'sessions.db') }));
  const eventStore = options.eventStore ?? new KernelEventStore(join(root, 'events.db'));
  const providerRegistry =
    options.providerRegistry ?? createKernelProviderRegistry(sdk, options.models ?? []);
  let models = structuredClone(options.models ?? []);
  const apps = new Map();
  const opening = new Map();
  const creating = new Set();
  const listeners = new Map();
  const dynamicTools = new NativeDynamicTools();
  const reconfiguring = new Set();
  let closed = false;
  let admissionGuard;

  function assertOpen() {
    if (closed) throw new Error('ZCode kernel manager is closed');
  }
  async function stored(id) {
    const row = await sessionStore.getSession(id);
    if (!row || row.time?.deleted)
      throw Object.assign(new Error(`Session not found: ${id}`), { code: 'SESSION_NOT_FOUND' });
    return row;
  }
  async function publish(event) {
    for (const listener of listeners.get(event.sessionId) ?? []) {
      try {
        await listener(event);
      } catch (error) {
        // A disconnected renderer must not turn a successfully persisted kernel event into a failed turn.
        if (options.onListenerError) options.onListenerError(error);
        else console.error('ZCode UI event listener failed:', error.message);
      }
    }
  }
  async function open(id, input, resume) {
    assertOpen();
    if (apps.has(id)) return apps.get(id);
    if (opening.has(id)) return opening.get(id);
    const pending = (async () => {
      const saved = resume ? await stored(id) : undefined;
      const team =
        resume && sessionStore.sessionEntries
          ? (await sessionStore.sessionEntries({ sessionID: id, type: 'studyui/delegation' })).at(-1)?.data
          : undefined;
      const lifecycle = new AbortController();
      const broker = sdk.createManualPermissionBroker({
        onRequest: (request) => options.onPermissionRequest?.(request),
      });
      const app = await sdk.createZCodeApp({
        sessionId: id,
        resume,
        sessionStore,
        eventStore,
        providerRegistry,
        eventSink: { onSessionEvent: publish },
        permissionBroker: broker,
        ...(options.automationPort ? { automationPort: options.automationPort } : {}),
        env: {
          ...process.env,
          ...options.env,
          ZCODE_STORAGE_DIR: root,
          ZCODE_SESSION_DB_PATH: join(root, 'sessions.db'),
        },
        skipUserConfig: true,
        ...(options.modelAdapter ? { modelAdapter: options.modelAdapter } : {}),
        runtimeConfig: {
          modelStreaming: 'on',
          ...options.runtimeConfig,
          ...(typeof team?.enabled === 'boolean'
            ? { subagents: { ...options.runtimeConfig?.subagents, enabled: team.enabled } }
            : {}),
          ...(ownedMaterialServer(options.mcpServers)
            ? { studyuiMcpToolEntryAdapter: materialToolPermission }
            : {}),
          ...(resume ? { mode: undefined, modelSelection: undefined } : {}),
          workingDirectory: resume ? saved.directory : input.cwd,
          ...(options.instructions ? { systemPrompt: options.instructions } : {}),
          ...(options.mcpServers
            ? {
                mcp: {
                  enabled: true,
                  servers: Object.fromEntries(
                    Object.entries(options.mcpServers).map(([name, server]) => [
                      name,
                      server.type === 'stdio'
                        ? {
                            ...server,
                            env: {
                              ...server.env,
                              ...((options.env?.STUDYUI_KERNEL_URL ?? process.env.STUDYUI_KERNEL_URL)
                                ? {
                                    STUDYUI_KERNEL_URL:
                                      options.env?.STUDYUI_KERNEL_URL ?? process.env.STUDYUI_KERNEL_URL,
                                  }
                                : {}),
                              ...((options.env?.STUDYUI_KERNEL_TOKEN ?? process.env.STUDYUI_KERNEL_TOKEN)
                                ? {
                                    STUDYUI_KERNEL_TOKEN:
                                      options.env?.STUDYUI_KERNEL_TOKEN ?? process.env.STUDYUI_KERNEL_TOKEN,
                                  }
                                : {}),
                              STUDYUI_KERNEL_SESSION_ID: id,
                            },
                          }
                        : server,
                    ]),
                  ),
                },
              }
            : {}),
          titleGeneration: options.runtimeConfig?.titleGeneration ?? { enabled: false },
          ...(!resume && input.mode ? { mode: input.mode } : {}),
          ...(!resume && input.model ? { modelSelection: completeModelSelection(input.model, models) } : {}),
        },
      });
      try {
        dynamicTools.attach(id, app.runtime.getToolRegistry());
        if (resume) await app.resume();
        else {
          await app.runtime.ensureSessionPersistedForExternalActivity(input.title ?? 'StudyUI');
          if (input.title) await app.setCustomSessionTitle({ title: input.title });
        }
        const record = { app, broker, lifecycle };
        apps.set(id, record);
        return record;
      } catch (error) {
        dynamicTools.detach(id);
        lifecycle.abort(error);
        await app.close?.();
        throw error;
      }
    })();
    opening.set(id, pending);
    try {
      return await pending;
    } finally {
      opening.delete(id);
    }
  }
  async function appFor(id) {
    if (reconfiguring.has(id))
      throw Object.assign(new Error('Session configuration is changing; retry after it completes'), {
        code: 'SESSION_RECONFIGURING',
      });
    return (await open(id, {}, true)).app;
  }
  async function describe(row) {
    const app = apps.get(row.id)?.app;
    const projection = app ? await app.runtime.getProjection() : undefined;
    const entries =
      !app && sessionStore.sessionEntries
        ? await sessionStore.sessionEntries({ sessionID: row.id, type: 'runtime/model_selection' })
        : [];
    return {
      id: row.id,
      cwd: row.directory,
      title: row.title,
      parentSessionId: row.parentID,
      taskType: row.taskType,
      createdAt: row.time.created,
      updatedAt: row.time.updated,
      mode: app?.getMode() ?? row.permission?.mode,
      model: app?.runtime.getSessionModelSelection() ?? entries.at(-1)?.data,
      status: projection?.status ?? 'idle',
      lastOutcome: row.lastOutcome,
      ...(projection ? { projection } : {}),
    };
  }
  const manager = {
    async readTeam(id) {
      await stored(id);
      const saved = (await sessionStore.sessionEntries({ sessionID: id, type: 'studyui/delegation' })).at(
        -1,
      )?.data;
      return {
        enabled: saved?.enabled ?? options.runtimeConfig?.subagents?.enabled ?? true,
        todos: await sessionStore.readTodos({ sessionID: id }),
      };
    },
    async setTeamEnabled(id, enabled) {
      if (typeof enabled !== 'boolean') throw new TypeError('Team mode must be a boolean');
      await admissionGuard?.(id);
      const info = await stored(id);
      if (['subagent', 'subagent_child'].includes(info.taskType))
        throw new Error('Change team mode from the parent session');
      if ((await manager.readTeam(id)).enabled === enabled) return manager.readTeam(id);
      const app = await appFor(id),
        record = apps.get(id);
      reconfiguring.add(id);
      try {
        const projection = await app.runtime.getProjection();
        const children = await app.readSubagents();
        if (
          projection.status !== 'idle' ||
          app.runtime.getActiveForegroundExecutionId() ||
          projection.pendingSteerInputs?.length ||
          projection.backgroundTasks?.some((task) => task.status === 'running') ||
          children.running.length ||
          record.broker.listPendingRequests().length
        ) {
          throw Object.assign(new Error('请先等待当前任务和子任务完成，再切换团队模式。'), {
            code: 'SESSION_BUSY',
          });
        }
        const now = Date.now();
        await sessionStore.saveSessionEntry({
          id: `${id}:studyui-delegation`,
          sessionID: id,
          type: 'studyui/delegation',
          touchSession: false,
          time: { created: now, updated: now },
          data: { enabled },
        });
        // The native subagent port is a construction-time option. Reopen this same
        // persisted session while idle; do not mutate runtime private fields.
        record.lifecycle.abort();
        dynamicTools.detach(id);
        apps.delete(id);
        await app.close();
        await open(id, {}, true);
      } finally {
        reconfiguring.delete(id);
      }
      return manager.readTeam(id);
    },
    setAdmissionGuard(guard) {
      assertOpen();
      admissionGuard = guard;
      return () => {
        if (admissionGuard === guard) admissionGuard = undefined;
      };
    },
    registerDynamicTool(entry, scope) {
      assertOpen();
      return dynamicTools.register(entry, scope);
    },
    dynamicToolSchemas(id) {
      assertOpen();
      return dynamicTools.schemas(id);
    },
    async workspaceChanges(id, turnId) {
      const app = await appFor(id);
      const events = await manager.readEvents(id);
      const existence = new Map();
      const result = await sdk.readConversationFileChangesFromEvents({
        events,
        targetTurnId: turnId,
        messageIds: events
          .filter((e) => e.type === 'turn_started' && (!turnId || e.turnId === turnId))
          .map((e) => e.payload.messageId)
          .filter(Boolean),
        readArtifact: async (uri) => {
          const content = (await app.readToolResultArtifact(uri)).content;
          for (const file of JSON.parse(content).files || []) {
            const first = existence.get(file.path);
            existence.set(file.path, {
              before: first?.before ?? file.existedBefore,
              after: file.afterContent === undefined ? undefined : file.afterContent !== null,
            });
          }
          return content;
        },
      });
      return { ...result, items: result.items.map((item) => ({ ...item, ...existence.get(item.path) })) };
    },
    async create(input) {
      assertOpen();
      const id = input.id ?? randomUUID();
      if (!input.cwd) throw new TypeError('Session cwd is required');
      if (creating.has(id) || opening.has(id) || apps.has(id))
        throw new Error(`Session already exists: ${id}`);
      creating.add(id);
      try {
        if (await sessionStore.getSession(id)) throw new Error(`Session already exists: ${id}`);
        await open(id, { ...input, cwd: resolve(input.cwd) }, false);
        return manager.get(id);
      } finally {
        creating.delete(id);
      }
    },
    async resume(id) {
      await appFor(id);
      return manager.get(id);
    },
    async fork(parentId, { id = randomUUID(), atTurn, checkpointId, afterUserMessageId } = {}) {
      const app = await appFor(parentId);
      if (await sessionStore.getSession(id)) throw new Error(`Session already exists: ${id}`);
      if (checkpointId) {
        await app.runtime.forkWorkspaceFromCheckpoint({
          forkedSessionId: id,
          targetCheckpointId: checkpointId,
        });
      } else {
        const messages = await sessionStore.messages({ sessionID: parentId });
        let turnId;
        if (afterUserMessageId) {
          const user = messages.find(
            (message) => message.info.id === afterUserMessageId && message.info.role === 'user',
          );
          if (!user?.info.anchor?.turnId)
            throw new Error('Fork target input is not in the native transcript');
          turnId = user.info.anchor.turnId;
        } else {
          const events = await eventStore.getEvents(parentId);
          const starts = events.filter((event) => event.type === 'turn_started');
          const wantedTurn = typeof atTurn === 'number' ? starts[atTurn - 1]?.turnId : atTurn;
          if (atTurn !== undefined && !wantedTurn) throw new Error('Fork target turn does not exist');
          const complete = events
            .filter(
              (event) =>
                event.type === 'turn_complete' &&
                event.payload.resultType === 'success' &&
                (!wantedTurn || event.turnId === wantedTurn),
            )
            .at(-1);
          if (!complete) throw new Error('Fork requires a successfully completed turn');
          turnId = complete.turnId;
        }
        const boundary = messages
          .filter(
            (message) =>
              message.info.role === 'assistant' &&
              message.info.anchor?.turnId === turnId &&
              !message.info.error,
          )
          .at(-1);
        if (!boundary) throw new Error('Fork target has no persisted assistant boundary');
        const resolution = await sdk.resolveStableForkTargetFromTranscript({
          candidate: {
            productTurnId: boundary.info.anchor.productTurnId ?? turnId,
            transcriptTurnId: turnId,
            boundaryMessageId: boundary.info.id,
            startMessageId: afterUserMessageId || boundary.info.parentID,
          },
          messages,
          store: sessionStore,
        });
        if (!resolution.ok) throw new Error(`Fork target cannot be resolved: ${resolution.reasonCode}`);
        await app.runtime.forkStableConversationAtMessage({
          forkedSessionId: id,
          target: resolution.target,
          goalBoundary: resolution.goalBoundary,
          sourceCommandId: randomUUID(),
        });
      }
      return manager.resume(id);
    },
    async get(id) {
      assertOpen();
      return describe(await stored(id));
    },
    async list(input = {}) {
      assertOpen();
      return Promise.all(
        (await sessionStore.listSessions({ taskTypes: ['interactive', 'fork'], ...input })).map(describe),
      );
    },
    async send(id, input, sendOptions) {
      await admissionGuard?.(id);
      return (await appFor(id)).sendInput(input, sendOptions);
    },
    async steer(id, input, steerOptions) {
      await admissionGuard?.(id);
      return (await appFor(id)).steerTurn(input, steerOptions);
    },
    async cancel(id, cancelOptions = {}) {
      const { app, broker } = await open(id, {}, true);
      const stopped = app.runtime.stopActiveForegroundExecution({
        reason: 'user_cancelled',
        ...cancelOptions,
      });
      for (const request of broker.listPendingRequests())
        broker.resolvePermission(request.requestId, {
          decision: 'deny',
          reason: 'Operation cancelled by user',
        });
      return stopped;
    },
    async history(id) {
      return (await appFor(id)).loadSessionTranscript();
    },
    async readTarget(id) {
      return (await appFor(id)).readTarget();
    },
    async setTarget(id, input) {
      return (await appFor(id)).setTarget(input);
    },
    async updateTargetStatus(id, status) {
      return (await appFor(id)).updateTargetStatus(status);
    },
    async clearTarget(id) {
      return (await appFor(id)).clearTarget();
    },
    async continueActiveTarget(id, options) {
      await admissionGuard?.(id);
      return (await appFor(id)).continueActiveTarget(options);
    },
    async readSubagents(id, input) {
      return (await appFor(id)).readSubagents(input);
    },
    async readSubagentTranscript(id, childId) {
      return (await appFor(id)).readSubagentTranscript(childId);
    },
    async cancelSubagent(id, childId) {
      const app = await appFor(id);
      const page = await app.readSubagents({ endedLimit: 100 });
      const child = page.running.find((item) => item.childSessionId === childId);
      if (!child) {
        await app.readSubagentTranscript(childId); // Ownership still applies to an already finished child.
        return { cancelled: false, status: 'completed' };
      }
      if (!child.agentId) throw new Error('The native child has no cancellable task identity');
      return app.runtime.cancelBackgroundTask(child.agentId);
    },
    async sendSubagentMessage(id, childId, message, { signal, requestId = randomUUID() } = {}) {
      if (typeof message !== 'string' || !message.trim())
        throw new TypeError('Subagent message cannot be empty');
      await admissionGuard?.(id);
      await admissionGuard?.(childId);
      const app = await appFor(id);
      await app.readSubagentTranscript(childId);
      let cursor, child;
      do {
        const page = await app.readSubagents({ endedLimit: 100, ...(cursor ? { endedCursor: cursor } : {}) });
        child = [...page.running, ...page.ended.items].find((item) => item.childSessionId === childId);
        cursor = page.ended.nextCursor;
      } while (!child && cursor);
      if (!child?.agentId) throw new Error('The native child cannot receive a follow-up');
      const result = await app.runtime.getToolExecutor().execute(
        {
          id: requestId,
          name: 'SendMessage',
          input: { to: child.agentId, summary: 'User follow-up from WebUI', message },
        },
        { signal },
      );
      if (!result.success || result.output?.status !== 'success')
        throw new Error(result.error?.message || result.output?.error || 'Native subagent delivery failed');
      return result.output;
    },
    async inheritedHistory(id) {
      assertOpen();
      await stored(id);
      const messages = await sessionStore.messages({ sessionID: id });
      return messages
        .filter((message) => message.info.metadata?.forkOrigin?.messageId)
        .flatMap((message) => {
          const attachments = message.parts
            .filter((part) => part.type === 'file')
            .map((part) => ({
              ref: part.metadata?.artifactUri || part.url,
              mime: part.mime,
              fileName: part.filename || 'file',
              bytes: part.metadata?.sizeBytes || 0,
            }));
          const projectedMessages = sdk.projectSessionTranscript([message]);
          if (!projectedMessages.length && message.info.role === 'user' && attachments.length)
            projectedMessages.push({ role: 'user', content: '' });
          return projectedMessages.map((projected) => ({
            ...projected,
            id: message.info.id,
            time: message.info.time.created,
            model: message.info.modelID,
            provider: message.info.providerID,
            ...(attachments.length ? { attachments } : {}),
          }));
        });
    },
    async rename(id, title) {
      if (typeof title !== 'string' || !title.trim()) throw new TypeError('Session title cannot be empty');
      await (await appFor(id)).setCustomSessionTitle({ title });
      return manager.get(id);
    },
    async delete(id) {
      assertOpen();
      await stored(id);
      const record = opening.has(id) ? await opening.get(id) : apps.get(id);
      if (record) {
        record.lifecycle.abort(new Error('Session deleted'));
        await record.app.close?.();
        apps.delete(id);
        dynamicTools.detach(id);
      }
      if (!sessionStore.softDeleteSession) throw new Error('The kernel store does not support soft deletion');
      await sessionStore.softDeleteSession(id);
      listeners.delete(id);
    },
    events(id, listener) {
      assertOpen();
      if (!listeners.has(id)) listeners.set(id, new Set());
      const set = listeners.get(id);
      set.add(listener);
      return () => {
        set.delete(listener);
        if (!set.size) listeners.delete(id);
      };
    },
    async readEvents(id, readOptions) {
      assertOpen();
      return eventStore.read(id, readOptions);
    },
    async latestEventSequence(id) {
      assertOpen();
      return eventStore.getLatestSequenceNumber(id);
    },
    async approve(id, requestId, result) {
      if (!['allow', 'deny'].includes(result?.decision))
        throw new TypeError('Permission decision must be allow or deny');
      return (await open(id, {}, true)).broker.resolvePermission(requestId, result);
    },
    async pendingPermissions(id) {
      return (await open(id, {}, true)).broker.listPendingRequests();
    },
    async authorize(id, request, authorizeOptions = {}) {
      await admissionGuard?.(id);
      const { app, lifecycle } = await open(id, {}, true);
      const toolName =
        request.tool_name ?? (request.action === 'tool.execute' ? request.parameters?.tool_name : undefined);
      let entry = toolName
        ? app.runtime.getToolRegistry().get(toolName)
        : applicationAuthorizationEntry(request.action);
      if (!entry) throw new Error(`Unknown kernel tool: ${toolName}`);
      if (request.action === 'tool.execute') entry = concreteToolAuthorization(entry);
      const input = toolName
        ? request.action === 'tool.execute'
          ? (request.parameters.arguments ?? {})
          : (request.parameters ?? {})
        : {
            action: request.action,
            resource: request.resource ?? {},
            parameters: request.parameters ?? {},
          };
      const allowedInput = await app.runtime.getToolExecutor().authorizeAppTool(
        {
          id: randomUUID(),
          name: entry.metadata.name,
          input,
        },
        entry,
        {
          ...authorizeOptions,
          signal: authorizeOptions.signal
            ? AbortSignal.any([authorizeOptions.signal, lifecycle.signal])
            : lifecycle.signal,
        },
      );
      return { allowed: true, input: allowedInput };
    },
    async setModel(id, model) {
      return (await appFor(id)).setModel(completeModelSelection(model, models));
    },
    models() {
      assertOpen();
      return models.map(({ apiKey, headers, ...model }) => ({
        ...structuredClone(model),
        hasApiKey: Boolean(apiKey),
      }));
    },
    configureModels(input) {
      assertOpen();
      const next = createKernelProviderRegistry(sdk, input);
      providerRegistry.replace(next.listProviders(), 'StudyUI model settings changed');
      models = structuredClone(input);
      return manager.models();
    },
    async setMode(id, mode) {
      return (await appFor(id)).setMode(mode);
    },
    async getControls(id) {
      const app = await appFor(id);
      return { mode: app.getMode(), planEnabled: app.runtime.getPlanEnabled() };
    },
    async setPlanEnabled(id, enabled) {
      if (typeof enabled !== 'boolean') throw new TypeError('planEnabled must be boolean');
      await (await appFor(id)).runtime.setExecutionState({ planEnabled: enabled });
      return manager.getControls(id);
    },
    async compact(id, { signal, instructions = '' } = {}) {
      await admissionGuard?.(id);
      const admitted = await (
        await appFor(id)
      ).sendInput(`/compact${instructions ? ` ${instructions}` : ''}`, {
        commandKind: 'compact',
        requireIdle: true,
        ...(signal ? { abortSignal: signal } : {}),
      });
      if (admitted.kind !== 'started_turn')
        throw new Error(`Compaction was not started: ${admitted.kind ?? admitted.reason ?? 'session busy'}`);
      return admitted.completion;
    },
    async setThoughtLevel(id, level) {
      return (await appFor(id)).setThoughtLevel(level);
    },
    async queue(id) {
      return (await (await appFor(id)).runtime.getProjection()).pendingSteerInputs;
    },
    async removeQueueItem(id, ...args) {
      return (await appFor(id)).removeQueueItem(...args);
    },
    async editQueueItem(id, ...args) {
      return (await appFor(id)).editQueueItem(...args);
    },
    async reorderQueueItem(id, ...args) {
      return (await appFor(id)).reorderQueueItem(...args);
    },
    async clearQueueItems(id, ...args) {
      return (await appFor(id)).clearQueueItems(...args);
    },
    async setQueueAutoDrain(id, ...args) {
      return (await appFor(id)).setQueueAutoDrain(...args);
    },
    async setFollowupMode(id, ...args) {
      return (await appFor(id)).setFollowupMode(...args);
    },
    async writePromptAttachment(id, input) {
      return (await appFor(id)).writePromptAttachment(input);
    },
    async readPromptAttachment(id, input) {
      const row = await stored(id);
      if (row.taskType === 'subagent_child' && row.parentID) {
        const parent = await appFor(row.parentID);
        await parent.readSubagentTranscript(id); // Native ownership check; never open a second child runtime.
        if (!input.messageId || !Number.isSafeInteger(input.attachmentIndex) || input.attachmentIndex < 0)
          throw new TypeError('A child attachment requires its native message and attachment index');
        const message = await sessionStore.messageWithParts({ sessionID: id, messageID: input.messageId });
        const part = message?.parts.filter((item) => item.type === 'file')[input.attachmentIndex];
        const ref =
          part?.metadata?.artifactUri ??
          (part?.url?.startsWith('zcode-artifact://') || isAbsolute(part?.url || '') ? part.url : undefined);
        if (!ref) throw new Error('The child attachment has no persisted readable reference');
        // Parent and child share the native artifact store. The child FilePart is
        // resolved above, so omit messageId when calling the parent's public reader.
        return parent.readPromptAttachment({ ref, mime: part.mime, maxBytes: input.maxBytes });
      }
      return (await appFor(id)).readPromptAttachment(input);
    },
    runtimeConfig() {
      assertOpen();
      return structuredClone(options.runtimeConfig ?? {});
    },
    configureRuntime(patch) {
      assertOpen();
      options.runtimeConfig = { ...options.runtimeConfig, ...structuredClone(patch) };
      return { requiresNewSession: true, activeSessionIds: [...apps.keys()] };
    },
    configureMcpServers(servers) {
      assertOpen();
      options.mcpServers = structuredClone(servers);
      return { requiresNewSession: true, activeSessionIds: [...apps.keys()] };
    },
    async listMcpServers(id) {
      return (await appFor(id)).listMcpServers();
    },
    async connectMcpServer(id, ...args) {
      return (await appFor(id)).connectMcpServer(...args);
    },
    async disconnectMcpServer(id, ...args) {
      return (await appFor(id)).disconnectMcpServer(...args);
    },
    async getSkillCatalog(id) {
      return (await appFor(id)).getSkillCatalog();
    },
    async listJobs(id) {
      return (await (await appFor(id)).runtime.getProjection()).backgroundTasks;
    },
    async readJob(id, workId) {
      return (await appFor(id)).readBackgroundBashOutput(workId, id);
    },
    async cancelJob(id, workId) {
      return (await appFor(id)).runtime.cancelBackgroundTask(workId);
    },
    async discoverSkills(cwd, discoverOptions) {
      assertOpen();
      const adapter = new sdk.NodeSkillAdapter(options.skillAdapterOptions);
      return adapter.discoverSkills({ workingDirectory: resolve(cwd) }, discoverOptions);
    },
    async close() {
      if (closed) return;
      closed = true;
      await Promise.allSettled([...opening.values()]);
      const results = await Promise.allSettled(
        [...apps.values()].map(({ app, lifecycle }) => {
          lifecycle.abort(new Error('ZCode kernel manager closed'));
          return app.close?.();
        }),
      );
      dynamicTools.clear();
      apps.clear();
      listeners.clear();
      if (!options.eventStore) eventStore.close();
      if (!options.sessionStore) sessionStore.close();
      const errors = results.filter((r) => r.status === 'rejected').map((r) => r.reason);
      if (errors.length) throw new AggregateError(errors, 'ZCode kernel close failed');
    },
  };
  return manager;
}
