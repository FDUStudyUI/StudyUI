/** Visual execution preferences, applied only when a native ZCode app is opened. */
import { mkdir, readFile, writeFile, rename } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { randomUUID } from 'node:crypto';

export const name = 'zcode-runtime-settings';
export const inject = ['zcodeKernel', 'webServer', 'connection'];

export function validateRuntimeSettings(input) {
  const allowed = [
    'maxTurns',
    'toolConcurrency',
    'defaultShellTimeoutSeconds',
    'maxShellTimeoutSeconds',
    'streamingToolExecution',
    'targetCompletionVerification',
  ];
  if (
    !input ||
    typeof input !== 'object' ||
    Array.isArray(input) ||
    Object.keys(input).some((key) => !allowed.includes(key))
  )
    throw new TypeError('包含不支持的执行参数。');
  const positive = (value, name, optional = false) => {
    if (optional && (value === null || value === undefined)) return null;
    if (!Number.isSafeInteger(value) || value < 1) throw new TypeError(`${name}必须为正整数。`);
    return value;
  };
  const value = {
    maxTurns: positive(input.maxTurns, '最大执行步数', true),
    toolConcurrency: positive(input.toolConcurrency, '并行工具数', true),
    defaultShellTimeoutSeconds: positive(input.defaultShellTimeoutSeconds ?? 120, 'Shell 默认超时'),
    maxShellTimeoutSeconds: positive(input.maxShellTimeoutSeconds ?? 600, 'Shell 最大超时'),
    streamingToolExecution: input.streamingToolExecution ?? 'inherit',
    targetCompletionVerification: input.targetCompletionVerification ?? 'inherit',
  };
  if (
    value.maxShellTimeoutSeconds < value.defaultShellTimeoutSeconds ||
    value.maxShellTimeoutSeconds > 2147483
  )
    throw new TypeError('Shell 最大超时必须不小于默认超时，且不超过 2147483 秒。');
  if (!['inherit', 'off', 'readOnly'].includes(value.streamingToolExecution))
    throw new TypeError('请选择有效的流式工具执行模式。');
  if (!['inherit', 'on', 'off'].includes(value.targetCompletionVerification))
    throw new TypeError('请选择有效的目标完成验证模式。');
  return value;
}

export function nativeRuntimeSettings(value) {
  return {
    maxTurns: value.maxTurns ?? undefined,
    toolConcurrency: value.toolConcurrency === null ? undefined : { maxConcurrency: value.toolConcurrency },
    bashTimeoutPolicy: {
      defaultTimeoutMs: value.defaultShellTimeoutSeconds * 1000,
      maxTimeoutMs: value.maxShellTimeoutSeconds * 1000,
    },
    streamingToolExecution:
      value.streamingToolExecution === 'inherit' ? undefined : value.streamingToolExecution,
    targetCompletionVerification:
      value.targetCompletionVerification === 'inherit'
        ? undefined
        : { enabled: value.targetCompletionVerification === 'on' },
  };
}

export async function createRuntimeSettings({ manager, configPath }) {
  const configured = manager.runtimeConfig();
  let value = validateRuntimeSettings({
    maxTurns: configured.maxTurns,
    toolConcurrency: configured.toolConcurrency?.maxConcurrency,
    defaultShellTimeoutSeconds: configured.bashTimeoutPolicy?.defaultTimeoutMs / 1000 || 120,
    maxShellTimeoutSeconds: configured.bashTimeoutPolicy?.maxTimeoutMs / 1000 || 600,
    streamingToolExecution: configured.streamingToolExecution,
    targetCompletionVerification:
      configured.targetCompletionVerification?.enabled === undefined
        ? 'inherit'
        : configured.targetCompletionVerification.enabled
          ? 'on'
          : 'off',
  });
  try {
    value = validateRuntimeSettings(JSON.parse(await readFile(configPath, 'utf8')));
    await manager.configureRuntime(nativeRuntimeSettings(value));
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  let saving = Promise.resolve();
  return {
    get: () => ({ settings: structuredClone(value), requiresNewSession: true }),
    save(input) {
      const next = validateRuntimeSettings(input);
      const operation = saving
        .catch(() => {})
        .then(async () => {
          await mkdir(dirname(configPath), { recursive: true });
          const temp = `${configPath}.${randomUUID()}.tmp`;
          await writeFile(temp, JSON.stringify(next, null, 2), { mode: 0o600 });
          await rename(temp, configPath);
          const result = await manager.configureRuntime(nativeRuntimeSettings(next));
          value = next;
          return { settings: structuredClone(value), ...result };
        });
      saving = operation;
      return operation;
    },
  };
}

export function runtimeSettingsHandler(ctx, settings) {
  return async (req, res) => {
    const reply = (code, body) => {
      res.writeHead(code, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
      res.end(JSON.stringify(body));
    };
    try {
      if ('rejection' in ctx.connection.admit(req)) return reply(401, { error: 'Unauthorized' });
      if (req.method === 'GET') return reply(200, settings.get());
      if (req.method !== 'PUT') return reply(405, { error: 'Method not allowed' });
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        if (size > 16384) throw new Error('执行设置内容过长。');
        chunks.push(chunk);
      }
      return reply(200, await settings.save(JSON.parse(Buffer.concat(chunks).toString('utf8'))));
    } catch (error) {
      reply(400, { error: error.message });
    }
  };
}

export async function apply(ctx) {
  const host = ctx.zcodeKernel;
  const controls = await createRuntimeSettings({
    manager: host.manager,
    configPath: join(host.config.storageRoot || process.env.STUDYUI_ZCODE_STORAGE, 'runtime-settings.json'),
  });
  ctx.effect(
    () =>
      ctx.webServer.register({
        kind: 'exact',
        path: '/studyui/runtime-settings',
        handler: runtimeSettingsHandler(ctx, controls),
      }),
    'zcode.runtime-settings',
  );
}
