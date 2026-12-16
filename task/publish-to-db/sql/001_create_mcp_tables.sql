-- Apply once to the destination DB; the publishing Task only inserts results.
CREATE TABLE public.mcp_check_results (
    run_uid uuid NOT NULL,
    run_id text NOT NULL,
    component_name text NOT NULL,
    git_url text NOT NULL,
    commit_sha text NOT NULL,
    started_at timestamptz NOT NULL,
    phase text NOT NULL,
    check_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('pass', 'fail', 'not_evaluated')),
    score double precision CHECK (score BETWEEN 0 AND 1),
    source text,
    message text NOT NULL DEFAULT '',
    fact_ref text,
    entity_ref text,
    PRIMARY KEY (run_uid, phase, check_id),
    CHECK (status <> 'not_evaluated' OR score IS NULL)
);

CREATE INDEX mcp_check_results_run_id_idx ON public.mcp_check_results (run_id);
CREATE INDEX mcp_check_results_fact_ref_idx ON public.mcp_check_results (fact_ref);

CREATE VIEW public.mcp_phase_rollups AS
SELECT run_uid, phase,
       count(*) FILTER (WHERE status = 'pass') AS passed_count,
       count(*) FILTER (WHERE status = 'fail') AS failed_count,
       count(*) FILTER (WHERE status = 'not_evaluated') AS not_evaluated_count,
       bool_and(status = 'pass') FILTER (WHERE status <> 'not_evaluated') AS passed
FROM public.mcp_check_results
GROUP BY run_uid, phase;

CREATE VIEW public.mcp_evaluations AS
SELECT DISTINCT ON (run_uid)
       run_uid AS id, run_id, component_name, git_url, commit_sha,
       CASE WHEN bool_or(status = 'fail') OVER (PARTITION BY run_uid)
            THEN 'fail' ELSE 'pass' END AS status,
       started_at
FROM public.mcp_check_results
ORDER BY run_uid, phase, check_id;

CREATE VIEW public.mcp_evaluation_history AS
SELECT e.*,
       row_number() OVER (
           PARTITION BY e.component_name, e.git_url
           ORDER BY e.started_at DESC, e.run_id DESC, e.id DESC
       ) = 1 AS is_latest
FROM public.mcp_evaluations e;

CREATE VIEW public.latest_mcp_evaluations AS
SELECT id, run_id, component_name, git_url, commit_sha, status, started_at
FROM public.mcp_evaluation_history
WHERE is_latest;
