# Runbook: roll a model back

**When:** a promoted model misbehaves: corrections jump on the weekly report, the fallback share
alert fires, or users report wrong foods (prd/03 §10.3, §11).

1. **Roll back** (one transaction, prd/01 §6.1):

       python -m scripts.promote_model food_classifier --roll-back

   It serves the version that served before and retires the current one. Use the task that
   misbehaves: `food_classifier`, `segmenter`, `food_gate`, `container` or `reference_detector`.
2. **Wait 60 seconds** (the registry's poll), then check every inference instance:

       curl -s http://<inference-host>:8001/ready   # "models" shows the version ids

3. **Confirm** on `GET /ready` of each instance that the old version id is back, and that
   recognitions succeed (`/v1/recognitions` p95 in the dashboards).
4. **Record** what happened in the incident log, with the version ids, and open a ticket to
   investigate the retired candidate before it's promoted again.

**To promote a specific version instead:** `python -m scripts.promote_model <task> <version>`.
**Never** edit `ml.model_version` by hand: the partial unique index allows one serving version
per task, and the scripts keep retire and promote in one transaction.
