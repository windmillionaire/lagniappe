# External Agent API Examples

Runnable cURL and Python examples for direct `/api/v1` REST clients. For full
contracts, security boundaries, and MCP tool details, see
[AI_EXTERNAL_API.md](AI_EXTERNAL_API.md) and
[AI_EXTERNAL_API_MCP.md](AI_EXTERNAL_API_MCP.md).

## File organization cURL example

In an interactive Bash session, read the API key without echoing it or saving it
to shell history. Keep shell tracing off and exclude credentials and upload
session URLs from shared captures:

```bash
read -r -s -p 'Lagniappe API key: ' LAGNIAPPE_API_KEY
printf '\n'
export LAGNIAPPE_API_KEY
export LAGNIAPPE_URL='https://your-app.example'

curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  "$LAGNIAPPE_URL/api/v1/me"

curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"instructions":"Organize the uploaded records into pages."}' \
  "$LAGNIAPPE_URL/api/v1/plans"
```

Save the returned Plan `id`, `contract_url`, `submit_url`, and `status_url` into
`PLAN_ID`, `CONTRACT_URL`, `SUBMIT_URL`, and `STATUS_URL`. Follow those
canonical URLs instead of reconstructing paths, and copy the upload-session
response's top-level `upload_batch_id` into `UPLOAD_BATCH_ID`:

```bash
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"files":[{"filename":"records.pdf","content_type":"application/pdf","size":12345}]}' \
  "$LAGNIAPPE_URL/api/v1/plans/$PLAN_ID/uploads"
```

Write `url = "<session_url>"` into a mode-`600` curl config file so the signed
upload URL never appears in command arguments or logs, and send the file bytes
without an `Authorization` header:

```bash
curl --disable --proto '=https' --silent --show-error --fail \
  --connect-timeout 10 --max-time 240 \
  --request PUT --header 'Content-Type: application/pdf' \
  --upload-file records.pdf --config /tmp/private-upload.curl \
  --output /dev/null --write-out '%{http_code}\n'
```

Require HTTP `200` or `201` (an error, timeout, or `308` leaves the batch
pending), delete `/tmp/private-upload.curl`, then finalize the batch:

```bash
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d "{\"upload_batch_id\":\"$UPLOAD_BATCH_ID\"}" \
  "$LAGNIAPPE_URL/api/v1/plans/$PLAN_ID/uploads/finalize"
```

Fetch filing guidance, inspect workspace targets, fetch the current contract,
and submit the proposal:

```bash
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"arguments":{"task":"filing"}}' \
  "$LAGNIAPPE_URL/api/v1/plans/$PLAN_ID/tools/get_guidelines"

curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  "$CONTRACT_URL"

curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  -H 'Content-Type: application/json' \
  --data-binary @submission.json \
  "$SUBMIT_URL"
```

Present the returned `preview_url` so the user can review and approve the
proposal on the authenticated website (unless auto-execute or experiments
`execute_plan` applies). Poll `STATUS_URL` later if needed:

```bash
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $LAGNIAPPE_API_KEY" \
  "$STATUS_URL"
```

### Example `submission.json`

Every `required_file_refs` entry must appear once in `file_usage` (`organize`,
`evidence`, `page_image`, or `document_image`). Organized uploads require an
attachment action and one `summarize_file` action with two distinct retrieval
terms (case-only duplicates are rejected); `page_image` uploads must be used in
`set_page_image` and `document_image` uploads must be embedded inline in
`create_page`, `append_page_document`, or `replace_page_document`
`document_markdown` as `![alt](doc-image:hash:<12-character-hash>)` (neither
requires an attachment or summary action):

```json
{
  "contract_version": 12,
  "file_usage": [{"file": "hash:012345abcdef", "usage": "organize"}],
  "proposal": {
    "summary": "File the annual inspection record on a new page.",
    "confidence": 0.94,
    "issues": [],
    "actions": [
      {"id": "page", "type": "create_page", "data": {"name": "Annual Inspection"}},
      {"id": "summary", "type": "summarize_file", "data": {
        "file": "hash:012345abcdef", "summary": "Record of the annual inspection.",
        "retrieval_terms": ["annual", "inspection"], "search": true
      }},
      {"type": "attach_file", "depends_on": ["page"], "data": {
        "file": "hash:012345abcdef", "entity_action": "page"
      }}
    ]
  }
}
```

## Python client skeleton

```python
from pathlib import Path
import os
import requests

base = os.environ["LAGNIAPPE_URL"].rstrip("/") + "/api/v1"
session = requests.Session()
session.headers["Authorization"] = f"Bearer {os.environ['LAGNIAPPE_API_KEY']}"


def api_json(method, url, **kwargs):
    response = session.request(
        method, url, timeout=(10, 240), allow_redirects=False, **kwargs
    )
    response.raise_for_status()
    if not 200 <= response.status_code < 300:
        raise RuntimeError("Unexpected API response; inspect before continuing.")
    return response.json()


plan = api_json(
    "POST",
    f"{base}/plans",
    json={"instructions": "Organize these files."},
)

path = Path("records.pdf")
upload_batch = api_json(
    "POST",
    f"{base}/plans/{plan['id']}/uploads",
    json={"files": [{
        "filename": path.name,
        "content_type": "application/pdf",
        "size": path.stat().st_size,
    }]},
)
upload = upload_batch["uploads"][0]

with path.open("rb") as source:
    transfer = requests.put(
        upload["session_url"],
        data=source,
        headers={"Content-Type": "application/pdf"},
        timeout=(10, 240),
        allow_redirects=False,
    )
if transfer.status_code not in (200, 201):
    raise RuntimeError("Upload incomplete; do not finalize this batch.")

api_json(
    "POST",
    f"{base}/plans/{plan['id']}/uploads/finalize",
    json={"upload_batch_id": upload_batch["upload_batch_id"]},
)
# Reuse this catalog for the rest of the run. Do not persist it as an HTTP cache.
tools = api_json("GET", f"{base}/tools")
filing_guidelines = api_json(
    "POST",
    f"{base}/plans/{plan['id']}/tools/get_guidelines",
    json={"arguments": {"task": "filing"}},
)["result"]
contract = api_json("GET", plan["contract_url"])
# Give the model the plan, tools, shared filing guidance, and contract.
# Run requested reads; settle structure first; then apply form_autofill and
# exact schemas to add final values before POSTing to plan["submit_url"].
```
