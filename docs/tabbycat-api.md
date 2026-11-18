# Tabbycat API

Tabbycat posiela spätné väzby do databázy cez autentifikované API.

## Endpoint

Endpoint:

```http
POST /api/tabbycat/feedback/
Authorization: Bearer <TABBYCAT_FEEDBACK_API_TOKEN>
Idempotency-Key: tabbycat-sda:feedback:12345:v1
Content-Type: application/json
```

Import je idempotentný podľa `Idempotency-Key` a podľa dvojice `source_system + feedback_id`. Rovnaký request sa vráti ako replay bez vytvorenia duplicitného feedbacku. Nový idempotency key pre rovnaký `source_system + feedback_id` aktualizuje existujúci feedback.
