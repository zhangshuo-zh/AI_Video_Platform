"""在隔离 Chromium 重放首帧回调缺口。定位、解码、绘制和页面切换都走真实工作台。"""

import json
import os
import unittest
from contextlib import closing
from unittest.mock import patch

from desktop_first_frame_browser_check import SCRIPT, TIME, bc, measure, seed


# 首轮正常手动定位后，只在下一次自动恢复时替换通知序列。
# 保持实际播放器在第 47 帧，确保仅用 currentTime 或 readyState 的实现会被检出。
REPLAY = r"""
(mode=>{
  const proto=HTMLVideoElement.prototype;
  const original=window.originalFrameCallback ??= proto.requestVideoFrameCallback;
  if(mode==='stale'){
    Object.defineProperty(VideoFrame.prototype,'timestamp',{get:()=>1916667});
  }
  const seen=new WeakSet();
  proto.requestVideoFrameCallback=function(callback){
    return original.call(this,(now,meta)=>{
      if(seen.has(this) || mode==='missing')return;
      seen.add(this);
      if(mode==='black')this.style.filter='brightness(0)';
      callback(now,{...meta,mediaTime:mode==='neighbor'?1.916667:0});
    });
  };
})
"""


class FrameRaceTest(unittest.TestCase):
    @patch.dict(os.environ, FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1")
    def test_paused_frame(self):
        with bc.isolated_browser(SCRIPT) as (c, token), closing(c.s):
            _, _, rows = seed(token)
            sid = rows[3][0]
            c.cmd("Page.bringToFront")
            c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
            bc.viewport(c, 1710, 984)
            c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
            self.assertTrue(bc.wait_for(c, "visible(q('[data-desktop-start]'))"))
            bc.P.click(c, "[data-desktop-start]")
            self.assertTrue(bc.wait_for(c, "qa('.ws-card').length===6"))
            _, reference = measure(c, sid, True, None)
            c.eval(f"{REPLAY}('gap')")
            result, _ = measure(c, sid, False, reference)
            desk = result["desk"]
            self.assertEqual((desk["method"], desk["callbacks"]), ("surface", [0]))
            self.assertAlmostEqual(desk["pts"], TIME, places=6)
            self.assertGreaterEqual(desk["frame"], desk["ready"])
            self.assertTrue(result["review"]["reused"])
            self.assertFalse(c.eval("window.__errs"))

            for mode, (error, expected) in MUTATIONS.items():
                with self.subTest(mode=mode):
                    c.eval(f"{REPLAY}({json.dumps(mode)})")
                    with self.assertRaisesRegex(error, expected):
                        measure(c, sid, False, reference)
                    self.assertTrue(c.eval("q('.ws video').paused && !q('.ws video').seeking"))
                    self.assertAlmostEqual(c.eval("q('.ws video').currentTime"), TIME, places=6)
                    self.assertFalse(c.eval("window.__errs"))
                    bc.P.click(c, "[data-board]")
                    self.assertTrue(bc.wait_for(c, "qa('.ws-card').length===6"))


MUTATIONS = {
    "black": (AssertionError, "恢复画面与手动定位帧不一致"),
    "neighbor": (RuntimeError, r"callbacks.*1\.916667"),
    "missing": (RuntimeError, r"callbacks.*\[\]"),
    "stale": (RuntimeError, r"callbacks.*\[0\]"),
}


if __name__ == "__main__":
    unittest.main()
