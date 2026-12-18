"""Store MCP check results from phase summaries in Postgres."""

import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from uuid import UUID

import yaml
from jsonschema import Draft202012Validator, ValidationError
from sqlalchemy import create_engine, text


def load_summaries(report_dir: Path) -> list[dict]:
    schema_path = Path(os.environ.get("REPORT_SCHEMA_PATH", "/opt/schemas/mcp_eval_report_schema.json"))
    validator = Draft202012Validator(json.loads(schema_path.read_text()))
    summaries = {}
    for path in sorted(report_dir.iterdir()):
        if not path.is_file():
            continue
        try:
            summary = json.loads(path.read_bytes())
            validator.validate(summary)
        except (ValueError, ValidationError) as error:
            detail = error.message if isinstance(error, ValidationError) else str(error)
            raise ValueError(f"Invalid MCP phase summary {path}: {detail}") from None
        phase = summary["phase"]
        if phase in summaries:
            raise ValueError(f"Duplicate phase {phase!r} in {path}")
        summaries[phase] = summary

    if not summaries:
        raise FileNotFoundError(f"No MCP phase summaries found in {report_dir}")
    return list(summaries.values())


def check_status(entry: dict) -> str:
    status = entry.get("status")
    if status in ("pass", "fail", "not_evaluated"):
        return status
    return "pass" if entry["passed"] else "fail"


def load_compass_identifiers(
    facts_dir: Path, scorecard_path: Path
) -> dict[tuple[str, str], tuple[str, str]]:
    """Return each check's fact and entity references."""
    if not facts_dir.is_dir():
        print(f"No facts directory at {facts_dir}; storing without Compass identifiers")
        return {}

    entity_by_fact_ref: dict[str, str] = {}
    for path in sorted(facts_dir.glob("*.json")):
        for fact in json.loads(path.read_text())["facts"]:
            entity_by_fact_ref[fact["factRef"]] = fact["entityRef"]

    checks_by_fact_ref = {}
    scorecard = yaml.safe_load(scorecard_path.read_text())
    for phase, phase_config in scorecard["phases"].items():
        for check_id, check in phase_config["checks"].items():
            fact_ref = check.get("fact_ref")
            if not fact_ref:
                continue
            if fact_ref in checks_by_fact_ref:
                raise ValueError(f"Duplicate fact_ref {fact_ref} in {scorecard_path}")
            checks_by_fact_ref[fact_ref] = (phase, check_id)

    unknown = entity_by_fact_ref.keys() - checks_by_fact_ref.keys()
    if unknown:
        raise ValueError(f"Fact refs missing from {scorecard_path}: {sorted(unknown)}")

    return {
        checks_by_fact_ref[ref]: (ref, entity)
        for ref, entity in entity_by_fact_ref.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--facts-dir", type=Path, required=True)
    parser.add_argument("--scorecard-config", type=Path, required=True)
    parser.add_argument("--component-name", required=True)
    parser.add_argument("--git-url", required=True)
    parser.add_argument("--commit-sha", required=True)
    parser.add_argument("--pipeline-run-id", required=True)
    parser.add_argument("--pipeline-run-uid", type=UUID, required=True)
    parser.add_argument("--started-at", type=datetime.fromisoformat, required=True)
    args = parser.parse_args()

    summaries = load_summaries(args.report_dir)
    compass_refs = load_compass_identifiers(args.facts_dir, args.scorecard_config)
    stored_checks = {
        (summary["phase"], entry["check"]) for summary in summaries for entry in summary["checks"]
    }
    unmatched = compass_refs.keys() - stored_checks
    if unmatched:
        raise ValueError(f"Generated facts have no matching check summary: {sorted(unmatched)}")

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL is required")

    rows = []
    for summary in summaries:
        phase = summary["phase"]
        for entry in summary["checks"]:
            check_id = entry["check"]
            status = check_status(entry)
            fact_ref, entity_ref = compass_refs.get((phase, check_id), (None, None))
            rows.append({
                "run_uid": args.pipeline_run_uid,
                "run_id": args.pipeline_run_id,
                "component_name": args.component_name,
                "git_url": args.git_url,
                "commit_sha": args.commit_sha,
                "started_at": args.started_at,
                "phase": phase,
                "check_id": check_id,
                "status": status,
                "score": None if status == "not_evaluated" else entry.get("score"),
                "source": entry.get("source"),
                "message": entry.get("message") or "",
                "fact_ref": fact_ref,
                "entity_ref": entity_ref,
            })

    if not rows:
        print(f"No checks to store for PipelineRun {args.pipeline_run_id}")
        return

    with create_engine(database_url).begin() as db:
        db.execute(
            text("""
                INSERT INTO public.mcp_check_results
                    (run_uid, run_id, component_name, git_url, commit_sha, started_at,
                     phase, check_id, status, score, source, message, fact_ref, entity_ref)
                VALUES
                    (:run_uid, :run_id, :component_name, :git_url, :commit_sha, :started_at,
                     :phase, :check_id, :status, :score, :source, :message, :fact_ref, :entity_ref)
                ON CONFLICT (run_uid, phase, check_id) DO NOTHING
            """),
            rows,
        )

    print(f"Published check results for PipelineRun {args.pipeline_run_id}")


if __name__ == "__main__":
    main()
