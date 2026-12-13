/** Host defaults for our local MCP. Actual material side effects use native App authorization. */
export const PUBLIC_MATERIAL_TOOLS = Object.freeze([
  'studyui_info',
  'list_science_operations',
  'describe_science_operation',
  'list_material_tasks',
  'get_material_task',
  'list_demo_datasets',
  'list_matos_tools',
  'describe_matos_tool',
  'list_reference_assets',
  'get_reference_asset',
  'search_reference_assets',
  'reference_asset_summary',
]);
export const RESOURCE_AUTHORIZED_TOOLS = Object.freeze([
  'load_demo_dataset',
  'inspect_table',
  'build_material_workflow',
  'edit_workflow',
  'run_workflow',
  'cancel_workflow_task',
]);
// Python calls native authorizeAppTool with the exact tool name and arguments
// before these handlers run. The manager removes delegation on that inner check.
export const TOOL_AUTHORIZED_TOOLS = Object.freeze([
  'run_science_operation',
  'run_matos_tool',
  'list_workflows',
  'get_workflow',
  'copy_workflow',
  'workflow_task_status',
]);

export function ownedMaterialServer(servers) {
  const owned = servers?.studyui;
  // Configuration provenance is our fixed Python module, never a third party's server name alone.
  if (
    owned?.type !== 'stdio' ||
    !Array.isArray(owned.args) ||
    owned.args.length !== 2 ||
    owned.args[0] !== '-m' ||
    owned.args[1] !== 'materials_quality.agent.mcp_server'
  )
    return false;
  return true;
}

export function materialToolPermission(entry) {
  const name = entry.metadata.name;
  const owned = entry.metadata.mcpPresentation;
  if (owned?.serverName !== 'studyui' || name !== `mcp__studyui__${owned.toolName}`) return entry;
  if (entry.resolveForExecution) {
    const resolve = entry.resolveForExecution;
    entry = {
      ...entry,
      resolveForExecution: async (...args) => {
        const result = await resolve(...args);
        return result.status === 'ready'
          ? { ...result, entry: materialToolPermission(result.entry) }
          : result;
      },
    };
  }
  if (
    [...PUBLIC_MATERIAL_TOOLS, 'list_workflows', 'get_workflow', 'workflow_task_status'].includes(
      owned.toolName,
    ) &&
    entry.metadata.readOnly === true
  )
    return {
      ...entry,
      metadata: { ...entry.metadata, needsApproval: false },
      permission: { ...entry.permission, needsApproval: false },
    };
  if ([...RESOURCE_AUTHORIZED_TOOLS, ...TOOL_AUTHORIZED_TOOLS].includes(owned.toolName))
    return {
      ...entry,
      permission: { ...entry.permission, confirmationHandledByTool: true },
    };
  return entry;
}

export function concreteToolAuthorization(entry) {
  const { confirmationHandledByTool: _delegated, ...permission } = entry.permission || {};
  return { ...entry, permission };
}
