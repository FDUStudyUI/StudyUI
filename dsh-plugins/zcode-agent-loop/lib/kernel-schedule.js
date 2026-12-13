import { mkdir } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';
import { loadTiming } from './schedule-timing.js';

const iso = (value) => new Date(value).toISOString();
const missing = (id) => ({ id, code: 'schedule_not_found' });
const cronKeys = [
  'automationId',
  'title',
  'cronExpr',
  'prompt',
  'enabled',
  'lifecycleStatus',
  'nextRunAt',
  'lastRunAt',
  'runCount',
  'recurring',
  'maxRuns',
  'modelSelection',
  'mode',
  'scheduleRule',
];
const cronView = (value) =>
  Object.fromEntries(cronKeys.filter((key) => value[key] !== undefined).map((key) => [key, value[key]]));

/** Native repository + host delivery bridge. No independent message or tool execution loop. */
export async function createKernelSchedule({
  sdk,
  storageRoot,
  cwd,
  manager: initialManager,
  timing: suppliedTiming,
  onChanged = () => {},
  onError = console.error,
  tickMs = 1000,
}) {
  await mkdir(storageRoot, { recursive: true });
  const repo = new sdk.AutomationRepo(join(storageRoot, 'automations.db'));
  const service = new sdk.AutomationService(repo);
  const timing = suppliedTiming ?? (await loadTiming());
  const metadata = new DatabaseSync(join(storageRoot, 'schedule-ui.db'));
  metadata.exec(
    'PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS schedule_ui (id TEXT PRIMARY KEY, data TEXT NOT NULL)',
  );
  metadata.exec(
    'CREATE TABLE IF NOT EXISTS schedule_receipts (run_id TEXT PRIMARY KEY, message_id TEXT NOT NULL)',
  );
  let manager = initialManager,
    timer,
    closed = false,
    chain = Promise.resolve();
  const running = new Map(),
    cancellation = new Map(),
    runSessions = new Map();
  const meta = (id) => {
    const row = metadata.prepare('SELECT data FROM schedule_ui WHERE id=?').get(id);
    return row ? JSON.parse(row.data) : undefined;
  };
  const put = (id, value) =>
    metadata
      .prepare(
        'INSERT INTO schedule_ui(id,data) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
      )
      .run(id, JSON.stringify(value));
  const receipt = (runId, event) => {
    const messageId =
      event.payload.messageId ||
      createHash('sha256').update(`${event.sessionId}:${event.id}:user`).digest('hex').slice(0, 32);
    metadata
      .prepare(
        'INSERT INTO schedule_receipts(run_id,message_id) VALUES(?,?) ON CONFLICT(run_id) DO UPDATE SET message_id=excluded.message_id',
      )
      .run(runId, messageId);
    return messageId;
  };
  async function delivery(run) {
    let messageId = metadata
      .prepare('SELECT message_id FROM schedule_receipts WHERE run_id=?')
      .get(run.runId)?.message_id;
    if (!messageId) {
      const event = (await manager.readEvents(run.sessionId)).find(
        (event) => event.type === 'turn_started' && event.payload.inputId === run.runId,
      );
      if (!event) throw new Error(`Native schedule delivery event is missing: ${run.runId}`);
      messageId = receipt(run.runId, event);
    }
    return {
      scheduledAt: iso(run.scheduledAt ?? run.createdAt),
      deliveredAt: iso(run.createdAt),
      messageId,
      targetSessionId: run.sessionId,
    };
  }
  function portView(item) {
    const value = cronView(item),
      rule = meta(item.automationId)?.timing;
    // Cron's five fields cannot describe seconds, IANA/DST rules or RRULE.
    // This output is a description, never an executable substitute schedule.
    return rule ? { ...value, cronExpr: `WebUI rule: ${JSON.stringify(rule)}` } : value;
  }
  const serialize = (work) => {
    const pending = chain.then(work);
    chain = pending.catch(() => {});
    return pending;
  };
  function validateText(value, title = false) {
    if (typeof value !== 'string' || !value.trim() || (title && value.trim().length > 120))
      throw new TypeError(title ? '任务名称应为 1–120 个字符。' : '请填写任务内容。');
    return value.trim();
  }
  async function targetOf(target = { kind: 'new_once' }) {
    if (target.kind === 'session') {
      const session = await manager.get(target.sessionId);
      if (session.parentSessionId) throw new Error('子智能体会话不能作为定时任务目标。');
      return { kind: 'session', sessionId: target.sessionId };
    }
    if (!['new', 'new_once'].includes(target.kind))
      throw new TypeError('请选择已有会话、新建一次或每次新建会话。');
    return {
      kind: target.kind,
      ...(target.kind === 'new_once' ? { sessionId: randomUUID() } : {}),
      create: { cwd: resolve(target.create?.cwd || cwd) },
    };
  }
  function nextAt(item, from) {
    const ui = meta(item.automationId);
    return ui?.timing
      ? timing.next(ui.timing, from)
      : sdk.isOneShotAutomation(item)
        ? null
        : sdk.computeAutomationNextRunAt(item, from);
  }
  async function view(item) {
    const ui = meta(item.automationId);
    const rule = ui?.timing ?? {
      kind: 'cron',
      expression: item.cronExpr,
      timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    };
    const target =
      ui?.target ??
      (item.targetTaskId
        ? { kind: 'session', sessionId: item.targetTaskId }
        : { kind: 'new', create: { cwd: item.workspacePath } });
    const runs = await repo.listRuns(item.automationId);
    const latest = runs.find((run) => run.dispatchStatus === 'dispatched' && run.sessionId);
    return {
      ...rule,
      id: item.automationId,
      title: item.title,
      prompt: item.prompt,
      target,
      involvedSessionIds: target.sessionId ? [target.sessionId] : [],
      status:
        item.lifecycleStatus === 'active' ? 'active' : item.lifecycleStatus === 'paused' ? 'paused' : 'ended',
      createdAt: iso(item.createdAt),
      updatedAt: iso(item.updatedAt),
      scheduledAt: iso(item.nextRunAt ?? item.lastRunAt ?? item.createdAt),
      ...(running.has(item.automationId) ? { executionActive: true } : {}),
      ...(latest ? { lastDelivery: await delivery(latest) } : {}),
    };
  }
  async function create(request) {
    const title = validateText(request.title, true),
      prompt = validateText(request.prompt);
    const rule = timing.normalize(request.timing);
    const nextRunAt = timing.next(rule);
    if (!nextRunAt) throw new Error('该规则没有未来的执行时间。');
    const target = await targetOf(request.target);
    const item = await repo.create(
      {
        title,
        prompt,
        cronExpr: '* * * * *',
        workspacePath: target.create?.cwd ?? (await manager.get(target.sessionId)).cwd,
        recurring: !['after', 'at'].includes(rule.kind),
      },
      { nextRunAt },
    );
    try {
      put(item.automationId, { timing: rule, target });
    } catch (error) {
      await repo.delete(item.automationId);
      throw error;
    }
    onChanged();
    return view(item);
  }
  async function edit(request) {
    const item = await repo.get(request.id);
    if (!item) return missing(request.id);
    if (request.expectedUpdatedAt != null && request.expectedUpdatedAt !== iso(item.updatedAt))
      return { id: request.id, code: 'schedule_conflict' };
    if (request.action === 'delete') {
      await service.delete(request.id);
      metadata.prepare('DELETE FROM schedule_ui WHERE id=?').run(request.id);
      onChanged();
      return { id: request.id, deleted: true };
    }
    if (request.action !== 'update') throw new TypeError('Unknown schedule action');
    const patch = request.patch ?? {};
    const prior = meta(request.id);
    const record = prior ?? {
      timing: {
        kind: 'cron',
        expression: item.cronExpr,
        timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      },
      target: item.targetTaskId
        ? { kind: 'session', sessionId: item.targetTaskId }
        : { kind: 'new', create: { cwd: item.workspacePath } },
    };
    const changed = {
      ...record,
      ...(patch.timing ? { timing: timing.normalize(patch.timing) } : {}),
      ...(patch.target ? { target: await targetOf(patch.target) } : {}),
    };
    const nextRunAt = patch.timing || patch.active === true ? timing.next(changed.timing) : undefined;
    if (nextRunAt === null && patch.active !== false) throw new Error('该规则没有未来的执行时间。');
    const fields = {
      ...(patch.title === undefined ? {} : { title: validateText(patch.title, true) }),
      ...(patch.prompt === undefined ? {} : { prompt: validateText(patch.prompt) }),
      ...(patch.timing ? { recurring: !['after', 'at'].includes(changed.timing.kind), maxRuns: null } : {}),
    };
    put(request.id, changed);
    let updated;
    try {
      updated = await repo.update(request.id, fields, {
        nextRunAt,
        ...(patch.active === undefined ? {} : { lifecycleStatus: patch.active ? 'active' : 'paused' }),
      });
    } catch (error) {
      if (prior) put(request.id, prior);
      else metadata.prepare('DELETE FROM schedule_ui WHERE id=?').run(request.id);
      throw error;
    }
    onChanged();
    return view(updated);
  }
  async function dispatch(item, suppliedRun) {
    const id = item.automationId;
    if (running.has(id)) {
      await repo.releaseClaim(id);
      return;
    }
    const runId = suppliedRun?.runId ?? `${id}:${item.nextRunAt}`;
    let admitted = false,
      unsubscribe;
    const controller = new AbortController();
    cancellation.set(id, controller);
    try {
      if (!suppliedRun)
        await repo.upsertRunClaimed({
          runId,
          automationId: id,
          workspaceKey: item.workspaceKey,
          scheduledAt: item.nextRunAt,
          trigger: 'schedule',
          modelSelection: item.modelSelection,
        });
      const ui = meta(id);
      const target =
        ui?.target ??
        (item.targetTaskId ? { kind: 'session', sessionId: item.targetTaskId } : { kind: 'new' });
      let sessionId = target.sessionId;
      if (target.kind !== 'session') {
        let existing;
        if (sessionId) {
          try {
            existing = await manager.get(sessionId);
          } catch (error) {
            if (error.code !== 'SESSION_NOT_FOUND') throw error;
          }
        }
        if (!existing)
          sessionId = (
            await manager.create({
              ...(sessionId ? { id: sessionId } : {}),
              cwd: target.create?.cwd ?? item.workspacePath,
              title: item.title,
              ...(item.mode ? { mode: item.mode } : {}),
              ...(item.modelSelection ? { model: item.modelSelection } : {}),
            })
          ).id;
      }
      await host.prepareSession?.(sessionId);
      runSessions.set(id, sessionId);
      unsubscribe = manager.events(sessionId, (event) => {
        if (event.type === 'turn_started' && event.payload.inputId === runId) receipt(runId, event);
      });
      const admission = await manager.send(sessionId, item.prompt, {
        requireIdle: true,
        automationId: id,
        inputId: runId,
        abortSignal: controller.signal,
      });
      if (admission.kind !== 'started_turn')
        throw Object.assign(
          new Error(`ZCode admission: ${admission.kind}${admission.reason ? ` (${admission.reason})` : ''}`),
          { code: 'ADMISSION_REJECTED' },
        );
      admitted = true;
      if (ui?.target.kind === 'new_once') put(id, { ...ui, target: { kind: 'session', sessionId } });
      if (suppliedRun) await repo.markManualRunDispatched({ runId, sessionId, dispatchedAt: Date.now() });
      else {
        await repo.markRunDispatch({ runId, dispatchStatus: 'dispatched', sessionId });
        const nextRunAt = nextAt(item, Date.now());
        await repo.markDispatched(id, { dispatchedAt: Date.now(), nextRunAt });
        if (item.recurring && nextRunAt === null) await repo.update(id, {}, { lifecycleStatus: 'completed' });
      }
      await repo.markRunOutcome(runId, 'running');
      onChanged();
      try {
        const result = await admission.completion;
        const ending = result.events?.findLast((event) => event.type === 'turn_complete');
        const outcome = ending?.payload?.resultType;
        await repo.markRunOutcome(
          runId,
          outcome === 'success' ? 'succeeded' : outcome === 'cancelled' ? 'stopped' : 'failed',
          outcome === 'success' || outcome === 'cancelled'
            ? undefined
            : outcome || 'Missing native turn_complete outcome',
        );
      } catch (error) {
        await repo.markRunOutcome(
          runId,
          error.code === 'TURN_CANCELLED' ? 'stopped' : 'failed',
          error.message,
        );
      }
    } catch (error) {
      await repo.markRunDispatch({ runId, dispatchStatus: 'failed_to_dispatch', error: error.message });
      await repo.markRunOutcome(runId, 'failed', error.message);
      if (!suppliedRun)
        await repo.markDispatchFailed(id, {
          failedAt: Date.now(),
          error: error.message,
          kind: error.code === 'SESSION_NOT_FOUND' ? 'permanent' : 'transient',
          nextRunAt: nextAt(item, Date.now()),
        });
      if (admitted) onError(error);
    } finally {
      unsubscribe?.();
      if (suppliedRun) await repo.releaseManualClaim(id, item.workspaceKey);
      running.delete(id);
      cancellation.delete(id);
      runSessions.delete(id);
      onChanged();
    }
  }
  function launch(item, run) {
    const promise = dispatch(item, run);
    running.set(item.automationId, promise);
    promise.catch(onError);
  }
  async function tick() {
    if (closed || !manager) return;
    for (const { automation, run } of await repo.claimManualRuns(Date.now())) {
      if (running.has(automation.automationId)) {
        await repo.releaseManualClaim(automation.automationId, automation.workspaceKey);
        continue;
      }
      launch(automation, run);
    }
    for (const item of await repo.claimDue(Date.now())) {
      if (running.has(item.automationId)) {
        await repo.releaseClaim(item.automationId);
        continue;
      }
      launch(item);
    }
  }
  const host = {
    repo,
    service,
    bind(value) {
      manager = value;
    },
    start() {
      if (!timer) {
        timer = setInterval(() => serialize(tick).catch(onError), tickMs);
        timer.unref();
      }
    },
    tick: () => serialize(tick),
    create: (request) => serialize(() => create(request)),
    edit: (request) => serialize(() => edit(request)),
    async catalog() {
      return Promise.all((await repo.list()).map(view));
    },
    async view({ id }) {
      const item = await repo.get(id);
      return item ? view(item) : missing(id);
    },
    async run({ id }) {
      return serialize(async () => {
        if (running.has(id)) return { id, code: 'schedule_execution_pending' };
        const result = await service.runNow(id);
        if (!result) return (await repo.get(id)) ? { id, code: 'schedule_execution_pending' } : missing(id);
        launch(result.automation, result.run);
        onChanged();
        return host.view({ id });
      });
    },
    async history({ id, limit = 50, before }) {
      if (!Number.isInteger(limit) || limit < 1 || limit > 100) throw new TypeError('limit must be 1–100');
      if (!(await repo.get(id))) return missing(id);
      const rows = (await repo.listRuns(id)).filter(
        (run) => run.sessionId && run.dispatchStatus === 'dispatched',
      );
      const index = before ? rows.findIndex((run) => run.runId === before) : -1;
      if (before && index < 0) return { id, code: 'delivery_cursor_not_found' };
      const page = rows.slice(index + 1, index + 1 + limit);
      return {
        id,
        records: await Promise.all(page.map(delivery)),
        earlierRecordsUnavailable: false,
        earlierRecordsPruned: false,
        retention: { days: Number.MAX_SAFE_INTEGER, records: Number.MAX_SAFE_INTEGER },
        ...(rows.length > index + 1 + limit ? { nextBefore: page.at(-1).runId } : {}),
      };
    },
    async deleteInactive() {
      return serialize(async () => {
        const items = (await repo.list()).filter((item) => item.lifecycleStatus !== 'active');
        for (const item of items) await edit({ id: item.automationId, action: 'delete' });
        return { deleted: items.length };
      });
    },
    async sessionActivity(sessionId) {
      return (await repo.list())
        .filter(
          (item) =>
            (item.lifecycleStatus === 'active' || running.has(item.automationId)) &&
            [
              meta(item.automationId)?.target?.sessionId,
              item.targetTaskId,
              runSessions.get(item.automationId),
            ].includes(sessionId),
        )
        .map((item) => ({ id: item.automationId, label: item.title }));
    },
    stopSessionTasks(sessionId) {
      return serialize(async () => {
        const active = await host.sessionActivity(sessionId);
        for (const item of active) {
          await service.pause(item.id);
          cancellation.get(item.id)?.abort(new Error('Session archived'));
        }
        await Promise.allSettled(active.map((item) => running.get(item.id)).filter(Boolean));
        onChanged();
      });
    },
    async close() {
      closed = true;
      clearInterval(timer);
      await chain;
      for (const controller of cancellation.values()) controller.abort();
      await Promise.allSettled([...running.values()]);
      await repo.close();
      metadata.close();
    },
  };
  host.port = {
    async create(input, context) {
      if (!context?.sessionId) throw new Error('CronCreate requires an owning session');
      const session = await manager.get(context.sessionId);
      const item = await service.create({
        title: input.title,
        prompt: input.prompt,
        cronExpr: input.cron ?? '* * * * *',
        relativeDelayMinutes: input.delayMinutes ?? undefined,
        recurring: input.delayMinutes ? false : (input.recurring ?? true),
        maxRuns: input.maxRuns,
        intervalUnit: input.intervalUnit,
        interval: input.interval,
        workspacePath: session.cwd,
        targetTaskId: session.id,
        modelSelection: session.model,
        mode: session.mode,
      });
      onChanged();
      return cronView(item);
    },
    async update({ id, cron, ...patch }) {
      const item = await service.update(id, { ...patch, ...(cron ? { cronExpr: cron } : {}) });
      if (!item) throw new Error(`Automation not found: ${id}`);
      if (cron || patch.intervalUnit) {
        const prior = meta(id);
        if (prior) put(id, { target: prior.target });
      }
      onChanged();
      return portView(item);
    },
    async list() {
      return (await service.list()).map(portView);
    },
    async delete({ id }) {
      const deleted = await service.delete(id);
      metadata.prepare('DELETE FROM schedule_ui WHERE id=?').run(id);
      onChanged();
      return deleted;
    },
    async pause({ id }) {
      const changed = await service.pause(id);
      onChanged();
      return changed;
    },
  };
  return host;
}
