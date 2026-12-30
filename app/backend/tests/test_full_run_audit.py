from types import SimpleNamespace

import pytest

from full_run_audit import FullRunAudit


def test_full_run_rejects_incomplete_or_duplicate_cases():
    def result(*ids, phases=("setup", "call", "teardown"), outcome="passed", extra=None):
        audit = FullRunAudit()
        config = SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda name: None))
        session = SimpleNamespace(config=config, items=[SimpleNamespace(nodeid=i) for i in ids], exitstatus=0)
        audit.pytest_collection_finish(session)
        for phase in phases:
            audit.pytest_runtest_logreport(SimpleNamespace(nodeid="case", when=phase, outcome=outcome))
        if extra == "skip":
            audit.pytest_collectreport(SimpleNamespace(skipped=True, nodeid="module"))
        if extra == "deselect":
            audit.pytest_deselected([SimpleNamespace(nodeid="filtered")])
        audit.pytest_sessionfinish(session, 0)
        return session.exitstatus

    assert result("case") == 0
    assert result("case", "case") == pytest.ExitCode.TESTS_FAILED
    assert result("case", "missing") == pytest.ExitCode.TESTS_FAILED
    assert result("other") == pytest.ExitCode.TESTS_FAILED
    assert result("case", phases=("setup", "call")) == pytest.ExitCode.TESTS_FAILED
    assert result("case", outcome="skipped") == pytest.ExitCode.TESTS_FAILED
    assert result("case", outcome="failed") == pytest.ExitCode.TESTS_FAILED
    assert result("case", extra="skip") == pytest.ExitCode.TESTS_FAILED
    assert result("case", extra="deselect") == pytest.ExitCode.TESTS_FAILED
    assert result("case", phases=("setup", "call", "call", "teardown")) == pytest.ExitCode.TESTS_FAILED
    assert result("case", outcome="xfail") == pytest.ExitCode.TESTS_FAILED
