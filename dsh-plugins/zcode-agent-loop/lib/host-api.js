import { createHash, randomUUID, timingSafeEqual } from 'node:crypto';
import { mkdir, writeFile, rename, rm } from 'node:fs/promises';
import { dirname } from 'node:path';

export const name = 'studyui-kernel-api';
// Core services only; optional controllers are resolved lazily so the health
// endpoint can answer before every WebUI controller has mounted.
export const inject = ['zcodeKernel', 'webServer', 'connection'];

function reply(res, code, body) {
  res.writeHead(code, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
  res.end(JSON.stringify(body));
}
async function jsonBody(req) {
  const chunks = [];
  let bytes = 0;
  for await (const chunk of req) {
    bytes += chunk.length;
    if (bytes > 262144) throw Object.assign(new Error('Request body is too large'), { status: 413 });
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
}
export function internalRequest(req, token) {
  const provided = Buffer.from(String(req.headers.authorization || ''));
  const expected = Buffer.from(`Bearer ${token || ''}`);
  return Boolean(token) && provided.length === expected.length && timingSafeEqual(provided, expected);
}

function collectWorkflowIds(value, found = new Set()) {
  if (typeof value === 'string') {
    try {
      collectWorkflowIds(JSON.parse(value), found);
    } catch {}
  } else if (Array.isArray(value)) {
    for (const item of value) collectWorkflowIds(item, found);
  } else if (value && typeof value === 'object') {
    for (const [key, item] of Object.entries(value)) {
      if (['workflow_id', 'flow_id'].includes(key) && typeof item === 'string') found.add(item);
      else collectWorkflowIds(item, found);
    }
  }
  return [...found];
}

export function createKernelHandler(ctx, token = process.env.STUDYUI_KERNEL_TOKEN) {
  const host = ctx.zcodeKernel,
    manager = host.manager;
  const authorizations = new Map();
  let modelWrite = Promise.resolve();
  const canonical = (value) =>
    Array.isArray(value)
      ? value.map(canonical)
      : value && typeof value === 'object'
        ? Object.fromEntries(
            Object.keys(value)
              .sort()
              .map((key) => [key, canonical(value[key])]),
          )
        : value;
  return async (req, res) => {
    try {
      const url = new URL(req.url, 'http://localhost');
      if (url.pathname === '/studyui/api/health' && req.method === 'GET') {
        return reply(res, 200, {
          status: 'ok',
          engine: 'zcode',
          services: {
            agentLoop: Boolean(ctx.get('agentLoop')),
            agentDefaultModel: Boolean(ctx.get('agentDefaultModel')),
            sessionController: Boolean(ctx.get('sessionController')),
            terminalController: Boolean(ctx.get('terminalController')),
            workspaceRegistry: Boolean(ctx.get('workspaceRegistry')),
            workspaceChanges: Boolean(ctx.get('workspaceChanges')),
            workspaceFiles: Boolean(ctx.get('workspaceFiles')),
            sandboxPolicy: Boolean(ctx.get('sandboxPolicy')),
            sessionQuery: Boolean(ctx.get('sessionQuery')),
          },
        });
      }
      const internal = internalRequest(req, token);
      const modelPath = url.pathname === '/studyui/kernel/models';
      const contextPath = /^\/studyui\/kernel\/sessions\/[^/]+\/context$/.test(url.pathname);
      if (!internal && !contextPath && (!modelPath || 'rejection' in ctx.connection.admit(req)))
        return reply(res, 401, { error: 'Unauthorized' });
      const match = url.pathname.match(/^\/studyui\/kernel\/sessions\/([^/]+)\/context$/);
      if (match && req.method === 'GET') {
        const info = await manager.get(decodeURIComponent(match[1]));
        const registry = ctx.get('workspaceRegistry');
        if (registry === undefined)
          return reply(res, 503, { error: 'Workspace service is not ready' });
        const workspace =
          (await registry.resolveByPath(info.cwd)) || (await registry.create(info.cwd));
        return reply(res, 200, {
          session_id: info.id,
          project_id: workspace.id,
          cwd: info.cwd,
          permission_mode: info.mode,
          approved_actions: [],
        });
      }
      if (url.pathname === '/studyui/kernel/authorize' && req.method === 'POST') {
        const body = await jsonBody(req);
        if (body.cancel === true) {
          const match = [...authorizations.entries()].find(
            ([, item]) => item.approval_id === body.approval_id && item.session_id === body.session_id,
          );
          if (!match) return reply(res, 404, { error: 'Authorization request not found' });
          const [key, pending] = match;
          pending.controller.abort(new Error('Authorization request cancelled'));
          await pending.promise;
          authorizations.delete(key);
          return reply(res, 200, { cancelled: true });
        }
        const key = createHash('sha256')
          .update(JSON.stringify(canonical(body)))
          .digest('hex');
        let pending = authorizations.get(key);
        if (!pending) {
          pending = {
            approval_id: randomUUID(),
            session_id: body.session_id,
            controller: new AbortController(),
            decision: 'approval_required',
          };
          authorizations.set(key, pending);
          pending.promise = manager
            .authorize(body.session_id, body, { signal: pending.controller.signal })
            .then(
              () => {
                pending.decision = 'allow';
              },
              (error) => {
                pending.decision = 'deny';
                pending.reason = error.message;
              },
            );
        }
        await Promise.race([pending.promise, new Promise((resolve) => setTimeout(resolve, 25))]);
        const response = {
          decision: pending.decision,
          approval_id: pending.approval_id,
          reason: pending.reason,
        };
        if (pending.decision !== 'approval_required') authorizations.delete(key);
        return reply(res, 200, response);
      }
      if (url.pathname === '/studyui/kernel/evaluate' && req.method === 'POST') {
        const body = await jsonBody(req);
        let id = body.session_id;
        if (!id) {
          const model = manager.models()[0];
          if (!model) return reply(res, 409, { error: 'Configure a model before evaluation' });
          id = (
            await manager.create({
              id: randomUUID(),
              cwd: body.cwd,
              mode: 'build',
              model: { providerId: model.providerId, modelId: model.modelId },
            })
          ).id;
        }
        const agentLoop = ctx.get('agentLoop');
        if (agentLoop === undefined)
          return reply(res, 503, { error: 'Agent loop is not ready' });
        await agentLoop.ensureAttached(id);
        const before = await manager.latestEventSequence(id);
        const admission = await manager.send(id, { text: body.prompt }, { requireIdle: true });
        if (admission.kind !== 'started_turn')
          return reply(res, 409, { error: 'Evaluation session is busy' });
        const result = await admission.completion;
        const events = await manager.readEvents(id, { after: before });
        const end = events.findLast((e) => e.type === 'turn_complete');
        const session = await manager.get(id);
        const calls = events.filter((e) => e.type === 'tool_call_scheduled').map((e) => e.payload);
        return reply(res, 200, {
          session_id: id,
          status: end?.payload.resultType === 'success' ? 'completed' : 'failed',
          message: result.response || '',
          workflow_ids: collectWorkflowIds(
            events.filter((e) => e.type === 'tool_call_result').map((e) => e.payload),
          ),
          tool_calls: calls,
          usage: result.usage || {},
          model: session.model,
          permission_mode: session.mode,
        });
      }
      if (modelPath && req.method === 'GET') {
        return reply(res, 200, { models: manager.models() });
      }
      if (modelPath && req.method === 'PUT') {
        const body = await jsonBody(req);
        if (!Array.isArray(body.models)) return reply(res, 400, { error: 'models must be an array' });
        const preceding = modelWrite;
        let release;
        modelWrite = new Promise((resolve) => {
          release = resolve;
        });
        await preceding;
        try {
          const previous = host.config.models || [];
          const models = body.models.map((model) => ({
            ...model,
            apiKey:
              model.apiKey ||
              previous.find((m) => m.providerId === model.providerId && m.modelId === model.modelId)
                ?.apiKey ||
              '',
          }));
          for (const m of models) {
            if (!m.providerId || !m.modelId || !m.baseUrl || !m.apiKey)
              throw Object.assign(new Error('Provider, model, endpoint and API key are required'), {
                status: 400,
              });
            const endpoint = new URL(m.baseUrl);
            if (!['http:', 'https:'].includes(endpoint.protocol))
              throw Object.assign(new Error('Model endpoint must use HTTP or HTTPS'), { status: 400 });
          }
          const file = host.config.modelsConfigPath;
          if (!file) throw new Error('Model configuration path is missing');
          await mkdir(dirname(file), { recursive: true });
          const temporary = `${file}.${randomUUID()}.tmp`;
          try {
            await writeFile(temporary, JSON.stringify({ models }, null, 2), { mode: 0o600 });
            try {
              await manager.configureModels(models);
              await rename(temporary, file);
            } catch (error) {
              await manager.configureModels(previous);
              throw error;
            }
          } finally {
            await rm(temporary, { force: true });
          }
          host.config.models = models;
          ctx.get('agentLoop')?.refreshCatalog();
          return reply(res, 200, { saved: true, models: models.length });
        } finally {
          release();
        }
      }
      reply(res, 404, { error: 'Unknown kernel endpoint' });
    } catch (error) {
      reply(res, error.status || (error.code === 'SESSION_NOT_FOUND' ? 404 : 400), { error: error.message });
    }
  };
}

export function apply(ctx) {
  const handler = createKernelHandler(ctx);
  ctx.effect(
    () => ctx.webServer.register({ kind: 'exact', path: '/studyui/api/health', handler }),
    'kernel.health',
  );
  ctx.effect(
    () => ctx.webServer.register({ kind: 'prefix', path: '/studyui/kernel', handler }),
    'kernel.api',
  );
}
