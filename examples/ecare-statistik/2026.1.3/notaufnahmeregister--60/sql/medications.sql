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
    m.[id] AS [medication_row_id],
    m.[fallNummer] AS [reported_hospital_case_number],
    m.[medicationId] AS [reported_medication_id],
    m.[medicationDisplayName] AS [medication_name],
    m.[dateCreation] AS [medication_created_at],
    m.[medicationLastUpdated] AS [medication_updated_at],
    m.[insertedAt] AS [medication_inserted_at],
    m.[dosageValue] AS [reported_dosage_value],
    m.[dosageUnit] AS [reported_dosage_unit],
    NULLIF(TRIM(CONCAT(m.[dosageValue], N' ', m.[dosageUnit])), N'') AS [dose_text]
FROM [Cases] AS c
JOIN [multilocation_REP].[dbo].[AKTIN_Medications_CBF] AS m
    ON CAST(m.[dossierId] AS varchar(128)) = c.[case_id];
