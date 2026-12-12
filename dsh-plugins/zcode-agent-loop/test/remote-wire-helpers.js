import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

export function loadUiModule(name) {
  const require = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
  return import(pathToFileURL(require.resolve(name)).href);
}

const jsonRoundtrip = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)));

/** Actual Gateway RPC/stream carrier with JSON envelopes, independent of business methods. */
export async function createWireHarness(t, { ctx, agents = new Map() } = {}) {
  const [{ Context }, { TypertRegistry }, { TypertGatewayService }] = await Promise.all([
    loadUiModule('@deepseek-ai/cordis'),
    loadUiModule('@deepseek-ai/dsh-typert-registry'),
    loadUiModule('@deepseek-ai/dsh-api-gateway'),
  ]);
  ctx ||= new Context();
  const abort = new AbortController();
  let rpc;
  ctx.provide('remoteAccess', { decide: () => ({ kind: 'allow' }) });
  ctx.provide('connection', {
    rpc: {
      intercept(_prefix, _claims, callback) {
        rpc = callback;
        return () => {};
      },
    },
  });
  await ctx.plugin(TypertRegistry).await();
  if (!ctx.typert.lookups.get('agent'))
    ctx.typert.lookups.register('agent', {
      parameter: 'agent',
      wire: 'agentId',
      resource: 'session',
      hostTypeSymbol: '@deepseek-ai/dsh-agent#Agent',
      wireTypeSymbol: '@deepseek-ai/dsh-session/types#SessionId',
      resolve: (id) => (typeof agents === 'function' ? agents(id) : agents.get(id)),
    });
  if (!ctx.typert.contexts.getHost('agent'))
    ctx.typert.contexts.registerHost('agent', {
      wire: 'agentId',
      wireTypeSymbol: '@deepseek-ai/dsh-session/types#SessionId',
      resource: 'session',
      resolve: (id) => (typeof agents === 'function' ? agents(id) : agents.get(id))?.ctx,
    });
  await ctx.plugin(TypertGatewayService, {}).await();
  const peer = {
    id: 'test-owner',
    ctx,
    principal: { kind: 'owner' },
    interactions: 'answer',
    signal: abort.signal,
  };
  t.after(async () => {
    abort.abort();
    await ctx.fiber.dispose();
  });
  return {
    ctx,
    agents,
    async invoke(namespace, method, args, signal = abort.signal) {
      const response = jsonRoundtrip(
        await rpc(`${namespace}/${method}`, jsonRoundtrip({ args }), signal, peer),
      );
      if (!response.ok) throw Object.assign(new Error(response.error.message), response.error);
      return response.value;
    },
    async stream(namespace, method, args, { signal = abort.signal, uplink } = {}) {
      const incoming = async function* () {
        if (uplink) for await (const item of uplink) yield jsonRoundtrip(item);
      };
      const source = await ctx.typertGateway.wireStream.open(
        `${namespace}/${method}`,
        jsonRoundtrip({ args }),
        incoming(),
        peer,
        signal,
      );
      return (async function* () {
        for await (const value of source) yield jsonRoundtrip(value);
      })();
    },
  };
}
