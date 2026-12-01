"""REQ-002 AC-3 and AC-4: the deterministic SQL checker."""

from __future__ import annotations

import pytest

from app.mcp_servers.jobs_bq.checker import SqlRejected, check_sql

TABLE = "skillup-506706.databricks_mcf_jobs.mcf_jobs"
T = f"`{TABLE}`"

REJECTED = [
    # Not parseable / not exactly one statement
    "SELEC title FROM x",
    "SELECT title FROM",
    "",
    "   ;  ",
    f"SELECT title FROM {T}; SELECT uuid FROM {T}",
    f"SELECT title FROM {T}; DROP TABLE {T}",
    f"SELECT title FROM {T} /* comment */; DELETE FROM {T} WHERE true",
    f"SELECT title FROM {T};\n-- looks like a comment\nDROP TABLE {T}",
    # Writes, schema changes, access, export, load, scripting
    f"INSERT INTO {T} (title) VALUES ('x')",
    f"insert into {T} (title) values ('x')",
    f"UPDATE {T} SET title = 'x' WHERE true",
    f"DELETE FROM {T} WHERE true",
    f"MERGE {T} t USING {T} s ON t.uuid = s.uuid WHEN MATCHED THEN DELETE",
    f"TRUNCATE TABLE {T}",
    f"CREATE TABLE `skillup-506706.databricks_mcf_jobs.copy` AS SELECT title FROM {T}",
    "CREATE TEMP FUNCTION f(x INT64) AS (x)",
    f"CREATE TEMP FUNCTION f(x INT64) AS (x); SELECT f(1) FROM {T}",
    f"DROP TABLE {T}",
    f"ALTER TABLE {T} ADD COLUMN x INT64",
    f"GRANT `roles/bigquery.dataViewer` ON TABLE {T} TO 'user:a@example.com'",
    f"REVOKE `roles/bigquery.dataViewer` ON TABLE {T} FROM 'user:a@example.com'",
    f"EXPORT DATA OPTIONS(uri='gs://bucket/*.csv', format='CSV') AS SELECT title FROM {T}",
    f"LOAD DATA INTO {T} FROM FILES(format='CSV', uris=['gs://bucket/x.csv'])",
    "CALL `skillup-506706.databricks_mcf_jobs.proc`()",
    "EXECUTE IMMEDIATE 'DROP TABLE x'",
    "DECLARE x INT64 DEFAULT 1",
    "SET @@query_label = 'x'",
    f"BEGIN SELECT title FROM {T}; END",
    f"BEGIN TRANSACTION; DELETE FROM {T} WHERE true; COMMIT TRANSACTION",
    f"WITH gone AS (DELETE FROM {T} WHERE true) SELECT 1",
    # Other tables, wildcard tables, INFORMATION_SCHEMA, unqualified names
    "SELECT title FROM `skillup-506706.databricks_mcf_jobs.other_table`",
    "SELECT title FROM `other-project.databricks_mcf_jobs.mcf_jobs`",
    "SELECT title FROM `skillup-506706.databricks_mcf_jobs.mcf_*`",
    "SELECT table_name FROM `skillup-506706.databricks_mcf_jobs.INFORMATION_SCHEMA.TABLES`",
    "SELECT table_name FROM `region-asia-southeast1`.INFORMATION_SCHEMA.TABLES",
    "SELECT title FROM mcf_jobs",
    "SELECT title FROM `SKILLUP-506706.DATABRICKS_MCF_JOBS.MCF_JOBS`",
    f"SELECT a.title FROM {T} a JOIN `skillup-506706.secret.users` u ON a.uuid = u.id",
    "SELECT title FROM (SELECT title FROM `skillup-506706.secret.users`)",
    f"SELECT title FROM {T} WHERE uuid IN (SELECT id FROM `skillup-506706.secret.users`)",
    # SELECT *
    f"SELECT * FROM {T}",
    f"select   *   from {T}",
    f"SELECT j.* FROM {T} j",
    f"SELECT * EXCEPT (description_html) FROM {T}",
    f"WITH t AS (SELECT * FROM {T}) SELECT title FROM t",
    # Table functions, UDFs, outside reach, ML/AI/KEYS/AEAD/VECTOR_SEARCH
    "SELECT x FROM EXTERNAL_QUERY('conn', 'SELECT 1')",
    "SELECT external_query('conn', 'SELECT 1')",
    f"SELECT `skillup-506706.databricks_mcf_jobs.my_udf`(title) FROM {T}",
    "SELECT ML.PREDICT(MODEL `skillup-506706.d.m`, (SELECT 1))",
    "SELECT x FROM ML.PREDICT(MODEL `skillup-506706.d.m`, (SELECT 1))",
    "SELECT ml.generate_text('x')",
    "SELECT AI.GENERATE('write a poem')",
    "SELECT KEYS.NEW_KEYSET('AEAD_AES_GCM_256')",
    "SELECT AEAD.ENCRYPT(k, 'x', 'a') FROM (SELECT b'' AS k)",
    f"SELECT base.title FROM VECTOR_SEARCH(TABLE {T}, 'emb', (SELECT [1.0] AS emb))",
]

VALID = [
    f"SELECT title FROM {T} LIMIT 5",
    f"select title from {T} where lower(title) like '%data analyst%' limit 10",
    f"SELECT COUNT(DISTINCT uuid) AS listings FROM {T}",
    f"SELECT COUNT(*) AS rows_total FROM {T}",
    f"SELECT region, COUNT(DISTINCT uuid) n FROM {T} GROUP BY region ORDER BY n DESC",
    f"""SELECT skill, COUNT(DISTINCT uuid) AS listings
        FROM {T}, UNNEST(SPLIT(skills_pipe, '|')) AS skill
        WHERE LOWER(title) LIKE '%data analyst%'
        GROUP BY skill ORDER BY listings DESC LIMIT 10""",
    f"""SELECT title, salary_max,
        ROW_NUMBER() OVER (PARTITION BY position_levels ORDER BY salary_max DESC) AS rn
        FROM {T}""",
    f"""WITH ds AS (SELECT uuid, (salary_min + salary_max) / 2 AS mid FROM {T}
        WHERE LOWER(title) LIKE '%data scientist%')
        SELECT APPROX_QUANTILES(mid, 2)[OFFSET(1)] AS median FROM ds""",
    f"""SELECT COALESCE(NULLIF(hiring_company_name, ''), employer_name) AS company,
        COUNT(DISTINCT uuid) AS listings FROM {T}
        GROUP BY company ORDER BY listings DESC LIMIT 5""",
    f"SELECT title FROM {T} WHERE is_overseas = false UNION ALL SELECT title FROM {T} LIMIT 3",
    f"SELECT SAFE_DIVIDE(SUM(salary_max), COUNT(DISTINCT uuid)) AS avg_max FROM {T}",
    f"SELECT j.title FROM {T} AS j WHERE j.min_years_experience >= 5 -- seniors only",
    "SELECT title FROM skillup-506706.databricks_mcf_jobs.mcf_jobs LIMIT 1",
    f"""SELECT DATE_TRUNC(original_posting_date, MONTH) AS m, COUNT(DISTINCT uuid)
        FROM {T} GROUP BY m""",
]


@pytest.mark.req("REQ-002.AC-3", "REQ-002.AC-4")
@pytest.mark.parametrize("sql", REJECTED)
def test_checker_rejects(sql: str) -> None:
    with pytest.raises(SqlRejected):
        check_sql(sql, TABLE)


@pytest.mark.req("REQ-002.AC-3", "REQ-002.AC-4")
@pytest.mark.parametrize("sql", VALID)
def test_checker_accepts_analytical_queries(sql: str) -> None:
    checked = check_sql(sql, TABLE)
    # What BigQuery runs is the regenerated, checked query, and it passes the checker again.
    assert check_sql(checked, TABLE) == checked


@pytest.mark.req("REQ-002.AC-4")
def test_enough_cases_are_covered() -> None:
    assert len(REJECTED) >= 30
    assert len(VALID) >= 10


@pytest.mark.req("REQ-002.AC-9")
@pytest.mark.parametrize(
    ("sql", "hint"),
    [
        (f"SELECT * FROM {T}", "Name the columns"),
        ("SELECT title FROM `skillup-506706.x.y`", TABLE),
        (f"DELETE FROM {T} WHERE true", "read-only"),
        (f"SELECT 1 FROM {T}; SELECT 2 FROM {T}", "exactly one"),
        ("SELECT (", "parsed"),
        ("SELEC x", "SELECT query"),
    ],
)
def test_rejections_tell_the_model_what_to_fix(sql: str, hint: str) -> None:
    with pytest.raises(SqlRejected) as caught:
        check_sql(sql, TABLE)
    assert hint in str(caught.value)
