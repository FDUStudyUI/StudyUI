import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile, rm, access } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { test } from 'node:test';
import { loadKernelSdk } from '../lib/kernel-manager.js';
import { createMcpControls } from '../lib/ui-mcp.js';

test(
  'native MCP probe initializes, lists real stdio tools and closes its child process',
  {
    skip: !process.env.STUDYUI_ZCODE_MANIFEST || process.platform !== 'linux',
  },
  async (t) => {
    const dir = await mkdtemp(join(tmpdir(), 'studyui-native-mcp-'));
    t.after(() => rm(dir, { recursive: true, force: true }));
    const file = join(dir, 'fixture.mjs'),
      pidFile = join(dir, 'pid');
    await writeFile(
      file,
      `import {createInterface} from 'node:readline'; import {writeFileSync} from 'node:fs';
writeFileSync(process.argv[2],String(process.pid));
for await (const line of createInterface({input:process.stdin})) {
  const msg=JSON.parse(line); if(msg.id===undefined)continue;
  const result=msg.method==='initialize'?{protocolVersion:msg.params.protocolVersion,capabilities:{tools:{}},serverInfo:{name:'studyui-test',version:'1'}}
    :msg.method==='tools/list'?{tools:[{name:'inspect_sample',description:'Inspect a sample',inputSchema:{type:'object',properties:{}}}]}:{};
  process.stdout.write(JSON.stringify({jsonrpc:'2.0',id:msg.id,result})+'\\n');
}
`,
    );
    const sdk = await loadKernelSdk(process.env.STUDYUI_ZCODE_MANIFEST);
    const controls = await createMcpControls({
      manager: { configureMcpServers: async () => {} },
      sdk,
      configPath: join(dir, 'config.json'),
    });
    const result = await controls.probe('fixture', {
      type: 'stdio',
      command: process.execPath,
      args: [file, pidFile],
    });
    assert.equal(result.ok, true);
    assert.equal(result.tools.length, 1);
    assert.match(result.tools[0].name, /inspect_sample/);
    const pid = (await readFile(pidFile, 'utf8')).trim();
    for (let n = 0; n < 30; n++) {
      try {
        await access(`/proc/${pid}`);
      } catch {
        return;
      }
      await delay(10);
    }
    assert.fail(`MCP probe child ${pid} survived native adapter.close()`);
  },
);
