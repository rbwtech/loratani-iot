import json
import logging
from urllib.parse import urlsplit

import paho.mqtt.client as mqtt

from app.config import Settings

logger = logging.getLogger("loratani-iot")

# Node hanya menunggu ACK 1 detik, jadi konfirmasi broker harus lebih cepat dari itu.
CONFIRM_TIMEOUT_SECONDS = 0.5


class MqttPublisher:
    """Koneksi ke broker lewat WebSocket. Tersambung ulang sendiri bila putus."""

    def __init__(self, settings: Settings):
        url = urlsplit(settings.mqtt_url)
        secure = url.scheme == "wss"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, transport="websockets")
        self.client.username_pw_set(settings.mqtt_user, settings.mqtt_password.get_secret_value())
        self.client.ws_set_options(path=url.path.rstrip("/") or "/loratani")
        if secure:
            self.client.tls_set()
        self.client.on_connect = lambda *args: logger.info("Master  MQTT: %s", args[3])
        self.client.on_disconnect = lambda *args: logger.warning("Master  MQTT putus: %s", args[3])
        self.client.reconnect_delay_set(1, 10)
        # Cloudflare menutup WebSocket yang diam sekitar 100 detik.
        self.client.connect_async(url.hostname, url.port or (443 if secure else 80), keepalive=30)
        self.client.loop_start()

    def is_connected(self) -> bool:
        return self.client.is_connected()

    def publish(self, topic: str, payload: dict) -> bool:
        try:
            info = self.client.publish(topic, json.dumps(payload), qos=1)
            info.wait_for_publish(CONFIRM_TIMEOUT_SECONDS)
            return info.is_published()
        except (RuntimeError, ValueError):
            return False
