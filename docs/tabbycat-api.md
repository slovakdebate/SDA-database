# Tabbycat API

Tabbycat sends feedback to the database through an authenticated API.

## Endpoint

```http
POST /api/tabbycat/feedback/
Authorization: Bearer <TABBYCAT_FEEDBACK_API_TOKEN>
Idempotency-Key: tabbycat-sda:feedback:12345:v1
Content-Type: application/json
```

Imports are idempotent by `Idempotency-Key` and by the pair `source_system + feedback_id`. A repeated request is returned as a replay without creating duplicate feedback. A new idempotency key for the same `source_system + feedback_id` updates the existing feedback.
