import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import store_mcp_results as writer


class StoreMcpResultsTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.reports = root / "reports"
        self.reports.mkdir()
        self.facts = root / "facts"
        self.scorecard = root / "scorecard.yaml"
        self.pipeline_run_uid = uuid4()
        self.enterContext(patch.object(sys, "argv", [
            "store_mcp_results.py",
            "--report-dir", str(self.reports),
            "--facts-dir", str(self.facts),
            "--scorecard-config", str(self.scorecard),
            "--component-name", "test-mcp",
            "--git-url", "https://example.test/mcp",
            "--commit-sha", "deadbeef",
            "--pipeline-run-id", "test-run",
            "--pipeline-run-uid", str(self.pipeline_run_uid),
            "--started-at", "2026-11-25T09:35:58Z",
        ]))
        schema = Path(__file__).with_name("mcp_eval_report_schema.json")
        if not schema.exists():
            schema = Path(__file__).resolve().parents[3] / "schemas" / schema.name
        self.enterContext(patch.dict(os.environ, {
            "DATABASE_URL": "postgresql+psycopg://test.invalid/mcp_test",
            "REPORT_SCHEMA_PATH": str(schema),
        }))
        engine = self.enterContext(patch.object(writer, "create_engine"))
        self.db = engine.return_value.begin.return_value.__enter__.return_value

    def summary(self, phase, passed, *checks):
        (self.reports / f"{phase}.report").write_text(json.dumps({
            "phase": phase, "passed": passed, "checks": checks,
        }))

    def inserted(self):
        self.db.execute.assert_called_once()
        sql, rows = self.db.execute.call_args.args
        self.assertIn("INSERT INTO public.mcp_check_results", str(sql))
        return rows

    def test_missing_summaries(self):
        with self.assertRaisesRegex(FileNotFoundError, "No MCP phase summaries"):
            writer.main()
        self.db.execute.assert_not_called()

    def test_invalid_summary_rejected_before_insert(self):
        (self.reports / "invalid.report").write_text(json.dumps({
            "phase": "transport-audit", "passed": True, "checks": "invalid",
        }))
        with self.assertRaisesRegex(ValueError, "Invalid MCP phase summary.*invalid.report"):
            writer.main()
        self.db.execute.assert_not_called()

    def test_duplicate_phase_rejected_before_insert(self):
        self.summary("transport-audit", True, {"check": "transport", "passed": True})
        first = self.reports / "transport-audit.report"
        (self.reports / "second.report").write_bytes(first.read_bytes())
        with self.assertRaisesRegex(ValueError, "Duplicate phase 'transport-audit'"):
            writer.main()
        self.db.execute.assert_not_called()

    def test_check_rows_include_run_metadata_and_phase(self):
        self.summary("transport-audit", True, {"check": "transport", "passed": True})
        self.summary(
            "conformance-eval", False,
            {"check": "http-support", "status": "pass", "passed": True, "source": "compass"},
            {"check": "tool-annotations", "status": "not_evaluated", "passed": False, "score": 0},
        )
        self.summary("static-eval", False, {"check": "mcp-secrets", "passed": False, "findings": 3})
        writer.main()
        checks = {row["check_id"]: row for row in self.inserted()}
        transport = checks["transport"]
        self.assertEqual(self.pipeline_run_uid, transport["run_uid"])
        self.assertEqual("test-run", transport["run_id"])
        self.assertEqual("test-mcp", transport["component_name"])
        self.assertEqual("transport-audit", transport["phase"])
        self.assertEqual("pass", transport["status"])
        self.assertIsNone(transport["source"])
        self.assertEqual("fail", checks["mcp-secrets"]["status"])
        self.assertNotIn("findings_count", checks["mcp-secrets"])
        self.assertEqual("compass", checks["http-support"]["source"])
        row = checks["tool-annotations"]
        self.assertEqual("not_evaluated", row["status"])
        self.assertIsNone(row["score"])
        self.assertIsNone(row["source"])

    def test_empty_phase_has_no_check_rows(self):
        self.summary("transport-audit", True)
        writer.main()
        self.db.execute.assert_not_called()

    def test_compass_fact_mapping(self):
        entity = "mcpserver:ai5-marketplace/test-mcp"
        other_entity = "mcpserver:ai5-marketplace/other-mcp"
        ref = "ai5-evaluation:default/mcp_http_support"
        other_ref = "ai5-evaluation:default/mcp_protocol_compliance"
        self.scorecard.write_text(json.dumps({"phases": {
            "conformance-eval": {"checks": {
                "http-support": {"fact_ref": ref},
                "protocol-compliance": {"fact_ref": other_ref},
            }},
        }}))
        self.facts.mkdir()
        (self.facts / "fact.json").write_text(json.dumps({
            "facts": [{"entityRef": entity, "factRef": ref, "data": {"passed": True}}],
        }))
        self.summary(
            "conformance-eval", True,
            {"check": "http-support", "passed": True},
            {"check": "protocol-compliance", "passed": True},
        )

        writer.main()
        first, second = self.inserted()
        self.assertEqual(ref, first["fact_ref"])
        self.assertEqual(entity, first["entity_ref"])
        self.assertIsNone(second["entity_ref"])

        self.db.reset_mock()
        (self.facts / "other.json").write_text(json.dumps({
            "facts": [{"entityRef": other_entity, "factRef": other_ref}],
        }))
        writer.main()
        checks = {row["check_id"]: row for row in self.inserted()}
        self.assertEqual(ref, checks["http-support"]["fact_ref"])
        self.assertEqual(entity, checks["http-support"]["entity_ref"])
        self.assertEqual(other_ref, checks["protocol-compliance"]["fact_ref"])
        self.assertEqual(other_entity, checks["protocol-compliance"]["entity_ref"])
