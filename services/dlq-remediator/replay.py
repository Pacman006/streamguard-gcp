import argparse
import os
import re
from pathlib import Path

from shared.events import OrderEvent, strict_json
from shared.publishing import publish

INTEGRAL_CENTS = re.compile(r"-?[0-9]{1,19}(?:\.0+)?")


def prepare(record):
    if not isinstance(record, dict) or not isinstance(record.get("payload"), dict):
        raise ValueError("Replay requires a quarantine record with an object payload")
    payload = dict(record["payload"])
    cents = payload.get("amount_cents")
    if isinstance(cents, str) and INTEGRAL_CENTS.fullmatch(cents):
        payload["amount_cents"] = int(cents.split(".", 1)[0])
    event = OrderEvent.parse_obj(payload)
    signer = record.get("partner_id")
    if record.get("kind") == "ingest_quarantine" and event.partner_id != signer:
        raise ValueError("Replay partner must match the authenticated partner")
    return event


def main():
    parser = argparse.ArgumentParser(description="Validate and replay an edited DLQ record")
    parser.add_argument("record", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        event = prepare(strict_json(args.record.read_bytes()))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.dry_run:
        print("Record validates")
        return
    message_id = publish(
        os.getenv("RAW_TOPIC", "partner-events-raw"),
        event.dict(),
        partner_id=event.partner_id,
        replayed="true",
    )
    print(f"Published replay as Pub/Sub message {message_id}")


if __name__ == "__main__":
    main()
