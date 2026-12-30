"""验证导航交接时只重试读探针，旧文档、脚本异常和超时都不能通过。"""
import io
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import production_browser_check as bc
else:
    import production_browser_check as bc


def interrupted(method="Runtime.evaluate", code=-32000, message="Inspected target navigated or closed"):
    return bc.P.CDPError(method, {"message": message, "code": code})


class BrowserWaitTest(unittest.TestCase):
    def test_only_managed_mac_profiles_use_mock_keychain(self):
        harness = bc.mc.H
        profile = harness.temp_dir("fv-mock-")
        for system, folder, expected in (
            ("darwin", profile, True),
            ("darwin", profile / "unmanaged", False),
            ("linux", profile, False),
        ):
            with self.subTest(system=system, folder=folder), patch.object(harness.sys, "platform", system), \
                    patch.object(harness, "chrome_binary", return_value="chrome"), \
                    patch.object(harness.subprocess, "Popen") as spawn, \
                    patch.dict(harness.os.environ, {"FASTVIDEO_CHECK_X11": "0"}):
                harness.launch_chrome(0, folder)
                flags = spawn.call_args.args[0]
                self.assertEqual("--use-mock-keychain" in flags, expected)
                self.assertIn(f"--user-data-dir={folder}", flags)

    def test_old_document_or_missing_control_never_passes(self):
        # 真实 Chrome 的空白页有 body。分别只满足“有控件”和“文档已换”。
        proc, cdp = bc.P.launch_browser()
        self.addCleanup(bc.mc.H.stop, proc)
        self.addCleanup(cdp.s.close)
        origin = cdp.eval("performance.timeOrigin")
        bc.mc.wait_document(cdp, "blank", "body", 0)
        for selector, previous in (("body", origin), ("#missing", 0)):
            with self.subTest(selector=selector), self.assertRaisesRegex(AssertionError, "新文档未就绪"):
                bc.mc.wait_document(cdp, "blank", selector, previous, timeout=0.2)

    def test_only_probe_repeats_after_navigation_interruption(self):
        cdp = Mock()
        cdp.eval.side_effect = [["#review", 123], interrupted(), False, True]
        with patch.object(bc.mc, "time") as clock:
            clock.monotonic.return_value = 0
            self.assertEqual(bc.mc.reload_document(cdp, "#player"), 123)
        cdp.cmd.assert_called_once_with("Page.reload", ignoreCache=True)
        probes = cdp.eval.call_args_list[1:]
        self.assertEqual(probes, [probes[0]] * 3)

    def test_repeated_interruption_does_not_extend_deadline(self):
        cdp = Mock()
        cdp.eval.side_effect = [interrupted(), interrupted(), ["#review", 123, "loading"]]
        with patch.object(bc.mc, "time") as clock:
            clock.monotonic.side_effect = [0, 0.1, 0.9, 1.1]
            with self.assertRaisesRegex(AssertionError, "新文档未就绪"):
                bc.mc.wait_document(cdp, "review", "#player", 123, timeout=1)

    def test_other_protocol_and_script_errors_propagate(self):
        for error in (interrupted(method="Page.reload"), interrupted(code=-32602),
                      interrupted(message="Other failure"), RuntimeError(str(interrupted()))):
            with self.subTest(error=error):
                cdp = Mock()
                cdp.eval.side_effect = [error, True]
                with self.assertRaises(RuntimeError) as caught:
                    bc.mc.wait_document(cdp, "review", "#player", 123)
                self.assertIs(caught.exception, error)
                cdp.eval.assert_called_once()

    def test_javascript_error_string_never_counts_as_success(self):
        cdp = Mock()
        with patch.object(bc, "time") as clock:
            clock.monotonic.side_effect = [0, 0.1, 0.2, 1, 1.1, 2.1]
            cdp.eval.side_effect = ["ERR:loading", 7, "ERR:invalid"]
            self.assertEqual(bc.wait_for(cdp, "count", timeout=1), 7)
            with self.assertRaisesRegex(AssertionError, "ERR:invalid"):
                bc.wait_for(cdp, "broken", timeout=1)

    def test_one_shot_check_records_script_error_as_failure(self):
        with patch.object(bc, "results", []), patch("sys.stdout", new=io.StringIO()):
            bc.check("合成按钮", "ERR:missing button")
            self.assertEqual(bc.results, [("合成按钮", False, "ERR:missing button")])


if __name__ == "__main__":
    unittest.main()
