import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { test } from 'node:test';
import { createTiming } from '../lib/schedule-timing.js';

export function fixtureTiming() {
  const host = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
  const native = createRequire(resolve(process.env.STUDYUI_ZCODE_ROOT, 'packages/services/package.json'));
  return createTiming({
    Cron: native('croner').Cron,
    Temporal: host('@js-temporal/polyfill').Temporal,
    RRule: host('@deepseek-ai/dsh-util-time').RRule,
  });
}
const available = !!process.env.STUDYUI_UI_MODULE_ROOT && !!process.env.STUDYUI_ZCODE_ROOT;

test(
  'browser one-shot RRULE and Cron keep their IANA zone independently of the host timezone',
  { skip: !available },
  () => {
    const saved = process.env.TZ;
    try {
      for (const hostZone of ['UTC', 'Asia/Shanghai', 'America/New_York']) {
        process.env.TZ = hostZone;
        const timing = fixtureTiming(),
          from = Date.parse('2026-12-11T10:26:00Z');
        const once = timing.normalize(
          { kind: 'rrule', rrule: 'DTSTART;TZID=Asia/Shanghai:20261211T192600\nRRULE:FREQ=DAILY;COUNT=1' },
          from,
        );
        assert.equal(timing.next(once, from), Date.parse('2026-12-11T11:26:00Z'), hostZone);
        assert.equal(timing.next(once, Date.parse('2026-12-11T11:26:00Z')), null);
        const cron = timing.normalize(
          { kind: 'cron', cron: { expression: '26 19 * * *', time_zone: 'Asia/Shanghai' } },
          from,
        );
        assert.equal(timing.next(cron, from), Date.parse('2026-12-11T11:26:00Z'), hostZone);
      }
    } finally {
      if (saved === undefined) delete process.env.TZ;
      else process.env.TZ = saved;
    }
  },
);

test('all seven WebUI schedule selectors compute their real future instants', { skip: !available }, () => {
  const timing = fixtureTiming(),
    now = Date.parse('2026-12-11T00:00:00Z');
  const cases = [
    [{ kind: 'after', after_seconds: 5 }, '2026-12-11T00:00:05Z'],
    [{ kind: 'every', every_seconds: 90 }, '2026-12-11T00:01:30Z'],
    [
      { kind: 'at', at: { date: '2026-12-11', time: '09:00:00', time_zone: 'Asia/Shanghai' } },
      '2026-12-11T01:00:00Z',
    ],
    [{ kind: 'daily', daily: { time: '09:15:20', time_zone: 'Asia/Shanghai' } }, '2026-12-11T01:15:20Z'],
    [
      { kind: 'weekly', weekly: { time: '09:00:00', time_zone: 'Asia/Shanghai', weekdays: [1] } },
      '2026-12-14T01:00:00Z',
    ],
    [
      { kind: 'cron', cron: { expression: '30 9 * * *', time_zone: 'Asia/Shanghai' } },
      '2026-12-11T01:30:00Z',
    ],
    [{ kind: 'rrule', rrule: 'DTSTART:20261211T100000Z\nRRULE:FREQ=DAILY;COUNT=2' }, '2026-12-11T10:00:00Z'],
  ];
  for (const [input, expected] of cases)
    assert.equal(timing.next(timing.normalize(input, now), now), Date.parse(expected), input.kind);
});

test(
  'daily calendar skips nonexistent DST wall time and preserves interval anchors',
  { skip: !available },
  () => {
    const timing = fixtureTiming();
    const from = Date.parse('2026-03-08T05:00:00Z');
    const daily = timing.normalize(
      { kind: 'daily', daily: { time: '02:30:00', time_zone: 'America/New_York' } },
      from,
    );
    assert.equal(timing.next(daily, from), Date.parse('2026-03-09T06:30:00Z'));
    const interval = timing.normalize({ kind: 'every', every_seconds: 90 }, 1000);
    assert.equal(timing.next(interval, 95000), 181000);
    assert.throws(() =>
      timing.normalize(
        { kind: 'at', at: { date: '2026-03-08', time: '02:30:00', time_zone: 'America/New_York' } },
        from,
      ),
    );
  },
);
