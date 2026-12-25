"""Merangkai semua bagian lalu menjalankan node bergantian. Jalankan: python -m app.main"""

import logging
import math
import os
import shutil
import time
from pathlib import Path

from app.adapters.aes_cipher import AesCipher
from app.adapters.debug_server import start_debug_server
from app.adapters.mqtt_publisher import MqttPublisher
from app.adapters.simulated_battery import SimulatedBattery
from app.adapters.simulated_radio import SimulatedRadio
from app.adapters.simulated_sensor import read_sensor
from app.config import NODE_INTERVAL_HOURS, NodeConfig, Settings, load_nodes
from app.domain.diagnosis import interval_factor
from app.services.master import SILENT_INTERVALS, MasterService
from app.services.node import NodeService

logger = logging.getLogger("loratani-iot")


def run(settings: Settings) -> None:
    if not settings.nodes_file.exists():  # misalnya folder data Docker yang masih kosong
        shutil.copyfile(Path(__file__).parents[1] / "nodes.json", settings.nodes_file)
    configs = load_nodes(settings.nodes_file)
    cipher = AesCipher(os.urandom(16))  # di alat asli, kunci yang sama ditanam di node dan master
    wrong_cipher = AesCipher(os.urandom(16))  # untuk gangguan KUNCI_BEDA
    publisher = MqttPublisher(settings)
    if settings.debug_port:
        publisher = start_debug_server(settings, publisher).recorder
    master = MasterService(publisher, cipher, settings.interval_seconds)
    nodes: dict[int, NodeService] = {}
    batteries: dict[int, SimulatedBattery] = {}
    # Yang dicatat waktu terakhirnya, bukan jadwal berikutnya, supaya interval baru langsung berlaku.
    woke: dict[int, tuple[float, int]] = {}  # id node: (kapan terakhir bangun, pengali intervalnya)
    reported = -math.inf
    last_error = ""
    logger.info(
        "SIMULASI %d node, kirim tiap %g detik. Ctrl+C untuk berhenti.", len(configs), settings.interval_seconds
    )

    while True:
        interval = settings.interval_seconds  # menu debug bisa mengubahnya di tengah putaran
        try:
            configs = load_nodes(settings.nodes_file)  # dibaca ulang supaya bisa diubah saat demo
            last_error = ""
        except (OSError, ValueError) as error:  # berkas sedang diedit atau salah isi
            if str(error) != last_error:
                last_error = str(error)
                logger.warning("%s diabaikan, pengaturan sebelumnya dipakai: %s", settings.nodes_file.name, last_error)

        # Nomor yang dihapus lalu dipakai lagi adalah alat baru, jadi tidak mewarisi ingatan alat lama.
        for gone in woke.keys() - {config.id for config in configs}:
            for memory in (nodes, batteries, woke, master.latest, master.heard, master.signals):
                memory.pop(gone, None)
            master.weak.discard(gone)

        for config in configs:
            woke_at, factor = woke.get(config.id, (-math.inf, 1))
            if not config.aktif or time.monotonic() < woke_at + interval * factor:
                continue
            battery = batteries.get(config.id)
            if battery is None or battery.start_percent != config.baterai:
                clock_hours = battery.clock_hours if battery else 0
                battery = batteries[config.id] = SimulatedBattery(config.baterai, clock_hours)

            vbat = battery.volt(config.cuaca, config.panel, config.gangguan)
            wakes = settings.battery_speedup
            if battery.mah == 0:
                nodes.pop(config.id, None)  # daya putus menghapus ingatan node
                wakes = 0
                logger.warning("%s  baterai habis, node mati", config.nama)
            else:
                _wake_node(config, nodes, battery, vbat, master, cipher, wrong_cipher)

            factor = interval_factor(vbat)
            hours = NODE_INTERVAL_HOURS * factor * settings.battery_speedup
            battery.run(hours, wakes, config.cuaca, config.panel, config.gangguan == "SAKLAR_SENSOR_MACET")
            woke[config.id] = time.monotonic(), factor

        master.silent_after = SILENT_INTERVALS * interval
        report_at = reported + min(60, interval)
        if time.monotonic() >= report_at and master.report([config.id for config in configs]):
            reported = time.monotonic()
        time.sleep(0.5)


def _wake_node(
    config: NodeConfig,
    nodes: dict[int, NodeService],
    battery: SimulatedBattery,
    vbat: float,
    master: MasterService,
    cipher: AesCipher,
    wrong_cipher: AesCipher,
) -> None:
    """Satu siklus node: periksa diri, kirim, tunggu ACK."""
    if config.id not in nodes or config.gangguan == "NODE_NYALA_ULANG":
        nodes[config.id] = NodeService(config.id, config.nama, cipher)
    node = nodes[config.id]
    node.name = config.nama
    if config.gangguan in ("NODE_KURANG_DAYA", "NODE_MACET"):
        node.reset = config.gangguan
    node.cipher = wrong_cipher if config.gangguan == "KUNCI_BEDA" else cipher

    reading = node.self_check.check(read_sensor(config), vbat, battery.clock_hours, node.reset)
    logger.info(
        "%s  hari %d pukul %02d.%02d, %s, baterai %d%% (%.2f V), masalah: %s",
        config.nama,
        (battery.clock_hours + 6) // 24 + 1,
        (battery.clock_hours + 6) % 24,
        battery.clock_hours * 60 % 60,
        config.cuaca if config.panel else f"{config.cuaca}, panel rusak",
        battery.percent,
        vbat,
        ", ".join(reading["masalah"]) or "-",
    )
    node.run_cycle(reading, SimulatedRadio(config.jarak_m, config.peluang_hilang), master.handle_packet)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    try:
        run(Settings())
    except KeyboardInterrupt:
        logger.info("Berhenti.")
