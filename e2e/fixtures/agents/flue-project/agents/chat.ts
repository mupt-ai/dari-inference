import { createAgent } from '@flue/runtime';

import { MODEL, OUTPUT_PREFIX } from '../shared/config';
import { registerDeterministicProvider } from '../shared/fake-provider';

registerDeterministicProvider(OUTPUT_PREFIX);

export default createAgent(() => ({ model: MODEL }));
