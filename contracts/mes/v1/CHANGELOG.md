# fw.mes.event/1 changes

Within v1 only additive changes are allowed: new optional fields, new event
types, new values in an enum that consumers already treat as "unknown → keep".
Anything that would make an old event invalid, or change the meaning of a
field, goes into `contracts/mes/v2/`.

## 1.4 — tool breaks (laser tool-break monitor on the depaneling router)

MillWright stops on a broken cutter (Panasonic HG-C laser monitor on the
spindle head, or a length / diameter check), parks, marks the cutter BROKEN
in Tool Life and resumes from the interrupted path once it is replaced.
Before 1.4 MES saw only `execution.ended` outcome `aborted`.

- `execution.ended` optional `stop_reason`: `operator`, `estop`,
  `tool_broken`, `interlock`, `alarm`, `power_loss`, `other`. Says why a run
  that did not complete stopped; omitted when the producer does not know. A
  `completed` run has none (new rule `rule:stop_reason`; no earlier event
  carries the field, so none becomes invalid). A run that resumes after the
  cutter is replaced and completes is `completed` without a `stop_reason`;
  the break is in `tool.break_detected`.
- New type `tool.break_detected` (MillWright): `head`, `tool`, `detector`
  (`laser_monitor`, `length_check`, `diameter_check`, `operator`), optional
  `type`, `diameter`, `line`, `path` (depaneling path number), `board`
  (position in the panel, fixture-position names), `cut_m` (cutter life used,
  metres). `execution_id` is the run it happened in; it is not required,
  because a length check at a manual tool change finds breaks outside a run.
- New type `tool.replaced` (MillWright, the Replace button in Tool Life):
  `tool`, `reason` (`broken`, `life_end`, `operator`, `other`), optional
  `head`, `type`, `diameter`, `cut_m`, `life_m`, `usage` (counters as in
  `tool.snapshot`) and `break_event_id` (the break it answers).
  `operator_session_id` is the session that replaced it, null when nobody
  was logged in.
- Additive: consumers keep an unknown `stop_reason`, `detector` or `reason`
  as unknown; a site service older than 1.4 holds `stop_reason` events as
  `newer_contract`; the agent forwards the new types only to a service whose
  `/v1/capabilities` lists them and keeps them in its spool until then.

## 1.3 — network code readers (MES plan P2.1: Keyence SR-X100 over TCP)

- `scan.rejected_local` reason `no_read`: a network code reader was triggered
  but found no code (it sent its no-read string). `partial_len` is 0.
- `scanner.state` state `setup`: a calibration tool (MillWright's Scanner
  setup, or the agent's `--scanner-calibrate`) owns the reader; the agent reads
  nothing from it until it is released.
- `scanner.state` optional `model`, `serial`, `firmware`: what a network reader
  reports about itself (USB scanners keep `usb`).
- Not in this contract, for the record: agents with a TCP scanner add
  `scanner_tcp` to `features` in their status packets (agent PROTOCOL.md).
- Additive: consumers keep an unknown reason or state as unknown; the site
  service holds such events as `newer_contract` until it is updated.
- Plan: agent repo `docs/SCANNER_KEYENCE_SRX_WORK.md`.

## 1.2 — `atc_check` run mode

- `execution.started` mode `atc_check`: an ATC tool pick/drop check run
  (MillWright's generated repeatability program). Machine time, not production:
  like `dryrun` / `frame` / `warmup` it is setup activity and never counts parts
  (plan P4.3). Before 1.2 MillWright sent no execution events for these runs.
  Additive: consumers keep an unknown mode as "not normal" (not production).

## 1.1 — `spool_full` (MES plan P2.4)

- `scan.rejected_local` reason `spool_full`: the agent's MES spool is at its
  disk budget, so a complete scan was not stored (`partial_len` = its length).
  Additive: consumers keep an unknown reason as an unknown rejection.

## 1.0 — first version (MES plan P1.1–P1.3)

- Envelope and 12 event types: `scan.received`, `scan.rejected_local`,
  `scanner.state`, `operator.session_started`, `operator.session_ended`,
  `execution.started`, `execution.ended`, `cycle.observed`,
  `binding.requested`, `binding.cleared`, `tool.snapshot`, `program.version`.
- Standard-library `validate.py`, fixtures and `MANIFEST.sha256`.
