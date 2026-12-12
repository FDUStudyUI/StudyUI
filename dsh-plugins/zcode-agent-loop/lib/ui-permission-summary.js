/** Display only selected resource identifiers; never echo arbitrary tool input. */
const actions = {
  'file.read': '读取文件',
  'file.write': '写入文件',
  'workflow.create': '创建工作流',
  'workflow.edit': '修改工作流',
  'workflow.run': '运行工作流',
  'workflow.cancel': '停止工作流',
  'workflow.delete': '删除工作流',
  external_data: '获取外部数据',
  'knowledge.evolution.apply': '应用知识修订',
  'knowledge.evolution.rollback': '回退知识修订',
};
const value = (input) => (typeof input === 'string' ? input.replace(/[\r\n\t]/g, ' ').slice(0, 240) : '');
export function permissionSummary(request) {
  const input = request.input || {},
    params = input.parameters || {},
    resource = input.resource || {};
  const lines = [`操作：${actions[input.action] || value(request.toolName) || '工具执行'}`];
  if (actions[input.action]) lines.push(`工具：${value(request.toolName)}`);
  const path = resource.path || input.file_path || input.path || params.file_path || params.path;
  if (value(path)) lines.push(`文件：${value(path)}`);
  const workflow =
    input.workflow_name ||
    input.workflow_id ||
    params.workflow_name ||
    params.workflow_id ||
    (resource.type === 'workflow' ? resource.id : undefined);
  if (value(workflow)) lines.push(`工作流：${value(workflow)}`);
  const dataset = input.dataset_id || params.dataset_id;
  if (value(dataset)) lines.push(`数据集：${value(dataset)}`);
  if (typeof input.command === 'string') {
    const executable = input.command.trim().match(/^(?:"([^"\n]+)"|'([^'\n]+)'|([^\s]+))/);
    const name = executable?.[1] || executable?.[2] || executable?.[3];
    if (name && !name.includes('=')) lines.push(`命令程序：${value(name)}（参数见工具详情）`);
  }
  if (request.reason) lines.push(`内核说明：${request.reason}`);
  return lines.join('\n');
}
