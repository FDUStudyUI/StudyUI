/**
 * ZCode CLI client used by the agent-loop bridge.
 *
 * Stage 1 drives the ZCode CLI in headless mode and normalises its JSON
 * output. The app-server protocol will replace this transport later without
 * changing the runner contract.
 */
import { spawn } from 'node:child_process';

export const DEFAULT_ZCODE_BIN = process.env.ZCODE_BIN || 'zcode';
export const DEFAULT_TIMEOUT_MS = 900_000;

export function parseZcodePayload(stdout) {
  const text = String(stdout ?? '').trim();
  if (!text) return {};
  try {
    return JSON.parse(text);
  } catch {
    // ZCode may print progress lines before the final JSON object.
  }
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  if (start >= 0 && end > start) {
    try {
      return JSON.parse(text.slice(start, end + 1));
    } catch {
      return {};
    }
  }
  return {};
}

/** Extract the text blocks from a DSH user message. */
export function userText(data) {
  const blocks = data?.content;
  if (!Array.isArray(blocks)) return '';
  return blocks
    .filter((block) => block && block.type === 'text' && typeof block.text === 'string')
    .map((block) => block.text)
    .join('\n')
    .trim();
}

/**
 * Run one non-interactive ZCode turn.
 *
 * @param {object} input
 * @param {string} input.prompt
 * @param {string} [input.cwd]
 * @param {string} [input.bin] executable, defaults to `zcode`
 * @param {string[]} [input.binArgs] extra argv before the ZCode flags
 * @param {string[]} [input.args] extra ZCode flags
 * @param {number} [input.timeoutMs]
 * @param {NodeJS.ProcessEnv} [input.env]
 * @returns {Promise<{ok: boolean, exitCode: number|null, text: string, sessionId: string|null, usage: object|null, stderr: string, timedOut: boolean, payload: object}>}
 */
export function runZcode(input = {}) {
  const {
    prompt,
    cwd = process.cwd(),
    bin = DEFAULT_ZCODE_BIN,
    binArgs = [],
    args = [],
    timeoutMs = DEFAULT_TIMEOUT_MS,
    env = process.env,
  } = input;
  if (typeof prompt !== 'string' || prompt.length === 0) {
    return Promise.reject(new TypeError('runZcode requires a non-empty prompt'));
  }
  const argv = [
    ...binArgs,
    '--prompt',
    prompt,
    '--cwd',
    cwd,
    '--mode',
    'yolo',
    '--disallowed-tools',
    'AskUserQuestion EnterPlanMode ExitPlanMode',
    '--json',
    '--no-color',
    ...args,
  ];
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = spawn(bin, argv, { cwd, env: { ...process.env, ...env }, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (error) {
      reject(error);
      return;
    }
    let stdout = '';
    let stderr = '';
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill('SIGKILL');
    }, timeoutMs);
    child.stdout.on('data', (chunk) => {
      stdout += chunk;
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk;
    });
    child.on('error', (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.on('close', (exitCode) => {
      clearTimeout(timer);
      const payload = parseZcodePayload(stdout);
      const text = typeof payload.response === 'string' ? payload.response : '';
      resolve({
        ok: exitCode === 0 && !timedOut && text.trim().length > 0,
        exitCode,
        text,
        sessionId: typeof payload.sessionId === 'string' ? payload.sessionId : null,
        usage: payload.usage && typeof payload.usage === 'object' ? payload.usage : null,
        stderr,
        timedOut,
        payload,
      });
    });
  });
}
