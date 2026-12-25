"""Test tanpa jaringan: radio dan broker palsu."""

import itertools
import json
import logging
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import main
from app.adapters.aes_cipher import AesCipher
from app.adapters.simulated_battery import SimulatedBattery
from app.adapters.simulated_radio import SimulatedRadio, airtime_seconds
from app.adapters.simulated_sensor import read_sensor
from app.config import Settings, load_nodes
from app.domain.diagnosis import NODE_PROBLEMS, SelfCheck, SensorReply, interval_factor
from app.domain.packet import pack_telemetry, unpack_telemetry
from app.domain.ports import Reception
from app.domain.telemetry import Telemetry
from app.services.master import STATUS_TOPIC, MasterService
from app.services.node import NodeService

NODES_FILE = Path(__file__).parents[1] / "nodes.json"
CIPHER = AesCipher(bytes(range(16)))
READING = dict(ph=5.62, lembap=61.8, suhu=27.4, ec=412, n=38, p=21, k=95, vbat=3.28)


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


def test_paket_sesuai_protokol():
    data = Telemetry(1, 1284, **READING)
    raw = pack_telemetry(data)
    assert len(raw) == 21 and len(CIPHER.encrypt(raw)) == 32
    assert raw[0] == 1 and raw[1:3] == (1284).to_bytes(2, "little") and raw[17:19] == (3280).to_bytes(2, "little")
    assert unpack_telemetry(CIPHER.decrypt(CIPHER.encrypt(raw))) == data


def test_paket_membawa_masalah_dan_nilai_kosong():
    data = Telemetry(1, 7, *[None] * 7, vbat=3.05, masalah=("SENSOR_DIAM", "BATERAI_LEMAH"))
    raw = pack_telemetry(data)
    assert raw[3:17] == b"\xff" * 14 and raw[19:] == (0b100001).to_bytes(2, "little")
    assert unpack_telemetry(raw) == data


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
    assert payload == {"id": 1, "seq": 1, **READING, "masalah": [], "rssi": -97, "snr": 7.5, "simulasi": True}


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


def test_kirim_ulang_memakai_ts_yang_sama(monkeypatch):
    """Broker bisa sudah menerima pesannya walaupun konfirmasinya terlambat."""
    monkeypatch.setattr("time.time", itertools.count(1000).__next__)
    publisher = FakePublisher(connected=True, confirmed=False)
    master = MasterService(publisher, CIPHER)
    for seq in (1, 1, 1, 2):
        packet = CIPHER.encrypt(pack_telemetry(Telemetry(1, seq, **READING)))
        assert master.handle_packet(Reception(packet, -97, 7.5)) is None
    ts = [payload["ts"] for _, payload in publisher.sent]
    assert ts[0] == ts[1] == ts[2] < ts[3]


def test_seq_terulang_setelah_node_menyala_ulang_tetap_dikirim(monkeypatch):
    monkeypatch.setattr("time.time", itertools.count(1000, step=60).__next__)
    publisher = FakePublisher(connected=True, confirmed=True)
    master = MasterService(publisher, CIPHER)
    for _ in range(2):
        assert master.handle_packet(Reception(CIPHER.encrypt(pack_telemetry(Telemetry(1, 1, **READING))), -97, 7.5))
    assert len(publisher.sent) == 2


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
    nodes = load_nodes(NODES_FILE)
    assert [n.id for n in nodes] == [1, 2]
    assert all(cycle(True, True, **read_sensor(n).values)[0] for n in nodes)


def test_sensor_di_nilai_batas_tidak_dibuang_master():
    node = load_nodes(NODES_FILE)[0].model_copy(update=dict(ph=14, lembap=100, suhu=60))
    assert all(SelfCheck().check(read_sensor(node), 3.3, 0)["masalah"] == () for _ in range(50))


def test_id_node_ganda_ditolak(tmp_path):
    path = tmp_path / "nodes.json"
    path.write_text(json.dumps(json.loads(NODES_FILE.read_text("utf-8"))[:1] * 2))
    with pytest.raises(ValueError, match="dua kali"):
        load_nodes(path)


def test_nodes_json_rusak_saat_simulator_jalan(tmp_path, monkeypatch, caplog):
    node, path = json.loads(NODES_FILE.read_text("utf-8"))[0], tmp_path / "nodes.json"
    path.write_text(json.dumps([node]))
    edits = iter(
        [
            lambda: path.write_text("["),
            lambda: None,  # masih rusak, peringatannya tidak boleh diulang
            path.unlink,
            lambda: path.write_text(json.dumps([node | {"nama": "Baru"}]), "utf-8-sig"),
        ]
    )
    publisher = FakePublisher(connected=True, confirmed=True)
    monkeypatch.setattr(main, "NODES_FILE", path)
    monkeypatch.setattr(main, "MqttPublisher", lambda _: publisher)
    monkeypatch.setattr(main, "SimulatedRadio", lambda *_: ScriptedRadio(True, True))
    # Tiap putaran satu siklus kirim, lalu satu perubahan berkas. Selesai saat perubahannya habis.
    clock = SimpleNamespace(monotonic=itertools.count(step=1000).__next__, sleep=lambda _: next(edits)())
    monkeypatch.setattr(main, "time", clock)
    caplog.set_level(logging.INFO)

    with pytest.raises(StopIteration):
        main.run(Settings(_env_file=None, mqtt_url="ws://x", mqtt_user="x", mqtt_password="x", interval_seconds=15))

    assert [payload["seq"] for topic, payload in publisher.sent if topic != STATUS_TOPIC] == [1, 2, 3, 4, 5]
    assert caplog.text.count("nodes.json diabaikan") == 2
    assert "Baru  seq 5" in caplog.text


SOIL_OK = dict(ph=6.2, lembap=62, suhu=27, ec=410, n=38, p=21, k=95)
IN_AIR = SOIL_OK | dict(lembap=0, ec=0, n=0, p=0, k=0)


def node_config(**change):
    return load_nodes(NODES_FILE)[0].model_copy(update=change)


@pytest.mark.parametrize(
    "gangguan, siklus",
    [
        ("SENSOR_DIAM", 1),
        ("SENSOR_DATA_RUSAK", 1),
        ("SENSOR_NILAI_MUSTAHIL", 1),
        ("SENSOR_LEPAS", 1),
        ("SENSOR_MACET", 24),
        ("CHARGER_TEGANGAN_LEBIH", 1),
        ("UKUR_BATERAI_RUSAK", 1),
        ("SAKLAR_SENSOR_MACET", 1),
    ],
)
def test_node_mengenali_gangguannya(gangguan, siklus):
    node, battery, health = node_config(gangguan=gangguan), SimulatedBattery(80), SelfCheck()
    volt = battery.volt("cerah", True, gangguan)
    found = [health.check(read_sensor(node), volt, hour / 4)["masalah"] for hour in range(siklus)]
    assert found == [()] * (siklus - 1) + [(gangguan,)]


def test_nilai_tanah_dikosongkan_bila_sensor_rusak():
    for reply in (
        SensorReply(None),
        SensorReply(None, True),
        SensorReply(SOIL_OK | {"suhu": 3276.7}),
        SensorReply(SOIL_OK | {"n": 0x7FFF}),
        SensorReply(SOIL_OK | {"ec": 0}),
    ):
        reading = SelfCheck().check(reply, 3.3, 0)
        assert reading["ph"] is None and reading["n"] is None and reading["vbat"] == 3.3
        ok, sent, _ = cycle(True, True, **reading)
        assert ok and sent[0][1]["ph"] is None and sent[0][1]["masalah"] == list(reading["masalah"])


def test_masalah_hilang_setelah_pulih():
    health = SelfCheck()
    assert health.check(SensorReply(IN_AIR), 3.05, 0)["masalah"] == ("SENSOR_LEPAS", "BATERAI_LEMAH")
    # Baterai baru dianggap pulih di 3,20 V, supaya pemberitahuan tidak hidup dan mati bergantian.
    assert health.check(SensorReply(SOIL_OK), 3.15, 0)["masalah"] == ("BATERAI_LEMAH",)
    assert health.check(SensorReply(SOIL_OK), 3.21, 0)["masalah"] == ()
    assert health.check(SensorReply(SOIL_OK), 2.85, 0)["masalah"] == ("BATERAI_KRITIS",)


def test_charger_berbahaya_ditahan_sampai_node_menyala_ulang():
    health = SelfCheck()
    assert [health.check(SensorReply(SOIL_OK), volt, 0)["masalah"] for volt in (4.2, 3.4)] == [
        ("CHARGER_TEGANGAN_LEBIH",)
    ] * 2


def test_panel_tidak_disalahkan_setelah_pengukur_baterai_pulih():
    health = SelfCheck()
    for clock, volt in ((0, 3.3), (1, 0.0), (100, 0.0), (101, 3.3)):
        reading = health.check(SensorReply(SOIL_OK), volt, clock)
    assert reading["masalah"] == ()


def test_alasan_menyala_dikirim_sampai_ada_ack():
    publisher = FakePublisher(connected=False, confirmed=True)
    node, master = NodeService(1, "Node A", CIPHER, sleep=lambda _: None), MasterService(publisher, CIPHER)
    for publisher.connected in (False, True, True):
        reading = node.self_check.check(SensorReply(SOIL_OK), 3.3, 0, node.reset)
        node.run_cycle(reading, ScriptedRadio(*[True] * 6), master.handle_packet)
    assert [payload["masalah"] for _, payload in publisher.sent] == [["NODE_NYALA_ULANG"], []]


def test_node_dan_master_sepakat_soal_mode_hemat():
    """Selisih pembulatan di 3,10 V membuat master mengira node diam padahal sedang mode hemat."""
    battery = SimulatedBattery(6)
    while battery.mah:
        volt = battery.volt("cerah", False)
        sent = unpack_telemetry(pack_telemetry(Telemetry(1, 1, **READING | {"vbat": volt})))
        assert interval_factor(sent.vbat) == interval_factor(volt)
        battery.run(0.25, 1, "cerah", False)


def test_saklar_macet_menguras_baterai_walaupun_cerah():
    battery = SimulatedBattery(100)
    battery.run(48, 192, "cerah", True, sensor_stuck_on=True)
    assert battery.percent < 40


def simulate(cuaca, panel, days, start=80, step_hours=0.25):
    """Return (baterai, hari pertama PANEL_TIDAK_MENGISI atau None)."""
    battery, health, first = SimulatedBattery(start), SelfCheck(), None
    while battery.clock_hours < days * 24 and battery.mah:
        volt = battery.volt(cuaca, panel)
        found = health.check(SensorReply(SOIL_OK | {"ph": battery.clock_hours % 14}), volt, battery.clock_hours)
        if "PANEL_TIDAK_MENGISI" in found["masalah"] and first is None:
            first = battery.clock_hours / 24
        battery.run(step_hours, step_hours * 4, cuaca, panel)
    return battery, first


@pytest.mark.parametrize("step_hours", [0.25, 6])
@pytest.mark.parametrize("cuaca", ["cerah", "mendung", "hujan"])
@pytest.mark.parametrize("start", [20, 60, 100])
def test_cuaca_saja_tidak_dianggap_panel_rusak(cuaca, start, step_hours):
    battery, first = simulate(cuaca, True, 20, start, step_hours)
    assert first is None and battery.percent > start - 5


@pytest.mark.parametrize("step_hours", [0.25, 6])
def test_panel_rusak_ketahuan_dalam_empat_hari(step_hours):
    _, first = simulate("cerah", False, 20, 80, step_hours)
    assert 3 <= first <= 4


def test_baterai_tanpa_matahari_sesuai_blueprint():
    battery, _ = simulate("cerah", False, 35, 100)
    assert battery.percent == pytest.approx(20, abs=1)


def test_baterai_kosong_terisi_lagi():
    battery = SimulatedBattery(0)
    battery.run(6, 0, "cerah", True)
    assert battery.mah > 0


def master_with(publisher, monkeypatch, start=1000.0):
    clock = SimpleNamespace(now=start)
    monkeypatch.setattr("time.monotonic", lambda: clock.now)
    return MasterService(publisher, CIPHER, interval_seconds=900), clock


def receive(master, node_id, seq, vbat=3.3, rssi=-97, snr=7.5, cipher=CIPHER):
    packet = cipher.encrypt(pack_telemetry(Telemetry(node_id, seq, **READING | {"vbat": vbat})))
    return master.handle_packet(Reception(packet, rssi, snr))


def test_master_melaporkan_node_diam(monkeypatch):
    publisher = FakePublisher(connected=True, confirmed=True)
    master, clock = master_with(publisher, monkeypatch)

    def report():
        assert master.report([1, 2])
        topic, payload = publisher.sent[-1]
        assert topic == "loratani/master/status" and payload["simulasi"] is True
        return payload["masalah"], payload["node_diam"]

    assert report() == (["MASTER_NYALA_ULANG"], [])
    receive(master, 1, 1)
    receive(master, 2, 1, vbat=3.05)  # mode hemat: baru dianggap diam setelah empat kali lebih lama
    clock.now += 900 * 2.5 + 1
    assert report() == ([], [1])
    clock.now += 900 * 7.5
    assert report() == (["SEMUA_NODE_DIAM"], [1, 2])
    # Node 3 baru dikenal: ditunggu selama mode hemat, tidak langsung dianggap diam.
    assert master.report([3]) and publisher.sent[-1][1]["node_diam"] == []
    receive(master, 1, 2)
    assert report() == ([], [2])


def test_node_tidak_dianggap_diam_karena_mqtt_putus(monkeypatch):
    publisher = FakePublisher(connected=False, confirmed=True)
    master, clock = master_with(publisher, monkeypatch)
    clock.now += 3000
    assert receive(master, 1, 1) is None and not master.report([1])
    publisher.connected = True
    assert master.report([1]) and publisher.sent[-1][1]["node_diam"] == []


def test_kunci_beda_dilaporkan(monkeypatch):
    publisher = FakePublisher(connected=True, confirmed=True)
    master, clock = master_with(publisher, monkeypatch)
    for _ in range(3):
        assert receive(master, 1, 1, cipher=AesCipher(bytes(16))) is None
    clock.now += 900 * 4  # node mode hemat baru mengirim lagi setelah empat interval
    assert master.report([1]) and "KUNCI_BEDA" in publisher.sent[-1][1]["masalah"]


@pytest.mark.parametrize("rssi, snr, lemah", [(-97, 7.5, False), (-122, 0, True), (-110, -8, True)])
def test_sinyal_lemah(rssi, snr, lemah):
    publisher = FakePublisher(connected=True, confirmed=True)
    master = MasterService(publisher, CIPHER)
    for seq in range(1, 4):
        receive(master, 1, seq, rssi=rssi, snr=snr)
    assert [bool(payload["masalah"]) for _, payload in publisher.sent] == [False, False, lemah]


def test_sinyal_lemah_tidak_berkedip_di_ambang():
    publisher = FakePublisher(connected=True, confirmed=True)
    master = MasterService(publisher, CIPHER)
    for seq, rssi in enumerate([-122] * 3 + [-120] * 8 + [-110] * 8, start=1):
        receive(master, 1, seq, rssi=rssi, snr=0)
    lemah = [bool(payload["masalah"]) for _, payload in publisher.sent]
    assert lemah[2:11] == [True] * 9 and lemah[-1] is False


def test_status_tetap_tiap_menit_walaupun_konfirmasi_terlambat():
    publisher = FakePublisher(connected=True, confirmed=False)
    master = MasterService(publisher, CIPHER)
    assert master.report([1]) and master.report([1])
    assert [payload["masalah"] for _, payload in publisher.sent] == [["MASTER_NYALA_ULANG"], []]


def test_setiap_kode_punya_penjelasan():
    catalog = json.loads((NODES_FILE.parent / "masalah.json").read_text("utf-8"))
    from_master = {"SINYAL_LEMAH", "NODE_DIAM", "SEMUA_NODE_DIAM", "KUNCI_BEDA", "MASTER_NYALA_ULANG"}
    firmware_only = {"RADIO_MASTER_RUSAK", "MASTER_KURANG_DAYA"}
    assert set(catalog) == set(NODE_PROBLEMS) | from_master | firmware_only | {"MASTER_DIAM"}
    for entry in catalog.values():
        assert entry.keys() == {"tingkat", "judul", "petani", "teknisi", "ganti"}
        assert entry["tingkat"] in ("info", "peringatan", "kritis") and entry["petani"] and entry["teknisi"]


def test_nodes_json_salah_ketik_ditolak(tmp_path):
    path, node = tmp_path / "nodes.json", json.loads(NODES_FILE.read_text("utf-8"))[0]
    for wrong in ({"vbat": 3.0}, {"gangguan": "SENSOR_MATI"}, {"cuaca": "badai"}):
        path.write_text(json.dumps([node | wrong]))
        with pytest.raises(ValueError):
            load_nodes(path)
