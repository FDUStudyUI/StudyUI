/** Existing goal controls backed by ZCode's persisted target and continuation. */
import { createHash } from 'node:crypto';
import { expose } from './ui-controls.js';

export const name = 'zcode-ui-goal';
export const inject = ['zcodeKernel', 'agentLoop', 'commands', 'sessionProjections'];
export const GOAL_RECORD = 'plugin:zcode/goal';

const fault = (message, code) => Object.assign(new Error(message), { code });
const idOf = (agent) => agent?.session?.id ?? agent?.id;

export function nativeGoalRecord(event) {
  if (event.type === 'target_changed') return { target: event.payload.target };
}

/** A revision fingerprint detects stale browser edits; the native target remains authoritative. */
export function goalView(target) {
  if (!target) return undefined;
  const revision =
    Number.parseInt(
      createHash('sha256')
        .update(JSON.stringify([target.targetID, target.objective, target.status, target.tokenBudget]))
        .digest('hex')
        .slice(0, 12),
      16,
    ) + 1;
  return {
    id: target.targetID,
    revision,
    objective: target.objective,
    phase: target.status === 'budget_limited' ? 'blocked' : target.status,
    ...(target.status === 'budget_limited'
      ? { blockedReason: { code: 'token-budget', message: '目标已达到 token 预算。编辑预算后可以继续。' } }
      : {}),
    tokenBudget: target.tokenBudget,
    tokensUsed: target.tokensUsed,
    timeUsedSeconds: target.timeUsedSeconds,
    createdAt: target.time.created,
    updatedAt: target.time.updated,
    activation: target.activeInputId ? 'armed' : 'disarmed',
  };
}

export function goalProjectionDefinition(z) {
  const schema = z
    .object({
      goal: z.object({
        id: z.string(),
        revision: z.number(),
        objective: z.string(),
        phase: z.enum(['active', 'paused', 'blocked', 'complete']),
        blockedReason: z.object({ code: z.string(), message: z.string() }).optional(),
        tokenBudget: z.number().nullable(),
        tokensUsed: z.number(),
        timeUsedSeconds: z.number(),
        createdAt: z.number(),
        updatedAt: z.number(),
        activation: z.enum(['armed', 'disarmed']),
      }),
    })
    .nullable();
  return {
    key: 'goal',
    stateVersion: 1,
    stateSchema: schema,
    init: () => null,
    apply: (state, event) =>
      event.type === GOAL_RECORD ? (event.data.target ? { goal: goalView(event.data.target) } : null) : state,
    wire: { viewSchema: schema, view: (state) => state },
  };
}

function inputSpec(request) {
  if (request.maxGoalRounds !== undefined)
    throw fault('ZCode 使用 token 预算，请填写 tokenBudget；不支持按目标轮数限制。', 'GOAL_INVALID_BUDGET');
  const objective = request.objective?.trim();
  if (!objective || [...objective].length > 4000)
    throw fault('目标需要 1 至 4000 个字符。', 'GOAL_INVALID_OBJECTIVE');
  if (
    request.tokenBudget !== undefined &&
    request.tokenBudget !== null &&
    (!Number.isSafeInteger(request.tokenBudget) || request.tokenBudget < 1)
  ) {
    throw fault('Token 预算应为正整数，或留空。', 'GOAL_INVALID_BUDGET');
  }
  return { objective, ...(request.tokenBudget !== undefined ? { tokenBudget: request.tokenBudget } : {}) };
}

export function createUiGoals(
  manager,
  { prepareSession = async () => {}, publish = () => {}, onError = () => {} } = {},
) {
  const mutations = new Map(),
    continuations = new Map();
  const read = async (agent) => manager.readTarget(idOf(agent));
  const refresh = async (agent) => {
    const target = await read(agent);
    publish(agent, { target });
    return goalView(target);
  };
  const serial = (agent, action) => {
    const id = idOf(agent),
      previous = mutations.get(id) || Promise.resolve();
    const pending = previous.catch(() => {}).then(action);
    mutations.set(id, pending);
    void pending
      .finally(() => {
        if (mutations.get(id) === pending) mutations.delete(id);
      })
      .catch(() => {});
    return pending;
  };
  async function current(agent, ref) {
    const target = await read(agent),
      view = goalView(target);
    if (!view) throw fault('当前会话还没有目标。', 'GOAL_NOT_FOUND');
    if (view.id !== ref?.id || view.revision !== ref?.revision)
      throw fault('目标已更新，请查看当前状态后再操作。', 'GOAL_STALE_REF');
    return target;
  }
  async function runnable(agent) {
    await prepareSession(idOf(agent));
    const session = await manager.get(idOf(agent));
    if (!session.model?.modelId) throw fault('请先在模型设置中选择可用模型。', 'GOAL_MODEL_REQUIRED');
    if (session.mode === 'plan') throw fault('请先退出计划模式，再执行目标。', 'GOAL_PLAN_MODE');
    if (session.status !== 'idle') throw fault('请等待当前任务结束，再启动目标。', 'GOAL_SESSION_BUSY');
  }
  async function start(agent) {
    const id = idOf(agent);
    if (continuations.has(id)) return;
    let resolveStarted;
    const started = new Promise((resolve) => {
      resolveStarted = resolve;
    });
    const unsubscribe = manager.events(id, (event) => {
      if (event.type === 'turn_started') resolveStarted();
    });
    // One native continuation call. Its loop, token accounting and completion
    // verification belong to ZCode, not a WebUI goal driver.
    const operation = () => manager.continueActiveTarget(id);
    const completion =
      typeof agent.track === 'function' ? agent.track(operation) : Promise.resolve().then(operation);
    continuations.set(id, completion);
    void completion
      .catch((error) => {
        if (!agent.track) onError(error, agent);
      })
      .finally(() => {
        continuations.delete(id);
        unsubscribe();
        void refresh(agent).catch((error) => onError(error, agent));
      });
    try {
      await Promise.race([started, completion]);
    } finally {
      unsubscribe();
    }
  }
  const controls = {
    get: async (agent) => goalView(await read(agent)),
    create: (agent, request) =>
      serial(agent, async () => {
        const spec = inputSpec(request),
          previous = await read(agent);
        if (previous && previous.status !== 'complete')
          throw fault('已有目标，请先编辑或清除。', 'GOAL_ALREADY_EXISTS');
        await runnable(agent);
        await manager.setTarget(idOf(agent), {
          ...spec,
          status: 'active',
          displayText: `/goal ${spec.objective}`,
        });
        await start(agent);
        return refresh(agent);
      }),
    edit: (agent, ref, request) =>
      serial(agent, async () => {
        const previous = await current(agent, ref);
        const spec = inputSpec({
          objective: previous.objective,
          tokenBudget: previous.tokenBudget,
          ...request,
        });
        await manager.setTarget(idOf(agent), {
          ...spec,
          status: previous.status,
          displayText: `/goal edit ${spec.objective}`,
        });
        return refresh(agent);
      }),
    pause: (agent, ref) =>
      serial(agent, async () => {
        await current(agent, ref);
        await manager.updateTargetStatus(idOf(agent), 'paused');
        return refresh(agent);
      }),
    resume: (agent, ref) =>
      serial(agent, async () => {
        const target = await current(agent, ref);
        if (target.status === 'complete') throw fault('目标已完成，请创建新目标。', 'GOAL_ALREADY_COMPLETE');
        if (target.tokenBudget !== null && target.tokensUsed >= target.tokenBudget)
          throw fault('目标已达到 token 预算，请先提高预算或清空预算。', 'GOAL_BUDGET_LIMITED');
        await runnable(agent);
        await manager.updateTargetStatus(idOf(agent), 'active');
        await start(agent);
        return refresh(agent);
      }),
    complete: (agent, ref) =>
      serial(agent, async () => {
        await current(agent, ref);
        await manager.updateTargetStatus(idOf(agent), 'complete');
        return refresh(agent);
      }),
    clear: (agent, ref) =>
      serial(agent, async () => {
        await current(agent, ref);
        await manager.clearTarget(idOf(agent));
        await refresh(agent);
      }),
  };
  return controls;
}

export function goalCommand(controls) {
  return {
    definitionId: '@deepseek-ai/dsh-command-goal',
    name: 'goal',
    description: '设置目标并由 ZCode 持续执行',
    input: { hint: '[目标|edit 目标|pause|resume|complete|clear|budget 数值|budget none]' },
    async handler({ agent, rawInput }) {
      try {
        const input = rawInput.trim(),
          current = await controls.get(agent);
        let view = current;
        const known = /^(?:pause|resume|complete|clear|edit(?:\s|$)|budget(?:\s|$))/.test(input);
        if (known && !current) throw fault('当前会话还没有目标。', 'GOAL_NOT_FOUND');
        if (['pause', 'resume', 'complete', 'clear'].includes(input))
          view = await controls[input](agent, current);
        else if (/^edit(?:\s|$)/.test(input))
          view = await controls.edit(agent, current, { objective: input.slice(4).trim() });
        else if (/^budget(?:\s|$)/.test(input)) {
          const value = input.slice(6).trim();
          view = await controls.edit(agent, current, {
            tokenBudget: value === 'none' ? null : Number(value),
          });
        } else if (input) view = await controls.create(agent, { objective: input });
        return {
          kind: 'success',
          text: view
            ? `目标：${view.objective}\n状态：${view.phase}\nToken 用量：${view.tokensUsed}${view.tokenBudget === null ? '（未设预算）' : ` / ${view.tokenBudget}`}`
            : '当前没有目标。使用 /goal 目标内容 开始。',
        };
      } catch (error) {
        return { kind: 'error', text: error.message };
      }
    },
  };
}

export async function mountUiGoals(ctx, { TypertRemoteService, Remote, z, appendPluginRecord }) {
  await ctx.sessionProjections.register(goalProjectionDefinition(z));
  const controls = createUiGoals(ctx.zcodeKernel.manager, {
    prepareSession: (id) => ctx.agentLoop.ensureAttached(id),
    publish: (agent, value) => appendPluginRecord(agent.session, GOAL_RECORD, value),
    onError: (error) => ctx.logger.error(error),
  });
  class Goals extends TypertRemoteService {
    constructor(context) {
      super(context, 'goals');
    }
    get(agent) {
      return controls.get(agent);
    }
    async create(agent, request) {
      const view = await controls.create(agent, request);
      return { ref: { id: view.id, revision: view.revision } };
    }
    edit(agent, ref, request) {
      return controls.edit(agent, ref, request);
    }
    pause(agent, ref) {
      return controls.pause(agent, ref);
    }
    resume(agent, ref) {
      return controls.resume(agent, ref);
    }
    complete(agent, ref) {
      return controls.complete(agent, ref);
    }
    clear(agent, ref) {
      return controls.clear(agent, ref);
    }
  }
  for (const method of ['get', 'create', 'edit', 'pause', 'resume', 'complete', 'clear'])
    expose(Remote, Goals, method);
  await ctx.plugin(Goals).await();
  ctx.effect(() => ctx.commands.register(goalCommand(controls)));
}

export async function apply(ctx) {
  const [protocol, { z }, session] = await Promise.all([
    import('@deepseek-ai/dsh-typert-protocol'),
    import('zod'),
    import('@deepseek-ai/dsh-session'),
  ]);
  await mountUiGoals(ctx, { ...protocol, ...session, z });
}
