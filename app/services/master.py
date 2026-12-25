import logging
import statistics
import time
from collections import defaultdict, deque
from dataclasses import asdict

from app.domain.diagnosis import SAVER_FACTOR, interval_factor
from app.domain.packet import pack_ack, unpack_telemetry
from app.domain.ports import Cipher, Publisher, Reception

logger = logging.getLogger("loratani-iot")

TOPIC = "loratani/node/{id}/telemetry"
STATUS_TOPIC = "loratani/master/status"

# Kiriman ulang selesai kurang dari 10 detik. Lebih lama dari itu berarti node menyala ulang dan seq terulang.
RESEND_SECONDS = 10
SILENT_INTERVALS = 2.5
UNREADABLE_PACKETS = 3

# SF9 masih terbaca sampai SNR -12,5 dB dan RSSI -131 dBm. Ambang ini menyisakan 5 dB dan 10 dB.
WEAK_SNR_DB, WEAK_RSSI_DBM = -7.5, -121
RECOVERED_SNR_DB, RECOVERED_RSSI_DBM = -5, -118


class MasterService:
    """Master gateway: terima paket LoRa, teruskan ke MQTT, lalu balas ACK."""

    def __init__(self, publisher: Publisher, cipher: Cipher, interval_seconds: float = 900):
        self.publisher = publisher
        self.cipher = cipher
        self.silent_after = SILENT_INTERVALS * interval_seconds
        self.just_started = True
        self.latest: dict[int, tuple[int, int, bool]] = {}  # id node: (seq, waktu pertama diterima, sudah di server)
        self.heard: dict[int, tuple[float, int]] = {}  # id node: (kapan terakhir terdengar, pengali intervalnya)
        self.signals: dict[int, deque[Reception]] = defaultdict(lambda: deque(maxlen=8))
        self.weak: set[int] = set()
        self.unreadable: deque[float] = deque(maxlen=UNREADABLE_PACKETS)

    def handle_packet(self, reception: Reception) -> bytes | None:
        """Return paket ACK, atau None bila paket dibuang atau server belum menerimanya."""
        raw = self.cipher.decrypt(reception.packet)
        data = unpack_telemetry(raw) if raw else None
        if data is None:
            self.unreadable.append(time.monotonic())
            return None
        if not data.is_plausible():
            return None

        # Dicatat walaupun MQTT putus, supaya node tidak dianggap diam karena internet master mati.
        self.heard[data.id] = (time.monotonic(), interval_factor(data.vbat))
        self.signals[data.id].append(reception)
        if not self.publisher.is_connected():
            return None

        # Node mengirim ulang bila ACK hilang: balas ACK lagi, tanpa mengirim data ganda.
        now = int(time.time())
        seq, ts, delivered = self.latest.get(data.id, (None, 0, False))
        if seq != data.seq or now - ts > RESEND_SECONDS:
            ts, delivered = now, False
        if not delivered:
            # Konfirmasi yang terlambat membuat pesan yang sama terkirim lagi. ts-nya harus tetap,
            # supaya backend mengenalinya sebagai data ganda lewat (id, seq, ts).
            payload = asdict(data) | {
                "masalah": [*data.masalah, *self._signal_problem(data.id)],
                "rssi": reception.rssi,
                "snr": reception.snr,
                "ts": ts,
                "simulasi": True,
            }
            delivered = self.publisher.publish(TOPIC.format(id=data.id), payload)
            self.latest[data.id] = (data.seq, ts, delivered)

        return self.cipher.encrypt(pack_ack(data.id, data.seq)) if delivered else None

    def report(self, node_ids: list[int]) -> bool:
        """Kabari server keadaan master dan node yang diam. Return False bila MQTT putus.

        Bila kabar ini berhenti, berarti masternya yang mati.
        """
        if not self.publisher.is_connected():
            return False
        now = time.monotonic()
        silent = []
        for node_id in node_ids:
            # Node yang belum pernah terdengar mungkin sedang mode hemat, jadi ditunggu lebih lama.
            heard_at, factor = self.heard.setdefault(node_id, (now, SAVER_FACTOR))
            if now - heard_at > self.silent_after * factor:
                silent.append(node_id)
        problems = []
        if self.just_started:
            problems.append("MASTER_NYALA_ULANG")
        # Tegangan node ini tidak terbaca, jadi pakai jeda terlama supaya kodenya tidak hilang di antara kiriman.
        window = self.silent_after * SAVER_FACTOR
        if len(self.unreadable) == UNREADABLE_PACKETS and now - self.unreadable[0] < window:
            problems.append("KUNCI_BEDA")
        if len(silent) == len(node_ids) > 1:
            problems.append("SEMUA_NODE_DIAM")

        payload = {"masalah": problems, "node_diam": silent, "ts": int(time.time()), "simulasi": True}
        # Hasilnya tidak diperiksa: MQTT mengirim ulang sendiri, dan status berikutnya segera menyusul.
        self.publisher.publish(STATUS_TOPIC, payload)
        self.just_started = False
        if problems or silent:
            logger.warning("Master  masalah: %s, node diam: %s", ", ".join(problems) or "-", silent or "-")
        return True

    def _signal_problem(self, node_id: int) -> list[str]:
        signals = self.signals[node_id]
        if len(signals) >= 3:
            snr = statistics.median(signal.snr for signal in signals)
            rssi = statistics.median(signal.rssi for signal in signals)
            if snr < WEAK_SNR_DB or rssi < WEAK_RSSI_DBM:
                self.weak.add(node_id)
            elif snr >= RECOVERED_SNR_DB and rssi >= RECOVERED_RSSI_DBM:
                self.weak.discard(node_id)
        return ["SINYAL_LEMAH"] if node_id in self.weak else []
