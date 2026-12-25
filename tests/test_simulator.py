"""Test tanpa jaringan: radio dan broker palsu."""

import random
from pathlib import Path

import pytest

from app.adapters.aes_cipher import AesCipher
from app.adapters.simulated_radio import SimulatedRadio, airtime_seconds
from app.adapters.simulated_sensor import read_sensor
from app.config import load_nodes
from app.domain.packet import pack_telemetry, unpack_telemetry
from app.domain.ports import Reception
from app.domain.telemetry import Telemetry
from app.services.master import MasterService
from app.services.node import NodeService

CIPHER = AesCipher(bytes(range(16)))
READING = dict(ph=5.62, lembap=61.8, suhu=27.4, ec=412, n=38, p=21, k=95, vbat=3.28)  # contoh blueprint


class FakePublisher:
    def __init__(self, connected: bool, confirmed: bool):
        self.connected, self.confirmed, self.sent = connected, confirmed, []

    def is_connected(self):
        return self.connected

    def publish(self, topic, payload):
        self.sent.append((topic, payload))
        return self.confirmed


class ScriptedRadio:
    """Nasib tiap paket ditentukan: True sampai, False hilang."""

    def __init__(self, *fates):
        self.fates, self.count = iter(fates), 0

    def send(self, packet):
        self.count += 1
        return Reception(packet, -97, 7.5) if next(self.fates) else None


def cycle(*fates, connected=True, confirmed=True, **change):
    publisher, radio = FakePublisher(connected, confirmed), ScriptedRadio(*fates)
    node = NodeService(1, "Node A", CIPHER, sleep=lambda _: None)
    ok = node.run_cycle(READING | change, radio, MasterService(publisher, CIPHER).handle_packet)
    return ok, publisher.sent, radio.count


def test_paket_sesuai_blueprint():
    data = Telemetry(1, 1284, **READING)
    raw = pack_telemetry(data)
    assert len(raw) == 19 and len(CIPHER.encrypt(raw)) == 32
    assert raw[0] == 1 and raw[1:3] == (1284).to_bytes(2, "little") and raw[17:] == (3280).to_bytes(2, "little")
    assert unpack_telemetry(CIPHER.decrypt(CIPHER.encrypt(raw))) == data


def test_paket_rusak_atau_kunci_beda_ditolak():
    packet = CIPHER.encrypt(pack_telemetry(Telemetry(1, 7, **READING)))
    assert AesCipher(bytes(16)).decrypt(packet) is None
    assert CIPHER.decrypt(packet[:-1]) is None
    assert CIPHER.decrypt(packet[:-1] + bytes([packet[-1] ^ 1])) is None


@pytest.mark.parametrize("size, sf, ms", [(20, 7, 56.6), (20, 12, 1318.9), (32, 9, 246.8), (16, 9, 164.9)])
def test_airtime(size, sf, ms):
    assert airtime_seconds(size, sf) * 1000 == pytest.approx(ms, abs=0.1)


def test_langsung_sampai():
    ok, sent, count = cycle(True, True)
    topic, payload = sent[0]
    assert ok and count == 2 and len(sent) == 1 and topic == "loratani/node/1/telemetry"
    assert payload.pop("ts") > 0
    assert payload == {"id": 1, "seq": 1, **READING, "rssi": -97, "snr": 7.5, "simulasi": True}


def test_ack_hilang_tidak_membuat_data_ganda():
    ok, sent, _ = cycle(True, False, True, True)
    assert ok and len(sent) == 1


def test_berhenti_setelah_dua_kali_ulang():
    assert cycle(False, False, False, True, True) == (False, [], 3)


def test_mqtt_putus_tidak_dibalas_ack():
    assert cycle(True, True, True, connected=False) == (False, [], 3)


def test_broker_tidak_konfirmasi_tidak_dibalas_ack():
    ok, _, count = cycle(True, True, True, confirmed=False)
    assert not ok and count == 3


def test_nilai_mustahil_dibuang():
    assert cycle(True, True, True, ph=20) == (False, [], 3)


def test_radio_jarak_dan_peluang_hilang():
    def arrived(distance, loss):
        radio = SimulatedRadio(distance, loss, random.Random(1), lambda _: None)
        return sum(radio.send(b"x") is not None for _ in range(500))

    assert arrived(150, 0) == 500
    assert arrived(9000, 0) < 25
    assert 400 < arrived(150, 0.1) < 490


def test_nodes_json():
    nodes = load_nodes(Path(__file__).parents[1] / "nodes.json")
    assert [n.id for n in nodes] == [1, 2]
    assert all(cycle(True, True, **read_sensor(n))[0] for n in nodes)
