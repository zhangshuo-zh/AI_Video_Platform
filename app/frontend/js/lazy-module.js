/**
 * 按操作载入代码。并发打开共享同一次导入，数据与页面生命周期仍由调用方管理。
 * 浏览器会记住导入失败的 URL，只有用户再次打开时才换一个 URL 重试。
 */
export function lazyModule(url) {
  let pending;
  let loaded;
  let attempt = 0;
  return {
    peek: () => loaded,
    load() {
      if (!pending) {
        const src = new URL(url);
        if (attempt) src.searchParams.set('retry', String(attempt));
        pending = import(src.href).then((mod) => {
          loaded = mod;
          return mod;
        }, (error) => {
          pending = undefined;
          attempt++;
          throw error;
        });
      }
      return pending;
    },
  };
}
