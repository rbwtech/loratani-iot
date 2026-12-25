"""Hal yang dibutuhkan services dari dunia luar. Implementasinya ada di app/adapters/."""

from typing import NamedTuple, Protocol


class Reception(NamedTuple):
    """Paket yang berhasil diterima radio."""

    packet: bytes
    rssi: int  # dBm
    snr: float  # dB


class Radio(Protocol):
    """Pengirim paket antara node dan master. Sekarang ditiru, nanti modul RA-01."""

    def send(self, packet: bytes) -> Reception | None:
        """Return None bila paket hilang di jalan."""
        ...


class Cipher(Protocol):
    def encrypt(self, raw: bytes) -> bytes: ...

    def decrypt(self, packet: bytes) -> bytes | None:
        """Return None bila paket rusak atau kuncinya beda."""
        ...


class Publisher(Protocol):
    """Penerus data ke server."""

    def is_connected(self) -> bool: ...

    def publish(self, topic: str, payload: dict) -> bool:
        """Return True hanya bila server sudah mengonfirmasi."""
        ...
