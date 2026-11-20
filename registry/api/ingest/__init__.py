from dataclasses import dataclass


@dataclass
class IngestResult:
    """What an ingest produced.

    ``status`` is ``imported`` (new record), ``updated`` (an existing record
    was replaced by a newer payload) or ``replayed`` (same key, same payload,
    nothing written).
    """

    status: str
    obj: object
    event: object
