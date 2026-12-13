import assert from 'node:assert/strict';
import test from 'node:test';
import { createWireHarness, loadUiModule } from './remote-wire-helpers.js';
import * as teams from '../lib/ui-teams.js';
import * as controls from '../lib/ui-controls.js';
import * as questions from '../lib/ui-user-questions.js';

test(
  'original browser descriptors round-trip through the real gateway to native team, permission and question adapters',
  {
    skip: !process.env.STUDYUI_UI_MODULE_ROOT,
  },
  async (t) => {
    const wire = await createWireHarness(t);
    const [{ Session }, { SessionProjectionRegistry }, teamClient, permissionClient, questionClient] =
      await Promise.all([
        loadUiModule('@deepseek-ai/dsh-session'),
        loadUiModule('@deepseek-ai/dsh-session-projection'),
        loadUiModule('@deepseek-ai/dsh-agent-team/remote'),
        loadUiModule('@deepseek-ai/dsh-permission-presets/remote'),
        loadUiModule('@deepseek-ai/dsh-user-questions/remote'),
      ]);
    const session = Session.create('11111111-1111-4111-8111-111111111111');
    const agent = { id: session.id, session, ctx: wire.ctx, refresh: async () => {} };
    wire.agents.set(agent.id, agent);
    const question = {
      questions: [{ question: '选择拟合区间', options: [{ label: '弹性区' }, { label: '全曲线' }] }],
    };
    const pending = [
      {
        toolName: 'AskUserQuestion',
        toolCallId: 'child-original-call',
        requestId: 'native-question',
        input: question,
      },
    ];
    const approvals = [],
      selections = [];
    const manager = {
      setTeamEnabled: async (id, enabled) => {
        selections.push([id, enabled]);
        return { enabled, todos: [] };
      },
      pendingPermissions: async () => pending,
      readEvents: async () => [
        {
          type: 'permission_requested',
          payload: {
            toolName: 'AskUserQuestion',
            toolCallId: 'tool_subagent_child_original',
            requestId: 'native-question',
            childSessionId: 'child',
          },
        },
      ],
      approve: async (...args) => {
        approvals.push(args);
        return true;
      },
      getControls: async () => ({ mode: 'build', planEnabled: false }),
    };
    wire.ctx.provide('zcodeKernel', { manager });
    wire.ctx.provide('commands', { register: () => () => {} });
    wire.ctx.provide('agents', { list: () => [] });
    await wire.ctx.plugin(SessionProjectionRegistry).await();
    await wire.ctx.plugin(teams).await();
    await wire.ctx.plugin(controls).await();
    await wire.ctx.plugin(questions).await();
    async function invoke(client, endpoint, args) {
      const descriptor = client.TYPERT_REMOTE.methods[endpoint];
      descriptor.input({ strict: true }).create().parse(args);
      const [namespace, method] = endpoint.split('/');
      return descriptor.result.create().parse(await wire.invoke(namespace, method, args));
    }
    await invoke(teamClient, 'agentTeams/setEnabled', { agentId: agent.id, enabled: false });
    assert.deepEqual(selections, [[agent.id, false]]);
    assert.equal(wire.ctx.sessionProjections.stateOf(session, 'agentTeam').enabled, false);
    const catalog = await invoke(permissionClient, 'permissionPresets/catalog', {});
    assert.equal(catalog.defaultPreset, 'build');
    assert.equal(catalog.options.length, 4);
    const answer = { answers: [{ id: 'question-0', selected: ['弹性区'] }] };
    assert.equal(
      await invoke(questionClient, 'userQuestions/answer', {
        agentId: agent.id,
        callId: 'tool_subagent_child_original',
        answer,
      }),
      true,
    );
    assert.equal(approvals[0][0], agent.id);
    assert.equal(approvals[0][1], 'native-question');
    assert.equal(approvals[0][2].modifiedInput.answers['选择拟合区间'], '弹性区');
    const args = { agentId: agent.id, callId: 'tool_subagent_child_original' };
    questionClient.TYPERT_REMOTE.methods['userQuestions/attachWait']
      .input({ strict: true })
      .create()
      .parse(args);
    assert.deepEqual(await Array.fromAsync(await wire.stream('userQuestions', 'attachWait', args)), []);
    await assert.rejects(
      wire.invoke('agentTeams', 'setEnabled', { _agent: agent.id, enabled: true }),
      (error) => error.code === 'gateway/arguments-invalid',
    );
  },
);
