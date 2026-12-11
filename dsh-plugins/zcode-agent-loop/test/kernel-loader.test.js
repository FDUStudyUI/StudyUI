import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { loadKernelSdk } from '../lib/kernel-manager.js';

test('an intact but outdated bundle cannot silently omit the native host adapter', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'studyui-sdk-contract-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  for (const [name, source] of [
    ['old', 'export const createZCodeApp = () => {};'],
    ['future', 'export const STUDYUI_KERNEL_ADAPTER_VERSION = 2;'],
    ['current', 'export const STUDYUI_KERNEL_ADAPTER_VERSION = 1;'],
  ]) {
    await writeFile(join(root, `${name}.mjs`), source);
    const manifest = join(root, `${name}.json`);
    await writeFile(
      manifest,
      JSON.stringify({
        entry: `${name}.mjs`,
        entrySha256: createHash('sha256').update(source).digest('hex'),
      }),
    );
    if (name === 'current') assert.equal((await loadKernelSdk(manifest)).STUDYUI_KERNEL_ADAPTER_VERSION, 1);
    else await assert.rejects(loadKernelSdk(manifest), /adapter version mismatch.*setup_zcode/);
  }
});

test('kernel loader rejects tampered bundles before importing them', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'studyui-sdk-hash-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  await writeFile(join(root, 'kernel.mjs'), 'throw new Error("must not import");');
  await writeFile(join(root, 'manifest.json'), JSON.stringify({ entry: 'kernel.mjs', entrySha256: 'bad' }));
  await assert.rejects(loadKernelSdk(join(root, 'manifest.json')), /checksum mismatch/);
});
