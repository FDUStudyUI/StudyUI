/** Build actual model providers. ZCode is the execution kernel, never a provider. */
export function createKernelProviderRegistry(sdk, models) {
  const grouped = new Map();
  for (const model of models) {
    if (!model.providerId || !model.modelId || !model.baseUrl)
      throw new TypeError('Model providerId, modelId and baseUrl are required');
    const provider = grouped.get(model.providerId);
    if (
      provider &&
      (provider[0].baseUrl !== model.baseUrl ||
        provider[0].apiKey !== model.apiKey ||
        provider[0].apiFormat !== model.apiFormat)
    ) {
      throw new Error(`Conflicting configuration for provider ${model.providerId}`);
    }
    if (provider) provider.push(model);
    else grouped.set(model.providerId, [model]);
  }
  return new sdk.ProviderRegistry(
    [...grouped].map(([providerId, entries]) => ({
      providerId,
      providerName: entries[0].label ?? providerId,
      config: new sdk.ProviderConfig({
        access: new sdk.ApiKeyAccessConfig({ apiKey: entries[0].apiKey }),
        api: new sdk.ProviderApiConfig({
          type: entries[0].apiFormat ?? 'openai-chat-completions',
          baseUrl: entries[0].baseUrl,
          headers: entries[0].headers ?? {},
        }),
        builtinModelIds: entries.map((m) => m.modelId),
        personalModelIds: [],
        enabled: true,
        visibility: 'visible',
      }),
      models: entries.map((m) => ({
        modelId: m.modelId,
        config: new sdk.ModelConfig({
          enabled: true,
          properties: new sdk.ModelPropertiesConfig({
            requiresMfjsToolSchema: false,
            contextWindow: m.contextWindow ?? 128000,
            inputFormat: {
              supportsText: true,
              supportsImage: false,
              supportsVideo: false,
              supportsAudio: false,
              supportsPdf: false,
              ...m.inputFormat,
            },
            outputFormat: { supportsText: true },
            supportsToolCall: true,
            supportsJsonSchemaOutput: false,
            supportsNativeWebSearch: false,
            supportsMidConversationSystem: false,
            ...m.properties,
          }),
          optionSpecs: new sdk.ModelOptionSpecsConfig({
            reasoningLevel: m.reasoningLevel ?? { values: ['none'], map: '{}' },
            maxOutputTokens: m.maxOutputTokens ?? { max: 8192, map: '{"max_tokens":maxOutputTokens}' },
          }),
        }),
      })),
    })),
  );
}

export function completeModelSelection(selection, models = []) {
  if (typeof selection === 'string') return selection;
  if (!selection?.providerId || !selection.modelId)
    throw new TypeError('Model selection requires providerId and modelId');
  const model = models?.find((m) => m.providerId === selection.providerId && m.modelId === selection.modelId);
  return {
    ...selection,
    options: {
      reasoningLevel: model?.defaultReasoningLevel ?? model?.reasoningLevel?.values?.[0] ?? 'none',
      ...selection.options,
    },
  };
}
