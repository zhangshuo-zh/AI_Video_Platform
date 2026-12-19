/** 模块地图和项目中心一致，只展示仍需处理的作业组。 */
export function recoveryActions(counts) {
  return [['attention', '结果待核对'], ['unverified', '重试关联待查'], ['failed', '当前失败']]
    .map(([key, label], priority) => ({ key, label, priority, count: counts?.[key],
      entry: { module: 'generate', job_recovery: key } }))
    .filter(row => row.count > 0);
}
