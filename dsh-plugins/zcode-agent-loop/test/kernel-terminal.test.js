import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { nativeTerminalHandle } from '../lib/kernel-terminal.js';

test('native terminal control forwards bytes, dimensions and explicit cleanup exactly once', async () => {
  const events = new EventEmitter(),
    calls = [];
  const on = (key) => (listener) => {
    events.on(key, listener);
    return { dispose: () => events.off(key, listener) };
  };
  const service = {
    onDynamicData: () => on('data'),
    onDynamicExit: () => on('exit'),
    write: async (value) => calls.push(['write', value]),
    resize: async (value) => calls.push(['resize', value]),
    dispose: async (value) => calls.push(['dispose', value]),
  };
  const handle = nativeTerminalHandle(service, 'native-id');
  const output = [];
  const reading = (async () => {
    for await (const chunk of handle.output) output.push(chunk.toString());
  })();
  events.emit('data', '材料');
  await handle.write('pwd\r');
  await handle.resize(100, 30);
  await handle.terminate();
  await handle.terminate();
  await reading;
  assert.equal(output.join(''), '材料');
  assert.equal(calls.filter(([kind]) => kind === 'dispose').length, 1);
  assert.deepEqual(calls[1], ['resize', { id: 'native-id', cols: 100, rows: 30 }]);
  assert.deepEqual(await handle.done, { exitCode: null });
});

test('natural native exit preserves the exit code and does not kill a replacement process', async () => {
  const events = new EventEmitter();
  let disposed = false;
  const on = (key) => (listener) => {
    events.on(key, listener);
    return { dispose: () => events.off(key, listener) };
  };
  const handle = nativeTerminalHandle(
    {
      onDynamicData: () => on('data'),
      onDynamicExit: () => on('exit'),
      dispose: async () => {
        disposed = true;
      },
    },
    'native-id',
  );
  events.emit('exit', 7);
  await handle.terminate();
  assert.deepEqual(await handle.done, { exitCode: 7 });
  assert.equal(disposed, false);
});
