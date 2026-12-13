/** Rebuildable DSH display events from the canonical ZCode kernel event log. */
import { createHash } from 'node:crypto';
import { isAbsolute } from 'node:path';
import { nativeGoalRecord } from './ui-goal.js';
import { TODO_RECORD, nativeTodoResult } from './ui-teams.js';
import { nativeQuestionRecord } from './ui-user-questions.js';
import { CONTEXT_RECORD, nativeContextRecord, displayUsage } from './ui-context.js';

const textBlock = (text) => ({ type: 'text', text });
const jsonText = (value) => (typeof value === 'string' ? value : JSON.stringify(value ?? {}));
const failure = (value) => ({
  message: value?.message || value?.detail || 'Kernel execution failed',
  code: value?.code || 'KERNEL_ERROR',
});
const messageId = (event, role) =>
  createHash('sha256').update(`${event.sessionId}:${event.id}:${role}`).digest('hex').slice(0, 32);

export class KernelUiProjection {
  constructor({ append, record = () => {}, stream = () => {}, signal = () => {}, model = {} }) {
    this.append = append;
    this.record = record;
    this.stream = stream;
    this.signal = signal;
    this.model = model;
    this.seen = new Set();
    this.turns = new Map();
    this.turn = 0;
    this.step = null;
    this.revision = 0;
    this.closed = new Set();
    this.calls = new Map();
    this.queue = [];
  }

  write(type, data, surface = false) {
    return this.append(type, data, ...(surface ? [{ surfaceOp: 'append' }] : []));
  }

  updateQueue(next, canceled = false) {
    for (const [delivery, target] of [
      ['queue', 'next-turn'],
      ['guide', 'next-step'],
    ]) {
      const before = this.queue.filter((item) => (item.delivery || 'queue') === delivery);
      const after = next.filter((item) => (item.delivery || 'queue') === delivery);
      if (JSON.stringify(before) === JSON.stringify(after)) continue;
      this.write('agent/inbox/spliced', {
        target,
        start: 0,
        ...(before.length ? { removedCount: before.length } : {}),
        inserted: after.map((item) => ({
          id: item.pendingInputId,
          role: 'user',
          source: { kind: 'user', rpcId: item.inputId || item.pendingInputId },
          content: [textBlock(item.input || '')],
        })),
        ...(canceled ? { outcome: 'canceled' } : {}),
      });
    }
    this.queue = next;
  }

  /** Native forked messages precede this child's live event log; never persist this view. */
  acceptInherited(history, onMessage = () => {}) {
    if (this.inheritedAccepted) return;
    this.inheritedAccepted = true;
    let open = false,
      step = 0;
    const close = () => {
      if (open) this.write('turn/end', { turn: this.turn, reason: { kind: 'completed' } });
      open = false;
    };
    for (const message of history) {
      onMessage(message);
      if (message.role === 'user') {
        close();
        this.turn++;
        step = 0;
        open = true;
        this.write('turn/start', { turn: this.turn });
        this.write(
          'user/message',
          {
            id: message.id,
            role: 'user',
            source: { kind: 'user' },
            content: [textBlock(message.content), ...(message.uiAttachments || [])],
          },
          true,
        );
        continue;
      }
      if (!open) {
        this.turn++;
        open = true;
        this.write('turn/start', { turn: this.turn });
      }
      step++;
      this.write('step/start', { turn: this.turn, step });
      const parts = message.parts ?? [];
      const tools = parts.filter((part) => part.type === 'tool');
      const content = parts
        .filter((part) => ['text', 'thought'].includes(part.type))
        .map((part) => ({ type: part.type === 'thought' ? 'reasoning' : 'text', text: part.text }));
      if (!content.some((block) => block.type === 'text') && message.content)
        content.push(textBlock(message.content));
      for (const tool of tools)
        content.push({
          type: 'tool-call',
          id: tool.toolCallId,
          name: tool.toolName,
          arguments: jsonText(tool.input),
        });
      this.write(
        'assistant/message',
        {
          turn: this.turn,
          step,
          message: {
            id: message.id,
            role: 'assistant',
            content,
            source: {
              kind: 'model',
              provider: message.provider || this.model.provider || 'unconfigured',
              model: message.model || this.model.model || 'unconfigured',
            },
          },
          stream: [],
        },
        true,
      );
      for (const tool of tools) {
        this.write('tool/call', {
          turn: this.turn,
          step,
          callId: tool.toolCallId,
          name: tool.toolName,
          arguments: jsonText(tool.input),
        });
        this.write(
          'tool/result',
          {
            turn: this.turn,
            step,
            message: {
              id: `${message.id}:${tool.toolCallId}`,
              role: 'tool',
              source: { kind: 'tool', callId: tool.toolCallId },
              toolCallId: tool.toolCallId,
              isError: tool.status === 'failed',
              content: [textBlock(tool.error ?? tool.output ?? '')],
            },
          },
          true,
        );
      }
      this.write('step/end', { turn: this.turn, step });
    }
    close();
  }

  startStep(event) {
    if (this.step) return this.step;
    const turn = this.turns.get(event.turnId) || this.turn;
    this.step = {
      turn,
      number: (this.stepNumber = (this.stepNumber || 0) + 1),
      event,
      chunks: [],
      blocks: new Map(),
      committed: false,
      streamed: false,
      index: 0,
    };
    this.write('step/start', { turn, step: this.step.number });
    return this.step;
  }

  closeStep() {
    if (!this.step) return;
    this.write('step/end', { turn: this.step.turn, step: this.step.number });
    this.step = null;
  }

  streamChunk(event) {
    const step = this.startStep(event),
      payload = event.payload || {};
    const kind = payload.kind || (payload.delta ? 'text_delta' : 'finish');
    if (!['text_delta', 'reasoning_delta'].includes(kind)) return;
    const type = kind === 'reasoning_delta' ? 'reasoning' : 'text';
    const key = `${type}:${payload.partId || type}`;
    if (!step.blocks.has(key)) step.blocks.set(key, { type, text: '' });
    step.blocks.get(key).text += payload.delta || '';
    const blockIndex = [...step.blocks.keys()].indexOf(key);
    if (!step.streamed) {
      step.streamed = true;
      step.attemptId = `${event.sessionId}:${step.event.id}`;
      this.stream({
        type: 'start',
        attemptId: step.attemptId,
        revision: ++this.revision,
        turn: step.turn,
        step: step.number,
      });
    }
    const chunk = { type: `${type}-delta`, index: blockIndex, text: payload.delta || '' };
    const time = new Date(event.timestamp).getTime();
    step.chunks.push({ type: 'chunk', time, chunk });
    this.stream({
      type: 'chunk',
      attemptId: step.attemptId,
      revision: ++this.revision,
      index: step.index++,
      time,
      chunk,
    });
  }

  commitMessage(event, { interrupted = false } = {}) {
    const step = this.startStep(event);
    if (step.committed) return;
    const payload = event.payload || {};
    let blocks = [...step.blocks.values()].filter((block) => block.text.length);
    if (typeof payload.content === 'string') {
      const delivered = blocks
        .filter((block) => block.type === 'text')
        .map((block) => block.text)
        .join('');
      if (delivered !== payload.content) {
        blocks = blocks.filter((block) => block.type !== 'text');
        if (payload.content) blocks.push(textBlock(payload.content));
      }
    }
    if (!blocks.length && !payload.toolCalls?.length) return;
    for (const call of payload.toolCalls || [])
      blocks.push({
        type: 'tool-call',
        id: call.id || call.toolCallId,
        name: call.name || call.toolName,
        arguments: jsonText(call.arguments ?? call.input),
      });
    const seq = this.write(
      'assistant/message',
      {
        turn: step.turn,
        step: step.number,
        message: {
          id: messageId(step.event, 'assistant'),
          role: 'assistant',
          content: blocks,
          source: {
            kind: 'model',
            provider: this.model.provider || 'unconfigured',
            model: this.model.model || 'unconfigured',
          },
        },
        stream: step.chunks,
        ...(payload.usage ? { usage: displayUsage(payload.usage) } : {}),
        ...(interrupted ? { interrupted: true } : {}),
      },
      true,
    );
    step.committed = true;
    if (step.streamed)
      this.stream({
        type: 'end',
        attemptId: step.attemptId,
        revision: ++this.revision,
        index: step.index,
        outcome: { kind: 'committed', eventType: 'assistant/message', seq },
      });
  }

  finish(event, reason) {
    const key = event.turnId || this.turn;
    if (this.closed.has(key)) return;
    this.closed.add(key);
    if (this.step && !this.step.committed)
      this.commitMessage(event, { interrupted: reason.kind !== 'completed' });
    this.closeStep();
    this.write('turn/end', { turn: this.turns.get(event.turnId) || this.turn, reason });
  }

  workspace(event, summary) {
    if (!summary?.items?.length) return;
    this.write('workspace/changes', {
      turn: this.turns.get(event.turnId) || this.turn,
      nativeTurnId: event.turnId,
      nativeSummary: summary,
    });
  }

  accept(event) {
    if (this.seen.has(event.id)) return;
    this.seen.add(event.id);
    const p = event.payload || {};
    const goal = nativeGoalRecord(event);
    if (goal !== undefined) this.record('plugin:zcode/goal', goal);
    const question = nativeQuestionRecord(event);
    if (question) this.record('plugin:zcode/question', question);
    const context = nativeContextRecord(event);
    if (context) this.record(CONTEXT_RECORD, context);
    if (p.querySource && !['main_turn', 'subagent'].includes(p.querySource)) return;
    switch (event.type) {
      case 'turn_steer_queued': {
        const index = this.queue.findIndex((item) => item.pendingInputId === p.pendingInputId);
        const next = [...this.queue];
        if (index < 0) next.push(p);
        else next[index] = { ...next[index], ...p };
        this.updateQueue(next);
        break;
      }
      case 'turn_steer_delivery_changed':
        this.updateQueue(
          this.queue.map((item) =>
            item.pendingInputId === p.pendingInputId ? { ...item, delivery: p.admittedDelivery } : item,
          ),
        );
        break;
      case 'turn_steer_reordered': {
        const order = new Map(p.orderedPendingInputIds.map((id, i) => [id, i]));
        this.updateQueue(
          [...this.queue].sort(
            (a, b) => (order.get(a.pendingInputId) ?? Infinity) - (order.get(b.pendingInputId) ?? Infinity),
          ),
        );
        break;
      }
      case 'turn_steer_drained':
      case 'turn_steer_discarded':
        this.updateQueue(
          this.queue.filter((item) => !p.pendingInputIds.includes(item.pendingInputId)),
          event.type === 'turn_steer_discarded',
        );
        break;
      case 'session_created':
      case 'session_mode_changed':
        this.write('permission/preset', { preset: p.mode === 'plan' ? 'build' : p.mode });
        this.write('plan/mode', { active: p.planEnabled ?? p.mode === 'plan' });
        break;
      case 'session_title_updated':
        this.write('session/title', { title: p.title, messageSeqs: [], source: { kind: 'user' } });
        break;
      case 'turn_started': {
        // Native turnNumber is zero-based. Browser coordinates are rebuilt from
        // ordered turn identities so zero cannot alias the following turn.
        this.turn++;
        this.turns.set(event.turnId, this.turn);
        this.stepNumber = 0;
        this.write('turn/start', { turn: this.turn });
        if (p.inputVisibility !== 'hidden')
          this.write(
            'user/message',
            {
              id: p.messageId || messageId(event, 'user'),
              role: 'user',
              source: {
                kind: !p.input && !p.attachments?.length ? 'retry' : 'user',
                ...(p.inputId ? { rpcId: p.inputId } : {}),
              },
              content: [textBlock(p.input || ''), ...(p.uiAttachments || [])],
            },
            true,
          );
        break;
      }
      case 'model_selected': {
        const selection = p.modelSelection;
        if (selection) {
          this.model = {
            provider: selection.providerId,
            model: selection.modelId,
            ...(p.effectiveReasoningLevel ? { reasoningEffort: p.effectiveReasoningLevel } : {}),
          };
          this.write('model/selection', this.model);
        }
        break;
      }
      case 'model_request':
        this.closeStep();
        if (p.providerId && p.modelId) {
          this.model = { provider: p.providerId, model: p.modelId };
          this.write('model/selection', this.model);
        }
        this.startStep(event);
        break;
      case 'model_streaming':
        this.streamChunk(event);
        break;
      case 'workspace_file_change_summary':
        this.workspace(event, p);
        break;
      case 'model_complete':
        this.workspace(event, p.fileChanges);
        this.commitMessage(event);
        break;
      case 'assistant_message':
        this.commitMessage(event);
        break;
      case 'tool_call_scheduled': {
        const step = this.startStep(event);
        if (this.calls.has(p.toolCallId)) break;
        this.calls.set(p.toolCallId, {
          turn: step.turn,
          step: step.number,
          name: p.toolName,
          input: p.input,
        });
        this.write('tool/call', {
          turn: step.turn,
          step: step.number,
          callId: p.toolCallId,
          name: p.toolName,
          arguments: jsonText(p.input),
        });
        break;
      }
      case 'tool_call_result':
      case 'tool_call_error': {
        const call = this.calls.get(p.toolCallId);
        if (!call) throw new Error(`Kernel result has no preceding tool call: ${p.toolCallId}`);
        const result = p.result || {};
        const failed = event.type === 'tool_call_error' || result.success === false;
        if (!failed) {
          let content = result.content;
          try {
            content = typeof content === 'string' ? JSON.parse(content) : content;
          } catch {}
          const artifacts = content?.artifacts || content?.result?.artifacts || [];
          const files = new Map();
          for (const item of Array.isArray(artifacts) ? artifacts : []) {
            if (typeof item?.path === 'string' && isAbsolute(item.path))
              files.set(item.path, { path: item.path, description: item.name || '' });
          }
          let input = call.input;
          try {
            input = typeof input === 'string' ? JSON.parse(input) : input;
          } catch {}
          if (['Write', 'Edit'].includes(call.name) && typeof input?.file_path === 'string')
            files.set(input.file_path, { path: input.file_path });
          if (files.size)
            this.write('deliverables/presented', {
              turn: call.turn,
              callId: p.toolCallId,
              files: [...files.values()],
            });
        }
        if (!failed && call.name === 'TodoWrite') {
          const output = nativeTodoResult(result.content);
          if (output) this.record(TODO_RECORD, output);
        }
        this.write(
          'tool/result',
          {
            turn: call.turn,
            step: call.step,
            message: {
              id: messageId(event, 'tool'),
              role: 'tool',
              source: { kind: 'tool', callId: p.toolCallId },
              toolCallId: p.toolCallId,
              isError: failed,
              content: [
                textBlock(failed ? failure(p.error || result.error).message : jsonText(result.content)),
              ],
            },
            ...(failed
              ? {
                  error: {
                    name: 'KernelToolError',
                    code: failure(p.error || result.error).code,
                    reason: failure(p.error || result.error).message,
                  },
                }
              : {}),
            ...(result.display ? { meta: result.display } : {}),
          },
          true,
        );
        break;
      }
      case 'turn_error':
        this.finish(event, { kind: 'error', error: failure(p.error) });
        break;
      case 'turn_complete': {
        const reason =
          p.resultType === 'cancelled'
            ? { kind: 'aborted', reason: { kind: 'user' } }
            : p.resultType === 'success'
              ? { kind: 'completed' }
              : {
                  kind: 'error',
                  error: { message: `Kernel ended: ${p.resultType}`, code: p.resultType || 'KERNEL_ERROR' },
                };
        this.finish(event, reason);
        break;
      }
    }
    this.signal(event);
  }
}
