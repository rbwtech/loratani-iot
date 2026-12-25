import time
from dataclasses import asdict

from app.domain.packet import pack_ack, unpack_telemetry
from app.domain.ports import Cipher, Publisher, Reception

TOPIC = "loratani/node/{id}/telemetry"


class MasterService:
    """Master gateway: terima paket LoRa, teruskan ke MQTT, lalu balas ACK (Blueprint lembar 08)."""

    def __init__(self, publisher: Publisher, cipher: Cipher):
        self.publisher = publisher
        self.cipher = cipher
        self.last_seq: dict[int, int] = {}

    def handle_packet(self, reception: Reception) -> bytes | None:
        """Return paket ACK, atau None bila paket dibuang atau server belum menerimanya."""
        if not self.publisher.is_connected():
            return None

        raw = self.cipher.decrypt(reception.packet)
        data = unpack_telemetry(raw) if raw else None
        if data is None or not data.is_plausible():
            return None

        # Node mengirim ulang bila ACK hilang: balas ACK lagi, tanpa mengirim data ganda.
        if self.last_seq.get(data.id) != data.seq:
            payload = asdict(data) | {
                "rssi": reception.rssi,
                "snr": reception.snr,
                "ts": int(time.time()),
                "simulasi": True,
            }
            if not self.publisher.publish(TOPIC.format(id=data.id), payload):
                return None
            self.last_seq[data.id] = data.seq

        return self.cipher.encrypt(pack_ack(data.id, data.seq))
