import { mkdirSync } from 'node:fs';
import { dirname } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

/** ZCode SessionEventStorePort. The UI reads this log; only the kernel appends it. */
export class KernelEventStore {
  constructor(path) {
    if (path !== ':memory:') mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec(`
      PRAGMA journal_mode=WAL;
      PRAGMA busy_timeout=5000;
      CREATE TABLE IF NOT EXISTS kernel_events (
        session_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        event_id TEXT NOT NULL, event_json TEXT NOT NULL, dates_json TEXT,
        PRIMARY KEY(session_id, sequence), UNIQUE(session_id, event_id)
      );
    `);
    if (
      !this.db
        .prepare('PRAGMA table_info(kernel_events)')
        .all()
        .some((column) => column.name === 'dates_json')
    ) {
      this.db.exec('ALTER TABLE kernel_events ADD COLUMN dates_json TEXT');
    }
  }

  async append(event) {
    if (!event?.id || !event.sessionId || !event.type) throw new TypeError('Invalid kernel event');
    this.db.exec('BEGIN IMMEDIATE');
    try {
      const existing = this.db
        .prepare('SELECT event_json, dates_json FROM kernel_events WHERE session_id=? AND event_id=?')
        .get(event.sessionId, event.id);
      if (existing) {
        this.db.exec('COMMIT');
        return decode(existing);
      }
      const latest = this.db
        .prepare('SELECT COALESCE(MAX(sequence),0) AS n FROM kernel_events WHERE session_id=?')
        .get(event.sessionId).n;
      const stored = { ...event, sequenceNumber: Number(latest) + 1 };
      const row = { event_json: JSON.stringify(stored), dates_json: JSON.stringify(datePaths(stored)) };
      this.db
        .prepare(
          'INSERT INTO kernel_events(session_id,sequence,event_id,event_json,dates_json) VALUES (?,?,?,?,?)',
        )
        .run(stored.sessionId, stored.sequenceNumber, stored.id, row.event_json, row.dates_json);
      this.db.exec('COMMIT');
      return decode(row);
    } catch (error) {
      this.db.exec('ROLLBACK');
      throw error;
    }
  }

  read(sessionId, { after = 0, limit = 1000 } = {}) {
    if (!Number.isSafeInteger(after) || after < 0) throw new RangeError('after must be nonnegative');
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > 10000) {
      throw new RangeError('limit must be between 1 and 10000');
    }
    return this.db
      .prepare(
        'SELECT event_json, dates_json FROM kernel_events WHERE session_id=? AND sequence>? ORDER BY sequence LIMIT ?',
      )
      .all(sessionId, after, limit)
      .map(decode);
  }

  async getEvents(sessionId) {
    return this.getEventsAfter(sessionId, 0);
  }

  async getEventsAfter(sessionId, sequenceNumber) {
    return this.db
      .prepare(
        'SELECT event_json, dates_json FROM kernel_events WHERE session_id=? AND sequence>? ORDER BY sequence',
      )
      .all(sessionId, sequenceNumber)
      .map(decode);
  }

  async getLatestSequenceNumber(sessionId) {
    return Number(
      this.db
        .prepare('SELECT COALESCE(MAX(sequence),0) AS n FROM kernel_events WHERE session_id=?')
        .get(sessionId).n,
    );
  }

  async deleteSession(sessionId) {
    this.db.prepare('DELETE FROM kernel_events WHERE session_id=?').run(sessionId);
  }

  close() {
    this.db.close();
  }
}

function datePaths(value, path = [], output = []) {
  if (value instanceof Date) {
    if (!Number.isFinite(value.getTime())) throw new TypeError('Invalid Date in native event');
    output.push(path);
  } else if (value && typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) datePaths(child, [...path, key], output);
  }
  return output;
}

function decode(row) {
  const event = JSON.parse(row.event_json);
  const paths = row.dates_json == null ? legacyDatePaths(event) : JSON.parse(row.dates_json);
  for (const path of paths) {
    let parent = event;
    for (const key of path.slice(0, -1)) parent = parent?.[key];
    const key = path.at(-1);
    if (parent && Object.hasOwn(parent, key) && typeof parent[key] === 'string')
      parent[key] = new Date(parent[key]);
  }
  event.timestamp = new Date(event.timestamp);
  return event;
}

// Rows written before dates_json existed used the official payload contract.
// Restrict that migration to native typed fields; instrument/user strings stay text.
function legacyDatePaths(event) {
  const fields = event.type.startsWith('background_task_')
    ? ['startedAt', 'completedAt', 'cancelRequestedAt']
    : event.type === 'tool_call_started'
      ? ['startedAt']
      : event.type === 'streaming_tool_ledger_updated'
        ? ['startedAt', 'committedAt']
        : event.type === 'stream_recovery_anchor_created'
          ? ['committedAt']
          : [];
  return fields.filter((key) => typeof event.payload?.[key] === 'string').map((key) => ['payload', key]);
}
