import test from 'node:test';
import assert from 'node:assert/strict';
import { patchMcpSource, ZCODE_SHA } from '../../../scripts/patch_zcode_mcp.mjs';

test('MCP extension is restricted to the pinned upstream entry seam and is repeatable', () => {
  const source =
    'function mcpToolRegistration(runtime, session, officialCuaServerNames) {\n    return {\n        allowedTools: runtime.config.toolAllowlist,\n    };\n}';
  const patched = patchMcpSource(source, 'runtime/methods/mcp.js', ZCODE_SHA);
  assert.match(patched, /adaptEntry: runtime.config.studyuiMcpToolEntryAdapter/);
  assert.equal(patchMcpSource(patched, 'runtime/methods/mcp.js', ZCODE_SHA), patched);
  assert.throws(() => patchMcpSource(source, 'runtime/methods/mcp.js', 'other'), /revision/);
  assert.throws(
    () => patchMcpSource(source.replace('return {', 'return null;'), 'runtime/methods/mcp.js', ZCODE_SHA),
    /contract/,
  );
});
