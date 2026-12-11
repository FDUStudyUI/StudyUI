import assert from 'node:assert/strict';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { parseZcodePayload, runZcode, userText } from '../lib/zcode-client.js';

const here = dirname(fileURLToPath(import.meta.url));
const fixture = join(here, 'fixtures', 'fake-zcode.mjs');
const bin = process.execPath;
const binArgs = [fixture];

test('parses a plain JSON payload', () => {
  const payload = parseZcodePayload('{"response":"hi","sessionId":"s1"}');
  assert.equal(payload.response, 'hi');
  assert.equal(payload.sessionId, 's1');
});

test('parses JSON after progress lines', () => {
  const payload = parseZcodePayload('starting...\n{"response":"ok"}\n');
  assert.equal(payload.response, 'ok');
});

test('returns an empty payload for non-JSON output', () => {
  assert.deepEqual(parseZcodePayload('not json at all'), {});
});

test('extracts text blocks from a user message', () => {
  const text = userText({
    content: [
      { type: 'text', text: 'first' },
      { type: 'image', data: 'x' },
      { type: 'text', text: 'second' },
    ],
  });
  assert.equal(text, 'first\nsecond');
});

test('ignores empty or malformed user messages', () => {
  assert.equal(userText(undefined), '');
  assert.equal(userText({ content: 'not an array' }), '');
  assert.equal(userText({ content: [] }), '');
});

test('runs the fake CLI and returns text and usage', async () => {
  const result = await runZcode({ prompt: 'hello', bin, binArgs });
  assert.equal(result.ok, true);
  assert.equal(result.exitCode, 0);
  assert.equal(result.text, 'echo: hello');
  assert.equal(result.sessionId, 'fake-session');
  assert.deepEqual(result.usage, { inputTokens: 3, outputTokens: 5 });
  assert.equal(result.timedOut, false);
});

test('reports a non-zero exit as not ok', async () => {
  const result = await runZcode({ prompt: 'x', bin, binArgs, args: ['--fail'] });
  assert.equal(result.ok, false);
  assert.equal(result.exitCode, 2);
  assert.match(result.stderr, /fake zcode failure/);
});

test('kills a turn that exceeds the timeout', async () => {
  const result = await runZcode({ prompt: 'x', bin, binArgs, args: ['--sleep'], timeoutMs: 300 });
  assert.equal(result.ok, false);
  assert.equal(result.timedOut, true);
});

test('rejects an empty prompt', async () => {
  await assert.rejects(() => runZcode({}), /non-empty prompt/);
});
