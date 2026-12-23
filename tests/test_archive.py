"""Offline V0.3 regression checks. No network access or user database required."""
import csv
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import sys
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_archive(directory):
    # Load real archive code with the two network adapters replaced by metadata.
    tree, candidates = json.loads((ROOT / "service/directory.json").read_text("utf8"))
    leaves = [r for r in tree if r[0] in {"全国月度数据", "全国季度数据", "全国年度数据"}
              and r[5] == "末级"]
    adapters = {
        "national": SimpleNamespace(leaves=leaves, candidates=candidates, reps=leaves[:15]),
        "reports": SimpleNamespace(entries=[], families={}),
    }
    spec = importlib.util.spec_from_file_location("archive", ROOT / "service/archive.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, adapters), patch.dict(os.environ, GL_DATA=directory):
        spec.loader.exec_module(module)
    return module


class ArchiveChecks(unittest.TestCase):
    def setUp(self):
        self.archive = load_archive(str(ROOT))
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.archive.db = lambda: nullcontext(self.conn)
        self.archive.init()

    def record(self, text):
        a, c = self.archive, self.conn
        batch = a.enqueue(c, [a.gdp], source="csv")
        job = c.execute("SELECT * FROM jobs WHERE batch=?", (batch,)).fetchone()
        payload = text.encode()
        a.save(c, job, a.parse(payload, "csv"), a.keep(c, payload))
        return a.audit(c, job["id"])

    def test_duplicate_keeps_receipts_but_reuses_snapshot(self):
        data = "指标,2024年,2025年\n隔离测试,1,2"
        first = self.record(data)
        repeat = self.record(data)
        self.assertNotEqual(first["job"]["id"], repeat["job"]["id"])
        self.assertEqual(first["job"]["snap"], repeat["job"]["snap"])
        self.assertEqual(repeat["job"]["status"], "无变化")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM draft").fetchone()[0], 2)

    def test_revision_distinguishes_missing_blank_and_zero(self):
        self.record("指标,2024年,2025年\n甲,1,0\n乙,,5\n丙,1,2")
        result = self.record("指标,2024年,2025年\n甲,2,\n乙,0,5\n丁,1,2")
        self.assertEqual(result["stats"], {
            "数值变化": 1, "补空": 1, "变空": 1, "新增位置": 2, "本次未返回": 2,
        })
        self.assertEqual(result["oldproof"], "摘要一致")

    def test_missing_original(self):
        result = self.record("指标,2024年\n隔离测试,1")
        self.conn.execute("DELETE FROM files WHERE h=?", (result["job"]["raw"],))
        self.assertEqual(self.archive.audit(self.conn, result["job"]["id"])["proof"], "原件缺失")

    def test_published_summary_totals(self):
        with (ROOT / "docs/sample-checks.csv").open(encoding="utf8", newline="") as data:
            rows = list(csv.DictReader(data))
        self.assertEqual(len(rows), 28)
        self.assertEqual(len({r["节点"] for r in rows}), 28)
        self.assertEqual(sum(int(r["相等"]) for r in rows), 1921)
        for row in rows:
            self.assertEqual(row["相等"], row["原件位置"])
            for field in ("不同", "网页缺失", "同空", "其他", "网页额外"):
                self.assertEqual(int(row[field]), 0)


if __name__ == "__main__":
    unittest.main()
