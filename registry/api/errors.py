"""Error types for the machine API.

Every error leaves the API as one JSON envelope::

    {"error": {"code": "validation_error", "message": "...", "field": "tournament.id"}}

``code`` is a stable machine-readable identifier; ``message`` is English and
meant for logs and the Tabbycat export screen; ``field`` is present when the
error is about one payload field.
"""

from django.http import JsonResponse


class ApiError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message, *, code=None, status=None, field=None, headers=None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status
        self.field = field
        self.headers = headers or {}

    def as_dict(self):
        body = {"code": self.code, "message": self.message}
        if self.field:
            body["field"] = self.field
        return {"error": body}

    def response(self):
        return JsonResponse(self.as_dict(), status=self.status, headers=self.headers)


class PayloadValidationError(ApiError):
    """The request body is well-formed JSON but its content is invalid."""

    status = 400
    code = "validation_error"

    @property
    def status_code(self):  # kept for callers written against the old API
        return self.status


class PayloadConflictError(ApiError):
    """The Idempotency-Key was already used for a different payload."""

    status = 409
    code = "idempotency_conflict"

    @property
    def status_code(self):
        return self.status
