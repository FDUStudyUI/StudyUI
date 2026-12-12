import { agentEvents } from '@deepseek-ai/dsh-agent';
import { appendPluginRecord } from '@deepseek-ai/dsh-session';
import { createScope, scopeTarget } from '@deepseek-ai/dsh-scope';
import { KernelUiProjection } from './ui-projection.js';
import { createUiAttachmentResolver } from './ui-attachments.js';
import { permissionSummary } from './ui-permission-summary.js';
import { browserQuestions, answeredInput } from './ui-user-questions.js';
import { catalogView, readNativeChildren } from './ui-subagents.js';

const asModel = (model) =>
  model && {
    provider: model.providerId,
    model: model.modelId,
    ...(model.options?.reasoningLevel ? { reasoningEffort: model.options.reasoningLevel } : {}),
  };
const messageText = (message) =>
  message.content
    .filter((p) => p.type === 'text')
    .map((p) => p.text)
    .join('\n');

/** Display/controller facade. Admission, queue consumption and execution belong to ZCodeApp. */
export class KernelUiAgent {
  constructor(ctx, manager, session, record, options = {}, restoredProjection) {
    this.id = session.id;
    this.session = session;
    this.manager = manager;
    this.options = options;
    this.record = record;
    this.status = 'idle';
    this.pending = new Set();
    this.queueItems = [];
    this.disposed = false;
    this.scope = createScope(ctx, this);
    this.ctx = this.scope.ctx;
    this.dispatch = agentEvents(ctx, this);
    this.permissionControllers = new Map();
    const store = ctx.get('attachments');
    this.attachmentStore = store;
    this.attachments = store ? createUiAttachmentResolver(manager, store) : null;
    this.model = {
      current: () => asModel(this.record.model),
      select: (selection) =>
        this.track(async () => {
          await manager.setModel(this.id, { providerId: selection.provider, modelId: selection.model });
          if (selection.reasoningEffort) await manager.setThoughtLevel(this.id, selection.reasoningEffort);
          this.session.append('model/selection', {
            provider: selection.provider,
            model: selection.model,
            ...(selection.reasoningEffort ? { reasoningEffort: selection.reasoningEffort } : {}),
          });
          await this.refresh();
        }),
    };
    const agent = this;
    this.inbox = {
      get nextTurn() {
        return agent.queueMessages('queue');
      },
      get nextStep() {
        return agent.queueMessages('guide');
      },
      clear: () =>
        this.track(async () => {
          await manager.clearQueueItems(this.id);
          await this.refresh();
        }),
      append: (target, message) => this.send(message, target, true),
      prepend: async (target, message) => {
        const before = this.queueMessages(target === 'next-step' ? 'guide' : 'queue')[0]?.id ?? null;
        const result = await this.send(message, target, false);
        await manager.reorderQueueItem(this.id, result.pendingInputId, before);
        await this.refresh();
        return result;
      },
      remove: async (id) => {
        if (!this.queueItems.some((item) => item.pendingInputId === id)) return false;
        return this.track(async () => {
          await manager.removeQueueItem(this.id, id);
          await this.refresh();
          return true;
        });
      },
      replace: async (id, message) => {
        if (!this.queueItems.some((item) => item.pendingInputId === id)) return false;
        return this.track(async () => {
          const input = await this.toInput(message);
          await manager.editQueueItem(this.id, id, input.text, { attachments: input.attachments });
          await this.refresh();
          return true;
        });
      },
      splice: async (target, start, count, inserted) => {
        const messages = target === 'next-step' ? this.inbox.nextStep : this.inbox.nextTurn;
        const removed = messages.slice(start, start + count);
        for (const message of removed) await this.inbox.remove(message.id);
        const before = messages[start + count]?.id ?? null;
        for (const message of inserted) {
          const result = await this.send(message, target, false);
          await manager.reorderQueueItem(this.id, result.pendingInputId, before);
        }
        await this.refresh();
        return removed;
      },
    };
    const projectionCallbacks = {
      model: asModel(record.model),
      append: (...args) => session.append(...args).seq,
      record: (type, data) => appendPluginRecord(session, type, data),
      stream: (frame) => this.dispatch.emit('agent/assistant-stream', { frame }),
      signal: (event) => this.signal(event),
    };
    this.projection = restoredProjection || new KernelUiProjection(projectionCallbacks);
    Object.assign(this.projection, projectionCallbacks);
  }

  queueMessages(delivery) {
    return this.queueItems
      .filter((item) => (item.delivery || item.intent?.delivery || 'queue') === delivery)
      .map((item) => ({
        id: item.pendingInputId,
        role: 'user',
        source: { kind: 'user', rpcId: item.inputId || item.pendingInputId },
        content: [{ type: 'text', text: item.input }],
      }));
  }

  async toInput(message) {
    const attachments = [];
    for (const block of message.content) {
      if (block.type === 'text') continue;
      if (block.type === 'file') {
        const path = this.attachmentStore.fileHostPath(block.attachment);
        if (!path) throw new Error('The uploaded file has no host path');
        attachments.push({
          type: 'file',
          path,
          filename: block.attachment.name,
          sizeBytes: block.attachment.bytes,
        });
      } else if (block.type === 'image') {
        const stored = await this.attachmentStore.readImage(block.attachment);
        const path = this.attachmentStore.imageHostPath(stored.ref);
        if (!path) throw new Error('The uploaded image has no local preview path');
        attachments.push({
          type: 'image',
          path,
          filename: block.attachment.name || 'image',
          mimeType: block.attachment.mediaType,
          sizeBytes: block.attachment.bytes,
        });
      } else {
        throw new Error(`Unsupported prompt content: ${block.type}`);
      }
    }
    return { text: messageText(message), ...(attachments.length ? { attachments } : {}) };
  }

  /** Own only host calls; the kernel owns every running turn and queue. */
  track(operation) {
    if (this.disposed) throw new Error('Session is closed');
    const pending = Promise.resolve().then(operation);
    this.pending.add(pending);
    void pending.then(
      () => this.pending.delete(pending),
      (error) => {
        this.pending.delete(pending);
        this.lastError = error;
        this.ctx.logger.error(`ZCode session ${this.id}: ${error.message}`);
        this.dispatch.emit('agent/error', {
          turn: this.projection.turn,
          step: this.projection.stepNumber || 0,
          error,
        });
        this.dispatch.emit('agent/status', { status: this.status });
      },
    );
    return pending;
  }

  async refresh() {
    this.record = await this.manager.get(this.id);
    this.queueItems = (await this.manager.queue(this.id)) || [];
    const status = this.record.status === 'idle' ? 'idle' : 'running';
    if (status !== this.status) {
      this.status = status;
      this.dispatch.emit('agent/status', { status });
    }
    this.dispatch.emit('agent/status', { status: this.status });
  }

  send(message, target = 'next-turn', wakeup = true) {
    if (!this.record.model?.modelId) throw new Error('请先在模型设置中选择可用模型。');
    return this.track(async () => {
      const input = await this.toInput(message);
      const result = await this.manager.send(this.id, input, {
        inputId: message.source?.rpcId || message.id,
        queueDelivery: target === 'next-step' ? 'guide' : 'queue',
        ...(!wakeup ? { requireQueue: true } : {}),
      });
      if (result.kind === 'rejected')
        throw Object.assign(new Error(`Prompt rejected: ${result.reason}`), { code: result.reason });
      if (result.kind === 'started_turn') {
        // ACK follows native admission, not generation completion. Keep lifecycle
        // cleanup observed even when the browser closes before the turn settles.
        this.track(async () => {
          try {
            await result.completion;
          } catch (error) {
            if (error.code !== 'TURN_CANCELLED') throw error;
          } finally {
            await this.refresh();
          }
        });
      }
      await this.refresh();
      return result;
    });
  }
  followup(message) {
    return this.send(message, 'next-turn', true);
  }
  steer(message) {
    return this.send(message, 'next-step', true);
  }
  inject(message) {
    return this.send(message, 'next-step', false);
  }

  cancel(_cause, { keepInbox = false } = {}) {
    this.maintenance?.abort();
    for (const controller of this.permissionControllers.values()) controller.abort();
    return this.track(async () => {
      if (!keepInbox) await this.manager.clearQueueItems(this.id);
      await this.manager.cancel(this.id);
      await this.refresh();
    });
  }
  async whenIdle() {
    while (this.pending.size) await Promise.allSettled([...this.pending]);
  }
  async runMaintenance(task) {
    if (this.status !== 'idle') throw new Error('Session is running');
    const controller = new AbortController();
    this.maintenance = controller;
    try {
      return await this.track(() => task(controller.signal));
    } finally {
      this.maintenance = null;
    }
  }

  async answerPermission(event) {
    const p = event.payload;
    if (!p.requestId || this.permissionControllers.has(p.requestId)) return;
    const controller = new AbortController();
    this.permissionControllers.set(p.requestId, controller);
    try {
      if (p.toolName === 'AskUserQuestion') {
        const answer = await this.ctx.waterfall(
          scopeTarget(this, this),
          'user-questions/request',
          {
            agent: this,
            questions: browserQuestions(p.input),
            signal: controller.signal,
            wait: { callId: p.toolCallId },
          },
          () => Promise.resolve({ answers: [] }),
        );
        if (!controller.signal.aborted)
          await this.manager.approve(this.id, p.requestId, {
            decision: 'allow',
            modifiedInput: answeredInput(p.input, answer),
            reason: 'User answered in WebUI',
          });
        return;
      }
      const outcome = await this.ctx.waterfall(
        scopeTarget(this, this),
        'approval/request',
        {
          agent: this,
          toolName: p.toolName,
          callId: p.toolCallId,
          reason: permissionSummary(p),
          signal: controller.signal,
        },
        () => Promise.resolve('unavailable'),
      );
      if (!controller.signal.aborted)
        await this.manager.approve(this.id, p.requestId, {
          decision: outcome === 'allowed-once' ? 'allow' : 'deny',
          reason: outcome === 'allowed-once' ? 'Approved once in WebUI' : 'Permission denied by user',
        });
    } finally {
      this.permissionControllers.delete(p.requestId);
    }
  }

  signal(event) {
    if (this.replaying) return;
    if (event.type === 'permission_requested') this.track(() => this.answerPermission(event));
    if (['permission_resolved', 'permission_denied'].includes(event.type)) {
      this.permissionControllers.get(event.payload.requestId)?.abort();
    }
    if (
      ['turn_started', 'turn_complete', 'turn_error', 'model_selected', 'session_mode_changed'].includes(
        event.type,
      ) ||
      event.type.startsWith('turn_steer_')
    )
      this.track(() => this.refresh());
  }

  async attach() {
    this.replaying = true;
    // Subscribe before reading; native event IDs make overlapping replay idempotent.
    this.detachEvents = this.manager.events(this.id, async (event) => {
      this.projection.accept(this.attachments ? await this.attachments.event(event) : event);
      if (
        this.manager.readSubagents &&
        (/subagent|background_task/.test(event.type) ||
          (event.type === 'tool_call_result' && ['Agent', 'SendMessage'].includes(event.payload.toolName)))
      ) {
        appendPluginRecord(this.session, 'plugin:zcode/subagents', {
          catalog: catalogView(await readNativeChildren(this.manager, this.id)),
        });
      }
    });
    try {
      const inherited = await this.manager.inheritedHistory(this.id);
      this.projection.acceptInherited(
        this.attachments ? await this.attachments.history(this.id, inherited) : inherited,
      );
      let after = 0;
      for (;;) {
        const batch = await this.manager.readEvents(this.id, { after, limit: 1000 });
        for (const event of batch)
          this.projection.accept(this.attachments ? await this.attachments.event(event) : event);
        if (batch.length < 1000) break;
        after = batch.at(-1).sequenceNumber;
      }
    } finally {
      this.replaying = false;
    }
    await this.refresh();
    for (const request of await this.manager.pendingPermissions(this.id)) {
      this.track(() => this.answerPermission({ payload: request }));
    }
  }

  async dispose() {
    if (this.disposed) return;
    this.maintenance?.abort();
    await this.cancel({ kind: 'disposed' }, { keepInbox: true });
    await this.whenIdle();
    this.disposed = true;
    this.detachEvents?.();
    await this.scope.dispose();
  }
}
