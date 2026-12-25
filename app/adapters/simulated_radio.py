import math
import random
import time
from collections.abc import Callable

from app.domain.ports import Reception

# Lihat bagian Protokol LoRa di README
SPREADING_FACTOR = 9
BANDWIDTH_HZ = 125_000
TX_POWER_DBM = 17
FREQUENCY_HZ = 433e6

# Datasheet SX1276/77/78/79 rev. 5, RFS_L125_LF (BW 125 kHz, band 3)
SENSITIVITY_DBM = {7: -125, 8: -128, 9: -131, 10: -134, 11: -136, 12: -137}[SPREADING_FACTOR]
NOISE_FLOOR_DBM = -174 + 10 * math.log10(BANDWIDTH_HZ) + 6

# Asumsi simulasi, BUKAN hasil ukur di sawah
PATH_LOSS_EXPONENT = 3.5
SHADOWING_DB = 3.0


def airtime_seconds(size: int, sf: int = SPREADING_FACTOR) -> float:
    """Lama paket di udara, datasheet bagian 4.1.1.7 (CR 4/5, preamble 8, header eksplisit, CRC aktif)."""
    symbol = 2**sf / BANDWIDTH_HZ
    low_rate = 2 if sf >= 11 else 0
    payload = math.ceil((8 * size - 4 * sf + 28 + 16) / (4 * (sf - low_rate))) * 5
    return (8 + 4.25 + 8 + max(payload, 0)) * symbol


class SimulatedRadio:
    """Pengganti modul RA-01: paket butuh waktu, melemah oleh jarak, dan bisa hilang."""

    # shortcut: tabrakan antar node tidak ditiru, tambahkan bila node lebih dari dua.
    def __init__(
        self,
        distance_m: float,
        loss_rate: float,
        rng: random.Random | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.distance_m = distance_m
        self.loss_rate = loss_rate
        self.rng = rng or random.Random()
        self.sleep = sleep

    def send(self, packet: bytes) -> Reception | None:
        self.sleep(airtime_seconds(len(packet)))
        loss_at_1m = 20 * math.log10(4 * math.pi * FREQUENCY_HZ / 299_792_458)
        path_loss = loss_at_1m + 10 * PATH_LOSS_EXPONENT * math.log10(max(self.distance_m, 1))
        rssi = TX_POWER_DBM - path_loss + self.rng.gauss(0, SHADOWING_DB)
        if rssi < SENSITIVITY_DBM or self.rng.random() < self.loss_rate:
            return None
        # Chip melaporkan SNR paling tinggi sekitar 10 dB walaupun sinyalnya sangat kuat.
        return Reception(packet, round(rssi), round(min(rssi - NOISE_FLOOR_DBM, 10), 1))
