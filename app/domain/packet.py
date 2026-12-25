"""Susunan byte paket LoRa, lihat bagian Protokol LoRa di README. Firmware ESP32 harus memakai susunan yang sama."""

import struct

from app.domain.diagnosis import NODE_PROBLEMS
from app.domain.telemetry import Telemetry

_DATA = struct.Struct("<B10H")  # 21 byte little-endian: id, seq, delapan nilai di _SCALE, lalu bit masalah
_ACK = struct.Struct("<BH")  # 3 byte: id dan seq paket yang diterima
_SCALE = {"ph": 100, "lembap": 10, "suhu": 10, "ec": 1, "n": 1, "p": 1, "k": 1, "vbat": 1000}
_NO_VALUE = 0xFFFF


def pack_telemetry(data: Telemetry) -> bytes:
    values = ((getattr(data, name), scale) for name, scale in _SCALE.items())
    numbers = (_NO_VALUE if value is None else round(value * scale) for value, scale in values)
    flags = sum(1 << bit for bit, code in enumerate(NODE_PROBLEMS) if code in data.masalah)
    return _DATA.pack(data.id, data.seq, *numbers, flags)


def unpack_telemetry(raw: bytes) -> Telemetry | None:
    if len(raw) != _DATA.size:
        return None
    node_id, seq, *numbers, flags = _DATA.unpack(raw)
    values = {
        name: None if number == _NO_VALUE else number / scale if scale > 1 else number
        for (name, scale), number in zip(_SCALE.items(), numbers, strict=True)
    }
    problems = tuple(code for bit, code in enumerate(NODE_PROBLEMS) if flags >> bit & 1)
    return Telemetry(node_id, seq, **values, masalah=problems)


def pack_ack(node_id: int, seq: int) -> bytes:
    return _ACK.pack(node_id, seq)


def unpack_ack(raw: bytes) -> tuple[int, int] | None:
    return _ACK.unpack(raw) if len(raw) == _ACK.size else None
