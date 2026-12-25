import logging
import time
from collections.abc import Callable

from app.domain.diagnosis import SelfCheck
from app.domain.packet import pack_telemetry, unpack_ack
from app.domain.ports import Cipher, Radio, Reception
from app.domain.telemetry import Telemetry

logger = logging.getLogger("loratani-iot")

ACK_TIMEOUT_SECONDS = 1
MAX_RETRIES = 2


class NodeService:
    """Node sensor: kirim data, tunggu ACK, ulangi paling banyak dua kali."""

    def __init__(self, node_id: int, name: str, cipher: Cipher, sleep: Callable[[float], None] = time.sleep):
        self.node_id = node_id
        self.name = name
        self.cipher = cipher
        self.sleep = sleep
        self.seq = 0
        self.self_check = SelfCheck()
        self.reset: str | None = "NODE_NYALA_ULANG"  # alasan menyala, dikirim sampai ada ACK

    def run_cycle(self, reading: dict, radio: Radio, master: Callable[[Reception], bytes | None]) -> bool:
        """Return True bila master membalas ACK."""
        self.seq = (self.seq + 1) % 65536
        packet = self.cipher.encrypt(pack_telemetry(Telemetry(self.node_id, self.seq, **reading)))

        for attempt in range(1, MAX_RETRIES + 2):
            received = radio.send(packet)
            reply = master(received) if received else None
            ack = radio.send(reply) if reply else None

            if ack and self._is_my_ack(ack.packet):
                self._log(attempt, f"ACK diterima (RSSI {received.rssi} dBm, SNR {received.snr} dB)")
                self.reset = None
                return True

            if not received:
                self._log(attempt, "paket hilang di jalan")
            elif not reply:
                self._log(attempt, "ditolak master atau MQTT putus")
            else:
                self._log(attempt, "ACK hilang di jalan")
            self.sleep(ACK_TIMEOUT_SECONDS)

        logger.warning("%s  seq %d  GAGAL, coba lagi siklus berikutnya", self.name, self.seq)
        return False

    def _is_my_ack(self, packet: bytes) -> bool:
        raw = self.cipher.decrypt(packet)
        return raw is not None and unpack_ack(raw) == (self.node_id, self.seq)

    def _log(self, attempt: int, message: str) -> None:
        logger.info("%s  seq %d  kirim ke-%d: %s", self.name, self.seq, attempt, message)
