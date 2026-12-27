"""只用临时占位字节和合成数字，检查人工对照工具，不产生人工验收记录。"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import stage4_trial as trial
else:
    import stage4_trial as trial


class TrialTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="trial-unit-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.run_index = 0
        self.args = argparse.Namespace(file=root / "fixture.json", materials=root / "materials",
                                       rounds=3, output=root / "report.md")
        for label, path in trial.sources(self.args.materials):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("fixture-" + label).encode())
        trial.prepare(self.args)
        self.records = json.loads(self.args.file.read_text(encoding="utf-8"))
        self.records["context"].update(operator="fixture", machine="fixture", browser="test", viewport="test")
        for row in self.records["rows"]:
            row.update(complete=True, actions=100, switches=10, choice_s=10, locate_s=20, active_s=50,
                       restore_actions=4, first_usable=10, false_alerts=0, blind_pairs=4, blind_same=3,
                       finished_s=25, render_wait_s=0, **dict.fromkeys(trial.CRITICAL, 0))
            if row["version"] == "candidate":
                row.update(actions=70, switches=6, choice_s=7, locate_s=12, restore_actions=3)

    def report(self, records=None, expected=0):
        self.args.file.write_text(json.dumps(self.records if records is None else records), encoding="utf-8")
        self.run_index += 1
        self.args.output = self.args.output.with_name(f"report-{self.run_index}.md")
        self.assertEqual(trial.report(self.args), expected)
        return self.args.output.read_text(encoding="utf-8")

    def test_template_and_paired_medians(self):
        self.assertEqual(len(self.records["materials"]), 14)
        self.assertEqual([r["version"] for r in self.records["rows"]],
                         ["base", "candidate", "candidate", "base", "base", "candidate"])
        text = self.report()
        self.assertIn("| 有效操作 | 3 | 100.000 | 70.000 | 30.0% | ≥ 30% 达到 |", text)
        self.assertIn("| 人工分钟 / 成片分钟 | 3 | 2.000 | 2.000 |", text)
        self.assertIn("| 盲看复选一致比例 | 3 | 0.750 | 0.750 |", text)
        with self.assertRaises(FileExistsError):
            trial.report(self.args)
        with self.assertRaises(FileExistsError):
            trial.prepare(self.args)

    def test_complete_flag_does_not_override_missing_fields(self):
        for key in [*trial.GOALS, *trial.EXTRA, *trial.CRITICAL, "complete"]:
            with self.subTest(key=key):
                records = deepcopy(self.records)
                del records["rows"][0][key]
                text = self.report(records, 2)
                self.assertIn("| 有效操作 | 2 |", text)
                self.assertIn("| 误报数 | 2 |", text)
                self.assertNotIn("达到", text)

    def test_zero_denominators(self):
        for key in ("blind_pairs", "finished_s"):
            with self.subTest(key=key):
                records = deepcopy(self.records)
                records["rows"][0].update({key: 0, "blind_same": 0})
                text = self.report(records, 2)
                self.assertIn("| 有效操作 | 2 |", text)
                self.assertNotIn("达到", text)
        for row in self.records["rows"]:
            row["switches"] = 0
        text = self.report(expected=2)
        self.assertIn("原版分母为零", text)
        self.assertNotIn("达到", text)

    def test_unpaired_or_skipped_round(self):
        records = deepcopy(self.records)
        records["rows"].pop()
        self.assertNotIn("达到", self.report(records, 2))
        for row in self.records["rows"]:
            if row["round"] == 2:
                row["round"] = 4
        self.assertNotIn("达到", self.report(expected=2))

    def test_removed_last_round(self):
        self.args.rounds = 4
        self.args.file = self.args.file.with_name("four.json")
        trial.prepare(self.args)
        records = json.loads(self.args.file.read_text(encoding="utf-8"))
        records.update(rows=self.records["rows"], context=self.records["context"])
        self.args.rounds = 3
        self.assertNotIn("达到", self.report(records, 2))

    def test_incomplete_rows_cannot_change_median(self):
        records = deepcopy(self.records)
        for row in records["rows"]:
            if row["round"] == 3 and row["version"] == "base":
                row.update(actions=200)
        records["rows"] += [dict(records["rows"][1], round=4, finished_s=None),
                            dict(records["rows"][0], round=4, actions=300)]
        text = self.report(records, 2)
        self.assertIn("| 有效操作 | 3 | 100.000 | 70.000 |", text)
        self.assertNotIn("达到", text)

    def test_critical_incidents_on_incomplete_pairs(self):
        for key in [*trial.CRITICAL, "restore_actions"]:
            with self.subTest(key=key):
                records = deepcopy(self.records)
                records["rows"][1].update(complete=False, **{key: 4})
                text = self.report(records, 1)
                self.assertIn("恢复超过 3 步" if key == "restore_actions" else key, text)
                self.assertIn("| 有效操作 | 2 |", text)

    def test_single_restore_violation_cannot_hide_in_median(self):
        self.records["rows"][1]["restore_actions"] = 4
        text = self.report(expected=1)
        self.assertIn("第 1 轮恢复超过 3 步", text)
        self.assertIn("| 恢复步数 | 3 | 4.000 | 3.000 |", text)

    def test_no_data_is_incomplete(self):
        self.records["rows"] = []
        text = self.report(expected=2)
        self.assertIn("完整配对 0 / 3", text)
        self.assertIn("缺少 3 整轮", text)
        self.assertNotIn("达到", text)

    def test_below_threshold_fails(self):
        for row in self.records["rows"]:
            if row["version"] == "candidate":
                row["actions"] = 71
        self.assertIn("有效操作 降幅未达", self.report(expected=1))

    def test_exact_decimal_threshold(self):
        for row in self.records["rows"]:
            row["choice_s"] = .03 if row["version"] == "base" else .021
        self.assertIn("≥ 30% 达到", self.report())
        for row in self.records["rows"]:
            if row["version"] == "candidate":
                row["choice_s"] = .021001
        self.assertIn("选片秒 降幅未达", self.report(expected=1))

    def test_invalid_identity_or_material(self):
        for field, key, value in [("context", "task", "另一种任务"), ("context", "operator", " "),
                                  ("materials", "原片-01", "0" * 64)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                records = deepcopy(self.records)
                records[field][key] = value
                self.report(records)
        path = next(trial.sources(self.args.materials))[1]
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.report()

    def test_invalid_values_and_duplicates(self):
        for key, value in [("actions", True), ("restore_actions", 1.5), ("active_s", float("inf")),
                           ("locate_s", -1), ("choice_s", float("nan")), ("first_usable", 11),
                           ("blind_same", 5), ("round", True), ("round", 0), ("version", "foreign")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                records = deepcopy(self.records)
                records["rows"][1][key] = value
                self.report(records)
        self.records["rows"].append(self.records["rows"][0])
        with self.assertRaises(ValueError):
            self.report()

    def test_cli_material_flag_and_exit_codes(self):
        cmd = [sys.executable, "-B", trial.__file__, "report", self.args.file, "--output", self.args.output]
        missing = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--materials", missing.stderr)
        for expected in (0, 1, 2):
            with self.subTest(code=expected):
                records = deepcopy(self.records)
                if expected == 1:
                    records["rows"][0]["wrong_files"] = 1
                if expected == 2:
                    records["rows"][1]["finished_s"] = None
                self.args.file.write_text(json.dumps(records), encoding="utf-8")
                report = self.args.output.with_name(f"cli-{expected}.md")
                result = subprocess.run([*cmd[:-1], report, "--materials", self.args.materials],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertTrue(report.is_file())

    def test_schema_one_legacy(self):
        self.records.pop("rounds", None)
        self.report()


if __name__ == "__main__":
    unittest.main()
