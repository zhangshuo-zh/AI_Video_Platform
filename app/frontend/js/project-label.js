/** 同名项目在截断前就能分辨。返回纯文本，HTML 调用方负责转义。 */
const duplicates = new WeakMap();

export function projectLabel(project, projects) {
  if (!project) return '';
  if (!projects || project.id == null) return project.name;
  // store 每次加载、增删项目都会替换数组。同一批列表只需统计一次。
  let names = duplicates.get(projects);
  if (!names) {
    names = new Set();
    const seen = new Set();
    for (const {name} of projects) {
      if (seen.has(name)) names.add(name);
      seen.add(name);
    }
    duplicates.set(projects,names);
  }
  return names.has(project.name) ? `#${project.id} · ${project.name}` : project.name;
}
