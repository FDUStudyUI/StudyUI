import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { test } from 'node:test';

test(
  'actual browser registry discovers terminal and jobs without loading their old hosts',
  {
    skip: !process.env.STUDYUI_UI_MODULE_ROOT,
  },
  async (t) => {
    const require = createRequire(resolve(process.env.STUDYUI_UI_MODULE_ROOT, 'package.json'));
    const load = (name) => import(pathToFileURL(require.resolve(name)).href);
    const [{ Context }, { ClientModuleRegistry }] = await Promise.all([
      load('@deepseek-ai/cordis'),
      load('@deepseek-ai/dsh-client-modules'),
    ]);
    const root = await mkdtemp(join(tmpdir(), 'studyui-browser-discovery-'));
    t.after(() => rm(root, { recursive: true, force: true }));
    const modules = join(root, 'node_modules');
    const packages = ['@deepseek-ai/dsh-api-terminal-controller', '@deepseek-ai/dsh-api-job-controller'];
    for (const name of packages) {
      const manifestPath = require.resolve(`${name}/package.json`);
      const manifest = JSON.parse(await readFile(manifestPath, 'utf8'));
      const relative = manifest.exports['./client'].default;
      const target = join(modules, name);
      await mkdir(dirname(join(target, relative)), { recursive: true });
      await writeFile(join(target, 'package.json'), JSON.stringify(manifest));
      await writeFile(join(target, relative), await readFile(join(dirname(manifestPath), relative)));
      await writeFile(join(target, 'lib/index.js'), 'throw Error("Old DSH controller was imported");\n');
    }
    const project = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
    execFileSync(
      process.env.STUDYUI_TEST_PYTHON || 'python3',
      [
        '-c',
        'from pathlib import Path; import sys; from materials_quality.agent.dsh_web import install_client_only_entries; install_client_only_entries(Path(sys.argv[1]))',
        modules,
      ],
      { env: { ...process.env, PYTHONPATH: join(project, 'materials-quality/src') } },
    );
    const ctx = new Context();
    t.after(() => ctx.fiber.dispose());
    const entries = [];
    for (const name of packages) {
      const path = join(modules, name, 'studyui-client-only.mjs');
      const plugin = await import(pathToFileURL(path).href);
      assert.deepEqual(Object.keys(plugin), ['apply']);
      await ctx.plugin(plugin).await();
      entries.push({
        options: { name: path },
        fiber: {},
        parent: { tree: { ctx: { baseUrl: pathToFileURL(`${root}/`).href } } },
      });
    }
    ctx.provide('loader', { entries: () => entries });
    await ctx.plugin(ClientModuleRegistry).await();
    const graph = ctx.clientModules.graph();
    for (const name of packages) {
      assert.ok(
        graph.entries.some((row) => row.id === name),
        `${name} missing from browser boot graph`,
      );
      assert.equal(ctx.clientModules.clientPath(name), join(modules, name, 'lib/client.js'));
    }
    assert.equal(ctx.get('terminalController'), undefined);
    assert.equal(ctx.get('jobs'), undefined);
  },
);
