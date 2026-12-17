# ECare CBF input for AKTIN 2026.1.3

This site bundle reads the CBF results in `multilocation_REP.dbo`. It uses
the ECare reporting schema from local `ecare-statistik` main at `aa9dab2`
and the supplied column list for `AKTIN_Medications_CBF`. Use the compiled
`2026.1.3` workspace with transaction
`2.16.840.1.113883.2.6.60.3.4.60@2026-03-25T00:00:00` and its reviewed
CDA mapping and lock.

| SQL file | Output | Relationship |
|---|---|---|
| [cases.sql](sql/cases.sql) | `cases.csv` | One row per `Statistik_CBF_Basis.ID`. The same dossier ID supplies the episode number. The SAP case number is a separate identifier. |
| [diagnoses.sql](sql/diagnoses.sql) | `diagnoses.csv` | One row per diagnosis with a code or description. `Reihenfolge` identifies occurrences within a snapshot. Rank 1 supplies the leading-diagnosis indicator only when explicitly marked. |
| [vitals.sql](sql/vitals.sql) | `vitals.csv` | One row per retained respiratory rate, SpO₂ or pressure component with its own measurement time. The key combines the reporting window and measurement kind. |
| [medications.sql](sql/medications.sql) | `medications.csv` | `dossierId` joins to the ECare dossier ID and `id` identifies a medication row within that dossier. Product name and dose wording feed the existing medication mappings. |

[csv-mapping.json](csv-mapping.json) binds the SQL aliases to dataset paths.
[codes-mapping.json](codes-mapping.json) defines the site aliases for referral,
disposition, and administrative gender. [site.json](site.json) configures the
ODBC adapter and repeated input sources.

Each query takes one inclusive lower-bound date (`?`). A dossier qualifies
when the reporting row was recalculated or a medication row has an insert or
update timestamp on or after that date. Once a dossier qualifies, all its
available related rows are read, including older medications. The manifest's
`snapshot_max_ts` is the maximum of the case rows' `written_at` values. Use a
consistent replica state across the four reads and set an earlier `--since`
for a backfill. The default window is 90 days.

## Mapping decisions to review

- Medication product name uses `medicationDisplayName`. The dose wording
  combines the supplied value and unit and retains each separately in the
  snapshot. Confirm the unit vocabulary and per-dose semantics before enabling
  structured dosage. The feed's column list gives no code system for
  `medicationId`, administration time, or order/administration status.
  Leave the code and administration time unassigned. Fill the medication
  mood and status settings only after confirming the row semantics. The
  rehearsal with two medications exposed a renderer limitation: a scalar
  site mood fallback fills the first occurrence and leaves the second
  `moodCode` required. The extract retains both rows.
- Use the recorded CEDIS label and code from the first complaint pair. Check
  representative codes against the selected CEDIS domain. Add the source for
  the emergency history and organization-scoped patient identifier when
  available. ECare dossier IDs identify visits. Referral values outside the
  supplied aliases and accepted domain surface in input validation.
- Use SAP admission, the calculated initial MTS and first physician contact
  from the reporting worker, and the original event time. Send readiness only
  when its source is `PATIENT_READY` and departure only when the reporting
  departure comes from `DateDeparture`. Disposition codes use explicit
  destinations and exclude SAP defaults and cases with a DU indicator.
- Local gender `d` is retained in the snapshot for review. The coded
  mapping covers `m` and `w`. Diagnosis probability remains available for
  review pending an ICD certainty crosswalk. Heart rate requires the ECG
  method and temperature requires the measurement site to be established.
  GCS requires an occurrence link between its components. Lab, radiology, and
  isolation require further evidence for this profile.
- CDA rendering requires narrative content including Transport,
  Notfallanamnese, Klinische Basisinformationen, and Diagnostik. The reporting
  transport label is available as `reported_transport`. Supply admitted
  2026.1.3 transport values or an approved mapping that preserves the reporting
  fact, along with reviewed content for the remaining required sections.
  `check-input` validates the dataset before these CDA requirements apply.

## Extract and check

1. Copy the bundle to a site configuration directory. Confirm the table and
   column metadata on the read replica, including the medication timestamp
   types, the dossier key correspondence, and non-null unique medication row
   IDs per dossier. Verify the source timestamps use the configured
   `Europe/Berlin` wall clock.
2. Provide an ODBC driver and read-only DSN or connection string through
   `DECOR2HL7_ECARE_CBF_DSN`. Set the site's approved organization, identifier
   roots, author, confidentiality, and medication settings in `site.json`.
3. Use the directory containing the three JSON files and `sql/` as
   `--site-config`.

```bash
decor2hl7 --root "$aktin_workspace" check --site-config "$cbf_bundle"
decor2hl7 --root "$aktin_workspace" extract-source --site-config "$cbf_bundle" \
  --output "$new_snapshot" --since 2026-12-01
decor2hl7 --root "$aktin_workspace" check-input --site-config "$cbf_bundle" \
  --input "$new_snapshot"
```

These commands check configuration, publish a source snapshot, and validate
normalized input. Use a separate rehearsal workspace to check rendered CDA
and receiver acceptance.
