import { expose } from './ui-controls.js';

export const name = 'zcode-user-questions';
export const inject = ['zcodeKernel', 'sessionProjections'];

export function browserQuestions(input) {
  if (!Array.isArray(input?.questions)) throw new TypeError('Native question input is missing questions');
  return input.questions.map((question, index) => ({
    id: `question-${index}`,
    question: question.question,
    ...(question.header ? { header: question.header } : {}),
    multiSelect: Boolean(question.multiSelect),
    options: question.options.map((option) => ({
      label: option.label,
      ...(option.description || option.preview
        ? { description: [option.description, option.preview].filter(Boolean).join('\n\n') }
        : {}),
    })),
  }));
}

export function answeredInput(input, answer) {
  if (!Array.isArray(answer?.answers)) throw new TypeError('Question answer must contain an answers array');
  const questions = browserQuestions(input),
    seen = new Set(),
    answers = {};
  for (const item of answer.answers) {
    const index = questions.findIndex((question) => question.id === item.id);
    if (index < 0 || seen.has(item.id)) throw new TypeError('Unknown or repeated question answer');
    seen.add(item.id);
    if (
      !Array.isArray(item.selected) ||
      item.selected.some((label) => !questions[index].options.some((option) => option.label === label))
    )
      throw new TypeError('Unknown question option');
    if (!questions[index].multiSelect && item.selected.length > 1)
      throw new TypeError('This question accepts a single option');
    const text = [...item.selected, item.custom?.trim()].filter(Boolean).join(', ');
    if (text) answers[input.questions[index].question] = text;
  }
  return { ...input, answers };
}

export function nativeQuestionRecord(event) {
  const p = event.payload;
  if (event.type === 'permission_requested' && p.toolName === 'AskUserQuestion')
    return {
      kind: 'ask',
      callId: p.toolCallId,
      questions: browserQuestions(p.input),
    };
  if (event.type === 'permission_resolved')
    return { kind: 'resolved', callId: p.toolCallId, answers: p.modifiedInput?.answers || {} };
  if (event.type === 'permission_denied') return { kind: 'resolved', callId: p.toolCallId, answers: {} };
  if (event.type === 'turn_complete') return { kind: 'turn_end' };
}

export function questionProjection(z) {
  const schema = z.object({ active: z.array(z.any()), settled: z.array(z.any()) });
  return {
    key: 'userQuestions',
    stateVersion: 1,
    stateSchema: schema,
    init: () => ({ active: [], settled: [] }),
    apply(state, event) {
      if (event.type !== 'plugin:zcode/question') return state;
      const value = event.data;
      if (value.kind === 'ask')
        return {
          ...state,
          active: [
            ...state.active.filter((q) => q.callId !== value.callId),
            { callId: value.callId, questions: value.questions, state: 'open' },
          ],
        };
      if (value.kind === 'turn_end') return { ...state, active: [] };
      const question = state.active.find((q) => q.callId === value.callId);
      if (!question) return state;
      return {
        active: state.active.filter((q) => q.callId !== value.callId),
        settled: [
          ...state.settled,
          {
            callId: value.callId,
            answers: question.questions
              .filter((q) => value.answers[q.question])
              .map((q) => ({ id: q.id, selected: [], custom: value.answers[q.question] })),
          },
        ],
      };
    },
    wire: { viewSchema: schema, view: (state) => state },
  };
}

export async function apply(ctx) {
  const { TypertRemoteService, Remote } = await import('@deepseek-ai/dsh-typert-protocol');
  const { z } = await import('zod');
  const manager = ctx.zcodeKernel.manager;
  await ctx.sessionProjections.register(questionProjection(z));
  class NativeQuestions extends TypertRemoteService {
    constructor(context) {
      super(context, 'userQuestions');
    }
    async answer(agent, callId, answer) {
      const pending = await manager.pendingPermissions(agent.id);
      let request = pending.find((item) => item.toolName === 'AskUserQuestion' && item.toolCallId === callId);
      if (!request) {
        // A child's interaction is mirrored onto the parent timeline with a
        // display toolCallId; the shared native broker retains its requestId.
        let after = 0;
        do {
          const batch = await manager.readEvents(agent.id, { after, limit: 1000 });
          const mirrored = batch.findLast(
            (event) =>
              event.type === 'permission_requested' &&
              event.payload.toolName === 'AskUserQuestion' &&
              event.payload.toolCallId === callId,
          );
          request = pending.find(
            (item) => item.toolName === 'AskUserQuestion' && item.requestId === mirrored?.payload.requestId,
          );
          if (request || batch.length < 1000) break;
          after = batch.at(-1).sequenceNumber;
        } while (!request);
      }
      if (!request) return false;
      return manager.approve(agent.id, request.requestId, {
        decision: 'allow',
        modifiedInput: answeredInput(request.input, answer),
        reason: 'User answered in WebUI',
      });
    }
    async *attachWait(agent, callId, signal) {
      signal.throwIfAborted();
      // Native AskUserQuestion waits without a countdown. Preserve the exact
      // agent/callId wire names while returning no timed-wait frames.
      void agent;
      void callId;
    }
  }
  expose(Remote, NativeQuestions, 'answer');
  expose(Remote, NativeQuestions, 'attachWait', { mode: 'stream' });
  await ctx.plugin(NativeQuestions);
}
