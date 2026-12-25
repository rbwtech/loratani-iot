"""Merangkai semua bagian lalu menjalankan node bergantian. Jalankan: python -m app.main"""

import logging
import os
import time
from pathlib import Path

from app.adapters.aes_cipher import AesCipher
from app.adapters.mqtt_publisher import MqttPublisher
from app.adapters.simulated_radio import SimulatedRadio
from app.adapters.simulated_sensor import read_sensor
from app.config import Settings, load_nodes
from app.services.master import MasterService
from app.services.node import NodeService

logger = logging.getLogger("loratani-iot")

NODES_FILE = Path("nodes.json")

# Baterai di bawah 3,10 V membuat interval 15 menit menjadi 60 menit.
LOW_BATTERY_VOLT = 3.10
LOW_BATTERY_FACTOR = 4


def run(settings: Settings) -> None:
    configs = load_nodes(NODES_FILE)
    cipher = AesCipher(os.urandom(16))  # di alat asli, kunci yang sama ditanam di node dan master
    master = MasterService(MqttPublisher(settings), cipher)
    nodes: dict[int, NodeService] = {}
    wake_at: dict[int, float] = {}
    last_error = ""
    logger.info("SIMULASI %d node, kirim tiap %g detik. Ctrl+C untuk berhenti.", len(configs), settings.interval_seconds)

    while True:
        try:
            configs = load_nodes(NODES_FILE)  # dibaca ulang supaya bisa diubah saat demo
            last_error = ""
        except (OSError, ValueError) as error:  # berkas sedang diedit atau salah isi
            if str(error) != last_error:
                last_error = str(error)
                logger.warning("nodes.json diabaikan, pengaturan sebelumnya dipakai: %s", last_error)

        for config in configs:
            if not config.aktif or time.monotonic() < wake_at.get(config.id, 0):
                continue
            node = nodes.setdefault(config.id, NodeService(config.id, config.nama, cipher))
            node.name = config.nama
            radio = SimulatedRadio(config.jarak_m, config.peluang_hilang)
            node.run_cycle(read_sensor(config), radio, master.handle_packet)
            factor = LOW_BATTERY_FACTOR if config.vbat < LOW_BATTERY_VOLT else 1
            wake_at[config.id] = time.monotonic() + settings.interval_seconds * factor
        time.sleep(0.5)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    try:
        run(Settings())
    except KeyboardInterrupt:
        logger.info("Berhenti.")
