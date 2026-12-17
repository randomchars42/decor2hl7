-- One ODBC date parameter. Keep this cohort identical in all four queries.
WITH [WindowStart] AS (
    SELECT CAST(? AS date) AS [since_date]
),
[Changes] AS (
    SELECT b.[ID] AS [case_id], b.[ZeitpunktLetztesUpdate] AS [written_at]
    FROM [multilocation_REP].[dbo].[Statistik_CBF_Basis] AS b
    CROSS JOIN [WindowStart] AS w
    WHERE b.[ZeitpunktLetztesUpdate] >= w.[since_date]

    UNION ALL

    SELECT CAST(m.[dossierId] AS varchar(128)), m.[insertedAt]
    FROM [multilocation_REP].[dbo].[AKTIN_Medications_CBF] AS m
    CROSS JOIN [WindowStart] AS w
    WHERE m.[insertedAt] >= w.[since_date]

    UNION ALL

    SELECT CAST(m.[dossierId] AS varchar(128)), m.[medicationLastUpdated]
    FROM [multilocation_REP].[dbo].[AKTIN_Medications_CBF] AS m
    CROSS JOIN [WindowStart] AS w
    WHERE m.[medicationLastUpdated] >= w.[since_date]
),
[ChangedDossiers] AS (
    SELECT [case_id], MAX([written_at]) AS [written_at]
    FROM [Changes]
    GROUP BY [case_id]
),
[Cases] AS (
    SELECT b.[ID] AS [case_id], d.[written_at]
    FROM [multilocation_REP].[dbo].[Statistik_CBF_Basis] AS b
    JOIN [ChangedDossiers] AS d ON d.[case_id] = b.[ID]
)
SELECT
    c.[case_id],
    d.[Reihenfolge] AS [diagnosis_rank],
    d.[ICD10] AS [icd10],
    d.[DiagnoseText] AS [diagnosis_text],
    d.[Wahrscheinlichkeit] AS [reported_probability],
    CASE WHEN d.[IstHauptdiagnose] = 1 OR d.[Reihenfolge] > 1
         THEN d.[Reihenfolge] END AS [diagnosis_sequence]
FROM [Cases] AS c
JOIN [multilocation_REP].[dbo].[Statistik_CBF_Diagnosen] AS d
    ON d.[IDEDdossier] = c.[case_id]
WHERE NULLIF(TRIM(d.[ICD10]), '') IS NOT NULL
   OR NULLIF(TRIM(d.[DiagnoseText]), '') IS NOT NULL;
