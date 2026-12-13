/** Read-only browser views of native session directories and file checkpoints. */
import { stat } from 'node:fs/promises';
import { isAbsolute, relative } from 'node:path';
import { z } from 'zod';

export const name = 'zcode-ui-workspace';
export const inject = ['zcodeKernel', 'sessions', 'sessionProjections', 'workspaceRegistry'];

export function changeSummary(session, sequence) {
  const event = session
    ?.snapshotEvents()
    .find((item) => item.seq === sequence && item.type === 'workspace/changes');
  if (!event?.data.nativeSummary) return;
  const raw = event.data.nativeSummary,
    cwd = session.header.cwd;
  const files = raw.items.map((item) => ({
    path: item.path,
    display: isAbsolute(item.path) ? relative(cwd, item.path) || item.path : item.path,
    added: item.additions,
    deleted: item.deletions,
  }));
  return {
    turn: event.data.turn,
    cwd,
    files,
    total: raw.files,
    added: raw.additions,
    deleted: raw.deletions,
  };
}

export async function apply(ctx) {
  const manager = ctx.zcodeKernel.manager;
  const directory = process.env.STUDYUI_WEB_WORKSPACE || process.cwd();
  await ctx.workspaceRegistry.initializeDefault(async () => directory);
  // This legacy-named UI dependency only supplies a file-browser root. Native
  // permissions and execution policy remain entirely in ZCode.
  ctx.provide('sandboxPolicy', { workspaceRoot: directory });
  ctx.provide('workingDirectory', {
    defaultDirectory: directory,
    get: (session) => session.header.cwd || directory,
    async ensure(agent, signal) {
      signal?.throwIfAborted();
      const { cwd } = await manager.get(agent.id);
      if (!(await stat(cwd)).isDirectory()) throw new Error('会话工作目录不存在。');
      signal?.throwIfAborted();
      return cwd;
    },
  });
  await ctx.sessionProjections.register({
    key: 'workingDirectory',
    stateVersion: 1,
    stateSchema: z.string().nullable(),
    init: (header) => header.cwd || null,
    apply: (state) => state,
    wire: { viewSchema: z.string().nullable(), view: (state) => state },
  });
  ctx.provide('workspaceChanges', {
    summary: (id, seq) => changeSummary(ctx.sessions.get(id), seq),
    async diff(id, seq, index, signal) {
      const session = ctx.sessions.get(id),
        summary = changeSummary(session, seq);
      const file = summary?.files[index];
      if (!file) return;
      signal?.throwIfAborted();
      const event = session.snapshotEvents().find((item) => item.seq === seq);
      const changes = await manager.workspaceChanges(id, event.data.nativeTurnId);
      const native = changes.items.find((item) => item.path === file.path);
      if (
        !native?.patches ||
        native.checkpointMissing ||
        typeof native.before !== 'boolean' ||
        typeof native.after !== 'boolean'
      )
        return;
      signal?.throwIfAborted();
      return {
        kind: 'text',
        path: file.path,
        display: file.display,
        before: native.before,
        after: native.after,
        hunks: native.patches,
        coarse: Boolean(native.discontinuous),
      };
    },
  });
}
