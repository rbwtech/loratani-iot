from dataclasses import dataclass

SOIL = ("ph", "lembap", "suhu", "ec", "n", "p", "k")

# Di luar rentang ini berarti sensor atau paketnya rusak. Sesuaikan dengan manual sensor yang dibeli.
LIMITS = {
    "ph": (0, 14),
    "lembap": (0, 100),
    "suhu": (0, 60),
    "ec": (0, 20_000),
    "n": (0, 2_000),
    "p": (0, 2_000),
    "k": (0, 2_000),
}


def within_limits(values: dict[str, float | None]) -> bool:
    return all(values[name] is None or low <= values[name] <= high for name, (low, high) in LIMITS.items())


@dataclass(frozen=True)
class Telemetry:
    """Satu kiriman node. Nama field sama dengan key JSON di MQTT. Nilai tanah None bila sensor bermasalah."""

    id: int
    seq: int
    ph: float | None
    lembap: float | None  # %
    suhu: float | None  # °C
    ec: int | None  # µS/cm
    n: int | None  # mg/kg
    p: int | None  # mg/kg
    k: int | None  # mg/kg
    vbat: float  # volt
    masalah: tuple[str, ...] = ()  # kode di NODE_PROBLEMS, penjelasannya di masalah.json

    def is_plausible(self) -> bool:
        return within_limits(vars(self))
