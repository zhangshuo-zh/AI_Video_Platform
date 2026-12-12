"""Exercise background isolation and count whole-document modal scans."""
import json
import time

import _harness as H
from proto_cdp_check import CDP

port = H.free_port()
debug = H.free_port()
server = H.serve_static(H.FRONTEND, port)[0]
chrome = H.launch_chrome(debug, H.temp_dir("fv-modal-"))
try:
    c = CDP(H.wait_cdp(debug))
    c.cmd("Page.navigate", url=f"http://127.0.0.1:{port}/css/app.css")
    time.sleep(0.5)
    result = c.eval("""(async () => {
      const {bindModalDismiss} = await import('/js/util.js');
      document.body.innerHTML = '<div class="app"><aside inert></aside><main><section></section></main></div>';
      const main = document.querySelector('main');
      const list = main.querySelector('section');
      list.innerHTML = '<button>row</button>'.repeat(2000);
      const modal = document.createElement('div');
      modal.className = 'modal';
      modal.hidden = true;
      modal.innerHTML = '<button>close</button>';
      main.append(modal);
      bindModalDismiss(modal, () => { modal.hidden = true; });
      const original = document.querySelectorAll.bind(document);
      let scans = 0;
      document.querySelectorAll = selector => {
        if (selector === '.modal') scans++;
        return original(selector);
      };
      const start = performance.now();
      for (let i = 0; i < 500; i++) {
        list.firstChild.textContent = String(i);
        list.lastChild.hidden = !list.lastChild.hidden;
        await Promise.resolve();
      }
      const elapsed = performance.now() - start;
      const idle = scans;
      modal.hidden = false;
      await Promise.resolve();
      const opened = list.inert && !modal.inert;
      const sibling = document.createElement('button');
      main.append(sibling);
      await Promise.resolve();
      const locked = sibling.inert;
      modal.hidden = true;
      await Promise.resolve();
      const closed = !list.inert && !sibling.inert;
      const wrapper = document.createElement('div');
      wrapper.innerHTML = '<div class="modal"></div>';
      main.append(wrapper);
      await Promise.resolve();
      const inserted = list.inert;
      wrapper.remove();
      await Promise.resolve();
      return {idle, elapsed, opened, locked, closed, inserted, removed: !list.inert,
              preserved: document.querySelector('aside').inert};
    })()""")
    print(json.dumps(result))
    assert all(result[k] for k in ("opened", "locked", "closed", "inserted", "removed", "preserved"))
    assert result["idle"] == 0
finally:
    H.stop(chrome)
    server.shutdown()
