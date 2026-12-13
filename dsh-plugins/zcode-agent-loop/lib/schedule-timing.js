/** Calendar input adapters; all execution/claim state belongs to ZCode AutomationRepo. */
export function createTiming({ Cron, Temporal, RRule }) {
  const invalid = (message) => {
    throw Object.assign(new TypeError(message), { code: 'invalid_rule' });
  };
  function positive(value) {
    if (!Number.isFinite(value) || value <= 0) invalid('时间间隔必须大于 0 秒。');
    return value;
  }
  function zone(value) {
    new Intl.DateTimeFormat('en', { timeZone: value }).format();
    return value;
  }
  function normalize(timing, now = Date.now()) {
    if (!timing || typeof timing !== 'object') invalid('请选择任务的执行时间。');
    const kind = timing.kind;
    if (kind === 'after') return { kind, afterSeconds: positive(timing.after_seconds), anchorAt: now };
    if (kind === 'every') return { kind, everySeconds: positive(timing.every_seconds), anchorAt: now };
    if (kind === 'at') {
      const value = timing.at;
      const at =
        typeof value === 'string'
          ? Temporal.Instant.from(value).epochMilliseconds
          : Temporal.PlainDateTime.from(`${value.date}T${value.time}`).toZonedDateTime(
              zone(value.time_zone),
              { disambiguation: 'reject' },
            ).epochMilliseconds;
      if (!(at > now)) invalid('执行时间必须晚于当前时间。');
      return { kind, at };
    }
    if (kind === 'daily' || kind === 'weekly') {
      const rule = timing[kind];
      const time = Temporal.PlainTime.from(rule.time).toString({ fractionalSecondDigits: 3 });
      const timeZone = zone(rule.time_zone);
      const weekdays = kind === 'weekly' ? [...new Set(rule.weekdays)].sort() : undefined;
      if (
        weekdays &&
        (!weekdays.length || weekdays.some((day) => !Number.isInteger(day) || day < 1 || day > 7))
      )
        invalid('请选择周一到周日。');
      return { kind, time, timeZone, ...(weekdays ? { weekdays } : {}) };
    }
    if (kind === 'cron') {
      const expression = timing.cron.expression.trim();
      if (expression.split(/\s+/).length !== 5) invalid('Cron 必须包含五个字段。');
      const timeZone = zone(timing.cron.time_zone);
      new Cron(expression, { timezone: timeZone, paused: true });
      return { kind, expression, timeZone };
    }
    if (kind === 'rrule') {
      if (!/^DTSTART(?:;[^:]+)?:/m.test(timing.rrule) || !/^RRULE:/m.test(timing.rrule))
        invalid('RRULE 需要 DTSTART 和 RRULE 两行。');
      const parsed = RRule.parse(timing.rrule);
      if (parsed.kind !== 'accepted') invalid('RRULE 日期或重复规则无效。');
      return { kind, rrule: parsed.rule.expression };
    }
    invalid(`未知定时类型：${kind}`);
  }
  function next(rule, from = Date.now()) {
    if (rule.kind === 'after')
      return rule.anchorAt + rule.afterSeconds * 1000 > from
        ? rule.anchorAt + rule.afterSeconds * 1000
        : null;
    if (rule.kind === 'at') return rule.at > from ? rule.at : null;
    if (rule.kind === 'every') {
      const step = rule.everySeconds * 1000;
      return rule.anchorAt + Math.max(1, Math.floor((from - rule.anchorAt) / step) + 1) * step;
    }
    if (rule.kind === 'cron')
      return (
        new Cron(rule.expression, { timezone: rule.timeZone, paused: true })
          .nextRun(new Date(from))
          ?.getTime() ?? null
      );
    if (rule.kind === 'rrule') {
      const parsed = RRule.parse(rule.rrule);
      if (parsed.kind !== 'accepted') invalid('RRULE 日期或重复规则无效。');
      const next = parsed.rule.next(from);
      return next === undefined ? null : Date.parse(next);
    }
    const local = Temporal.Instant.fromEpochMilliseconds(from).toZonedDateTimeISO(rule.timeZone);
    for (let offset = 0; offset <= 8; offset++) {
      const date = local.toPlainDate().add({ days: offset });
      if (rule.weekdays && !rule.weekdays.includes(date.dayOfWeek)) continue;
      const wall = date.toPlainDateTime(Temporal.PlainTime.from(rule.time));
      const instant = wall.toZonedDateTime(rule.timeZone, { disambiguation: 'earlier' });
      // A nonexistent spring-forward wall time skips that date; repeated fall-back uses its first instant.
      if (!instant.toPlainDateTime().equals(wall)) continue;
      if (instant.epochMilliseconds > from) return instant.epochMilliseconds;
    }
    return null;
  }
  return { normalize, next };
}

export async function loadTiming() {
  const [{ Cron }, { Temporal }, { RRule }] = await Promise.all([
    import('croner'),
    import('@js-temporal/polyfill'),
    import('@deepseek-ai/dsh-util-time'),
  ]);
  return createTiming({ Cron, Temporal, RRule });
}
