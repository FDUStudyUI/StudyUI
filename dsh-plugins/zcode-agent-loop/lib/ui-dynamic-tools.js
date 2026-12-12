/** Registry facade for the retained dynamic-plugin UI; no DSH tool executor. */
import { Service } from '@deepseek-ai/cordis';
import { scopeOf, scopeChainOf } from '@deepseek-ai/dsh-scope';
import { nativeDynamicEntry } from './native-dynamic-tools.js';

const sessionFor = (scope) => scopeChainOf(scope).find((key) => key?.session?.id)?.session.id;

export class ZcodeUiTools extends Service {
  static inject = ['zcodeKernel', 'agents'];
  constructor(ctx) {
    super(ctx, 'tools');
  }
  [Service.init]() {
    const context = this.ctx;
    this.manager = context.zcodeKernel.manager;
    const agents = context.agents;
    this.agentFor = (id) => agents.get(id);
  }
  register(definition) {
    const entry = nativeDynamicEntry(definition, this.agentFor);
    const dispose = this.manager.registerDynamicTool(entry, { sessionId: sessionFor(scopeOf(this.ctx)) });
    return this.ctx.effect(() => dispose, `zcode.dynamic-tool(${definition.name})`);
  }
  schemas(scope) {
    return this.manager.dynamicToolSchemas(sessionFor(scope));
  }
}
export function apply(ctx) {
  ctx.plugin(ZcodeUiTools);
}
