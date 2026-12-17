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
    c.[written_at],
    b.[Fallnummer] AS [hospital_case_number],
    b.[PLZ] AS [postal_code],
    b.[Geschlecht] AS [reported_gender],
    CASE WHEN b.[Geschlecht] IN ('m', 'w') THEN b.[Geschlecht] END AS [gender],
    b.[Versicherung] AS [payer_name],
    b.[VersichertenNummer] AS [insurance_number],
    b.[ZeitpunktAufnahmeSAP] AS [admission_at],
    b.[Zuweisung] AS [referral],
    b.[Transportmittel] AS [reported_transport],
    b.[ZeitpunktTriageInitial] AS [triage_at],
    b.[MTSStufeInitial] AS [mts_level],
    CASE WHEN b.[ZeitpunktTriageInitial] IS NOT NULL OR b.[MTSStufeInitial] IN (1, 2, 3, 4, 5)
         THEN '713009001' END AS [triage_system],
    b.[CEDISPCLName] AS [complaint_text],
    b.[CEDISPCLCode] AS [cedis_code],
    b.[ZeitpunktEreignis] AS [event_at],
    b.[ZeitpunktArztkontakt] AS [first_physician_contact_at],
    b.[Allergien] AS [allergy_text],
    b.[SchmerzintensitaetInitial] AS [pain_nrs],
    b.[Verbleib] AS [reporting_disposition],
    b.[VerbleibQuelle] AS [reporting_disposition_source],
    CASE WHEN b.[DecisionUnitECare] = 0 AND b.[DecisionUnitSAP] = 0
         AND b.[VerbleibQuelle] <> 'SAP_DEFAULT'
         AND b.[Verbleib] IN (
             N'Intern: Normalstation', N'Extern: Normalstation',
             N'Intern: Überwachung', N'Extern: Überwachung'
         ) THEN b.[Verbleib] END AS [transfer_type],
    CASE WHEN b.[DecisionUnitECare] = 0 AND b.[DecisionUnitSAP] = 0
         AND b.[VerbleibQuelle] <> 'SAP_DEFAULT'
         AND b.[Verbleib] IN (
             N'Tod', N'Gegen ärztlichen Rat', N'Abbruch durch Patient',
             N'Nach Hause', N'Zu weiterbehandelndem Arzt', N'Kein Arztkontakt'
         ) THEN b.[Verbleib] END AS [discharge_type],
    CASE WHEN b.[BehandlungsendeQuelle] = 'PATIENT_READY'
         THEN b.[ZeitpunktBehandlungsende] END AS [ready_at],
    CASE WHEN b.[BehandlungsendeBox] = 0 THEN b.[ZeitpunktEntlassung] END AS [departure_at]
FROM [Cases] AS c
JOIN [multilocation_REP].[dbo].[Statistik_CBF_Basis] AS b ON b.[ID] = c.[case_id];
