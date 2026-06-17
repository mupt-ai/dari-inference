import { registerApiProvider, registerProvider } from '@flue/runtime';

import { MODULE_MARKER, MODEL } from './config';
import { SimpleAssistantMessageStream } from './stream';
import { userText } from './text';
import { zeroUsage } from './usage';

function fakeStream(outputPrefix: string, model: any, context: any): any {
  const stream = new SimpleAssistantMessageStream();
  const userMessages = context.messages.filter(
    (message: any) => message.role === 'user',
  );
  const lastUserText = userText(userMessages.at(-1));
  const text = `${outputPrefix} ${MODULE_MARKER} turn=${userMessages.length} said=${lastUserText}`;
  const message = {
    role: 'assistant',
    content: [{ type: 'text', text }],
    api: model.api,
    provider: model.provider,
    model: model.id,
    usage: zeroUsage(),
    stopReason: 'stop',
    timestamp: Date.now(),
  };
  queueMicrotask(() => {
    stream.push({ type: 'start', partial: message });
    stream.push({ type: 'done', reason: 'stop', message });
    stream.end(message);
  });
  return stream;
}

export function registerDeterministicProvider(outputPrefix: string) {
  registerApiProvider({
    api: 'dari-fake',
    stream: (model: any, context: any) => fakeStream(outputPrefix, model, context),
    streamSimple: (model: any, context: any) =>
      fakeStream(outputPrefix, model, context),
  });
  registerProvider('dari-fake', {
    api: 'dari-fake',
    baseUrl: 'http://fake.invalid',
    apiKey: 'fake',
    contextWindow: 100000,
    maxTokens: 1000,
  });
}

export { MODEL };
