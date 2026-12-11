import assert from 'node:assert/strict';
import { test } from 'node:test';
import { NativeDynamicTools, nativeDynamicEntry } from '../lib/native-dynamic-tools.js';

function registry() {
  const entries = new Map();
  return {
    register: (entry) => entries.set(entry.metadata.name, entry),
    unregister: (name) => entries.delete(name),
    get: (name) => entries.get(name),
    has: (name) => entries.has(name),
  };
}
function entry(name) {
  return { metadata: { name, description: name }, inputSchema: { type: 'object' } };
}

test('registrations reach current and future native registries and disposers remove exact entries', () => {
  const bridge = new NativeDynamicTools();
  const a = registry();
  const b = registry();
  bridge.attach('a', a);
  const shared = entry('Plot');
  const remove = bridge.register(shared);
  bridge.attach('b', b);
  assert.equal(a.get('Plot'), shared);
  assert.equal(b.get('Plot'), shared);
  const scoped = entry('Plot');
  const removeScoped = bridge.register(scoped, { sessionId: 'a' });
  assert.equal(a.get('Plot'), scoped);
  assert.equal(b.get('Plot'), shared);
  removeScoped();
  assert.equal(a.get('Plot'), shared);
  const schemas = bridge.schemas('a');
  schemas[0].parameters.type = 'array';
  assert.equal(shared.inputSchema.type, 'object');
  remove();
  remove();
  assert.equal(a.has('Plot'), false);
  assert.equal(b.has('Plot'), false);
});

test('dynamic plugins cannot replace a native tool or invoke a leaked schema handler', () => {
  const bridge = new NativeDynamicTools();
  const a = registry();
  a.register(entry('Read'));
  bridge.attach('a', a);
  assert.throws(() => bridge.register(entry('Read')), /already registered/);
  bridge.register(entry('Plot'));
  assert.equal(bridge.schemas('a')[0].handler, undefined);
  assert.throws(() => bridge.register(entry('Plot')), /already registered/);
  bridge.clear();
  assert.equal(a.has('Read'), true);
  assert.equal(a.has('Plot'), false);
});

test('native handler preserves call identity, cancellation, rendered content and approval metadata', async () => {
  const signal = new AbortController();
  const agent = { id: 'session-a' };
  let invocation;
  const native = nativeDynamicEntry(
    {
      name: 'Plot',
      description: 'Plot result',
      parameters: { type: 'object' },
      async execute(args, exec) {
        invocation = exec;
        return args.value + 1;
      },
      output: { render: (args, value) => [{ type: 'text', text: String(value) }] },
    },
    () => agent,
  );
  assert.equal(native.metadata.needsApproval, true);
  assert.equal(native.permission.permission, 'execute');
  const result = await native.handler(
    { value: 2 },
    { toolCallId: 'call-a', sessionId: agent.id, abortSignal: signal.signal },
  );
  assert.equal(result.value, 3);
  assert.equal(invocation.agent, agent);
  assert.equal(invocation.callId, 'call-a');
  assert.equal(invocation.signal, signal.signal);
  assert.deepEqual(native.formatModelContent(result), [{ type: 'text', text: '3' }]);
  signal.abort();
  await assert.rejects(native.handler({}, { abortSignal: signal.signal }), /abort/i);
});
