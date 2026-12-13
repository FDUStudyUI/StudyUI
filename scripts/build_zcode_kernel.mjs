// Build only the public execution kernel. No ZCode CLI, TUI or Web client entry.
import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { patchCompiledMcp } from './patch_zcode_mcp.mjs';

const source = resolve(process.argv[2]);
await patchCompiledMcp(source);
const require = createRequire(resolve(source, 'package.json'));
const { build } = require('esbuild');
const upstream = await import(
  pathToFileURL(resolve(source, 'apps/zcode-cli/packages/cli/scripts/build.mjs')).href
);
const { stageThirdPartyNotices } = await import(
  pathToFileURL(resolve(source, 'scripts/third-party-notices.mjs')).href
);
const output = resolve(source, '.studyui-kernel');
await mkdir(output, { recursive: true });
const entry = resolve(output, 'entry.ts');
await writeFile(
  entry,
  `export const STUDYUI_KERNEL_ADAPTER_VERSION = 1;
export { createZCodeApp, listZCodeSessions } from '@zcode/bootstrap';
export { createManualPermissionBroker } from '@zcode/core';
export { openStartupSqliteSessionStore } from '@zcode/adapters/storage';
export { NodeSkillAdapter } from '../apps/zcode-cli/packages/adapters/dist/skills/index.js';
export { createMcpAdapter } from '../apps/zcode-cli/packages/adapters/dist/mcp/index.js';
export { resolveStableForkTargetFromTranscript } from '../apps/zcode-cli/packages/bootstrap/dist/zcode-protocol-v4/stable-fork-target.js';
export { projectSessionTranscript } from '../apps/zcode-cli/packages/bootstrap/dist/session-transcript.js';
export { readConversationFileChangesFromEvents } from '../apps/zcode-cli/packages/bootstrap/dist/zcode-protocol-v4/cold-file-change-summaries.js';
export { AutomationRepo } from '../packages/services/src/session/automationRepo.ts';
export { AutomationService } from '../packages/services/src/session/automationService.ts';
export { computeAutomationNextRunAt, isOneShotAutomation } from '../packages/services/src/session/automationCron.ts';
export { createTerminalService, resolveTerminalShell } from '../packages/services/src/terminal/terminalService.ts';
export {
  ProviderRegistry, ProviderConfig, ProviderApiConfig, ApiKeyAccessConfig,
  ModelConfig, ModelPropertiesConfig, ModelOptionSpecsConfig,
} from '@zcode/provider';
`,
);
const { version } = JSON.parse(await readFile(resolve(source, 'package.json'), 'utf8'));
const result = await build({
  absWorkingDir: source,
  entryPoints: [entry],
  outfile: resolve(output, 'kernel.mjs'),
  bundle: true,
  format: 'esm',
  platform: 'node',
  target: 'node24',
  treeShaking: true,
  metafile: true,
  legalComments: 'eof',
  define: { __CLI_VERSION__: JSON.stringify(version) },
  banner: { js: "import { createRequire as __studyuiCreateRequire } from 'node:module'; import { fileURLToPath as __studyuiFileURLToPath } from 'node:url'; import { dirname as __studyuiDirname } from 'node:path'; const require = __studyuiCreateRequire(import.meta.url); const __filename = __studyuiFileURLToPath(import.meta.url); const __dirname = __studyuiDirname(__filename);" },
  external: ['koffi', '@napi-rs/keyring', 'playwright-core', 'node-pty'],
  alias: {
    ...upstream.resolveBuildAliases(),
    '@zcode/bootstrap': resolve(source, 'apps/zcode-cli/packages/bootstrap/dist/index.js'),
    '@zcode/adapters/storage': resolve(source, 'apps/zcode-cli/packages/adapters/dist/storage/index.js'),
    '@zcode/provider': resolve(source, 'packages/provider/src/index.ts'),
    '@zcode/rpc': resolve(source, 'packages/rpc/src/index.ts'),
  },
  plugins: [
    upstream.createZodDedupePlugin({ expectedV4Version: await upstream.readZodBuildVersion() }),
  ],
});
const forbidden = Object.keys(result.metafile.inputs).filter((path) =>
  /(?:^|\/)(?:packages\/(?:cli|tui|desktop|web|ui))\/(?:src|dist)\//.test(path.replaceAll('\\', '/')),
);
if (forbidden.length) {
  throw new Error(`Kernel bundle contains client entrypoints: ${forbidden.join(', ')}`);
}
await writeFile(resolve(output, 'build-meta.json'), JSON.stringify(result.metafile, null, 2));
await copyFile(resolve(source, 'LICENSE'), resolve(output, 'LICENSE'));
await stageThirdPartyNotices(output, source);
