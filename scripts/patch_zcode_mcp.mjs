/** Fixed-upstream host extension for both ordinary and late-discovered MCP entries. */
import { execFileSync } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

export const ZCODE_SHA = '82a618d43999f50b22115cfba5d602ec2c6b9e8b';
const marker = '// StudyUI: host-owned MCP entry adapter v1\n';
const registration = 'registry.register(createMcpToolEntry(name, descriptor, mcpPort, officialCuaAuthorityVerified, { pluginId: options.pluginIdByServerName?.get(descriptor.serverName) }, options.resolveLiveDescriptor));';
const patches = {
  'runtime/methods/mcp.js': [
    'function mcpToolRegistration(runtime, session, officialCuaServerNames) {\n    return {',
    'function mcpToolRegistration(runtime, session, officialCuaServerNames) {\n    return {\n        adaptEntry: runtime.config.studyuiMcpToolEntryAdapter,',
  ],
  'mcp/index.js': [registration,
    'const entry = createMcpToolEntry(name, descriptor, mcpPort, officialCuaAuthorityVerified, { pluginId: options.pluginIdByServerName?.get(descriptor.serverName) }, options.resolveLiveDescriptor);\n        registry.register(options.adaptEntry ? options.adaptEntry(entry) : entry);'],
};

export function patchMcpSource(source, file, sha) {
  if (sha !== ZCODE_SHA) throw new Error('Unsupported ZCode revision for MCP host adapter');
  const pair = patches[file];
  if (!pair) throw new Error('Unsupported MCP patch target');
  source = source.replaceAll('\r\n', '\n');
  if (source.startsWith(marker)) {
    if (source.split(pair[1]).length !== 2) throw new Error('Patched MCP host adapter contract changed');
    return source;
  }
  if (source.split(pair[0]).length !== 2) throw new Error('ZCode MCP entry contract changed');
  return marker + source.replace(pair[0], pair[1]);
}

export async function patchCompiledMcp(root) {
  const sha = execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim();
  const prepared = await Promise.all(Object.keys(patches).map(async relative => {
    const file = join(root, 'apps/zcode-cli/packages/core/dist', relative);
    const before = await readFile(file, 'utf8');
    return { file, before, after: patchMcpSource(before, relative, sha) };
  }));
  for (const item of prepared) if (item.before !== item.after) await writeFile(item.file, item.after);
}
