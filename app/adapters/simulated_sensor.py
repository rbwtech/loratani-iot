import random

from app.config import NodeConfig


def read_sensor(node: NodeConfig) -> dict:
    """Pengganti sensor 7-in-1 RS485: nilai dari nodes.json dengan variasi sekitar 1%."""
    reading = {
        name: getattr(node, name) * random.gauss(1, 0.01)
        for name in ("ph", "lembap", "suhu", "ec", "n", "p", "k")
    }
    return reading | {"vbat": node.vbat}
