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
),
[VitalWindows] AS (
    SELECT c.[case_id], v.[FensterNummer],
        v.[ZeitpunktVitalparameterAF], v.[VitalparameterAF],
        v.[ZeitpunktVitalparameterSpO2], v.[VitalparameterSpO2],
        v.[ZeitpunktVitalparameterRRsys], v.[VitalparameterRRsys],
        v.[ZeitpunktVitalparameterRRdias], v.[VitalparameterRRdias]
    FROM [Cases] AS c
    JOIN [multilocation_REP].[dbo].[Statistik_CBF_Vitalparameter] AS v
        ON v.[IDEDdossier] = c.[case_id]
),
[Observations] AS (
    SELECT [case_id], [FensterNummer], 'respiration' AS [vital_kind],
        [ZeitpunktVitalparameterAF] AS [measured_at],
        CONCAT([VitalparameterAF], ' /min') AS [respiratory_rate],
        NULL AS [oxygen_saturation], NULL AS [systolic_pressure], NULL AS [diastolic_pressure]
    FROM [VitalWindows]
    WHERE [VitalparameterAF] IS NOT NULL

    UNION ALL

    SELECT [case_id], [FensterNummer], 'spo2', [ZeitpunktVitalparameterSpO2],
        NULL, [VitalparameterSpO2], NULL, NULL
    FROM [VitalWindows]
    WHERE [VitalparameterSpO2] IS NOT NULL

    UNION ALL

    SELECT [case_id], [FensterNummer], 'systolic', [ZeitpunktVitalparameterRRsys],
        NULL, NULL, [VitalparameterRRsys], NULL
    FROM [VitalWindows]
    WHERE [VitalparameterRRsys] IS NOT NULL

    UNION ALL

    SELECT [case_id], [FensterNummer], 'diastolic', [ZeitpunktVitalparameterRRdias],
        NULL, NULL, NULL, [VitalparameterRRdias]
    FROM [VitalWindows]
    WHERE [VitalparameterRRdias] IS NOT NULL
)
SELECT [case_id], CONCAT([FensterNummer], ':', [vital_kind]) AS [vital_id],
    [measured_at], [respiratory_rate], [oxygen_saturation], [systolic_pressure], [diastolic_pressure]
FROM [Observations]
WHERE [measured_at] IS NOT NULL;
