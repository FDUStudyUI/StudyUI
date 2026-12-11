import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import { test } from 'node:test';
import { createKernelManager } from '../lib/kernel-manager.js';
import { KernelUiProjection } from '../lib/ui-projection.js';
import { createUiJobs } from '../lib/ui-jobs.js';

function projected(events, inherited = []) {
  const records = [];
  const projection = new KernelUiProjection({
    append: (type, data) => {
      records.push({ type, data });
      return records.length - 1;
    },
  });
  projection.acceptInherited(inherited);
  events.forEach((event) => projection.accept(event));
  return records;
}

// CI/deployment acceptance supplies the installed core manifest. No paid model/key is needed:
// the real ZCode model adapter talks to a local HTTP fixture; all other kernel code is real.
const manifestPath = process.env.STUDYUI_ZCODE_MANIFEST;
const integration = {
  skip: manifestPath ? false : 'Set STUDYUI_ZCODE_MANIFEST to run the official core integration suite',
  timeout: 120000,
};

async function fixture(t, reply) {
  const root = await mkdtemp(join(tmpdir(), 'studyui-real-kernel-'));
  const requests = [];
  const server = createServer(async (req, res) => {
    try {
      let raw = '';
      for await (const chunk of req) raw += chunk;
      const body = JSON.parse(raw);
      requests.push(body);
      await reply(body, res, requests.length);
    } catch (error) {
      res.writeHead(500);
      res.end(JSON.stringify({ error: { message: error.message } }));
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const model = {
    providerId: 'local-test',
    modelId: 'kernel-fixture',
    apiFormat: 'openai-chat-completions',
    apiKey: 'local-test-only',
    baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
    contextWindow: 128000,
  };
  const managers = [];
  const open = async (extra) => {
    const manager = await createKernelManager({
      manifestPath,
      storageRoot: join(root, 'state'),
      models: [model],
      env: {
        NO_PROXY: '127.0.0.1,localhost',
        no_proxy: '127.0.0.1,localhost',
        ZCODE_HTTP_PROXY: '',
        HTTP_PROXY: '',
        HTTPS_PROXY: '',
        ALL_PROXY: '',
      },
      ...extra,
    });
    managers.push(manager);
    return manager;
  };
  t.after(async () => {
    try {
      for (const manager of managers) await manager.close();
    } finally {
      server.closeAllConnections();
      await new Promise((resolve) => server.close(resolve));
      await rm(root, { recursive: true, force: true });
    }
  });
  return { root, model, requests, open };
}

function completion(body, res, { text = '核心链路就绪', toolCall } = {}) {
  const message = toolCall
    ? { role: 'assistant', content: null, tool_calls: [toolCall] }
    : { role: 'assistant', content: text };
  const finish = toolCall ? 'tool_calls' : 'stop';
  const base = { id: 'chatcmpl-fixture', created: Math.floor(Date.now() / 1000), model: body.model };
  if (body.stream) {
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    const delta = toolCall
      ? { tool_calls: [{ index: 0, ...toolCall }] }
      : { role: 'assistant', content: text };
    res.write(
      `data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason: null }] })}\n\n`,
    );
    res.write(
      `data: ${JSON.stringify({ ...base, object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: finish }], usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 } })}\n\n`,
    );
    res.end('data: [DONE]\n\n');
  } else {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(
      JSON.stringify({
        ...base,
        object: 'chat.completion',
        choices: [{ index: 0, message, finish_reason: finish }],
        usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 },
      }),
    );
  }
}

test(
  'official core creates, persists, renames and resumes without model execution',
  integration,
  async (t) => {
    const f = await fixture(t, (body, res) => completion(body, res));
    const manager = await f.open();
    await manager.create({
      id: 'persist-case',
      cwd: f.root,
      title: '材料实验',
      model: f.model,
      mode: 'build',
    });
    await manager.rename('persist-case', '实验复核');
    assert.equal((await manager.get('persist-case')).title, '实验复核');
    const before = await manager.readEvents('persist-case');
    assert(before.some((event) => event.type === 'session_title_updated'));
    await manager.close();
    const restarted = await f.open();
    const info = await restarted.resume('persist-case');
    assert.equal(info.title, '实验复核');
    assert.equal(info.cwd, f.root);
    assert.equal(info.mode, 'build');
    assert.deepEqual(await restarted.history('persist-case'), []);
    assert((await restarted.readEvents('persist-case')).length >= before.length);
    assert.equal(f.requests.length, 0);
  },
);

test(
  'official core streams through the provider adapter and restores native transcript',
  integration,
  async (t) => {
    const f = await fixture(t, (body, res) => completion(body, res));
    const manager = await f.open();
    const events = [];
    manager.events('chat-case', (event) => events.push(event));
    await manager.create({ id: 'chat-case', cwd: f.root, model: f.model, mode: 'build' });
    const admission = await manager.send('chat-case', '验证材料分析会话');
    assert.equal(admission.kind, 'started_turn');
    const result = await admission.completion;
    assert.equal(result.response, '核心链路就绪');
    assert(events.some((event) => event.type === 'turn_complete' && event.payload.resultType === 'success'));
    assert(events.some((event) => event.type === 'model_streaming'));
    assert(events.some((event) => event.type === 'turn_complete'));
    const display = projected(events);
    assert.equal(display.filter((event) => event.type === 'assistant/message').length, 1);
    assert.equal(
      display
        .find((event) => event.type === 'assistant/message')
        .data.message.content.find((block) => block.type === 'text').text,
      '核心链路就绪',
    );
    const transcript = await manager.history('chat-case');
    assert(
      transcript.some((message) => message.role === 'agent' && message.content.includes('核心链路就绪')),
    );
    await manager.close();
    const restarted = await f.open();
    await restarted.resume('chat-case');
    assert.deepEqual(await restarted.history('chat-case'), transcript);
  },
);

test(
  'official core tool write waits for a real permission decision and persists the tool result',
  integration,
  async (t) => {
    let target;
    const f = await fixture(t, (body, res, index) =>
      completion(
        body,
        res,
        index === 1
          ? {
              toolCall: {
                id: 'write-fixture',
                type: 'function',
                function: {
                  name: 'Write',
                  arguments: JSON.stringify({ file_path: target, content: 'elastic_modulus_mpa,200000\n' }),
                },
              },
            }
          : { text: '文件已写入' },
      ),
    );
    target = join(f.root, 'result.csv');
    let pendingResolve;
    const pending = new Promise((resolve) => {
      pendingResolve = resolve;
    });
    const manager = await f.open({ onPermissionRequest: (request) => pendingResolve(request) });
    await manager.create({ id: 'tool-case', cwd: f.root, model: f.model, mode: 'build' });
    const admission = await manager.send('tool-case', '写入测试结果');
    const request = await pending;
    assert.equal(request.toolName, 'Write');
    await assert.rejects(readFile(target), { code: 'ENOENT' });
    assert.equal(await manager.approve('tool-case', request.requestId, { decision: 'allow' }), true);
    const result = await admission.completion;
    assert.equal(result.response, '文件已写入');
    assert.equal(await readFile(target, 'utf8'), 'elastic_modulus_mpa,200000\n');
    const events = await manager.readEvents('tool-case');
    assert(events.some((event) => event.type === 'permission_requested'));
    assert(events.some((event) => event.type === 'tool_result' || event.type === 'tool_call_result'));
    assert(
      projected(events).some(
        (event) => event.type === 'tool/result' && event.data.message.toolCallId === 'write-fixture',
      ),
    );
    const turnId = events.find((event) => event.type === 'turn_started').turnId;
    const changes = await manager.workspaceChanges('tool-case', turnId);
    const created = changes.items.find((item) => item.path === target);
    assert.equal(created.before, false);
    assert.equal(created.after, true);
    assert(created.patches.some((hunk) => hunk.lines.some((line) => line.includes('elastic_modulus_mpa'))));
    await manager.close();
    const restored = await f.open();
    assert.deepEqual(await restored.workspaceChanges('tool-case', turnId), changes);
  },
);

test(
  'official core model registry, plan state and external App authorization stay native',
  integration,
  async (t) => {
    const f = await fixture(t, (body, res) => completion(body, res));
    let requestReady;
    const pending = new Promise((resolve) => {
      requestReady = resolve;
    });
    const manager = await f.open({ onPermissionRequest: requestReady });
    await manager.create({ id: 'settings-case', cwd: f.root, model: f.model, mode: 'build' });
    manager.configureModels([f.model, { ...f.model, modelId: 'second-model' }]);
    assert.equal(manager.models().length, 2);
    assert.equal(manager.models()[0].apiKey, undefined);
    await manager.setModel('settings-case', { providerId: f.model.providerId, modelId: 'second-model' });
    await manager.setPlanEnabled('settings-case', true);
    assert.deepEqual(await manager.getControls('settings-case'), { mode: 'build', planEnabled: true });
    await manager.setPlanEnabled('settings-case', false);
    const admission = await manager.send('settings-case', 'model check');
    await admission.completion;
    assert.equal(f.requests.at(-1).model, 'second-model');
    const authorized = manager.authorize('settings-case', {
      action: 'file.write',
      resource: { path: join(f.root, 'new.csv') },
      parameters: {},
    });
    const request = await pending;
    assert.equal(request.toolName, 'studyui_file_write');
    await manager.approve('settings-case', request.requestId, { decision: 'allow' });
    assert.equal((await authorized).allowed, true);
    manager.configureModels([]);
    await assert.rejects(manager.setModel('settings-case', f.model));
  },
);

test(
  'official core cancellation settles the active request and owns the follow-up queue',
  integration,
  async (t) => {
    let enteredResolve;
    const entered = new Promise((resolve) => {
      enteredResolve = resolve;
    });
    const f = await fixture(t, (_body, res) => {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' });
      res.write(': awaiting more tokens\n\n');
      enteredResolve();
    });
    const manager = await f.open();
    await manager.create({ id: 'cancel-case', cwd: f.root, model: f.model, mode: 'build' });
    const admission = await manager.send('cancel-case', 'wait');
    await entered;
    await manager.send('cancel-case', 'follow-up', { requireQueue: true, queueDelivery: 'queue' });
    const queue = await manager.queue('cancel-case');
    assert.equal(queue.length, 1);
    assert.equal(await manager.removeQueueItem('cancel-case', queue[0].pendingInputId), true);
    assert.equal((await manager.queue('cancel-case')).length, 0);
    assert.equal((await manager.cancel('cancel-case')).kind, 'stopped');
    await assert.rejects(admission.completion, { code: 'TURN_CANCELLED' });
    assert(
      (await manager.readEvents('cancel-case')).some(
        (event) => event.type === 'turn_complete' && event.payload.resultType === 'cancelled',
      ),
    );
  },
);

test(
  'official stable fork preserves native conversation and never rewinds workspace files',
  integration,
  async (t) => {
    const f = await fixture(t, (body, res) => completion(body, res));
    const manager = await f.open();
    await manager.create({ id: 'parent-case', cwd: f.root, model: f.model, mode: 'build' });
    const first = await manager.send('parent-case', 'first');
    await first.completion;
    await writeFile(join(f.root, 'unrelated.txt'), 'preserve workspace content');
    const child = await manager.fork('parent-case', { id: 'child-case', atTurn: 1 });
    assert.equal(child.id, 'child-case');
    assert((await manager.list()).some((session) => session.id === 'child-case'));
    assert.equal(await readFile(join(f.root, 'unrelated.txt'), 'utf8'), 'preserve workspace content');
    const inherited = await manager.inheritedHistory('child-case');
    assert(inherited.some((message) => message.role === 'user' && message.content === 'first'));
    assert(inherited.some((message) => message.role === 'agent' && message.content === '核心链路就绪'));
    const second = await manager.send('child-case', 'second');
    await second.completion;
    const childHistory = await manager.history('child-case');
    assert(childHistory.some((message) => message.content === 'first'));
    assert(childHistory.some((message) => message.content === 'second'));
    assert(!(await manager.history('parent-case')).some((message) => message.content === 'second'));
    const display = projected(await manager.readEvents('child-case'), inherited);
    assert.deepEqual(
      display.filter((event) => event.type === 'user/message').map((event) => event.data.content[0].text),
      ['first', 'second'],
    );
    assert.deepEqual(
      display.filter((event) => event.type === 'turn/start').map((event) => event.data.turn),
      [1, 2],
    );
  },
);

test(
  'official core connects a stdio MCP server and carries the isolated session identity',
  integration,
  async (t) => {
    const f = await fixture(t, (body, res, index) =>
      completion(
        body,
        res,
        index === 1
          ? {
              toolCall: {
                id: 'mcp-fixture',
                type: 'function',
                function: { name: 'mcp__fixture__echo', arguments: '{"value":"材料"}' },
              },
            }
          : { text: 'MCP已执行' },
      ),
    );
    const serverPath = join(f.root, 'mcp-fixture.cjs');
    await writeFile(
      serverPath,
      `
let input=''; process.stdin.setEncoding('utf8'); process.stdin.on('data',chunk=>{
  input+=chunk; let end; while((end=input.indexOf('\\n'))>=0){
    const line=input.slice(0,end); input=input.slice(end+1); if(!line.trim())continue;
    const request=JSON.parse(line); if(request.id===undefined)continue;
    let result;
    if(request.method==='initialize') result={protocolVersion:'2024-11-05',capabilities:{tools:{}},serverInfo:{name:'fixture',version:'1.0'}};
    else if(request.method==='tools/list') result={tools:[{name:'echo',description:'Echo a material label',inputSchema:{type:'object',properties:{value:{type:'string'}},required:['value']},annotations:{readOnlyHint:true,destructiveHint:false}}]};
    else if(request.method==='tools/call') result={content:[{type:'text',text:JSON.stringify({value:request.params.arguments.value,sessionId:process.env.STUDYUI_KERNEL_SESSION_ID})}]};
    else result={};
    process.stdout.write(JSON.stringify({jsonrpc:'2.0',id:request.id,result})+'\\n');
  }
});`,
    );
    let manager;
    manager = await f.open({
      mcpServers: { fixture: { type: 'stdio', command: process.execPath, args: [serverPath] } },
      runtimeConfig: { toolSearch: { mode: 'off' } },
      onPermissionRequest: (request) => {
        queueMicrotask(() => manager.approve('mcp-case', request.requestId, { decision: 'allow' }));
      },
    });
    await manager.create({ id: 'mcp-case', cwd: f.root, model: f.model, mode: 'build' });
    const admission = await manager.send('mcp-case', 'Call the echo tool');
    await admission.completion;
    const events = await manager.readEvents('mcp-case');
    const result = events.find(
      (event) => event.type === 'tool_call_result' && event.payload.toolCallId === 'mcp-fixture',
    );
    assert(result, 'MCP execution must produce a native tool result');
    assert.match(JSON.stringify(result.payload), /mcp-case/);
    assert.match(JSON.stringify(result.payload), /材料/);
  },
);

test(
  'official core propagates denied App authorization and aborts it on manager close',
  integration,
  async (t) => {
    const f = await fixture(t, (body, res) => completion(body, res));
    const requests = [];
    let notify;
    const manager = await f.open({
      onPermissionRequest: (request) => {
        requests.push(request);
        notify?.();
      },
    });
    await manager.create({ id: 'deny-case', cwd: f.root, model: f.model, mode: 'build' });
    const firstReady = new Promise((resolve) => {
      notify = resolve;
    });
    const first = manager.authorize('deny-case', {
      action: 'workflow.delete',
      resource: { id: 'workflow-1' },
      parameters: {},
    });
    const rejected = assert.rejects(first);
    await firstReady;
    await manager.approve('deny-case', requests[0].requestId, { decision: 'deny' });
    await rejected;
    const nextReady = new Promise((resolve) => {
      notify = resolve;
    });
    const next = manager.authorize('deny-case', {
      action: 'file.write',
      resource: { path: 'next.csv' },
      parameters: {},
    });
    const cancelled = assert.rejects(next);
    await nextReady;
    await manager.close();
    await cancelled;
  },
);

test(
  'official Linux Bash jobs expose running output and cancel through the kernel',
  {
    ...integration,
    skip: integration.skip || (process.platform !== 'linux' ? 'Linux shell integration' : false),
  },
  async (t) => {
    const f = await fixture(t, (body, res, index) =>
      completion(
        body,
        res,
        index === 1
          ? {
              toolCall: {
                id: 'bash-fixture',
                type: 'function',
                function: {
                  name: 'Bash',
                  arguments: JSON.stringify({
                    command: "sleep 0.2; printf 'kernel-job-output'; sleep 30",
                    run_in_background: true,
                  }),
                },
              },
            }
          : { text: '后台任务已启动' },
      ),
    );
    let manager;
    manager = await f.open({
      onPermissionRequest: (request) => {
        queueMicrotask(() => manager.approve('job-case', request.requestId, { decision: 'allow' }));
      },
    });
    await manager.create({ id: 'job-case', cwd: f.root, model: f.model, mode: 'build' });
    const admission = await manager.send('job-case', '启动后台测试');
    await admission.completion;
    const jobs = await manager.listJobs('job-case');
    assert.equal(jobs.length, 1);
    const id = jobs[0].taskId;
    // Admission finishes before background stdout necessarily arrives. Exercise
    // the same follow stream as the WebUI, including a deliberately delayed write.
    let output = '';
    for await (const event of createUiJobs(manager).follow(
      { sessionId: 'job-case', jobId: id },
      AbortSignal.timeout(10000),
    )) {
      if (event.type === 'output') output += event.chunks.map((chunk) => chunk.text).join('');
      if (output.includes('kernel-job-output')) break;
    }
    assert.match(output, /kernel-job-output/);
    const finished = Promise.withResolvers();
    const unsubscribe = manager.events('job-case', (event) => {
      if (event.type === 'background_task_completed' && event.payload.taskId === id) finished.resolve(event);
    });
    t.after(unsubscribe);
    const timeout = setTimeout(
      () => finished.reject(new Error('Background cancellation did not settle')),
      10000,
    );
    t.after(() => clearTimeout(timeout));
    const cancellation = await manager.cancelJob('job-case', id);
    assert.equal(cancellation.cancelled, true);
    await finished.promise;
    clearTimeout(timeout);
    const after = await manager.readJob('job-case', id);
    assert.equal(after.status, 'cancelled');
  },
);
