/** Existing team controls over native delegation and the native session todo list. */
import { createHash } from 'node:crypto';
import { expose } from './ui-controls.js';

export const name = 'zcode-ui-teams';
export const inject = ['zcodeKernel', 'sessionProjections', 'commands'];
export const TEAM_RECORD = 'plugin:zcode/team';
export const TODO_RECORD = 'plugin:zcode/team-todos';

export function nativeTodoResult(content) {
  let value = content;
  if (typeof content === 'string') {
    try {
      value = JSON.parse(content);
    } catch {
      return;
    } // Large results may be artifact previews.
  }
  if (
    Array.isArray(value?.todos) &&
    value.todos.every(
      (item) =>
        typeof item.content === 'string' &&
        ['pending', 'in_progress', 'completed'].includes(item.status) &&
        ['high', 'medium', 'low'].includes(item.priority),
    )
  ) {
    return { todos: value.todos };
  }
}

export function teamTasks(todos) {
  return todos.map((todo, index) => ({
    id: `native-todo-${index + 1}`,
    revision:
      Number.parseInt(createHash('sha256').update(JSON.stringify(todo)).digest('hex').slice(0, 12), 16) + 1,
    subject: todo.content,
    description: `优先级：${{ high: '高', medium: '中', low: '低' }[todo.priority] || todo.priority}`,
    status: todo.status,
    blockedBy: [],
    writeScopes: [],
    ready: todo.status === 'pending',
    writeScopeWarnings: [],
  }));
}

export function teamProjectionDefinition(z) {
  const schema = z.object({
    enabled: z.boolean(),
    tasks: z.array(
      z.object({
        id: z.string(),
        revision: z.number(),
        subject: z.string(),
        description: z.string(),
        status: z.enum(['pending', 'in_progress', 'completed']),
        blockedBy: z.array(z.string()),
        writeScopes: z.array(z.string()),
        ready: z.boolean(),
        writeScopeWarnings: z.array(z.string()),
      }),
    ),
  });
  return {
    key: 'agentTeam',
    stateVersion: 1,
    stateSchema: schema,
    init: () => ({ enabled: true, tasks: [] }),
    apply(state, event) {
      if (event.type === TEAM_RECORD)
        return { enabled: event.data.enabled, tasks: teamTasks(event.data.todos) };
      if (event.type === TODO_RECORD) return { ...state, tasks: teamTasks(event.data.todos) };
      return state;
    },
    wire: { viewSchema: schema, view: (state) => state },
  };
}

export function createTeamControls(manager, publish) {
  return {
    async setEnabled(agent, enabled, signal) {
      signal?.throwIfAborted();
      const value = await manager.setTeamEnabled(agent.id, enabled);
      publish(agent, value);
      await agent.refresh?.();
    },
  };
}

export async function mountUiTeams(ctx, { TypertRemoteService, Remote, z, appendPluginRecord }) {
  const manager = ctx.zcodeKernel.manager;
  await ctx.sessionProjections.register(teamProjectionDefinition(z));
  const controls = createTeamControls(manager, (agent, value) =>
    appendPluginRecord(agent.session, TEAM_RECORD, value),
  );
  class Teams extends TypertRemoteService {
    constructor(context) {
      super(context, 'agentTeams');
    }
    setEnabled(agent, enabled, signal) {
      return controls.setEnabled(agent, enabled, signal);
    }
  }
  expose(Remote, Teams, 'setEnabled');
  await ctx.plugin(Teams).await();
  ctx.effect(() =>
    ctx.commands.register({
      definitionId: 'studyui-native-team',
      name: 'team',
      description: '切换 ZCode 子任务协作并查看任务板',
      input: { hint: '[on|off]' },
      async handler({ agent, rawInput }) {
        try {
          const command = rawInput.trim();
          if (command && !['on', 'off'].includes(command)) throw new Error('使用 /team on 或 /team off。');
          if (command) await controls.setEnabled(agent, command === 'on');
          const value = await manager.readTeam(agent.id);
          return {
            kind: 'success',
            text: `子任务协作：${value.enabled ? '开启' : '关闭'}\n任务板：${value.todos.length} 项。由 ZCode 的 Agent、SendMessage 和 TodoWrite 工具执行及更新。`,
          };
        } catch (error) {
          return { kind: 'error', text: error.message };
        }
      },
    }),
  );
}

export async function apply(ctx) {
  const [protocol, session, { z }] = await Promise.all([
    import('@deepseek-ai/dsh-typert-protocol'),
    import('@deepseek-ai/dsh-session'),
    import('zod'),
  ]);
  await mountUiTeams(ctx, { ...protocol, ...session, z });
}
