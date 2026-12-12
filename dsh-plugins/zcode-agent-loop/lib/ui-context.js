/** Read-only display projections of native provider usage and compaction results. */
export const CONTEXT_RECORD = 'plugin:zcode/context';
const count = (value) => (Number.isSafeInteger(value) && value >= 0 ? value : undefined);
const zero = () => ({ uncachedInputTokens: 0, outputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0 });

export function displayUsage(usage = {}) {
  const read = count(usage.cacheReadTokens) ?? 0,
    write = count(usage.cacheWriteTokens) ?? 0;
  const output = count(usage.outputTokens) ?? 0;
  const input =
    count(usage.inputTokens) ??
    (count(usage.totalTokens) !== undefined ? Math.max(0, usage.totalTokens - output) : read + write);
  return {
    inputTokens: Math.max(0, input - read - write),
    outputTokens: output,
    cacheReadTokens: read,
    cacheWriteTokens: write,
    ...(count(usage.reasoningTokens) === undefined ? {} : { reasoningTokens: usage.reasoningTokens }),
  };
}

export function nativeContextRecord(event) {
  const payload = event.payload || {};
  if (event.type === 'model_complete') {
    const data = {
      kind: 'usage',
      eventId: event.id,
      ...(payload.querySource ? { querySource: payload.querySource } : {}),
      ...(payload.usage ? { usage: displayUsage(payload.usage) } : {}),
      ...(count(payload.contextWindow) ? { contextWindow: payload.contextWindow } : {}),
      ...(Array.isArray(payload.contextUsageBreakdown)
        ? {
            breakdownChars: payload.contextUsageBreakdown
              .filter((item) => typeof item.source === 'string' && count(item.chars) !== undefined)
              .map(({ source, chars }) => ({ source, chars })),
          }
        : {}),
    };
    return data;
  }
  if (event.type === 'compact_completed')
    return {
      kind: 'compact',
      eventId: event.id,
      status: payload.status,
      ...(count(payload.truePostCompactTokenCount ?? payload.postCompactTokenCount) === undefined
        ? {}
        : { projectedTokens: payload.truePostCompactTokenCount ?? payload.postCompactTokenCount }),
    };
  return undefined;
}

export function contextProjectionDefinitions(z) {
  const nonnegative = z.number().int().nonnegative();
  const usageSchema = z.object({
    inputTokens: nonnegative,
    outputTokens: nonnegative,
    cacheReadTokens: nonnegative,
    cacheWriteTokens: nonnegative,
    reasoningTokens: nonnegative.optional(),
  });
  const recordSchema = z.object({
    kind: z.enum(['usage', 'compact']),
    eventId: z.string(),
    querySource: z.string().optional(),
    usage: usageSchema.optional(),
    contextWindow: nonnegative.optional(),
    projectedTokens: nonnegative.optional(),
    status: z.string().optional(),
    breakdownChars: z.array(z.object({ source: z.string(), chars: nonnegative })).optional(),
  });
  const record = (event) => {
    if (event.type !== CONTEXT_RECORD || event.ignorable !== true) return undefined;
    const parsed = recordSchema.safeParse(event.data);
    return parsed.success ? parsed.data : undefined;
  };
  const totalsSchema = z.object({
    uncachedInputTokens: nonnegative,
    outputTokens: nonnegative,
    cacheReadTokens: nonnegative,
    cacheWriteTokens: nonnegative,
  });
  const pressureSchema = z.object({
    pressureTokens: nonnegative.optional(),
    projectedTokens: nonnegative.optional(),
    contextWindow: z.number().int().positive().optional(),
  });
  const breakdownSchema = z.object({
    systemTokens: nonnegative,
    toolsTokens: nonnegative,
    messageTokens: nonnegative,
  });
  return [
    {
      key: 'tokenUsage',
      stateVersion: 1,
      stateSchema: totalsSchema,
      init: zero,
      apply: (state, event) => {
        const data = record(event);
        if (!data?.usage) return state;
        const next = data.usage;
        return {
          uncachedInputTokens: state.uncachedInputTokens + next.inputTokens,
          outputTokens: state.outputTokens + next.outputTokens,
          cacheReadTokens: state.cacheReadTokens + next.cacheReadTokens,
          cacheWriteTokens: state.cacheWriteTokens + next.cacheWriteTokens,
        };
      },
      wire: { viewSchema: totalsSchema, view: (state) => state },
    },
    {
      key: 'contextPressure',
      stateVersion: 1,
      stateSchema: pressureSchema,
      init: () => ({}),
      apply: (state, event) => {
        const data = record(event);
        if (!data) return state;
        if (data.kind === 'compact')
          return data.status === 'completed' && data.projectedTokens !== undefined
            ? { ...state, projectedTokens: data.projectedTokens }
            : state;
        if (data.querySource && !['main_turn', 'subagent'].includes(data.querySource)) return state;
        const pressureTokens = data.usage
          ? data.usage.inputTokens + data.usage.cacheReadTokens + data.usage.cacheWriteTokens
          : undefined;
        return {
          ...state,
          ...(data.contextWindow ? { contextWindow: data.contextWindow } : {}),
          ...(pressureTokens === undefined
            ? {}
            : { pressureTokens, projectedTokens: pressureTokens + data.usage.outputTokens }),
        };
      },
      wire: { viewSchema: pressureSchema, view: (state) => state },
    },
    {
      key: 'contextBreakdown',
      stateVersion: 1,
      stateSchema: breakdownSchema,
      init: () => ({ systemTokens: 0, toolsTokens: 0, messageTokens: 0 }),
      apply: (state, event) => {
        const data = record(event);
        if (
          !data?.breakdownChars ||
          (data.querySource && !['main_turn', 'subagent'].includes(data.querySource))
        )
          return state;
        // The existing UI explicitly labels composition heuristic. Preserve native
        // character counts in the record and estimate at four characters/token.
        const chars = { systemTokens: 0, toolsTokens: 0, messageTokens: 0 };
        for (const item of data.breakdownChars)
          chars[
            item.source === 'messages'
              ? 'messageTokens'
              : ['system_tool_schemas', 'mcp_tool_schemas', 'tool_prompt'].includes(item.source)
                ? 'toolsTokens'
                : 'systemTokens'
          ] += item.chars;
        return Object.fromEntries(Object.entries(chars).map(([key, value]) => [key, Math.ceil(value / 4)]));
      },
      wire: { viewSchema: breakdownSchema, view: (state) => state },
    },
  ];
}
