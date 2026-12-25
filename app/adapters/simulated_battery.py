"""Pengganti panel surya dan baterai LiFePO4. Angka dayanya dari Blueprint lembar 08."""

import itertools
import math

CAPACITY_MAH = 6000
WAKE_MAH = 0.71  # sekali bangun: baca sensor lalu kirim
SLEEP_MA = 1
SENSOR_ON_MA = 184
SAFETY_FACTOR = 1.5
SUNNY_DAY_MAH = 7.2 / 3.2 * 1000  # panel 3 W, 7,2 Wh per hari cerah

# Asumsi hasil panel sehari dibanding hari cerah, BUKAN hasil ukur di sawah.
WEATHER = {"cerah": 1.0, "mendung": 0.55, "hujan": 0.25}

# (isi %, volt saat diam). Titik 5-90% dari data sel A123 di CALCE, University of Maryland. Kedua ujungnya perkiraan.
REST_VOLT = (
    (0, 2.5), (5, 3.098), (10, 3.209), (20, 3.251), (30, 3.283), (50, 3.307),
    (60, 3.31), (70, 3.325), (80, 3.346), (90, 3.352), (100, 3.4),
)  # fmt: skip
CHARGING_RISE_VOLT = 0.1  # perkiraan saat matahari penuh
FULL_CHARGING_VOLT = 3.55  # TP5000 berhenti mengisi di 3,6 V


def _sun_days(hours: float) -> float:
    """Jumlah hari matahari sampai jam ini. Jam 0 = pukul 06.00, matahari terbenam 12 jam kemudian."""
    days, hour = divmod(hours, 24)
    return days + (1 - math.cos(math.pi * min(hour, 12) / 12)) / 2


class SimulatedBattery:
    def __init__(self, start_percent: float, clock_hours: float = 0):
        self.start_percent = start_percent
        self.mah = CAPACITY_MAH * start_percent / 100
        self.clock_hours = clock_hours

    @property
    def percent(self) -> float:
        return self.mah / CAPACITY_MAH * 100

    def run(self, hours: float, wakes: float, weather: str, panel_ok: bool, sensor_stuck_on: bool = False) -> None:
        """Majukan waktu: panel mengisi, node memakai."""
        sun = _sun_days(self.clock_hours + hours) - _sun_days(self.clock_hours)
        charged = SUNNY_DAY_MAH * WEATHER[weather] * sun * panel_ok
        # Node yang mati tidak memakai daya, jadi baterainya bisa terisi lagi.
        used = (wakes * WAKE_MAH + hours * SLEEP_MA) * SAFETY_FACTOR + hours * SENSOR_ON_MA * sensor_stuck_on
        if not self.mah:
            used = 0
        self.mah = min(max(self.mah + charged - used, 0), CAPACITY_MAH)
        self.clock_hours += hours

    def volt(self, weather: str, panel_ok: bool, fault: str | None = None) -> float:
        """Tegangan di ADC node. Dibulatkan ke mV seperti di paket, supaya node dan master memakai angka yang sama."""
        if fault == "UKUR_BATERAI_RUSAK":
            return 0.0
        if fault == "CHARGER_TEGANGAN_LEBIH":
            return 4.2
        hour = self.clock_hours % 24
        sunlight = math.sin(math.pi * hour / 12) * WEATHER[weather] if panel_ok and hour < 12 else 0
        if sunlight and self.mah == CAPACITY_MAH:
            return FULL_CHARGING_VOLT
        (low, low_volt), (high, high_volt) = next(
            pair for pair in itertools.pairwise(REST_VOLT) if self.percent <= pair[1][0]
        )
        rest = low_volt + (self.percent - low) / (high - low) * (high_volt - low_volt)
        return round(rest + CHARGING_RISE_VOLT * sunlight, 3)
