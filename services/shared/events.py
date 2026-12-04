import base64
import binascii
import json
import math
import os
import tempfile
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, StrictInt, constr, validator

Identifier = constr(strict=True, min_length=1, max_length=128)
Currency = constr(strict=True, regex=r"^[A-Z]{3}$")
Timestamp = constr(strict=True, regex=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$")


class OrderEvent(BaseModel):
    event_id: Identifier
    partner_id: Identifier
    order_id: Identifier
    amount_cents: StrictInt
    currency: Currency
    event_timestamp: Timestamp

    class Config:
        extra = "forbid"

    @validator("amount_cents")
    def signed_int64(cls, value):
        if not -(2**63) <= value < 2**63:
            raise ValueError("amount_cents is outside the INT64 range")
        return value

    @validator("event_timestamp")
    def valid_timestamp(cls, value):
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value


def json_bytes(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def strict_json(data):
    def reject_constant(value):
        raise ValueError(f"Unsupported JSON constant {value}")

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('Number is outside the supported JSON range')
        return number

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON property")
            result[key] = value
        return result

    return json.loads(data, parse_constant=reject_constant, parse_float=finite_float, object_pairs_hook=unique_object)


def unpack_push(envelope):
    try:
        message = envelope["message"]
        message_id = message["messageId"]
        if not isinstance(message_id, str) or not 0 < len(message_id) <= 128:
            raise ValueError("Invalid message ID")
        attributes = message.get("attributes", {})
        if not isinstance(attributes, dict):
            raise ValueError("Invalid attributes")
        return message_id, base64.b64decode(message["data"], validate=True), attributes
    except (AttributeError, KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise ValueError("Invalid Pub/Sub envelope") from exc


def mask_pii(value):
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if key.casefold() in {"customer_email", "phone"} else mask_pii(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [mask_pii(item) for item in value]
    return value


def atomic_write(path: Path, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            write(output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
