from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    mqtt_url: str = Field(pattern=r"^wss?://[^/]+")
    mqtt_user: str = Field(min_length=1)
    mqtt_password: SecretStr = Field(min_length=1)
    interval_seconds: float = Field(default=900, ge=15)  # harus lebih lama dari satu siklus kirim ulang
    # Lebih dari 24 membuat tiap kiriman jatuh di jam yang sama, sehingga pengisian siang hari tidak terlihat.
    battery_speedup: float = Field(default=1, ge=1, le=24)


class NodeConfig(BaseModel):
    """Satu node di nodes.json: kondisi radio, nilai dasar sensor, daya, dan gangguan yang ditiru."""

    model_config = ConfigDict(extra="forbid")  # salah ketik nama field harus ketahuan

    id: int = Field(ge=1, le=255)
    nama: str
    aktif: bool
    jarak_m: float = Field(gt=0)
    peluang_hilang: float = Field(ge=0, le=1)
    ph: float = Field(ge=0, le=14)
    lembap: float = Field(ge=0, le=100)
    suhu: float = Field(ge=0, le=60)
    ec: float = Field(ge=0, le=20_000)
    n: float = Field(ge=0, le=2_000)
    p: float = Field(ge=0, le=2_000)
    k: float = Field(ge=0, le=2_000)
    baterai: float = Field(ge=0, le=100)
    cuaca: Literal["cerah", "mendung", "hujan"]
    panel: bool
    gangguan: (
        Literal[
            "SENSOR_DIAM",
            "SENSOR_DATA_RUSAK",
            "SENSOR_NILAI_MUSTAHIL",
            "SENSOR_LEPAS",
            "SENSOR_MACET",
            "CHARGER_TEGANGAN_LEBIH",
            "UKUR_BATERAI_RUSAK",
            "NODE_NYALA_ULANG",
            "NODE_KURANG_DAYA",
            "NODE_MACET",
            "SAKLAR_SENSOR_MACET",
            "KUNCI_BEDA",
        ]
        | None
    )


def load_nodes(path: Path) -> list[NodeConfig]:
    # utf-8-sig: PowerShell dan sebagian editor Windows menambahkan BOM di awal berkas.
    nodes = TypeAdapter(list[NodeConfig]).validate_json(path.read_text("utf-8-sig"))
    if len({node.id for node in nodes}) < len(nodes):
        raise ValueError("ada id node yang dipakai dua kali")
    return nodes
