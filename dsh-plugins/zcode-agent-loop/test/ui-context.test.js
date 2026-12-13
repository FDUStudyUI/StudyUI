import assert from 'node:assert/strict';
import { test } from 'node:test';
import { displayUsage, nativeContextRecord } from '../lib/ui-context.js';
import { KernelUiProjection } from '../lib/ui-projection.js';
import { compactFeedback } from '../lib/ui-controls.js';

test('inclusive native input cache accounting becomes disjoint display buckets', () => {
  assert.deepEqual(
    displayUsage({
      inputTokens: 1000,
      outputTokens: 200,
      cacheReadTokens: 600,
      cacheWriteTokens: 100,
      reasoningTokens: 150,
    }),
    {
      inputTokens: 300,
      outputTokens: 200,
      cacheReadTokens: 600,
      cacheWriteTokens: 100,
      reasoningTokens: 150,
    },
  );
  assert.equal(displayUsage({ totalTokens: 1200, outputTokens: 200, cacheReadTokens: 600 }).inputTokens, 400);
});

test('native composition is retained in character units and compaction uses native post-count', () => {
  const result = nativeContextRecord({
    id: 'a',
    type: 'model_complete',
    payload: { contextUsageBreakdown: [{ source: 'messages', chars: 1000 }] },
  });
  assert.deepEqual(result.breakdownChars, [{ source: 'messages', chars: 1000 }]);
  const compact = nativeContextRecord({
    id: 'b',
    type: 'compact_completed',
    payload: { status: 'completed', postCompactTokenCount: 500, truePostCompactTokenCount: 450 },
  });
  assert.equal(compact.projectedTokens, 450);
});

test('auxiliary model usage is recorded once without becoming chat content', () => {
  const records = [],
    messages = [];
  const view = new KernelUiProjection({
    append: (...args) => messages.push(args),
    record: (...args) => records.push(args),
  });
  const event = {
    id: 'a',
    type: 'model_complete',
    payload: { querySource: 'title', content: 'title', usage: { inputTokens: 100, outputTokens: 10 } },
  };
  view.accept(event);
  view.accept(event);
  assert.equal(records.length, 1);
  assert.equal(messages.length, 0);
});

test('compact feedback distinguishes native skipped, completed and resolved error outcomes', () => {
  assert.equal(
    compactFeedback({ events: [{ type: 'compact_completed', payload: { status: 'skipped' } }] }),
    '上下文已是最新，无需压缩。',
  );
  assert.match(
    compactFeedback({
      events: [
        { type: 'compact_completed', payload: { status: 'completed', truePostCompactTokenCount: 500 } },
      ],
    }),
    /500 tokens/,
  );
  assert.throws(
    () =>
      compactFeedback({
        events: [{ type: 'turn_complete', payload: { resultType: 'error_during_execution' } }],
      }),
    /未完成/,
  );
});
