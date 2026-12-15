import { createMatcher } from './writing-match.js';

if (typeof WorkerGlobalScope !== 'undefined' && self instanceof WorkerGlobalScope) {
  let match;
  self.onmessage = ({ data }) => {
    if (data.assets) match = createMatcher(data.assets);
    else self.postMessage({ version: data.version, hits: match(data.text) });
  };
}
