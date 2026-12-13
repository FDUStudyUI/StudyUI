import { PassThrough } from 'node:stream';

/** Byte/control adapter for the WebUI renderer; the native service owns PTY processes. */
export function nativeTerminalHandle(service, nativeId) {
  const output = new PassThrough();
  let settle,
    ended = false;
  const done = new Promise((resolve) => {
    settle = resolve;
  });
  const finish = (exitCode) => {
    if (ended) return;
    ended = true;
    output.end();
    settle({ exitCode });
  };
  const data = service.onDynamicData(nativeId)((chunk) => output.write(Buffer.from(chunk)));
  const exit = service.onDynamicExit(nativeId)((code) => finish(code));
  return {
    output,
    done,
    write: (data) => service.write({ id: nativeId, data }),
    resize: (cols, rows) => service.resize({ id: nativeId, cols, rows }),
    async terminate() {
      if (!ended) await service.dispose({ id: nativeId });
      data.dispose();
      exit.dispose();
      finish(null);
    },
  };
}
