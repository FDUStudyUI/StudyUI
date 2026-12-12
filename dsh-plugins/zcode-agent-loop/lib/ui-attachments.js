import { basename, dirname, resolve } from 'node:path';

/** Rebuild browser preview assets from native attachment bytes; no conversation is stored here. */
export function createUiAttachmentResolver(manager, store) {
  const cached = new Map();
  async function content(sessionId, attachments = [], messageId) {
    return Promise.all(
      attachments.map(async (meta, index) => {
        if (!meta.ref) throw new Error(`Native attachment has no durable reference: ${meta.fileName}`);
        const key = `${sessionId}:${meta.ref}`;
        if (!cached.has(key))
          cached.set(
            key,
            (async () => {
              // Uploaded files already have a content-addressed browser copy. Reuse the
              // provider's exact path contract rather than reading large tables into RAM.
              if (!meta.mime?.startsWith('image/')) {
                const digest = basename(dirname(meta.ref));
                if (/^[a-f0-9]{64}$/.test(digest)) {
                  const ref = { attachmentId: `sha256:${digest}`, name: meta.fileName, bytes: meta.bytes };
                  const path = store.fileHostPath(ref);
                  if (path && resolve(path) === resolve(meta.ref)) return { type: 'file', attachment: ref };
                }
              }
              const read = await manager.readPromptAttachment(sessionId, {
                ref: meta.ref,
                mime: meta.mime || 'application/octet-stream',
                maxBytes: Math.max(meta.bytes || 0, 50 * 1024 * 1024),
                ...(messageId ? { messageId, attachmentIndex: index } : {}),
              });
              const image = read.mediaType.startsWith('image/');
              const attachment = image
                ? await store.saveImage({ data: read.bytes, mediaType: read.mediaType, name: meta.fileName })
                : await store.saveFile({ data: read.bytes, name: meta.fileName });
              return { type: image ? 'image' : 'file', attachment };
            })().catch((error) => {
              cached.delete(key);
              throw error;
            }),
          );
        return cached.get(key);
      }),
    );
  }
  return {
    async event(event) {
      if (event.type !== 'turn_started' || !event.payload.attachments?.length) return event;
      return {
        ...event,
        payload: {
          ...event.payload,
          uiAttachments: await content(event.sessionId, event.payload.attachments, event.payload.messageId),
        },
      };
    },
    async history(sessionId, messages) {
      return Promise.all(
        messages.map(async (message) =>
          message.attachments?.length
            ? { ...message, uiAttachments: await content(sessionId, message.attachments, message.id) }
            : message,
        ),
      );
    },
  };
}
