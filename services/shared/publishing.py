import os
from functools import lru_cache

from google.cloud import pubsub_v1

from shared.events import json_bytes


@lru_cache(maxsize=1)
def publisher():
    return pubsub_v1.PublisherClient()


def publish(topic, payload, **attributes):
    client = publisher()
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    path = client.topic_path(project, topic)
    return client.publish(path, json_bytes(payload), **attributes).result(timeout=10)
