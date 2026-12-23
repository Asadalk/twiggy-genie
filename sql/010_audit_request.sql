-- Which HTTP request (e.g. one chat message) caused this tool call. Nullable: older code does not write it.
ALTER TABLE tool_audit ADD COLUMN IF NOT EXISTS request_id text;
CREATE INDEX IF NOT EXISTS tool_audit_request ON tool_audit(request_id) WHERE request_id IS NOT NULL;
