## Column notes
Things the column list doesn't tell you. Edit this file to teach Mya about the table.

- Each row is one job listing. About 1,800 listings were scraped twice, so count listings with
  `COUNT(DISTINCT uuid)`, never `COUNT(*)`. `SUM(number_of_vacancies)` counts open positions
  instead; use it only when the question asks about headcount, vacancies or openings.
- `title` is free text. Match it with `LOWER(title) LIKE '%data analyst%'`, never `=`.
- `salary_min` and `salary_max` are monthly SGD. For one representative figure use the midpoint
  `(salary_min + salary_max) / 2`. A few outliers reach SGD 250k-350k a month, so prefer medians
  (`APPROX_QUANTILES(x, 2)[OFFSET(1)]`) to averages, and say so if you report a `MAX`.
- `employer_name` is who posted the listing, often a recruitment agency. The real employer is
  `hiring_company_name` when `is_posted_on_behalf` is true. For "which company is hiring" use
  `COALESCE(NULLIF(hiring_company_name, ''), employer_name)`.
- `skills_pipe` lists all extracted skills, pipe-separated (`Python|SQL|Java`). To count or rank
  skills, split first: `FROM {table}, UNNEST(SPLIT(skills_pipe, '|')) AS skill GROUP BY skill`.
  `key_skills_pipe` is a shorter list of headline skills.
- `categories` (industry tags) and `employment_types` are pipe-separated too; split them the
  same way when counting.
- `region` is one of Singapore's 5 planning regions or `Overseas`. No column contains the word
  "Singapore". Filter `is_overseas = false` only when the question separates local from overseas.
- `position_levels` is one seniority level per listing, safe to `GROUP BY`.
  `min_years_experience` is a whole number.
- `original_posting_date` is when a listing was first posted (not `new_posting_date`). The table
  is a snapshot of currently open listings, not a history.
- `lat`/`lng` of 0 means unknown. `employer_employee_count` of 0 means unknown.
- `ssoc_code`, `ssoc_version`, `occupation_id`, `ssec_eqa`, `ssec_fos` and `employer_ssic` are
  government classification codes; don't filter on them unless the user gives a code.
- `working_hours`, `other_requirements` and `shift_pattern` are always blank; `is_hide_salary` and
  `salary_type` are constant. Don't use them.

## Getting good answers
- Industry questions ("tech jobs", "finance jobs") filter on `categories`, not on words in the
  title: `LOWER(categories) LIKE '%information technology%'`. A title containing "tech" can be a
  legal or compliance role. If unsure which categories exist, query the distinct values first.
- Monthly salaries above SGD 50,000 are almost always data errors or annual figures. Exclude
  `salary_max > 50000` when ranking jobs or describing typical pay, and say you did.
- When ranking titles or companies, only include those with at least 5 listings
  (`HAVING COUNT(DISTINCT uuid) >= 5`), otherwise single unusual listings top the list. Report the
  listing count next to each figure.
- Titles are free text and often long ("Head of IT | Lead Architect | E-commerce"). For "which
  roles" questions, group by a few clear keywords (for example "data engineer", "software
  engineer") rather than by the raw title.

## Example queries
Median monthly salary for data scientists:
```sql
SELECT APPROX_QUANTILES((salary_min + salary_max) / 2, 2)[OFFSET(1)] AS median_salary
FROM {table}
WHERE LOWER(title) LIKE '%data scientist%'
```

Top 5 companies hiring software engineers:
```sql
SELECT COALESCE(NULLIF(hiring_company_name, ''), employer_name) AS company,
  COUNT(DISTINCT uuid) AS listings
FROM {table}
WHERE LOWER(title) LIKE '%software engineer%'
GROUP BY company
ORDER BY listings DESC
LIMIT 5
```

Most requested skills for data analysts:
```sql
SELECT skill, COUNT(DISTINCT uuid) AS listings
FROM {table}, UNNEST(SPLIT(skills_pipe, '|')) AS skill
WHERE LOWER(title) LIKE '%data analyst%'
GROUP BY skill
ORDER BY listings DESC
LIMIT 10
```

Top-paying tech roles, ignoring outliers and one-off listings:
```sql
SELECT title, COUNT(DISTINCT uuid) AS listings,
  APPROX_QUANTILES((salary_min + salary_max) / 2, 2)[OFFSET(1)] AS median_salary
FROM {table}
WHERE LOWER(categories) LIKE '%information technology%' AND salary_max <= 50000
GROUP BY title
HAVING COUNT(DISTINCT uuid) >= 5
ORDER BY median_salary DESC
LIMIT 10
```
