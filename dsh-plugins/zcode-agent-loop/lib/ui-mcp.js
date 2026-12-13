import { mkdir, readFile, writeFile, rename } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { randomUUID } from 'node:crypto';
import { loadKernelSdk } from './kernel-manager.js';

export const name = 'zcode-ui-mcp';
export const inject = ['zcodeKernel', 'webServer', 'connection'];

export function validateServers(input) {
  if (!input || Array.isArray(input) || typeof input !== 'object')
    throw new TypeError('MCP servers must be an object');
  const servers = {};
  for (const [name, value] of Object.entries(input)) {
    if (!/^[\w.-]{1,80}$/.test(name)) throw new TypeError('服务名称只能包含字母、数字、横线、下划线和点。');
    if (!value || typeof value !== 'object' || !['stdio', 'http', 'sse'].includes(value.type))
      throw new TypeError(`${name}: 请选择 stdio、HTTP 或 SSE。`);
    const config = { type: value.type, enabled: value.enabled !== false };
    if (value.timeoutMs !== undefined) {
      if (!Number.isInteger(value.timeoutMs) || value.timeoutMs < 1000 || value.timeoutMs > 600000)
        throw new TypeError(`${name}: 超时应为 1000–600000 毫秒。`);
      config.timeoutMs = value.timeoutMs;
    }
    const stringMap = (map) => {
      if (map === undefined) return {};
      if (
        !map ||
        Array.isArray(map) ||
        typeof map !== 'object' ||
        Object.values(map).some((item) => typeof item !== 'string')
      )
        throw new TypeError(`${name}: 参数值应为文本。`);
      return { ...map };
    };
    if (value.type === 'stdio') {
      if (typeof value.command !== 'string' || !value.command.trim())
        throw new TypeError(`${name}: 请填写启动命令。`);
      if (
        value.args !== undefined &&
        (!Array.isArray(value.args) || value.args.some((arg) => typeof arg !== 'string'))
      )
        throw new TypeError(`${name}: 每行填写一个启动参数。`);
      config.command = value.command.trim();
      config.args = value.args ?? [];
      config.env = stringMap(value.env);
      if (value.cwd) config.cwd = String(value.cwd);
    } else {
      const url = new URL(value.url);
      if (!['http:', 'https:'].includes(url.protocol)) throw new TypeError(`${name}: 请填写 HTTP(S) 地址。`);
      config.url = url.href;
      config.headers = stringMap(value.headers);
    }
    servers[name] = config;
  }
  return servers;
}

export async function createMcpControls({ manager, sdk, defaults, configPath, cwd = process.cwd() }) {
  let custom = {};
  try {
    custom = validateServers(JSON.parse(await readFile(configPath, 'utf8')).servers);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  const builtins = structuredClone(defaults ?? {});
  for (const server of Object.values(builtins)) if (!server.type && server.command) server.type = 'stdio';
  const merged = () => ({ ...builtins, ...custom });
  await manager.configureMcpServers(merged());
  return {
    async config() {
      const sessions = (await manager.list()).map(({ id, title, cwd: directory }) => ({
        id,
        title,
        cwd: directory,
      }));
      return {
        servers: structuredClone(custom),
        builtins: Object.keys(builtins),
        sessions,
        requiresNewSession: true,
      };
    },
    async save(input) {
      const servers = validateServers(input);
      for (const name of Object.keys(servers))
        if (Object.hasOwn(builtins, name)) throw new Error(`${name} 是系统材料服务，请使用其他名称。`);
      await mkdir(dirname(configPath), { recursive: true });
      const temp = `${configPath}.${randomUUID()}.tmp`;
      await writeFile(temp, JSON.stringify({ servers }, null, 2), { mode: 0o600 });
      await rename(temp, configPath);
      custom = servers;
      return { saved: true, ...(await manager.configureMcpServers(merged())) };
    },
    async probe(name, candidate, signal) {
      const config = candidate ? validateServers({ [name]: candidate })[name] : merged()[name];
      if (!config) throw new Error('未找到此 MCP 服务。');
      const adapter = sdk.createMcpAdapter({ workingDirectory: cwd });
      try {
        const status = await adapter.connectServer(
          name,
          { ...config, enabled: true },
          { signal: signal ?? AbortSignal.timeout(30000) },
        );
        const tools =
          status.status === 'connected'
            ? (await adapter.listTools()).map((tool) => ({ name: tool.name, description: tool.description }))
            : [];
        return { ok: status.status === 'connected', status, tools };
      } finally {
        await adapter.close();
      }
    },
    async status(sessionId) {
      return manager.listMcpServers(sessionId);
    },
    async operate({ sessionId, name, action }) {
      if (!sessionId || !name) throw new TypeError('请选择会话和服务。');
      if (action === 'connect') await manager.connectMcpServer(sessionId, name);
      else if (action === 'disconnect') await manager.disconnectMcpServer(sessionId, name);
      else if (action === 'restart') {
        await manager.disconnectMcpServer(sessionId, name);
        await manager.connectMcpServer(sessionId, name);
      } else throw new TypeError('Unknown MCP action');
      return manager.listMcpServers(sessionId);
    },
  };
}

export function createMcpHandler(ctx, controls) {
  const reply = (res, code, data) => {
    res.writeHead(code, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
    res.end(JSON.stringify(data));
  };
  return async (req, res) => {
    try {
      if ('rejection' in ctx.connection.admit(req)) return reply(res, 401, { error: 'Unauthorized' });
      const url = new URL(req.url, 'http://localhost');
      let body = {};
      if (['PUT', 'POST'].includes(req.method)) {
        const chunks = [];
        let length = 0;
        for await (const chunk of req) {
          length += chunk.length;
          if (length > 262144) throw new Error('MCP settings are too large');
          chunks.push(chunk);
        }
        body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
      }
      if (url.pathname === '/studyui/mcp/config' && req.method === 'GET')
        return reply(res, 200, await controls.config());
      if (url.pathname === '/studyui/mcp/config' && req.method === 'PUT')
        return reply(res, 200, await controls.save(body.servers));
      if (url.pathname === '/studyui/mcp/probe' && req.method === 'POST')
        return reply(res, 200, await controls.probe(body.name, body.config));
      if (url.pathname === '/studyui/mcp/status' && req.method === 'GET')
        return reply(res, 200, { servers: await controls.status(url.searchParams.get('sessionId')) });
      if (url.pathname === '/studyui/mcp/control' && req.method === 'POST')
        return reply(res, 200, { servers: await controls.operate(body) });
      reply(res, 404, { error: 'Unknown MCP endpoint' });
    } catch (error) {
      reply(res, 400, { error: error.message });
    }
  };
}

export async function apply(ctx) {
  const host = ctx.zcodeKernel;
  const sdk = await loadKernelSdk(host.config.manifestPath || process.env.STUDYUI_ZCODE_MANIFEST);
  const controls = await createMcpControls({
    manager: host.manager,
    sdk,
    defaults: host.config.mcpServers,
    cwd: host.config.cwd,
    configPath:
      host.config.mcpConfigPath ||
      join(host.config.storageRoot || process.env.STUDYUI_ZCODE_STORAGE, 'mcp-servers.json'),
  });
  const handler = createMcpHandler(ctx, controls);
  ctx.effect(
    () => ctx.webServer.register({ kind: 'prefix', path: '/studyui/mcp', handler }),
    'zcode.mcp-settings',
  );
}
