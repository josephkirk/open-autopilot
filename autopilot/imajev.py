"""Client for the local Imajev typed-decision server."""

import base64
import json
import os

import requests
from typesafe_sdk import Image, SystemOneResponse


def encode_state(value):
    """Keep image locations in the state while passing their contents to Imajev."""
    if isinstance(value, Image):
        data = value.data
        if isinstance(data, (str, os.PathLike)):
            with open(data, "rb") as image:
                data = image.read()
        data = bytes(data)
        media = "png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "jpeg"
        return f"data:image/{media};base64," + base64.b64encode(data).decode("ascii")
    if isinstance(value, dict):
        return {key: encode_state(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode_state(item) for item in value]
    return value


class ImajevClient:
    def __init__(self, url=None, timeout=30):
        self.url = (url or os.environ.get("AUTOPILOT_IMAJEV_URL") or "http://127.0.0.1:18765").rstrip("/")
        self.timeout = timeout
        self.decision_timeout = timeout

    def ready(self):
        try:
            response = requests.get(self.url + "/v1/models", timeout=2)
            response.raise_for_status()
            return response.json().get("loaded") is True
        except (requests.RequestException, ValueError, AttributeError):
            return False

    def system_one(self, state, questions, **kwargs):
        payload = {"state": encode_state(state), "questions": {
            name: question.model_dump(mode="json", exclude_none=True) for name, question in questions.items()
        }}
        response = requests.post(self.url + "/v1/systemone", json=payload,
                                 timeout=kwargs.get("timeout", self.timeout))
        response.raise_for_status()
        data = response.json()
        data.setdefault("usage", {"input_tokens": 0, "output_tokens": 0})
        return SystemOneResponse.model_validate_json(json.dumps(data))
