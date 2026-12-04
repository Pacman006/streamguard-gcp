import os
import time
from pathlib import Path

from google.api_core.exceptions import AlreadyExists, DeadlineExceeded, ServiceUnavailable
from google.cloud import pubsub_v1


def main():
    if not os.getenv("PUBSUB_EMULATOR_HOST"):
        raise RuntimeError("This bootstrap only provisions the local emulator")
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    publisher = pubsub_v1.PublisherClient()
    subscriber = pubsub_v1.SubscriberClient()
    raw = publisher.topic_path(project, "partner-events-raw")
    dlq = publisher.topic_path(project, "partner-events-dlq")
    for attempt in range(30):
        try:
            for topic in (raw, dlq):
                try:
                    publisher.create_topic(name=topic, retry=None, timeout=2)
                except AlreadyExists:
                    pass
            break
        except (ServiceUnavailable, DeadlineExceeded):
            if attempt == 29:
                raise
            time.sleep(1)

    for name, topic, endpoint in (
        ("streamguard-raw-push", raw, "http://stream-processor:8080/process"),
        ("streamguard-dlq-push", dlq, "http://dlq-remediator:8080/quarantine"),
    ):
        request = {
            "name": subscriber.subscription_path(project, name),
            "topic": topic,
            "push_config": {"push_endpoint": endpoint},
            "ack_deadline_seconds": 60,
        }
        if topic == raw:
            request["dead_letter_policy"] = {"dead_letter_topic": dlq, "max_delivery_attempts": 5}
        try:
            subscriber.create_subscription(request=request, timeout=10)
        except AlreadyExists:
            pass
    for directory in (Path("/data"), Path("/data/quarantine")):
        directory.mkdir(exist_ok=True)
        os.chown(directory, 65532, 65532)
    print("Local topics, subscriptions and evidence volume ready", flush=True)


if __name__ == "__main__":
    main()
