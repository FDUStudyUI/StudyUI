#!/usr/bin/env node
// Stand-in for the ZCode CLI used by the unit tests.
const args = process.argv.slice(2);
if (args.includes('--fail')) {
  console.error('fake zcode failure');
  process.exit(2);
}
if (args.includes('--sleep')) {
  await new Promise((resolve) => setTimeout(resolve, 5000));
}
const promptIndex = args.indexOf('--prompt');
const prompt = promptIndex >= 0 ? args[promptIndex + 1] : '';
console.log(
  JSON.stringify({
    sessionId: 'fake-session',
    response: `echo: ${prompt}`,
    usage: { inputTokens: 3, outputTokens: 5 },
  }),
);
