// 与服务器发生冲突时，只把相对旧基线的改动带到新基线。绝不自动重发写请求。
export function reconcileSelection(inputs, key, latest, message) {
  const changed = [];
  for (const field of inputs) {
    const value = latest.includes(field.dataset[key]);
    const mine = field.checked !== field.defaultChecked;
    const desired = field.checked;
    if (field.defaultChecked !== value) {
      const label = field.getAttribute('aria-label') || field.closest('label').textContent.trim();
      changed.push((value ? '新增' : '撤销') + label);
    }
    field.defaultChecked = value;
    field.checked = mine ? desired : value;
  }
  message.textContent = `另一位管理员已修改设置${changed.length ? '（' + changed.join('、') + '）' : ''}。已保留你的勾选，尚未提交，请核对后再保存。`;
  message.hidden = false;
}
