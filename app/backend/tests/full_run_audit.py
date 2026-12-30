"""Audit the default full backend run without changing test selection or ordering."""

from collections import Counter, defaultdict
from hashlib import sha256

import pytest


_PHASES = [("setup", "passed"), ("call", "passed"), ("teardown", "passed")]


class FullRunAudit:
    def __init__(self):
        self.expected = []
        self.reports = defaultdict(list)
        self.excluded = []

    def pytest_collectreport(self, report):
        if report.skipped:
            self.excluded.append(report.nodeid)

    def pytest_deselected(self, items):
        self.excluded.extend(item.nodeid for item in items)

    def pytest_collection_finish(self, session):
        self.expected = [item.nodeid for item in session.items]

    def pytest_runtest_logreport(self, report):
        outcome = "xfail" if hasattr(report, "wasxfail") else report.outcome
        self.reports[report.nodeid].append((report.when, outcome))

    def problems(self):
        counts = Counter(self.expected)
        invalid = {node for node, n in counts.items() if n != 1 or self.reports.get(node) != _PHASES}
        return sorted(invalid.union(self.excluded, self.reports.keys() - counts.keys()))

    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self, session, exitstatus):
        if exitstatus != 0:
            return
        problems = self.problems()
        terminal = session.config.pluginmanager.get_plugin("terminalreporter")
        if problems or not self.expected:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            if terminal:
                terminal.write_line(f"后端用例未完整通过：{problems[:10] or '空清单'}", red=True)
        elif terminal:
            digest = sha256("\n".join(sorted(self.expected)).encode()).hexdigest()
            terminal.write_line(f"后端用例清单 {len(self.expected)} SHA256 {digest}")
