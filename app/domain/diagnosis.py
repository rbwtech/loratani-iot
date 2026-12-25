"""Pemeriksaan mandiri node. Firmware ESP32 harus memakai urutan bit dan ambang yang sama."""

from typing import NamedTuple

from app.domain.telemetry import SOIL, within_limits

# Urutannya sama dengan posisi bit di paket LoRa. Kode baru ditambahkan di akhir.
NODE_PROBLEMS = (
    "SENSOR_DIAM",
    "SENSOR_DATA_RUSAK",
    "SENSOR_NILAI_MUSTAHIL",
    "SENSOR_LEPAS",
    "SENSOR_MACET",
    "BATERAI_LEMAH",
    "BATERAI_KRITIS",
    "PANEL_TIDAK_MENGISI",
    "CHARGER_TEGANGAN_LEBIH",
    "UKUR_BATERAI_RUSAK",
    "NODE_NYALA_ULANG",
    "NODE_KURANG_DAYA",
    "NODE_MACET",
    "SAKLAR_SENSOR_MACET",
)

LOW_VOLT, RECOVERED_VOLT, CRITICAL_VOLT = 3.10, 3.20, 2.90
OVERCHARGE_VOLT = 3.75  # TP5000 yang benar berhenti di 3,6 V, yang salah mode di 4,2 V
MEASURABLE_VOLT = (2.5, 4.3)  # di luar ini ESP32 pasti mati, jadi yang salah alat ukurnya

# Tegangan LiFePO4 hampir datar, jadi tanda mengisi adalah kenaikan siang hari, bukan nilainya.
CHARGED_VOLT, CHARGING_RISE_VOLT, UNCHARGED_HOURS = 3.40, 0.03, 72

FROZEN_CYCLES = 24
SAVER_FACTOR = 4


class SensorReply(NamedTuple):
    """Hasil membaca sensor 7-in-1 setelah tiga percobaan Modbus."""

    values: dict[str, float] | None
    garbled: bool = False  # ada balasan, tetapi CRC-nya salah
    answers_when_off: bool = False  # masih menjawab setelah catunya dimatikan


def interval_factor(vbat: float) -> int:
    """Mode hemat: baterai di bawah 3,10 V membuat interval 15 menit menjadi 60 menit."""
    return SAVER_FACTOR if MEASURABLE_VOLT[0] <= vbat < LOW_VOLT else 1


class SelfCheck:
    """Ingatan node antar siklus, di ESP32 disimpan di memori RTC."""

    def __init__(self):
        self.last_values: dict[str, float] | None = None
        self.same_count = 0
        self.battery_low = False
        self.overcharged = False
        self.lowest_volt: float | None = None
        self.charged_at = 0.0

    def check(self, reply: SensorReply, vbat: float, clock_hours: float, reset: str | None = None) -> dict:
        """Return isi kiriman: tujuh nilai tanah (None bila tidak bisa dipercaya), vbat, dan kode masalah."""
        values, soil_problem = self._check_soil(reply)
        found = {soil_problem, reset, *self._check_power(vbat, clock_hours)}
        if reply.answers_when_off:
            found.add("SAKLAR_SENSOR_MACET")
        return (values or dict.fromkeys(SOIL)) | {
            "vbat": vbat,
            "masalah": tuple(code for code in NODE_PROBLEMS if code in found),
        }

    def _check_soil(self, reply: SensorReply) -> tuple[dict[str, float] | None, str | None]:
        values = reply.values
        frozen = values is not None and values == self.last_values
        self.same_count = self.same_count + 1 if frozen else 1
        self.last_values = values

        if values is None:
            return None, "SENSOR_DATA_RUSAK" if reply.garbled else "SENSOR_DIAM"
        dead_electrode = values["ec"] < 1 and values["lembap"] > 20
        if not within_limits(values) or not any(values.values()) or dead_electrode:
            return None, "SENSOR_NILAI_MUSTAHIL"

        if values["lembap"] < 5 and values["ec"] <= 10:
            return values, "SENSOR_LEPAS"
        return values, "SENSOR_MACET" if self.same_count >= FROZEN_CYCLES else None

    def _check_power(self, vbat: float, clock_hours: float) -> set[str]:
        if not MEASURABLE_VOLT[0] <= vbat <= MEASURABLE_VOLT[1]:
            self.lowest_volt = None  # hitungan pengisian mulai lagi dari pembacaan sehat pertama
            return {"UKUR_BATERAI_RUSAK"}

        found = set()
        # Ditahan sampai node menyala ulang: tegangannya turun saat malam, tetapi chargernya tetap berbahaya.
        self.overcharged = self.overcharged or vbat > OVERCHARGE_VOLT
        if self.overcharged:
            found.add("CHARGER_TEGANGAN_LEBIH")

        # Dua ambang, supaya pemberitahuan tidak muncul dan hilang bergantian.
        self.battery_low = vbat < LOW_VOLT or (self.battery_low and vbat < RECOVERED_VOLT)
        if self.battery_low:
            found.add("BATERAI_KRITIS" if vbat < CRITICAL_VOLT else "BATERAI_LEMAH")

        if self.lowest_volt is None or vbat >= min(CHARGED_VOLT, self.lowest_volt + CHARGING_RISE_VOLT):
            self.lowest_volt, self.charged_at = vbat, clock_hours
        self.lowest_volt = min(self.lowest_volt, vbat)
        if clock_hours - self.charged_at >= UNCHARGED_HOURS:
            found.add("PANEL_TIDAK_MENGISI")
        return found
