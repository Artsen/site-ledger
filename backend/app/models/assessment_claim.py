"""SQLite claim boundary shared by migration 0034 and fresh metadata creation."""

CLAIM_GUARD = "frozen_assessment_worker_v1"
CREATE_CLAIM_GUARD = """
CREATE TRIGGER frozen_assessment_worker_v1
BEFORE UPDATE OF status, worker_id ON background_jobs
WHEN OLD.status = 'queued' AND NEW.status = 'running'
 AND json_type(NEW.payload_json, '$.public_assessment_policy') IS NOT NULL
 AND NOT EXISTS (
   SELECT 1 FROM worker_instances w
   WHERE w.worker_id = NEW.worker_id AND w.status = 'online' AND w.concurrency > 0
   AND json_extract(NEW.payload_json, '$.public_assessment_policy') = 'public-assessment-browser-v1'
   AND json_type(NEW.payload_json, '$.public_assessment_contract') = 'object'
   AND NOT EXISTS (
       SELECT key, value FROM json_each(w.metadata_json, '$.browser.public_assessment')
       EXCEPT SELECT key, value FROM json_each(NEW.payload_json, '$.public_assessment_contract')
   )
   AND json_extract(w.metadata_json, '$.browser.public_assessment.version')
       = 'public-assessment-browser-v1'
   AND json_extract(w.metadata_json, '$.browser.public_assessment.transport')
       = 'pinned-single-hop-v1'
   AND json_extract(w.metadata_json, '$.browser.public_assessment.browser_network') = 'offline'
   AND json_extract(w.metadata_json, '$.browser.public_assessment.methods') = '["GET"]'
   AND json_extract(w.metadata_json, '$.browser.public_assessment.closure') = 'seal-before-close-v1'
   AND json_extract(w.metadata_json, '$.browser.engine') = 'chromium'
   AND json_type(w.metadata_json, '$.browser.chromium_installed') = 'true'
   AND json_extract(w.metadata_json, '$.browser.browser_policy_version') = '2'
   AND json_type(w.metadata_json, '$.browser.browser_version') = 'text'
   AND length(trim(json_extract(w.metadata_json, '$.browser.browser_version'))) > 0
   AND json_type(w.metadata_json, '$.browser.playwright_version') = 'text'
   AND length(trim(json_extract(w.metadata_json, '$.browser.playwright_version'))) > 0
 )
BEGIN
 SELECT RAISE(IGNORE);
END
"""

# Migration 0034 imports the original constants. Keep them unchanged so the
# historical upgrade and downgrade remain reproducible. Migration 0035 and
# fresh databases use this separately named, stricter boundary.
CLAIM_GUARD_V2 = "frozen_assessment_worker_v2"
CREATE_CLAIM_GUARD_V2 = (
    CREATE_CLAIM_GUARD.replace(CLAIM_GUARD, CLAIM_GUARD_V2)
    .replace("public-assessment-browser-v1", "public-assessment-browser-v2")
    .replace(
        "   AND json_extract(w.metadata_json, '$.browser.public_assessment.version')",
        """   AND json_type(w.metadata_json, '$.browser.public_assessment') = 'object'
   AND (SELECT COUNT(*) FROM json_each(w.metadata_json, '$.browser.public_assessment')) = 5
   AND (SELECT COUNT(*) FROM json_each(NEW.payload_json, '$.public_assessment_contract')) = 5
   AND NOT EXISTS (
       SELECT key, value FROM json_each(NEW.payload_json, '$.public_assessment_contract')
       EXCEPT SELECT key, value FROM json_each(w.metadata_json, '$.browser.public_assessment')
   )
   AND json_extract(w.metadata_json, '$.browser.public_assessment.version')""",
    )
)
