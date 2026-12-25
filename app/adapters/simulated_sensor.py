import random

from app.config import NodeConfig
from app.domain.telemetry import LIMITS


def read_sensor(node: NodeConfig) -> dict:
    """Pengganti sensor 7-in-1 RS485: nilai dari nodes.json dengan variasi sekitar 1%."""
    reading = {
        name: getattr(node, name) * random.gauss(1, 0.01)
        for name in ("ph", "lembap", "suhu", "ec", "n", "p", "k")
    }
    # Variasi acak tidak boleh melewati batas, karena master akan membuang paketnya.
    capped = {name: min(reading[name], high) for name, (_, high) in LIMITS.items()}
    return reading | capped | {"vbat": node.vbat}
