from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, Secret, SecretStr, TypeAdapter, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

NODE_INTERVAL_HOURS = 0.25  # waktu simulasi baterai yang dilewati satu kiriman


class LiveSettings(BaseModel):
    """Bagian Settings yang juga bisa diubah lewat menu debug saat simulator berjalan."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    interval_seconds: float = Field(default=900, ge=15)  # harus lebih lama dari satu siklus kirim ulang
    # Lebih dari 24 membuat tiap kiriman jatuh di jam yang sama, sehingga pengisian siang hari tidak terlihat.
    battery_speedup: float = Field(
        default=1,
        ge=1,
        le=24,
        description="1 berarti satu kiriman dihitung 15 menit, 24 berarti 6 jam. "
        "Yang dipercepat hanya pengisian dan pemakaian baterai.",
    )


class Settings(BaseSettings, LiveSettings):
    # hide_input_in_errors: token atau sandi yang ditolak tidak boleh ikut tercetak.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    mqtt_url: str = Field(pattern=r"^wss?://[^/]+")
    mqtt_user: str = Field(min_length=1)
    mqtt_password: SecretStr = Field(min_length=1)
    debug_port: int | None = Field(default=None, ge=1, le=65535)  # kosong = menu debug mati
    debug_host: str = "127.0.0.1"
    # Hanya karakter yang bisa dikirim lewat header HTTP, jadi tanpa spasi dan huruf beraksen.
    debug_token: Secret[Annotated[str, Field(min_length=16, pattern=r"^[\x21-\x7e]+$")]] | None = None
    nodes_file: Path = Path("nodes.json")

    @model_validator(mode="before")
    @classmethod
    def _kosong_berarti_tidak_diisi(cls, values: dict) -> dict:
        # Baris seperti "DEBUG_PORT=" di .env sama dengan tidak menulisnya.
        optional = ("debug_port", "debug_host", "debug_token", "nodes_file")
        return {name: value for name, value in values.items() if value != "" or name not in optional}


class NodeConfig(BaseModel):
    """Satu node di nodes.json: kondisi radio, nilai dasar sensor, daya, dan gangguan yang ditiru."""

    # extra: salah ketik nama field harus ketahuan. inf_nan: Infinity tidak bisa dikirim sebagai JSON ke menu debug.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    id: int = Field(ge=1, le=255)
    # Nama dicetak di log, jadi harus satu baris tanpa karakter kendali.
    nama: str = Field(min_length=1, max_length=40, pattern=r"^[^\x00-\x1f\x7f-\x9f]+$")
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


def parse_nodes(data: str | bytes) -> list[NodeConfig]:
    """Satu-satunya pemeriksaan isi nodes.json, dipakai simulator dan menu debug."""
    nodes = TypeAdapter(Annotated[list[NodeConfig], Field(max_length=255)]).validate_json(data)
    if len({node.id for node in nodes}) < len(nodes):
        raise ValueError("ada id node yang dipakai dua kali")
    return nodes


def load_nodes(path: Path) -> list[NodeConfig]:
    # utf-8-sig: PowerShell dan sebagian editor Windows menambahkan BOM di awal berkas.
    return parse_nodes(path.read_text("utf-8-sig"))
