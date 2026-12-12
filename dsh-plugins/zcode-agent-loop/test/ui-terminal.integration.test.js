import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { Context, Service } from '@deepseek-ai/cordis';
import * as protocol from '@deepseek-ai/dsh-typert-protocol';
import { loadKernelSdk } from '../lib/kernel-manager.js';
import { mountUiTerminal } from '../lib/ui-terminal.js';
import { exportTerminalRenderer, UI_VERSION } from '../../../scripts/patch_webui_async.mjs';

const manifestPath = process.env.STUDYUI_ZCODE_MANIFEST;
test(
  'Linux native PTY renders output, reconnects with a screen snapshot, resizes and closes',
  {
    skip:
      process.platform !== 'linux' || !manifestPath
        ? 'Requires Linux core manifest and node-pty installation'
        : false,
    timeout: 30000,
  },
  async (t) => {
    const sdk = await loadKernelSdk(manifestPath);
    const source = await readFile(
      fileURLToPath(import.meta.resolve('@deepseek-ai/dsh-api-terminal-controller')),
      'utf8',
    );
    const root = await mkdtemp(join(dirname(fileURLToPath(import.meta.url)), '.terminal-'));
    const path = join(root, 'renderer.mjs');
    await writeFile(path, exportTerminalRenderer(source, UI_VERSION));
    const { BrowserTerminal } = await import(pathToFileURL(path).href);
    const ctx = new Context();
    class Host extends Service {
      constructor(context) {
        super(context, 'zcodeKernel');
        this.manager = { get: async () => ({ cwd: root }) };
      }
    }
    await ctx.plugin(Host);
    await mountUiTerminal(ctx, { ...protocol, BrowserTerminal, sdk });
    t.after(async () => {
      await ctx.fiber.dispose();
      await rm(root, { recursive: true, force: true });
    });
    const agent = { id: 'terminal-session', ctx };
    const signal = new AbortController();
    const info = await ctx.terminalController.create(
      agent,
      { id: 'browser-terminal', cols: 80, rows: 24 },
      signal.signal,
    );
    assert.equal(info.cwd, root);
    assert.equal(
      (
        await ctx.terminalController.create(
          agent,
          { id: 'browser-terminal', cols: 80, rows: 24 },
          signal.signal,
        )
      ).id,
      info.id,
    );
    const terminal = ctx.terminalController.terminal(agent.id, info.id);
    const input = async function* () {
      yield { type: 'write', sequence: 1, typed: true, data: "printf '__STUDYUI_PTY__\\n'\r" };
      yield { type: 'resize', sequence: 2, cols: 100, rows: 30 };
      await new Promise((resolve) => signal.signal.addEventListener('abort', resolve, { once: true }));
    };
    const stream = terminal.attach(
      input(),
      { maxInputBytes: 65536, maxCols: 500, maxRows: 200 },
      signal.signal,
    );
    const frames = [];
    for await (const frame of stream) {
      frames.push(frame);
      if (
        frames.some((f) => f.type === 'ack' && f.sequence === 2) &&
        frames.some((f) => f.type === 'output' && f.data.includes('__STUDYUI_PTY__'))
      ) {
        signal.abort();
        break;
      }
    }
    assert.equal(frames[0].type, 'snapshot');
    assert.equal(terminal.info.cols, 100);
    const reconnect = new AbortController();
    const empty = async function* () {
      await new Promise((resolve) => reconnect.signal.addEventListener('abort', resolve, { once: true }));
    };
    const next = terminal.attach(
      empty(),
      { maxInputBytes: 65536, maxCols: 500, maxRows: 200 },
      reconnect.signal,
    );
    const snapshot = await next.next();
    assert(snapshot.value.screen.includes('__STUDYUI_PTY__'));
    reconnect.abort();
    await next.return();
    ctx.terminalController.rename(agent, info.id, '材料终端');
    assert.equal(ctx.terminalController.list(agent.id)[0].title, '材料终端');
    await ctx.terminalController.close(agent, info.id);
    assert.deepEqual(ctx.terminalController.list(agent.id), []);
  },
);
