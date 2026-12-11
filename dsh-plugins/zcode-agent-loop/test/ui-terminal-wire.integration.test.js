import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { createWireHarness, loadUiModule } from './remote-wire-helpers.js';
import { loadKernelSdk } from '../lib/kernel-manager.js';
import { mountUiTerminal } from '../lib/ui-terminal.js';
import { mountUiJobs } from '../lib/ui-jobs.js';

const available = !!process.env.STUDYUI_UI_MODULE_ROOT;
test(
  'terminal generated wire arguments run all native PTY controls through Gateway',
  {
    skip: !available || process.platform !== 'linux' || !process.env.STUDYUI_ZCODE_MANIFEST,
    timeout: 30000,
  },
  async (t) => {
    const root = await mkdtemp(join(tmpdir(), 'studyui-terminal-wire-'));
    t.after(() => rm(root, { recursive: true, force: true }));
    const wire = await createWireHarness(t);
    const protocol = await loadUiModule('@deepseek-ai/dsh-typert-protocol');
    const { BrowserTerminal } = await loadUiModule('@deepseek-ai/dsh-api-terminal-controller');
    const { default: schema } = await loadUiModule('@deepseek-ai/dsh-api-terminal-controller/remote');
    const sdk = await loadKernelSdk(process.env.STUDYUI_ZCODE_MANIFEST);
    wire.ctx.provide('zcodeKernel', { manager: { get: async () => ({ cwd: root }) } });
    wire.agents.set('terminal-session', { id: 'terminal-session', ctx: wire.ctx });
    await mountUiTerminal(wire.ctx, { ...protocol, BrowserTerminal, sdk }).await();
    const args = (method, input) => schema.methods[`terminal/${method}`].input().create().parse(input);
    const invoke = async (method, input) =>
      schema.methods[`terminal/${method}`].result
        .create()
        .parse(await wire.invoke('terminal', method, args(method, input)));
    const agentId = 'terminal-session',
      id = 'wire-terminal';
    assert.equal((await invoke('environment', { agentId })).cwd, root);
    const shells = await invoke('shells', { agentId });
    assert.ok(shells[0].path);
    const info = await invoke('create', {
      agentId,
      request: { id, cols: 80, rows: 24, shellPath: shells[0].path },
    });
    assert.equal(info.id, id);
    assert.equal((await invoke('list', { sessionId: agentId })).length, 1);
    await invoke('rename', { agentId, id, title: '材料终端' });
    assert.equal((await invoke('list', { sessionId: agentId }))[0].title, '材料终端');
    for (const method of ['watch', 'retain']) {
      const control = new AbortController();
      const stream = await wire.stream(
        'terminal',
        method,
        args(method, { sessionId: agentId, ...(method === 'retain' ? { id } : {}) }),
        { signal: control.signal },
      );
      const first = await stream.next();
      schema.methods[`terminal/${method}`].result.create().parse(first.value);
      control.abort();
      await stream.return();
    }
    const control = new AbortController();
    const uplink = async function* () {
      yield { type: 'write', sequence: 1, typed: true, data: "printf '__WIRE_NATIVE_PTY__\\n'\r" };
      yield { type: 'resize', sequence: 2, cols: 100, rows: 30 };
      await new Promise((resolve) => control.signal.addEventListener('abort', resolve, { once: true }));
    };
    const frames = await wire.stream('terminal', 'attach', args('attach', { agentId, id }), {
      signal: control.signal,
      uplink: uplink(),
    });
    let output = false,
      resized = false;
    for await (const frame of frames) {
      schema.methods['terminal/attach'].result.create().parse(frame);
      if (frame.type === 'output' && frame.data.includes('__WIRE_NATIVE_PTY__')) output = true;
      if (frame.type === 'ack' && frame.sequence === 2) resized = true;
      if (output && resized) {
        control.abort();
        break;
      }
    }
    assert.ok(output && resized);
    await invoke('close', { agentId, id });
    assert.deepEqual(await invoke('list', { sessionId: agentId }), []);
  },
);

test(
  'Jobs generated wire request and stream response codecs match native adapter',
  { skip: !available },
  async (t) => {
    const wire = await createWireHarness(t);
    const protocol = await loadUiModule('@deepseek-ai/dsh-typert-protocol');
    const { default: schema } = await loadUiModule('@deepseek-ai/dsh-api-job-controller/remote');
    let cancelled = false;
    wire.ctx.provide('zcodeKernel', {
      manager: {
        listJobs: async () => [
          {
            taskId: 'bash-1',
            status: cancelled ? 'cancelled' : 'running',
            startedAt: '2026-12-11T00:00:00Z',
            command: 'printf native',
            outputBytes: 6,
          },
        ],
        readJob: async () => ({ kind: 'output', output: 'native', truncated: false }),
        cancelJob: async () => {
          cancelled = true;
          return { cancelled: true };
        },
      },
    });
    await mountUiJobs(wire.ctx, protocol, { pollMs: 1 });
    await new Promise((resolve) => setImmediate(resolve));
    const input = (method, request) => schema.methods[`job/${method}`].input().create().parse({ request });
    const request = { sessionId: 's', jobId: 'bash-1' };
    for (const method of ['list', 'follow']) {
      const abort = new AbortController();
      const stream = await wire.stream(
        'job',
        method,
        input(method, method === 'list' ? { sessionId: 's' } : request),
        { signal: abort.signal },
      );
      const first = await stream.next();
      schema.methods[`job/${method}`].result.create().parse(first.value);
      abort.abort();
      await stream.return();
    }
    const result = await wire.invoke('job', 'kill', input('kill', request));
    assert.equal(schema.methods['job/kill'].result.create().parse(result).outcome, 'requested');
  },
);
