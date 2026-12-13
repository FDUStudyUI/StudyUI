/** DSH display/command contracts over the native ZCode control surface. */
import { contextProjectionDefinitions } from './ui-context.js';

export const name = 'zcode-ui-controls';
export const inject = ['zcodeKernel', 'commands', 'sessionProjections', 'agents'];

export const PERMISSION_OPTIONS = Object.freeze(
  [
    {
      value: 'build',
      name: '逐项确认',
      description: '读取通常直接执行；有副作用的操作按 ZCode 规则请求确认。',
    },
    { value: 'edit', name: '项目编辑', description: '允许工作区文件编辑；其他操作仍按 ZCode 规则确认。' },
    {
      value: 'guarded',
      name: '自主执行 · 危险命令确认',
      description: '普通操作自动执行，命中危险命令规则时单次确认。',
    },
    {
      value: 'yolo',
      name: '自主执行',
      description: '执行通常不弹出权限确认；工具本身要求的确认和计划约束仍生效。',
    },
  ].map(Object.freeze),
);

function sessionId(agent) {
  const id = agent?.session?.id ?? agent?.id;
  if (typeof id !== 'string' || !id) throw new TypeError('A session is required for this control');
  return id;
}

export function controlView(value) {
  return {
    preset: value.mode === 'plan' ? 'build' : value.mode,
    planEnabled: value.planEnabled ?? value.mode === 'plan',
  };
}

export function compactFeedback(outcome) {
  const ending = outcome.events?.findLast((event) => event.type === 'turn_complete');
  if (ending && ending.payload.resultType !== 'success')
    throw new Error(`上下文压缩未完成：${ending.payload.resultType}`);
  const compact = outcome.events?.findLast((event) => event.type === 'compact_completed')?.payload;
  if (compact?.status === 'skipped') return '上下文已是最新，无需压缩。';
  if (compact?.status === 'completed') {
    const after = compact.truePostCompactTokenCount ?? compact.postCompactTokenCount;
    return Number.isFinite(after) ? `上下文已压缩，当前约 ${after} tokens。` : '上下文已压缩。';
  }
  if (compact && ['failed', 'interrupted'].includes(compact.status))
    throw new Error(compact.reason || `上下文压缩${compact.status === 'interrupted' ? '已中断' : '失败'}。`);
  return outcome.response || '已处理上下文压缩请求。';
}

/** Pure adapters, shared by host services and contract tests. No runtime state is owned here. */
export function createUiControls(manager, { publish = () => {} } = {}) {
  async function refresh(agent) {
    const value = controlView(await manager.getControls(sessionId(agent)));
    publish(agent, value);
    return value;
  }
  return {
    catalog() {
      return {
        options: PERMISSION_OPTIONS.map((option) => ({ ...option })),
        defaultOptions: PERMISSION_OPTIONS.map((option) => ({ ...option })),
        defaultPreset: 'build',
      };
    },
    refresh,
    async permission(agent, preset) {
      if (!PERMISSION_OPTIONS.some((option) => option.value === preset)) {
        throw new TypeError(`Unknown permission mode: ${preset}`);
      }
      await manager.setMode(sessionId(agent), preset);
      return refresh(agent);
    },
    async plan(agent, enabled) {
      if (typeof enabled !== 'boolean') throw new TypeError('Plan state must be a boolean');
      await manager.setPlanEnabled(sessionId(agent), enabled);
      return refresh(agent);
    },
    async compact(agent, { signal, instructions = '' } = {}) {
      signal?.throwIfAborted();
      return manager.compact(sessionId(agent), { signal, instructions });
    },
    async skills({ scope, cwd, signal } = {}) {
      signal?.throwIfAborted();
      const id = scope?.session?.id ?? scope?.id;
      if (!id && !cwd) throw new TypeError('Skill discovery requires a session or working directory');
      const outcome = id ? await manager.getSkillCatalog(id) : await manager.discoverSkills(cwd, { signal });
      signal?.throwIfAborted();
      return outcome.skills.map((skill) => ({
        name: skill.qualifiedName || skill.name,
        path: skill.path,
        description: skill.description,
        ...(skill.whenToUse ? { whenToUse: skill.whenToUse } : {}),
        invocation: { userInvocable: true, modelInvocable: skill.policy?.allowImplicitInvocation !== false },
        provider: 'zcode',
        source: { kind: 'file', path: skill.path },
      }));
    },
    async mcpServers(agent) {
      return manager.listMcpServers(sessionId(agent));
    },
    async connectMcp(agent, server) {
      return manager.connectMcpServer(sessionId(agent), server);
    },
    async disconnectMcp(agent, server) {
      return manager.disconnectMcpServer(sessionId(agent), server);
    },
  };
}

export function projectionDefinitions(z) {
  const permission = z.object({ currentValue: z.string() });
  const plan = z.object({ active: z.boolean(), pending: z.boolean() });
  return [
    ...contextProjectionDefinitions(z),
    {
      key: 'permissions',
      stateVersion: 1,
      stateSchema: permission,
      init: () => ({ currentValue: 'build' }),
      apply: (state, event) =>
        event.type === 'permission/preset' ? { currentValue: event.data.preset } : state,
      wire: { viewSchema: permission, view: (state) => state },
    },
    {
      key: 'plan',
      stateVersion: 1,
      stateSchema: plan,
      init: () => ({ active: false, pending: false }),
      apply: (state, event) =>
        event.type === 'plan/mode' ? { active: event.data.active, pending: false } : state,
      wire: { viewSchema: plan, view: (state) => state },
    },
  ];
}

export function commandDefinitions(controls) {
  const result = async (action) => {
    try {
      return { kind: 'success', text: await action() };
    } catch (error) {
      return { kind: 'error', text: error.message };
    }
  };
  return [
    {
      definitionId: '@deepseek-ai/dsh-permission-presets',
      name: 'permission',
      description: '选择 ZCode 执行权限',
      input: { hint: '<build|edit|guarded|yolo>' },
      handler: ({ agent, rawInput }) =>
        result(async () => {
          const preset = rawInput.trim();
          const value = preset ? await controls.permission(agent, preset) : await controls.refresh(agent);
          return `当前执行权限：${value.preset}`;
        }),
    },
    {
      definitionId: '@deepseek-ai/dsh-plan-mode',
      name: 'plan',
      description: '进入或退出计划模式',
      input: { hint: '[off|message]', attachments: true },
      handler: ({ agent, rawInput, attachments = [] }) =>
        result(async () => {
          const message = rawInput.trim();
          if (message === 'off' && attachments.length) throw new Error('/plan off 不接受附件。');
          await controls.plan(agent, message !== 'off');
          if (message !== 'off' && (message || attachments.length)) {
            await agent.steer({
              role: 'user',
              source: { kind: 'user' },
              content: [...attachments, ...(message ? [{ type: 'text', text: message }] : [])],
            });
          }
          return message === 'off' ? '已退出计划模式。' : '已进入计划模式。';
        }),
    },
    {
      definitionId: '@deepseek-ai/dsh-command-compact',
      name: 'compact',
      description: '使用 ZCode 压缩当前会话上下文',
      input: { hint: '[instructions]' },
      handler: ({ agent, rawInput, signal }) =>
        result(async () => {
          const outcome = await controls.compact(agent, { instructions: rawInput.trim(), signal });
          return compactFeedback(outcome);
        }),
    },
    {
      name: 'mcp',
      description: '查看、连接或断开当前会话的 MCP 服务',
      input: { hint: '[list|connect name|disconnect name]' },
      handler: ({ agent, rawInput }) =>
        result(async () => {
          const [action = 'list', ...parts] = rawInput.trim().split(/\s+/).filter(Boolean);
          const server = parts.join(' ');
          if (action === 'list') return JSON.stringify(await controls.mcpServers(agent), null, 2);
          if (!server) throw new Error('请输入 MCP 服务名称。');
          if (action === 'connect') await controls.connectMcp(agent, server);
          else if (action === 'disconnect') await controls.disconnectMcp(agent, server);
          else throw new Error('用法：/mcp [list|connect name|disconnect name]');
          return `MCP ${server}: ${action}`;
        }),
    },
  ];
}

/** Mark a plain-JS method using the protocol's public decorator contract. */
export function expose(Remote, Class, name, options = {}) {
  Remote({ name, ...options })(Class.prototype[name], {
    kind: 'method',
    name,
    static: false,
    private: false,
    addInitializer(initialize) {
      initialize.call(Object.create(Class.prototype));
    },
  });
}

export async function mountUiControls(ctx, { Service, Remote, TypertRemoteService, z }) {
  const projections = new Map();
  const controls = createUiControls(ctx.zcodeKernel.manager, {
    publish(agent, value) {
      const session = agent.session;
      if (projections.get('permissions').stateOf(session).currentValue !== value.preset) {
        session.append('permission/preset', { preset: value.preset });
      }
      if (projections.get('plan').stateOf(session).active !== value.planEnabled) {
        session.append('plan/mode', { active: value.planEnabled });
      }
    },
  });
  for (const definition of projectionDefinitions(z)) {
    projections.set(definition.key, await ctx.sessionProjections.register(definition));
  }
  class PermissionCatalog extends TypertRemoteService {
    constructor(context) {
      super(context, 'permissionPresets');
    }
    catalog() {
      return controls.catalog();
    }
    get defaultPreset() {
      return 'build';
    }
  }
  expose(Remote, PermissionCatalog, 'catalog');
  class Skills extends Service {
    constructor(context) {
      super(context, 'skills');
    }
    list(options) {
      return controls.skills(options);
    }
  }
  ctx.plugin(PermissionCatalog);
  ctx.plugin(Skills);
  for (const definition of commandDefinitions(controls)) ctx.effect(() => ctx.commands.register(definition));
  ctx.on('agent/created', ({ agent }) => {
    if (agent.session.header.origin !== 'subagent') return controls.refresh(agent);
  });
  for (const agent of ctx.agents.list()) {
    if (agent.session.header.origin !== 'subagent') await controls.refresh(agent);
  }
}

export async function apply(ctx) {
  const [cordis, protocol, schema] = await Promise.all([
    import('@deepseek-ai/cordis'),
    import('@deepseek-ai/dsh-typert-protocol'),
    import('zod'),
  ]);
  await mountUiControls(ctx, { ...cordis, ...protocol, z: schema.z });
}
