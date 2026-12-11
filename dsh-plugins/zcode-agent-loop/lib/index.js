/**
 * Cordis plugin that will provide the DSH `agentLoop` service backed by the
 * ZCode agent loop.
 *
 * Stage 1 is a skeleton: the service name, injection and runner plumbing are
 * in place, while the DSH session contract (turn, tool events, approvals) is
 * still marked not-wired. The profile must disable `agent-loop` before this
 * plugin is enabled, otherwise two providers claim the same service name.
 */
import { Service } from 'cordis';

import { runZcode } from './zcode-client.js';

export const name = 'zcode-agent-loop';
export const inject = ['sessions'];

export class ZcodeAgentLoopNotWired extends Error {
  constructor(method) {
    super(`zcode-agent-loop: ${method}() is not wired yet (stage 1 skeleton)`);
    this.name = 'ZcodeAgentLoopNotWired';
    this.code = 'ZCODE_AGENT_LOOP_NOT_WIRED';
    this.method = method;
  }
}

export class ZcodeAgentLoop extends Service {
  constructor(ctx, config = {}) {
    super(ctx, 'agentLoop');
    this.config = config;
  }

  async create() {
    throw new ZcodeAgentLoopNotWired('create');
  }

  async createAgent() {
    throw new ZcodeAgentLoopNotWired('createAgent');
  }

  async initializeAgent() {
    throw new ZcodeAgentLoopNotWired('initializeAgent');
  }

  async kick() {
    throw new ZcodeAgentLoopNotWired('kick');
  }

  async turn() {
    throw new ZcodeAgentLoopNotWired('turn');
  }

  async resume() {
    throw new ZcodeAgentLoopNotWired('resume');
  }

  async whenIdle() {
    return undefined;
  }

  /**
   * Drive one ZCode turn. Stage 2 will map the result onto DSH session events
   * (assistant/message, turn/end) instead of returning it to the caller.
   */
  async runTurn(prompt, options = {}) {
    return runZcode({
      prompt,
      cwd: this.config.cwd,
      bin: this.config.bin,
      timeoutMs: this.config.timeoutMs,
      ...options,
    });
  }
}

export function apply(ctx, config = {}) {
  ctx.plugin(ZcodeAgentLoop, config);
}
