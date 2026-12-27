export function newSubmissionKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/** Retain an operation key across unknown-result retries; changed input starts a new operation. */
export function submissionIdentity() {
  let signature = null;
  let key = null;
  return {
    key(body) {
      const next = JSON.stringify(body);
      if (next !== signature) {
        signature = next;
        key = newSubmissionKey();
      }
      return key;
    },
    clear() { signature = null; key = null; },
  };
}

// 对话框或编辑会话销毁时自动释放。只有确认收到了作业号才结束本次操作。
const textOperations = new WeakMap();

export async function submitTextJob(owner, submit, target, body) {
  let operation = textOperations.get(owner);
  if (!operation) {
    operation = { identity: submissionIdentity(), pending: null };
    textOperations.set(owner, operation);
  }
  const signature = JSON.stringify([target, body]);
  if (operation.pending) {
    if (operation.signature !== signature) throw new Error('上一条请求正在提交，请稍后再试。');
    return operation.pending;
  }
  operation.signature = signature;
  const idempotency_key = operation.identity.key([target, body]);
  operation.pending = Promise.resolve().then(() => submit(target, { ...body, idempotency_key })).then(job => {
    if (!job?.job_id) throw new Error('未收到作业编号，请重试以查找原作业');
    operation.identity.clear();
    return job;
  }).finally(() => { operation.pending = null; });
  return operation.pending;
}
