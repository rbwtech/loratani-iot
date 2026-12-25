from dataclasses import dataclass

# Di luar rentang ini berarti sensor atau paketnya rusak.
LIMITS = {"ph": (0, 14), "lembap": (0, 100), "suhu": (0, 60)}


@dataclass(frozen=True)
class Telemetry:
    """Satu kiriman node. Nama field sama dengan key JSON di MQTT (Blueprint lembar 02)."""

    id: int
    seq: int
    ph: float
    lembap: float  # %
    suhu: float  # °C
    ec: int  # µS/cm
    n: int  # mg/kg
    p: int  # mg/kg
    k: int  # mg/kg
    vbat: float  # volt

    def is_plausible(self) -> bool:
        return all(low <= getattr(self, name) <= high for name, (low, high) in LIMITS.items())
