import random

from app.config import NodeConfig
from app.domain.diagnosis import SensorReply
from app.domain.telemetry import LIMITS, SOIL


def read_sensor(node: NodeConfig) -> SensorReply:
    """Pengganti sensor 7-in-1 RS485: nilai dari nodes.json dengan variasi sekitar 1%, atau gejala gangguannya."""
    if node.gangguan in ("SENSOR_DIAM", "SENSOR_DATA_RUSAK"):
        return SensorReply(None, garbled=node.gangguan == "SENSOR_DATA_RUSAK")
    if node.gangguan == "SENSOR_NILAI_MUSTAHIL":
        return SensorReply(dict.fromkeys(SOIL, 0x7FFF))  # penanda "tidak tersambung" di sebagian merek

    values = {name: getattr(node, name) for name in SOIL}
    if node.gangguan == "SENSOR_MACET":
        return SensorReply(values)
    if node.gangguan == "SENSOR_LEPAS":
        values |= dict.fromkeys(("lembap", "ec", "n", "p", "k"), 0)

    varied = {name: value * random.gauss(1, 0.01) for name, value in values.items()}
    # Variasi acak tidak boleh melewati batas, karena node akan menganggap sensornya rusak.
    capped = {name: min(varied[name], high) for name, (_, high) in LIMITS.items()}
    return SensorReply(capped, answers_when_off=node.gangguan == "SAKLAR_SENSOR_MACET")
