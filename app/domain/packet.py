"""Susunan byte paket LoRa, lihat bagian Protokol LoRa di README. Firmware ESP32 harus memakai susunan yang sama."""

import struct

from app.domain.telemetry import Telemetry

_DATA = struct.Struct("<B9H")  # 19 byte little-endian: id, seq, lalu delapan nilai di _SCALE
_ACK = struct.Struct("<BH")  # 3 byte: id dan seq paket yang diterima
_SCALE = {"ph": 100, "lembap": 10, "suhu": 10, "ec": 1, "n": 1, "p": 1, "k": 1, "vbat": 1000}


def pack_telemetry(data: Telemetry) -> bytes:
    values = (round(getattr(data, name) * scale) for name, scale in _SCALE.items())
    return _DATA.pack(data.id, data.seq, *values)


def unpack_telemetry(raw: bytes) -> Telemetry | None:
    if len(raw) != _DATA.size:
        return None
    node_id, seq, *numbers = _DATA.unpack(raw)
    values = {
        name: number / scale if scale > 1 else number
        for (name, scale), number in zip(_SCALE.items(), numbers, strict=True)
    }
    return Telemetry(node_id, seq, **values)


def pack_ack(node_id: int, seq: int) -> bytes:
    return _ACK.pack(node_id, seq)


def unpack_ack(raw: bytes) -> tuple[int, int] | None:
    return _ACK.unpack(raw) if len(raw) == _ACK.size else None
