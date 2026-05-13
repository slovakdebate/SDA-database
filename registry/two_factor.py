import base64
import hashlib
import hmac
import os
import struct
import time
from urllib.parse import quote


TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6


def generate_totp_secret():
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def _secret_bytes(secret):
    padding = "=" * ((8 - len(secret) % 8) % 8)
    return base64.b32decode(f"{secret}{padding}", casefold=True)


def counter_for_time(for_time=None):
    timestamp = int(for_time if for_time is not None else time.time())
    return timestamp // TOTP_PERIOD_SECONDS


def totp_code(secret, counter):
    digest = hmac.new(
        _secret_bytes(secret),
        struct.pack(">Q", counter),
        hashlib.sha1,
    ).digest()
    offset = digest[-1] & 0x0F
    truncated = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(truncated % (10**TOTP_DIGITS)).zfill(TOTP_DIGITS)


def verify_totp_code(secret, code, last_verified_counter=None, for_time=None, window=1):
    normalized = "".join(str(code or "").split())
    if not normalized.isdigit() or len(normalized) != TOTP_DIGITS:
        return None

    current_counter = counter_for_time(for_time)
    for counter in range(current_counter - window, current_counter + window + 1):
        if last_verified_counter is not None and counter <= last_verified_counter:
            continue
        if hmac.compare_digest(totp_code(secret, counter), normalized):
            return counter
    return None


def otpauth_uri(user, secret, issuer="SDA Rozhodcovská databáza"):
    label = f"{issuer}:{user.get_username()}"
    return (
        "otpauth://totp/"
        f"{quote(label)}?secret={quote(secret)}&issuer={quote(issuer)}"
        f"&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD_SECONDS}"
    )
