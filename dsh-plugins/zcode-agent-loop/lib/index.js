/** ZCode owns execution; these services adapt the existing WebUI contracts. */
import { Service } from '@deepseek-ai/cordis';
import { readFile, writeFile } from 'node:fs/promises';
import { LlmAdapter } from '@deepseek-ai/dsh-llm';
import { modelSelectionProjectionDefinition } from '@deepseek-ai/dsh-agent';
import { createKernelManager, loadKernelSdk } from './kernel-manager.js';
import { createKernelSchedule } from './kernel-schedule.js';
import {
  foldSessionTitle,
  normalizeSessionTitle,
  SessionTitleInvalidError,
  titleProjectionDefinition,
} from '@deepseek-ai/dsh-session-title';
import { KernelUiAgent } from './ui-agent.js';
import { Session, SESSION_FORMAT_VERSION, appendPluginRecord } from '@deepseek-ai/dsh-session';
import { createKernelUiSnapshot } from './ui-persistence.js';

export const name = 'zcode-kernel';

export class ZcodeKernel extends Service {
  constructor(ctx, config = {}) {
    super(ctx, 'zcodeKernel');
    this.config = config;
  }
  async [Service.init]() {
    console.error('[zcode-kernel] init start');
    if (this.config.modelsConfigPath) {
      try {
        this.config.models = JSON.parse(await readFile(this.config.modelsConfigPath, 'utf8')).models;
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
      }
    }
    console.error('[zcode-kernel] models loaded:', (this.config.models || []).length);
    const manifestPath = this.config.manifestPath || process.env.STUDYUI_ZCODE_MANIFEST;
    const storageRoot = this.config.storageRoot || process.env.STUDYUI_ZCODE_STORAGE;
    const sdk = this.config.sdk ?? (await loadKernelSdk(manifestPath));
    console.error('[zcode-kernel] sdk loaded');
    this.schedule = await createKernelSchedule({
      sdk,
      storageRoot,
      cwd: this.config.cwd || process.cwd(),
      onError: (error) => this.ctx.logger.error(error),
    });
    try {
      this.manager = await createKernelManager({
        ...this.config,
        sdk,
        manifestPath,
        storageRoot,
        automationPort: this.schedule.port,
        onListenerError: (error) => this.ctx.logger.error(error),
      });
    } catch (error) {
      await this.schedule.close();
      throw error;
    }
    console.error('[zcode-kernel] manager created');
    this.schedule.bind(this.manager);
    console.error('[zcode-kernel] schedule bound');
    this.ctx.effect(
      () => async () => {
        await this.schedule.close();
        await this.manager.close();
      },
      'zcode-kernel.close',
    );
    for (const svc of [
      'sessions',
      'agents',
      'llm',
      'agentDefaultModel',
      'attachments',
      'sessionProjections',
      'agentLoop',
      'workspaceRegistry',
      'sessionController',
      'terminalController',
      'workspaceFiles',
    ]) {
      console.error('[zcode-probe]', svc, Boolean(this.ctx.get(svc)));
    }
    console.error('[zcode-kernel] init done');
  }
}

/** Model metadata only. All generation calls are admitted by the kernel. */
class KernelModelCatalog extends LlmAdapter {
  constructor(models) {
    super();
    this.models = models;
  }
  providerInfo(provider) {
    return { id: provider, name: provider };
  }
  async listModels(provider) {
    return this.models
      .filter((m) => m.providerId === provider)
      .map((m) => ({
        provider,
        id: m.modelId,
        name: m.name || m.modelId,
        contextWindow: m.contextWindow || 128000,
        inputModalities: m.inputModalities || [
          'text',
          ...(m.inputFormat?.supportsImage || m.properties?.inputFormat?.supportsImage ? ['image'] : []),
        ],
      }));
  }
  async resolveModel(provider, model) {
    const found = (await this.listModels(provider)).find((m) => m.id === model);
    if (!found) throw new Error(`Model is not configured: ${provider}/${model}`);
    return found;
  }
  async *stream() {
    throw new Error('Model execution must use ZCode session admission');
  }
}

export class ZcodeUiAgents extends Service {
  static inject = [
    'zcodeKernel',
    'sessions',
    'agents',
    'llm',
    'agentDefaultModel',
    'attachments',
    'sessionProjections',
  ];
  constructor(ctx) {
    super(ctx, 'agentLoop');
  }
  async [Service.init]() {
    console.error('[zcode-agentLoop] init start');
    this.kernelCtx = this.ctx;
    this.host = this.ctx.zcodeKernel;
    this.sessions = this.ctx.sessions;
    this.attachments = this.ctx.attachments;
    this.agents = this.ctx.agents;
    this.llm = this.ctx.llm;
    this.defaults = this.ctx.agentDefaultModel;
    this.manager = this.ctx.zcodeKernel.manager;
    await this.ctx.sessionProjections.register(modelSelectionProjectionDefinition);
    this.handles = new Map();
    console.error('[zcode-agentLoop] init done');
    this.attaching = new Map();
    try {
      this.ctx.effect(() => this.ctx.agents.setFactory(this), 'zcode-ui.factory');
      console.error('[zcode-agentLoop] factory registered');
      this.refreshCatalog();
      console.error('[zcode-agentLoop] catalog refreshed');
    } catch (error) {
      console.error('[zcode-agentLoop] post-init error', error);
      throw error;
    }
    // Archive membership is UI metadata. Its execution interlock applies before
    // native admission, including schedule/API calls that do not use this Agent.
    this.ctx.inject(['workspaceRegistry'], (archiveCtx) => {
      const registry = archiveCtx.workspaceRegistry;
      archiveCtx.effect(
        () =>
          this.manager.setAdmissionGuard(async (id) => {
            let info = await this.manager.get(id);
            const visited = new Set();
            while (info && !visited.has(info.id)) {
              visited.add(info.id);
              if (registry.archivedSessionIds.includes(info.id))
                throw Object.assign(new Error('Session is archived; restore it before running work'), {
                  code: 'SESSION_ARCHIVED',
                });
              if (!['subagent', 'subagent_child'].includes(info.taskType) || !info.parentSessionId) break;
              info = await this.manager.get(info.parentSessionId);
            }
          }),
        'zcode-ui.archive-admission',
      );
      archiveCtx.on('workspace/session-archived', async ({ sessionId }) => {
        const agent = this.agents.get(sessionId);
        if (agent) await agent.cancel({ kind: 'user' });
        else {
          await this.manager.clearQueueItems(sessionId);
          await this.manager.cancel(sessionId);
        }
      });
    });
  }
  refreshCatalog() {
    this.catalogHandle?.();
    const models = this.manager.models();
    const enabled = this.ctx.zcodeKernel?.config?.modelCatalog !== false;
    const registered = new Set(this.llm.listProviders().map((provider) => provider.id));
    const providers = [...new Set(models.map((m) => m.providerId))].filter((id) => !registered.has(id));
    this.catalogHandle =
      enabled && providers.length
        ? this.llm.registerAdapter(providers, new KernelModelCatalog(models))
        : null;
  }
  async ensureAttached(id) {
    const live = this.agents.get(id);
    if (live) return live;
    if (!this.attaching.has(id)) {
      const attaching = this.agents.resume({ resumeSessionId: id }).then((handle) => handle.agent);
      this.attaching.set(id, attaching);
      void attaching.finally(() => this.attaching.delete(id)).catch(() => {});
    }
    return this.attaching.get(id);
  }
  async createAgent(ownerCtx, options) {
    options.signal?.throwIfAborted();
    const model = options.agentOptions || this.defaults.currentSelection();
    const input = {
      id: options.sessionId,
      cwd: options.meta?.cwd || process.cwd(),
      mode: this.host.config.runtimeConfig?.mode || 'build',
      ...(model?.provider && model?.model
        ? {
            model: {
              providerId: model.provider,
              modelId: model.model,
              ...(model.reasoningEffort ? { options: { reasoningLevel: model.reasoningEffort } } : {}),
            },
          }
        : {}),
    };
    let record;
    if (options.meta?.parentSession) {
      const prefix = (options.seed || []).slice(0, options.inheritedEventCount);
      const end = prefix.findLast((e) => e.type === 'turn/end');
      const start = prefix.findLast((e) => e.type === 'turn/start');
      if (!end || end.data.reason.kind !== 'completed' || start?.seq > end.seq) {
        throw new Error('Choose a completed turn to create a conversation branch');
      }
      const user = prefix.findLast((e) => e.type === 'user/message' && e.seq > start.seq && e.seq < end.seq);
      if (!user) throw new Error('Fork target has no persisted user input');
      record = await this.manager.fork(options.meta.parentSession, {
        id: options.sessionId,
        afterUserMessageId: user.data.id,
      });
    } else record = await this.manager.create(input);
    return this.publish(ownerCtx, record, options, 'create');
  }
  async resume(ownerCtx, options) {
    options.signal?.throwIfAborted();
    return this.publish(ownerCtx, await this.manager.resume(options.resumeSessionId), options, 'resume');
  }
  async publish(ownerCtx, record, options, source) {
    const lineage = record.parentSessionId ? { parentSession: record.parentSessionId } : {};
    const snapshot = await createKernelUiSnapshot({
      id: record.id,
      manager: this.manager,
      Session,
      appendPluginRecord,
      attachmentStore: this.attachments,
      header: {
        version: SESSION_FORMAT_VERSION,
        id: record.id,
        cwd: record.cwd,
        createdAt: record.createdAt,
        isSeeded: false,
        ...lineage,
      },
    });
    const session = this.sessions.prepare(record.id, {
      seed: snapshot.events,
      meta: { cwd: record.cwd, createdAt: record.createdAt, ...lineage },
    });
    const detachSession = this.sessions.enter(session);
    const agent = new KernelUiAgent(
      this.kernelCtx,
      this.manager,
      session,
      record,
      options.agentOptions,
      snapshot.projection,
    );
    let detachAgent;
    let disposing;
    const dispose = () =>
      (disposing ??= (async () => {
        try {
          await agent.dispose();
        } finally {
          detachAgent?.();
          detachSession();
          this.handles.delete(record.id);
        }
      })());
    try {
      this.sessions.announce(session);
      await agent.attach();
      const commit = await options.setup?.(agent.ctx, agent);
      options.signal?.throwIfAborted();
      await commit?.commit();
      detachAgent = this.agents.enter(agent);
      await this.agents.announce(agent, source);
      ownerCtx.effect(() => dispose, `zcode-ui.session(${record.id})`);
      this.handles.set(record.id, { agent, dispose });
      return { agent, dispose };
    } catch (error) {
      await dispose();
      throw error;
    }
  }
  async whenIdle() {
    await Promise.all([...this.handles.values()].map((h) => h.agent.whenIdle()));
  }
}

export class KernelDefaultModel extends Service {
  static inject = ['zcodeKernel'];
  constructor(ctx) {
    super(ctx, 'agentDefaultModel');
  }
  [Service.init]() {
    this.host = this.ctx.zcodeKernel;
  }
  currentSelection() {
    const model = this.host.manager.models()[0];
    return model ? { provider: model.providerId, model: model.modelId } : { provider: '', model: '' };
  }
  async saveSelection(next) {
    const host = this.host;
    const models = host.config.models || [];
    const selected = models.find((m) => m.providerId === next.provider && m.modelId === next.model);
    if (!selected) throw new Error('Choose a configured model');
    const ordered = [selected, ...models.filter((m) => m !== selected)];
    await host.manager.configureModels(ordered);
    host.config.models = ordered;
    if (host.config.modelsConfigPath)
      await writeFile(host.config.modelsConfigPath, JSON.stringify({ models: ordered }, null, 2), {
        mode: 0o600,
      });
  }
}

/** Title edits go through native persistence; DSH receives only the event projection. */
export class KernelSessionTitle extends Service {
  static inject = ['zcodeKernel', 'sessionProjections'];
  constructor(ctx) {
    super(ctx, 'sessionTitle');
  }
  async [Service.init]() {
    this.manager = this.ctx.zcodeKernel.manager;
    await this.ctx.sessionProjections.register(titleProjectionDefinition);
  }
  get(session) {
    return foldSessionTitle(session.snapshotEvents());
  }
  async rename(session, raw) {
    const title = normalizeSessionTitle(raw, 512);
    if (!title) throw new SessionTitleInvalidError('请填写会话名称。');
    await this.manager.rename(session.id, title);
    const snapshot = this.get(session);
    if (snapshot?.title !== title) throw new Error('Native title event has not reached the live session');
    return snapshot;
  }
}

export function apply(ctx, config = {}) {
  ctx.plugin(ZcodeKernel, config);
  ctx.plugin(KernelDefaultModel);
  ctx.plugin(KernelSessionTitle);
  ctx.plugin(ZcodeUiAgents);
}
