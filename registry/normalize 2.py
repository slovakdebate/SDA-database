"""Text normalisation shared by models, services and importers.

Kept free of model imports so models can use it without a circular import.
"""

import re
import unicodedata


def normalize_email(value):
    return str(value or "").strip().casefold()


def normalize_lookup_text(value):
    return " ".join(str(value or "").strip().casefold().split())


def normalize_person_name(value):
    """Lower-case, accent-free, punctuation-free name for matching people."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[^0-9A-Za-z]+", " ", text.casefold())
    return " ".join(text.split())
