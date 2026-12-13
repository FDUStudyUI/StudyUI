import { basename } from 'node:path';
import { expose } from './ui-controls.js';
import { nativeTerminalHandle } from './kernel-terminal.js';

export const name = 'zcode-ui-terminal';
export const inject = ['zcodeKernel', 'typert'];
const limits = {
  maxInputBytes: 65536,
  maxBufferedBytes: 2097152,
  maxCols: 500,
  maxRows: 200,
  scrollback: 1000,
};
const wait = (signal) =>
  new Promise((resolve) => {
    if (signal.aborted) return resolve();
    signal.addEventListener('abort', resolve, { once: true });
  });

export function mountUiTerminal(ctx, { TypertRemoteService, Remote, RemoteError, BrowserTerminal, sdk }) {
  class TerminalController extends TypertRemoteService {
    constructor(context) {
      super(context, 'terminalController', { namespace: 'terminal' });
      this.native = sdk.createTerminalService({ settingService: { get: async () => ({}) } });
      this.owners = new Map();
      this.watchers = new Map();
      this.lifetime = new AbortController();
      context.effect(
        () => async () => {
          this.lifetime.abort();
          await Promise.all(
            [...this.owners.values()].flatMap((owner) =>
              [...owner.terminals.values()].map((t) => t.dispose()),
            ),
          );
          this.native.disposeAll();
        },
        'zcode-terminal.close',
      );
    }
    owner(agent) {
      let owner = this.owners.get(agent.id);
      if (!owner) {
        owner = { terminals: new Map(), pending: new Map(), closed: new Set() };
        this.owners.set(agent.id, owner);
        agent.ctx.effect(
          () => async () => {
            await Promise.allSettled(owner.pending.values());
            await Promise.all([...owner.terminals.values()].map((t) => t.dispose()));
            this.owners.delete(agent.id);
            this.changed(agent.id);
          },
          'zcode-terminal.owner',
        );
      }
      return owner;
    }
    terminal(sessionId, id) {
      const owner = this.owners.get(sessionId),
        terminal = owner?.terminals.get(id);
      if (!terminal || owner.closed.has(id))
        throw new RemoteError('terminal/unavailable', '终端已关闭。', {});
      return terminal;
    }
    changed(sessionId) {
      for (const callback of this.watchers.get(sessionId) || []) callback();
    }
    async environment(agent, signal) {
      signal.throwIfAborted();
      return { cwd: (await ctx.zcodeKernel.manager.get(agent.id)).cwd, ...limits };
    }
    async shells(agent, signal) {
      signal.throwIfAborted();
      await ctx.zcodeKernel.manager.get(agent.id);
      const path = sdk.resolveTerminalShell();
      return [{ path, name: basename(path), args: [] }];
    }
    list(sessionId) {
      return [...(this.owners.get(sessionId)?.terminals.values() || [])].map((t) => t.info);
    }
    async create(agent, request, signal) {
      signal.throwIfAborted();
      this.lifetime.signal.throwIfAborted();
      if (!/^[\w-]{1,128}$/.test(request.id)) throw new TypeError('Invalid terminal identity');
      if (
        !Number.isInteger(request.cols) ||
        request.cols < 2 ||
        request.cols > limits.maxCols ||
        !Number.isInteger(request.rows) ||
        request.rows < 1 ||
        request.rows > limits.maxRows
      )
        throw new TypeError('Invalid terminal dimensions');
      const owner = this.owner(agent);
      if (owner.closed.has(request.id)) throw new RemoteError('terminal/unavailable', '终端已关闭。', {});
      if (owner.terminals.has(request.id)) return owner.terminals.get(request.id).info;
      if (owner.pending.has(request.id)) return owner.pending.get(request.id);
      if (owner.terminals.size + owner.pending.size >= 8)
        throw new RemoteError('terminal/limit-reached', '已达到当前会话的终端数量上限。', { limit: 8 });
      const launch = (async () => {
        const shell = (await this.shells(agent, signal))[0];
        if (request.shellPath && request.shellPath !== shell.path)
          throw new TypeError('请选择当前 Linux 环境提供的默认 Shell。');
        const { cwd } = await this.environment(agent, signal);
        const native = await this.native.create({ cols: request.cols, rows: request.rows, cwd });
        const terminal = new BrowserTerminal(
          nativeTerminalHandle(this.native, native.id),
          {
            id: request.id,
            title: basename(native.shell),
            shell: { path: native.shell, name: basename(native.shell), args: [] },
            cwd,
            cols: request.cols,
            rows: request.rows,
            state: 'running',
            exitCode: null,
            origin: 'user',
            control: 'user',
          },
          limits.scrollback,
          limits.maxBufferedBytes,
        );
        if (signal.aborted || owner.closed.has(request.id) || this.lifetime.signal.aborted) {
          await terminal.dispose();
          throw new RemoteError('terminal/unavailable', '终端创建已取消。', {});
        }
        terminal.setStateListener(() => this.changed(agent.id));
        owner.terminals.set(request.id, terminal);
        this.changed(agent.id);
        return terminal.info;
      })();
      owner.pending.set(request.id, launch);
      try {
        return await launch;
      } finally {
        owner.pending.delete(request.id);
      }
    }
    async *watch(sessionId, signal) {
      const lifetime = AbortSignal.any([signal, this.lifetime.signal]);
      let wake,
        dirty = true;
      const changed = () => {
        dirty = true;
        wake?.();
      };
      const listeners = this.watchers.get(sessionId) || new Set();
      this.watchers.set(sessionId, listeners);
      listeners.add(changed);
      lifetime.addEventListener('abort', changed);
      try {
        while (!lifetime.aborted) {
          if (dirty) {
            dirty = false;
            yield this.list(sessionId);
          }
          if (!dirty && !lifetime.aborted)
            await new Promise((resolve) => {
              wake = resolve;
            });
        }
      } finally {
        listeners.delete(changed);
        lifetime.removeEventListener('abort', changed);
      }
    }
    async *retain(sessionId, id, signal) {
      this.terminal(sessionId, id);
      signal.throwIfAborted();
      yield { type: 'retained' };
      await wait(AbortSignal.any([signal, this.lifetime.signal]));
    }
    attach(agent, id, signal) {
      const invocation = this.ctx.invocation;
      if (!invocation) throw new Error('Terminal attachment requires a Remote invocation');
      return this.terminal(agent.id, id).attach(
        invocation.uplink(),
        limits,
        AbortSignal.any([signal, this.lifetime.signal]),
        invocation.uplinkWindow,
      );
    }
    rename(agent, id, title) {
      if (typeof title !== 'string' || !title.trim() || title.length > 120)
        throw new TypeError('终端名称应为 1–120 个字符。');
      this.terminal(agent.id, id).rename(title.trim());
      this.changed(agent.id);
    }
    async close(agent, id) {
      const owner = this.owner(agent);
      owner.closed.add(id);
      await owner.pending.get(id)?.catch(() => {});
      await owner.terminals.get(id)?.close();
      owner.terminals.delete(id);
      this.changed(agent.id);
    }
  }
  for (const method of ['environment', 'shells', 'list', 'create', 'rename', 'close'])
    expose(Remote, TerminalController, method);
  for (const method of ['watch', 'retain', 'attach'])
    expose(Remote, TerminalController, method, { mode: 'stream' });
  return ctx.plugin(TerminalController);
}

export async function apply(ctx) {
  const { loadKernelSdk } = await import('./kernel-manager.js');
  const sdk = await loadKernelSdk(ctx.zcodeKernel.config.manifestPath || process.env.STUDYUI_ZCODE_MANIFEST);
  const { BrowserTerminal } = await import('@deepseek-ai/dsh-api-terminal-controller');
  if (!BrowserTerminal) throw new Error('Run setup_dsh.py to install the reviewed terminal renderer export');
  await mountUiTerminal(ctx, { ...(await import('@deepseek-ai/dsh-typert-protocol')), BrowserTerminal, sdk });
}
