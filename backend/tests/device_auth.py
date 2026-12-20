"""לקוח בדיקות ששולח לבד את מפתח המכשיר של החדר שבהודעה (#114), כמו לוח אמיתי בחדר."""

import os

from fastapi.testclient import TestClient

from device_keys import KEY_HEADER, SECRET_ENV, device_key

os.environ.setdefault(SECRET_ENV, "test-device-secret")

READINGS_URL = "/api/sensors/readings"


class DeviceClient(TestClient):
    def post(self, url, *args, **kwargs):
        body = kwargs.get("json")
        if url == READINGS_URL and isinstance(body, dict) and "room_id" in body:
            kwargs["headers"] = {KEY_HEADER: device_key(body["room_id"]), **(kwargs.get("headers") or {})}
        return super().post(url, *args, **kwargs)
