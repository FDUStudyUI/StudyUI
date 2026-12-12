import assert from 'node:assert/strict';
import { test } from 'node:test';
import { commandDefinitions, controlView, createUiControls, PERMISSION_OPTIONS } from '../lib/ui-controls.js';

function fixture() {
  const calls = [],
    publications = [];
  const state = { mode: 'edit', planEnabled: false };
  const agent = {
    id: 'session-a',
    session: { id: 'session-a' },
    steer: async (message) => calls.push(['steer', message]),
  };
  const manager = {
    async getControls(id) {
      calls.push(['getControls', id]);
      return { ...state };
    },
    async setMode(id, mode) {
      calls.push(['setMode', id, mode]);
      state.mode = mode;
    },
    async setPlanEnabled(id, enabled) {
      calls.push(['setPlanEnabled', id, enabled]);
      state.planEnabled = enabled;
    },
    async compact(id, options) {
      calls.push(['compact', id, options]);
      return { response: 'No compactable history yet.' };
    },
    async getSkillCatalog(id) {
      calls.push(['getSkillCatalog', id]);
      return {
        skills: [
          {
            name: 'spectra',
            path: '/science/SKILL.md',
            description: 'Spectrum analysis',
            policy: { allowImplicitInvocation: false },
          },
        ],
      };
    },
    async discoverSkills(cwd, options) {
      calls.push(['discoverSkills', cwd, options]);
      return { skills: [] };
    },
    async listMcpServers(id) {
      calls.push(['listMcpServers', id]);
      return [{ name: 'science', connected: true }];
    },
    async connectMcpServer(id, name) {
      calls.push(['connectMcpServer', id, name]);
    },
    async disconnectMcpServer(id, name) {
      calls.push(['disconnectMcpServer', id, name]);
    },
  };
  const controls = createUiControls(manager, {
    publish: (agent, value) => publications.push([agent.id, value]),
  });
  const commands = Object.fromEntries(commandDefinitions(controls).map((item) => [item.name, item]));
  return { manager, agent, state, calls, publications, controls, commands };
}

test('permission dropdown exposes actual implemented kernel modes', () => {
  const { controls } = fixture();
  assert.deepEqual(
    controls.catalog().options.map((option) => option.value),
    ['build', 'edit', 'guarded', 'yolo'],
  );
  assert(!PERMISSION_OPTIONS.some((option) => option.value === 'auto'));
  const catalog = controls.catalog();
  catalog.options[0].name = 'changed';
  assert.notEqual(controls.catalog().options[0].name, 'changed');
});

test('permission and plan changes go to separate native controls', async () => {
  const f = fixture();
  await f.controls.plan(f.agent, true);
  await f.controls.permission(f.agent, 'yolo');
  assert.deepEqual(f.state, { mode: 'yolo', planEnabled: true });
  await f.controls.plan(f.agent, false);
  assert.deepEqual(f.state, { mode: 'yolo', planEnabled: false });
  assert.deepEqual(
    f.calls.filter((call) => call[0] === 'setMode'),
    [['setMode', 'session-a', 'yolo']],
  );
  assert.equal(f.publications.at(-1)[1].preset, 'yolo');
});

test('failed kernel permission change does not publish optimistic success', async () => {
  const f = fixture();
  f.manager.setMode = async () => {
    throw new Error('persistence failed');
  };
  await assert.rejects(f.controls.permission(f.agent, 'yolo'), /persistence failed/);
  assert.deepEqual(f.publications, []);
  assert.equal(f.state.mode, 'edit');
});

test('unknown and unimplemented modes do not reach the kernel', async () => {
  const f = fixture();
  for (const value of ['auto', 'unknown', 'danger-full-access', 'plan']) {
    await assert.rejects(f.controls.permission(f.agent, value), /Unknown permission/);
  }
  assert.deepEqual(f.calls, []);
});

test('legacy plan state projects as independent plan flag and build permissions', () => {
  assert.deepEqual(controlView({ mode: 'plan' }), { preset: 'build', planEnabled: true });
});

test('plan command awaits native mode commit before steering supplied text', async () => {
  const f = fixture();
  const result = await f.commands.plan.handler({ agent: f.agent, rawInput: '分析拉伸数据', attachments: [] });
  assert.equal(result.kind, 'success');
  assert.equal(f.calls[0][0], 'setPlanEnabled');
  assert.equal(f.calls.at(-1)[0], 'steer');
  assert.equal(f.calls.at(-1)[1].content[0].text, '分析拉伸数据');
});

test('plan off with an attachment returns an error without changing mode', async () => {
  const f = fixture();
  const result = await f.commands.plan.handler({
    agent: f.agent,
    rawInput: 'off',
    attachments: [{ type: 'file' }],
  });
  assert.equal(result.kind, 'error');
  assert.deepEqual(f.calls, []);
});

test('compact surfaces native no-op result instead of claiming compaction happened', async () => {
  const f = fixture();
  const signal = new AbortController().signal;
  const result = await f.commands.compact.handler({ agent: f.agent, rawInput: '保留实验参数', signal });
  assert.equal(result.text, 'No compactable history yet.');
  assert.deepEqual(f.calls[0], ['compact', 'session-a', { instructions: '保留实验参数', signal }]);
});

test('cancelled compact does not call the kernel', async () => {
  const f = fixture();
  const abort = new AbortController();
  abort.abort(new Error('user cancelled'));
  const result = await f.commands.compact.handler({ agent: f.agent, rawInput: '', signal: abort.signal });
  assert.equal(result.kind, 'error');
  assert.match(result.text, /user cancelled/);
  assert.deepEqual(f.calls, []);
});

test('live skills use the actual session and preserve invocation policy', async () => {
  const f = fixture();
  const skills = await f.controls.skills({ scope: f.agent, cwd: '/science' });
  assert.deepEqual(f.calls, [['getSkillCatalog', 'session-a']]);
  assert.deepEqual(skills[0].invocation, { userInvocable: true, modelInvocable: false });
  assert.equal(skills[0].path, '/science/SKILL.md');
});

test('cold skill reads use native directory discovery without selecting or creating a session', async () => {
  const f = fixture();
  await f.controls.skills({ cwd: '/new-project' });
  assert.deepEqual(f.calls, [['discoverSkills', '/new-project', { signal: undefined }]]);
  await assert.rejects(f.controls.skills(), /session or working directory/);
});

test('MCP command routes operations to current kernel session', async () => {
  const f = fixture();
  for (const rawInput of ['list', 'disconnect science', 'connect science']) {
    const result = await f.commands.mcp.handler({ agent: f.agent, rawInput });
    assert.equal(result.kind, 'success');
  }
  assert.deepEqual(f.calls, [
    ['listMcpServers', 'session-a'],
    ['disconnectMcpServer', 'session-a', 'science'],
    ['connectMcpServer', 'session-a', 'science'],
  ]);
});
