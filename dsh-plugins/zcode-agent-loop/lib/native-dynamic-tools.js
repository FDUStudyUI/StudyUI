/** Declarative registration bridge. Execution and permissions remain in ZCode. */
export class NativeDynamicTools {
  constructor() {
    this.layers = new Map();
    this.targets = new Map();
  }
  visible(sessionId) {
    return new Map([...(this.layers.get(undefined) || []), ...(this.layers.get(sessionId) || [])]);
  }
  attach(sessionId, registry) {
    const definitions = this.visible(sessionId);
    for (const name of definitions.keys())
      if (registry.has(name)) throw new Error(`Native tool name already registered: ${name}`);
    this.targets.set(sessionId, registry);
    for (const entry of definitions.values()) registry.register(entry);
  }
  detach(sessionId) {
    this.targets.delete(sessionId);
  }
  register(entry, { sessionId } = {}) {
    const name = entry.metadata.name;
    let layer = this.layers.get(sessionId);
    if (layer?.has(name)) throw new Error(`Dynamic tool already registered: ${name}`);
    const affected = [...this.targets].filter(([id]) => sessionId === undefined || id === sessionId);
    for (const [id, registry] of affected) {
      const prior = this.visible(id).get(name);
      if (registry.has(name) && registry.get(name) !== prior)
        throw new Error(`Native tool name already registered: ${name}`);
    }
    if (!layer) {
      layer = new Map();
      this.layers.set(sessionId, layer);
    }
    layer.set(name, entry);
    for (const [id, registry] of affected)
      registry.register(this.visible(id).get(name), { silentDuplicateWarning: true });
    let disposed = false;
    return () => {
      if (disposed) return;
      disposed = true;
      layer.delete(name);
      if (!layer.size) this.layers.delete(sessionId);
      for (const [id, registry] of this.targets) {
        if (sessionId !== undefined && id !== sessionId) continue;
        if (registry.get(name) !== entry) continue;
        const inherited = this.visible(id).get(name);
        if (inherited) registry.register(inherited, { silentDuplicateWarning: true });
        else registry.unregister(name);
      }
    };
  }
  schemas(sessionId) {
    return [...this.visible(sessionId).values()].map((entry) =>
      structuredClone({
        name: entry.metadata.name,
        description: entry.metadata.description,
        parameters: entry.inputSchema,
      }),
    );
  }
  clear() {
    for (const [id, registry] of this.targets) {
      for (const [name, entry] of this.visible(id))
        if (registry.get(name) === entry) registry.unregister(name);
    }
    this.layers.clear();
    this.targets.clear();
  }
}

export function nativeDynamicEntry(definition, agentFor = () => undefined) {
  if (
    !definition?.name ||
    typeof definition.execute !== 'function' ||
    typeof definition.output?.render !== 'function'
  ) {
    throw new TypeError('Dynamic tool requires name, execute and output.render');
  }
  const name = definition.name;
  return {
    capability: definition.description || name,
    metadata: {
      name,
      description: definition.description,
      readOnly: false,
      destructive: false,
      concurrentSafe: false,
      needsApproval: true,
      riskLevel: 'medium',
      sideEffectScope: 'workspace',
      ...(definition.timeoutMs ? { timeoutMs: definition.timeoutMs } : {}),
    },
    permission: {
      permission: 'execute',
      riskLevel: 'medium',
      sideEffectScope: 'workspace',
      reason: `Dynamic UI tool ${name}`,
    },
    inputSchema: structuredClone(definition.parameters || { type: 'object', properties: {} }),
    async handler(args, context) {
      context.abortSignal.throwIfAborted();
      const value = await definition.execute(args, {
        callId: context.toolCallId,
        rootCallId: context.toolCallId,
        name,
        arguments: args,
        signal: context.abortSignal,
        agent: agentFor(context.sessionId),
      });
      context.abortSignal.throwIfAborted();
      return {
        value,
        content: definition.output.render(args, value),
        ...(definition.output.presentationMeta
          ? { presentation: definition.output.presentationMeta(args, value) }
          : {}),
      };
    },
    formatModelContent(result) {
      return result.content.map((block) =>
        block.type === 'text' ? block : { type: 'text', text: JSON.stringify(block) },
      );
    },
  };
}
