from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, TypeAdapter
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    mqtt_url: str = Field(pattern=r"^wss?://[^/]+")
    mqtt_user: str = Field(min_length=1)
    mqtt_password: SecretStr = Field(min_length=1)
    interval_seconds: float = Field(default=900, gt=0)


class NodeConfig(BaseModel):
    """Satu node di nodes.json: kondisi radio dan nilai dasar sensornya."""

    id: int = Field(ge=1, le=255)
    nama: str
    aktif: bool
    jarak_m: float = Field(gt=0)
    peluang_hilang: float = Field(ge=0, le=1)
    ph: float = Field(ge=0, le=14)
    lembap: float = Field(ge=0, le=100)
    suhu: float = Field(ge=0, le=60)
    ec: float = Field(ge=0, le=20_000)
    n: float = Field(ge=0, le=20_000)
    p: float = Field(ge=0, le=20_000)
    k: float = Field(ge=0, le=20_000)
    vbat: float = Field(ge=0, le=5)


def load_nodes(path: Path) -> list[NodeConfig]:
    # utf-8-sig: PowerShell dan sebagian editor Windows menambahkan BOM di awal berkas.
    nodes = TypeAdapter(list[NodeConfig]).validate_json(path.read_text("utf-8-sig"))
    if len({node.id for node in nodes}) < len(nodes):
        raise ValueError("ada id node yang dipakai dua kali")
    return nodes
