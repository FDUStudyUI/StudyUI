/** Pinned UI-only compatibility: await asynchronous ZCode admission and mutations. */
import { readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

export const UI_VERSION = '0.2.2-rc.5';
const previousMarker = '// StudyUI: asynchronous native-kernel admission v1\n';
const marker = '// StudyUI: asynchronous native-kernel admission v2\n';
const replacements = [
  ['isSeeded: true,', 'isSeeded: true,\n\t\t\t\t\t\tparentSession: request.sessionId,', 1],
  ['agent.model.select(selected);', 'await agent.model.select(selected);', 1],
  ['const accepted = titles.rename(agent.session, request.title);', 'const accepted = await titles.rename(agent.session, request.title);', 1],
  ['agent.runMaintenance(() => {', 'agent.runMaintenance(async () => {', 1],
  ['agent.followup(createUserMessage({', 'await agent.followup(createUserMessage({', 1],
  ['agent.steer(message);', 'await agent.steer(message);', 2],
  ['agent.followup(message);', 'await agent.followup(message);', 1],
  ['agent.inbox.replace(request.itemId, freezeMessage({', 'await agent.inbox.replace(request.itemId, freezeMessage({', 1],
  ['agent.inbox.remove(request.itemId);', 'await agent.inbox.remove(request.itemId);', 2],
  ['\tcancel(request) {\n\t\tconst agent', '\tasync cancel(request) {\n\t\tconst agent', 1],
  ['agent.cancel({ kind: "user" }, { keepInbox: true });', 'await agent.cancel({ kind: "user" }, { keepInbox: true });', 1],
];

export function patchController(source, version) {
  if (version !== UI_VERSION) throw new Error(`Unsupported WebUI controller version: ${version}`);
  source = source.replaceAll('\r\n', '\n');
  if (source.startsWith(marker)) {
    for (const [, replacement, count] of replacements) {
      if (source.split(replacement).length - 1 !== count) throw new Error('Patched WebUI controller no longer matches the reviewed contract');
    }
    return source;
  }
  const upgrade = source.startsWith(previousMarker);
  if (upgrade) source = source.slice(previousMarker.length);
  for (const [before, after, count] of replacements) {
    if (upgrade && source.split(after).length - 1 === count) continue;
    if (source.split(before).length - 1 !== count) throw new Error(`WebUI contract changed: ${before}`);
    source = source.replaceAll(before, after);
  }
  return marker + source;
}

export async function installPatch(webRoot) {
  const root = join(webRoot, 'node_modules/@deepseek-ai/dsh-api-session-controller');
  const pkg = JSON.parse(await readFile(join(root, 'package.json'), 'utf8'));
  const path = join(root, 'lib/index.js');
  const before = await readFile(path, 'utf8');
  const after = patchController(before, pkg.version);
  if (before !== after) await writeFile(path, after);
  const terminalRoot = join(webRoot, 'node_modules/@deepseek-ai/dsh-api-terminal-controller');
  const terminalPkg = JSON.parse(await readFile(join(terminalRoot, 'package.json'), 'utf8'));
  const terminalPath = join(terminalRoot, 'lib/index.js');
  const terminalBefore = await readFile(terminalPath, 'utf8');
  const terminalAfter = exportTerminalRenderer(terminalBefore, terminalPkg.version);
  if (terminalBefore !== terminalAfter) await writeFile(terminalPath, terminalAfter);
}

/** Reuse the existing terminal renderer, without mounting its DSH process controller. */
export function exportTerminalRenderer(source, version) {
  if (version !== UI_VERSION) throw new Error(`Unsupported terminal UI version: ${version}`);
  const original = 'export { AgentTerminalError, TerminalController, TerminalController as default };';
  const patched = 'export { BrowserTerminal, AgentTerminalError, TerminalController, TerminalController as default };';
  if (source.includes(patched)) return source;
  if (source.split(original).length !== 2) throw new Error('Terminal renderer export contract changed');
  return source.replace(original, patched);
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  if (!process.argv[2]) throw new Error('Usage: node scripts/patch_webui_async.mjs WEB_ROOT');
  await installPatch(resolve(process.argv[2]));
}
