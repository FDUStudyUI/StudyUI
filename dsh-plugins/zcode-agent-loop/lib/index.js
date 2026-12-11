/**
 * Cordis plugin that provides the DSH `agentLoop` service backed by the ZCode
 * agent loop.
 *
 * The factory prepares a DSH session for each agent, registers the agent in the
 * registry, and bridges `user/message` events to a ZCode CLI turn: the reply is
 * written back as `assistant/message` followed by `turn/end`. Tool events and
 * approvals are not projected yet (stage 3).
 */
import { Service } from '@deepseek-ai/cordis';
import { createAssistantMessage } from '@deepseek-ai/dsh-llm';

import { runZcode, userText } from './zcode-client.js';

export const name = 'zcode-agent-loop';
export const inject = ['sessions', 'agents'];

const MODEL_SOURCE = 'zcode-agent-loop';

export class ZcodeAgentLoop extends Service {
  static inject = ['sessions', 'agents'];

  constructor(ctx, config = {}) {
    super(ctx, 'agentLoop');
    this.config = config;
    this.running = new Map();
  }

  async [Service.init]() {
    this.ctx.effect(() => this.ctx.agents.setFactory(this), 'zcode-agent-loop: factory');
  }

  async create(id, options = {}, meta = {}) {
    const handle = await this.createAgent(this.ctx, {
      sessionId: id,
      agentOptions: options,
      meta: meta?.cwd === undefined ? undefined : { cwd: meta.cwd },
    });
    return handle.agent;
  }

  async createAgent(ownerCtx, options) {
    const session = this.ctx.sessions.prepare(options.sessionId, {
      ...(options.seed === undefined ? {} : { seed: options.seed }),
      ...(options.meta === undefined ? {} : { meta: options.meta }),
    });
    const agent = {
      id: options.sessionId,
      session,
      followup: (input) => session.append('user/message', input, { surfaceOp: 'append' }),
      whenIdle: () => this.running.get(session.id) ?? Promise.resolve(),
    };
    const detachSession = this.ctx.sessions.enter(session);
    const detachAgent = this.ctx.agents.enter(agent);
    const off = this.ctx.on('session/event', (subject, event) => {
      if (subject !== session || event.type !== 'user/message') return;
      this.enqueue(session, event);
    });
    let disposed = false;
    const dispose = async () => {
      if (disposed) return;
      disposed = true;
      off();
      detachAgent();
      detachSession();
      this.running.delete(session.id);
    };
    try {
      this.ctx.sessions.announce(session);
      await this.ctx.agents.announce(agent, 'create');
    } catch (error) {
      await dispose();
      throw error;
    }
    return { agent, dispose };
  }

  async resume(ownerCtx, options) {
    const session = this.ctx.sessions.prepare(options.resumeSessionId, {});
    const agent = {
      id: options.resumeSessionId,
      session,
      followup: (input) => session.append('user/message', input, { surfaceOp: 'append' }),
      whenIdle: () => this.running.get(session.id) ?? Promise.resolve(),
    };
    const detachSession = this.ctx.sessions.enter(session);
    const detachAgent = this.ctx.agents.enter(agent);
    const off = this.ctx.on('session/event', (subject, event) => {
      if (subject !== session || event.type !== 'user/message') return;
      this.enqueue(session, event);
    });
    let disposed = false;
    const dispose = async () => {
      if (disposed) return;
      disposed = true;
      off();
      detachAgent();
      detachSession();
      this.running.delete(session.id);
    };
    try {
      this.ctx.sessions.announce(session);
      await this.ctx.agents.announce(agent, 'resume');
    } catch (error) {
      await dispose();
      throw error;
    }
    return { agent, dispose };
  }

  enqueue(session, event) {
    const previous = this.running.get(session.id) ?? Promise.resolve();
    const next = previous.then(() => this.handleTurn(session, event)).catch(() => {});
    this.running.set(session.id, next);
    next.finally(() => {
      if (this.running.get(session.id) === next) this.running.delete(session.id);
    });
  }

  async handleTurn(session, event) {
    const prompt = userText(event.data);
    if (prompt.length === 0) return;
    const boundary = this.ctx.agents.turnBoundaryOf(session);
    const turn = boundary.lastTurn + 1;
    try {
      session.append('turn/start', { turn });
    } catch (error) {
      return;
    }
    const result = await runZcode({
      prompt,
      cwd: this.config.cwd,
      bin: this.config.bin,
      binArgs: this.config.binArgs,
      timeoutMs: this.config.timeoutMs,
      args: this.config.args,
      env: this.config.env,
    });
    if (!result.ok) {
      const message = result.timedOut
        ? 'ZCode turn timed out'
        : result.stderr.trim() || `ZCode exited ${result.exitCode}`;
      this.appendEnd(session, turn, { kind: 'error', error: { message, code: 'ZCODE_TURN_FAILED' } });
      return;
    }
    try {
      session.append(
        'assistant/message',
        {
          turn,
          step: 1,
          message: createAssistantMessage({
            content: [{ type: 'text', text: result.text }],
            source: {
              kind: 'model',
              provider: MODEL_SOURCE,
              model: this.config.model ?? 'deepseek-v4.1-flash',
            },
          }),
          stream: [],
          ...(result.usage === null ? {} : { usage: result.usage }),
        },
        { surfaceOp: 'append' },
      );
    } catch (error) {
      this.appendEnd(session, turn, {
        kind: 'error',
        error: { message: String(error), code: 'ZCODE_APPEND_FAILED' },
      });
      return;
    }
    this.appendEnd(session, turn, { kind: 'completed' });
  }

  appendEnd(session, turn, reason) {
    try {
      session.append('turn/end', { turn, reason });
    } catch {
      // The session may already be disposed while the turn is settling.
    }
  }

  /**
   * Drive one ZCode turn without writing session events. Kept for diagnostics
   * and for the stage 3 app-server transport.
   */
  async runTurn(prompt, options = {}) {
    return runZcode({
      prompt,
      cwd: this.config.cwd,
      bin: this.config.bin,
      binArgs: this.config.binArgs,
      timeoutMs: this.config.timeoutMs,
      ...options,
    });
  }

  async whenIdle() {
    await Promise.all([...this.running.values()]);
  }
}

export function apply(ctx, config = {}) {
  ctx.plugin(ZcodeAgentLoop, config);
}
