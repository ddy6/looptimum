# Decision-Trace Examples

- `golden_acquisition_log.jsonl`: deterministic sample acquisition log
- `golden_acquisition_log.md`: field-by-field annotation and generation command
- `cli_transcript.md`: text transcript of `suggest -> evaluate -> ingest -> status`
- `regenerate_golden_log.sh`: one-command regeneration script for the golden log

Current sample characteristics:

- warmup and surrogate-acquisition records
- explicit `surrogate_backend` on every record
- nested `constraint_status` metadata on every record

The export uses normalized synthetic timestamps. To regenerate the golden log:

```bash
bash docs/examples/decision_trace/regenerate_golden_log.sh
```
