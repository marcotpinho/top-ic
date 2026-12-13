import json
import sys
from pathlib import Path

import chao_campaign_jobs as campaign
from topcc.core.application.result_io import result_path

reconcile = campaign.reconcile

def reuse_validated_result(job, record):
    if record.get("status") == "completed" and record.get("artifact_dir"):
        output = Path(record["artifact_dir"])
        if output.is_relative_to(job["output_dir"]):
            try:
                validation_path = output / "validation.json"
                validation = json.loads(validation_path.read_text())
                identity = json.loads((output / "job-info.json").read_text())
                artifacts = campaign.required_artifacts(job, output)
                if (
                    validation.get("status") == "passed"
                    and validation.get("exit_code") == 0
                    and identity.get("job_id") == job["job_id"]
                    and identity["identity"]["cwd"] == job["cwd"]
                    and all(path.is_file() and path.stat().st_size for path in artifacts)
                    and result_path(output / "result.json").stat().st_mtime <= validation_path.stat().st_mtime
                ):
                    return record, "complete"
            except (OSError, ValueError, KeyError):
                pass
    return reconcile(job, record)

campaign.reconcile = reuse_validated_result
raise SystemExit(campaign.main())
