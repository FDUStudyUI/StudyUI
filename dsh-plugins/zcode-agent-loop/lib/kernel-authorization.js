/** UI form operations described as official-kernel App tools for authorization only. */
const operations = {
  'file.read': { readOnly: true, riskLevel: 'low', sideEffectScope: 'workspace', permission: 'read' },
  'file.write': { riskLevel: 'medium', sideEffectScope: 'workspace', permission: 'edit' },
  'workflow.create': { riskLevel: 'medium', sideEffectScope: 'workspace', permission: 'edit' },
  'workflow.edit': { riskLevel: 'medium', sideEffectScope: 'workspace', permission: 'edit' },
  'workflow.run': { riskLevel: 'medium', sideEffectScope: 'workspace', permission: 'execute' },
  'workflow.cancel': { riskLevel: 'low', sideEffectScope: 'workspace', permission: 'execute' },
  'workflow.delete': {
    destructive: true,
    riskLevel: 'high',
    sideEffectScope: 'workspace',
    permission: 'edit',
  },
  external_data: { riskLevel: 'medium', sideEffectScope: 'network', permission: 'network' },
  'knowledge.evolution.apply': { riskLevel: 'medium', sideEffectScope: 'workspace', permission: 'edit' },
  'knowledge.evolution.rollback': { riskLevel: 'medium', sideEffectScope: 'workspace', permission: 'edit' },
};

export function applicationAuthorizationEntry(action) {
  const operation = operations[action];
  if (!operation) throw new Error(`Unknown application operation: ${action}`);
  const { permission, ...metadata } = operation;
  return {
    capability: `Authorize StudyUI ${action}`,
    metadata: {
      name: `studyui_${action.replaceAll('.', '_')}`,
      description: `StudyUI ${action}`,
      readOnly: false,
      destructive: false,
      concurrentSafe: false,
      needsApproval: !operation.readOnly,
      ...metadata,
    },
    inputSchema: {
      type: 'object',
      properties: {
        action: { const: action },
        resource: { type: 'object' },
        parameters: { type: 'object' },
      },
      required: ['action', 'resource', 'parameters'],
      additionalProperties: false,
    },
    permission: {
      permission,
      reason: `StudyUI ${action}`,
      riskLevel: operation.riskLevel,
      sideEffectScope: operation.sideEffectScope,
    },
    handler: async () => {
      throw new Error('Authorization-only application operation');
    },
  };
}
