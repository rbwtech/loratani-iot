"""Test tanpa jaringan: radio dan broker palsu."""

import hashlib
import http.client
import itertools
import json
import logging
import os
import random
import socket
import threading
import time
import tracemalloc
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import main
from app.adapters import debug_server
from app.adapters.aes_cipher import AesCipher
from app.adapters.simulated_battery import SimulatedBattery
from app.adapters.simulated_radio import SimulatedRadio, airtime_seconds
from app.adapters.simulated_sensor import read_sensor
from app.config import NodeConfig, Settings, load_nodes
from app.domain.diagnosis import NODE_PROBLEMS, SelfCheck, SensorReply, interval_factor
from app.domain.packet import pack_telemetry, unpack_telemetry
from app.domain.ports import Reception
from app.domain.telemetry import Telemetry
from app.services.master import STATUS_TOPIC, MasterService
from app.services.node import NodeService

NODES_FILE = Path(__file__).parents[1] / "nodes.json"
CIPHER = AesCipher(bytes(range(16)))
READING = dict(ph=5.62, lembap=61.8, suhu=27.4, ec=412, n=38, p=21, k=95, vbat=3.28)


def settings(**change):
    return Settings(_env_file=None, **dict(mqtt_url="ws://x", mqtt_user="x", mqtt_password="x") | change)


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
    monkeypatch.setattr(main, "MqttPublisher", lambda _: publisher)
    monkeypatch.setattr(main, "SimulatedRadio", lambda *_: ScriptedRadio(True, True))
    # Tiap putaran satu siklus kirim, lalu satu perubahan berkas. Selesai saat perubahannya habis.
    clock = SimpleNamespace(monotonic=itertools.count(step=1000).__next__, sleep=lambda _: next(edits)())
    monkeypatch.setattr(main, "time", clock)
    caplog.set_level(logging.INFO)

    with pytest.raises(StopIteration):
        main.run(settings(interval_seconds=15, nodes_file=path))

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


# Menu debug

TOKEN = "token-uji-cukup-panjang"
PEMICU = json.loads((NODES_FILE.parent / "pemicu.json").read_text("utf-8"))


def call(port, method, url, body=None, token=TOKEN, version=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if version:
        headers["If-Match"] = version
    connection.request(method, url, body, headers)
    response = connection.getresponse()
    result = response.status, json.loads(response.read())
    connection.close()
    return result


@pytest.fixture
def debug(tmp_path, monkeypatch):
    monkeypatch.setattr(debug_server, "WRONG_TOKEN_SECONDS", 0.1)
    path = tmp_path / "nodes.json"
    path.write_bytes(NODES_FILE.read_bytes())
    recorder = debug_server.RecordingPublisher(FakePublisher(connected=True, confirmed=True))
    used = settings(nodes_file=path, interval_seconds=30)
    server = debug_server.DebugServer(("127.0.0.1", 0), TOKEN, used, recorder)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    ask = partial(call, server.server_port)
    nodes = json.loads(path.read_text("utf-8"))
    yield SimpleNamespace(
        path=path, recorder=recorder, call=ask, nodes=nodes, settings=used, server=server, port=server.server_port
    )
    server.shutdown()
    server.server_close()


def put(debug, nodes, **change):
    body = nodes if isinstance(nodes, bytes) else json.dumps(nodes).encode()
    change.setdefault("version", hashlib.sha256(debug.path.read_bytes()).hexdigest())
    return debug.call("PUT", "/debug/nodes", body, **change)


def test_tanpa_debug_port_simulator_tetap_sama(monkeypatch):
    for name in ("DEBUG_PORT", "DEBUG_HOST", "DEBUG_TOKEN", "NODES_FILE"):
        monkeypatch.delenv(name, raising=False)
    plain = settings(debug_port="", debug_token="", nodes_file="")  # baris kosong di .env
    assert (plain.debug_port, plain.debug_token, plain.nodes_file) == (None, None, Path("nodes.json"))

    used = []
    publisher = FakePublisher(connected=True, confirmed=True)

    def master_service(given, *args):
        used.append(given)
        return MasterService(given, *args)

    def stop(_):
        raise StopIteration

    monkeypatch.chdir(NODES_FILE.parent)
    monkeypatch.setattr(main, "MqttPublisher", lambda _: publisher)
    monkeypatch.setattr(main, "MasterService", master_service)
    monkeypatch.setattr(main, "start_debug_server", lambda *_: pytest.fail("menu debug tidak boleh hidup"))
    monkeypatch.setattr(main, "SimulatedRadio", lambda *_: ScriptedRadio(*[True] * 6))
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=stop))
    with pytest.raises(StopIteration):
        main.run(plain)
    assert used == [publisher]


def test_debug_port_menyalakan_menu_di_simulator(monkeypatch, caplog):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    started, states = [], []

    def start(*args):
        started.append(debug_server.start_debug_server(*args))
        return started[0]

    def ask_then_stop(_):
        states.append(call(port, "GET", "/keadaan", token=None)[1])
        raise StopIteration

    monkeypatch.chdir(NODES_FILE.parent)
    monkeypatch.setattr(main, "MqttPublisher", lambda _: FakePublisher(connected=True, confirmed=True))
    monkeypatch.setattr(main, "start_debug_server", start)
    monkeypatch.setattr(main, "SimulatedRadio", lambda *_: ScriptedRadio(*[True] * 6))
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=ask_then_stop))
    caplog.set_level(logging.INFO)
    try:
        with pytest.raises(StopIteration):
            main.run(settings(debug_port=port, debug_token="", interval_seconds=30, nodes_file="nodes.json"))
        token = started[0].token.decode()
        assert len(token) >= 16 and caplog.text.count(token) == 1  # token acak ditulis sekali
    finally:
        started[0].shutdown()
        started[0].server_close()

    state = states[0]
    assert state["simulasi"] is True and state["interval"] == 30
    assert [(n["id"], n["nama"], n["aktif"], n["cuaca"]) for n in state["nodes"]] == [
        (1, "Node 1", True, "cerah"),
        (2, "Node 2", True, "cerah"),
    ]
    assert all(n["lembap"] > 0 and n["ts"] and n["masalah"] == ["NODE_NYALA_ULANG"] for n in state["nodes"])
    assert state["master"]["masalah"] == ["MASTER_NYALA_ULANG"] and state["master"]["ts"]


@pytest.mark.parametrize("token", ["rahasia-pendek", "rahasia dengan spasi", "rahasia-beraksén-panjang"])
def test_token_tidak_sah_ditolak_tanpa_ikut_tercetak(token):
    with pytest.raises(ValueError, match="debug_token") as error:
        settings(debug_token=token)
    assert token not in str(error.value)


def test_keadaan_dari_pesan_yang_terkirim(debug):
    status, state = debug.call("GET", "/keadaan", token=None)
    empty = dict.fromkeys(("ph", "lembap", "suhu", "ec", "n", "p", "k", "vbat", "rssi", "snr", "ts")) | {"masalah": [], "diam": False}
    assert status == 200 and empty.items() <= state["nodes"][0].items()
    assert state["judul"]["SENSOR_DIAM"] == "Sensor tanah tidak terbaca"  # label terbaca tanpa token
    assert state["master"] == {"masalah": [], "ts": None}

    telemetry = dict(id=1, ph=6.1, lembap=60.5, suhu=27.0, vbat=3.3, rssi=-122, masalah=["SINYAL_LEMAH"], ts=100)
    debug.recorder.publish("t", telemetry)
    debug.recorder.publish("s", {"masalah": ["SEMUA_NODE_DIAM"], "node_diam": [2], "ts": 101})
    debug.recorder.publisher.confirmed = False  # tidak sampai ke broker, jadi tidak boleh tampil
    debug.recorder.publish("t", telemetry | {"lembap": 1})

    state = debug.call("GET", "/keadaan", token=None)[1]
    a, b = state["nodes"]
    assert (a["lembap"], a["vbat"], a["rssi"], a["ts"], a["masalah"], a["diam"]) == (60.5, 3.3, -122, 100, ["SINYAL_LEMAH"], False)
    assert b["diam"] is True and b["lembap"] is None
    assert state["master"] == {"masalah": ["SEMUA_NODE_DIAM"], "ts": 101}

    debug.recorder.publisher.confirmed = True
    debug.recorder.publish("t", telemetry | {"id": 2, "ts": 102})  # datanya masuk lagi sebelum status berikutnya
    assert debug.call("GET", "/keadaan", token=None)[1]["nodes"][1]["diam"] is False

    debug.path.write_text("[")  # sedang disunting
    assert [n["id"] for n in debug.call("GET", "/keadaan", token=None)[1]["nodes"]] == [1, 2]


def test_debug_berisi_bahan_formulir(debug):
    status, body = debug.call("GET", "/debug")
    assert status == 200 and body["versi"] == hashlib.sha256(debug.path.read_bytes()).hexdigest()
    assert [n["id"] for n in body["nodes"]] == [1, 2]
    assert body["skema"]["properties"]["cuaca"]["enum"] == ["cerah", "mendung", "hujan"]
    assert body["pemicu"] == PEMICU and "SENSOR_DIAM" in body["masalah"]
    assert body["tunggu"].keys() | set(body["menetap"]) <= PEMICU.keys()
    assert body["tunggu"]["PANEL_TIDAK_MENGISI"] == 72 * 4 + 1  # percepatan 1, satu kiriman 15 menit
    assert body["setelan"] == {"interval_seconds": 30, "battery_speedup": 1}
    assert body["skema_setelan"]["properties"].keys() == body["setelan"].keys()
    assert body["skema_setelan"]["properties"]["battery_speedup"]["maximum"] == 24
    assert not any("mqtt" in text or "token" in text for text in (*body["setelan"], *body["skema_setelan"]["properties"]))


@pytest.mark.parametrize("token", [None, "salah", TOKEN + "x", TOKEN[:-1]])
def test_token_salah_ditolak_dan_diperlambat(debug, token):
    before = debug.path.read_bytes()
    start = time.perf_counter()
    assert debug.call("GET", "/debug", token=token)[0] == 401
    assert put(debug, [], token=token)[0] == 401
    assert time.perf_counter() - start >= 0.18 and debug.path.read_bytes() == before


def test_token_benar_tidak_ikut_menunggu_token_salah(debug, monkeypatch):
    monkeypatch.setattr(debug_server, "WRONG_TOKEN_SECONDS", 1)
    statuses = []
    guesses = [
        threading.Thread(target=lambda: statuses.append(debug.call("GET", "/debug", token="x")[0]))
        for _ in range(20)
    ]
    for guess in guesses:
        guess.start()
    start = time.perf_counter()
    assert debug.call("GET", "/debug")[0] == 200 and time.perf_counter() - start < 0.5
    for guess in guesses:
        guess.join()
    assert sorted(statuses) == [401] * 4 + [429] * 16


def test_isi_tanpa_token_tidak_disimpan_di_memori(debug):
    body = b"a" * 1024 * 1024
    tracemalloc.start()
    try:
        assert debug.call("PUT", "/debug/nodes", body, token=None)[0] == 401
        assert tracemalloc.get_traced_memory()[1] < 512 * 1024
    finally:
        tracemalloc.stop()


def test_koneksi_lambat_tidak_menghalangi_yang_lain(debug, monkeypatch):
    monkeypatch.setattr(debug_server, "REQUEST_SECONDS", 1)
    starts = (b"GET /keadaan HTTP/1.1\r\nX: ", b"PUT /debug/nodes HTTP/1.1\r\nContent-Length: 1000000\r\n\r\n")
    slow = []
    for start in starts * debug_server.MAX_CONNECTIONS:
        slow.append(socket.create_connection(("127.0.0.1", debug.port), timeout=5))
        slow[-1].sendall(start)
    assert debug.call("GET", "/keadaan", token=None)[0] == 200
    time.sleep(1.2)
    assert not debug.server.active  # semuanya diputus walaupun tiap pembacaan belum melewati batas waktunya
    if os.name != "nt":  # di Windows thread-nya baru selesai setelah batas waktu pembacaan habis
        assert threading.active_count() < 10
    for connection in slow:
        connection.close()


def test_panjang_isi_ribuan_digit_ditolak(debug, capfd):
    with socket.create_connection(("127.0.0.1", debug.port), timeout=5) as connection:
        connection.sendall(b"PUT /debug/nodes HTTP/1.1\r\nContent-Length: " + b"9" * 5000 + b"\r\n\r\n")
        assert b" 411 " in connection.recv(100)
    assert "Traceback" not in capfd.readouterr().err


def test_simpan_node(debug):
    debug.nodes[0] |= {"nama": "Sawah Timur", "cuaca": "hujan"}
    third = debug.nodes[1] | {"id": 3}
    status, body = put(debug, [*debug.nodes, third])
    assert status == 200 and body["versi"] == hashlib.sha256(debug.path.read_bytes()).hexdigest()
    assert [n.nama for n in load_nodes(debug.path)] == ["Sawah Timur", "Node 2", "Node 2"]
    assert body["nodes"][0]["cuaca"] == "hujan"
    assert debug.call("GET", "/keadaan", token=None)[1]["nodes"][0]["cuaca"] == "hujan"
    assert list(debug.path.parent.iterdir()) == [debug.path]


def test_versi_bentrok(debug):
    version = debug.call("GET", "/debug")[1]["versi"]
    debug.path.write_text(json.dumps(debug.nodes[:1]))  # disunting tangan sesudah menu dibuka
    before = debug.path.read_bytes()
    for stale in (version, None):
        status, body = put(debug, debug.nodes, version=stale)
        assert status == 409 and body["pesan"]
    assert debug.path.read_bytes() == before


def test_dua_simpan_bersamaan_hanya_satu_yang_menang(debug):
    version, statuses = hashlib.sha256(debug.path.read_bytes()).hexdigest(), []
    saves = [
        threading.Thread(target=lambda: statuses.append(put(debug, debug.nodes[:n], version=version)[0]))
        for n in (0, 1)
    ]
    for save in saves:
        save.start()
    for save in saves:
        save.join()
    assert sorted(statuses) == [200, 409]


@pytest.mark.parametrize(
    "change, lokasi, pesan",
    [
        (lambda a, b: [a, b | {"id": 1}], "id", "ada id node yang dipakai dua kali"),
        (lambda a, b: [a | {"warna": "hijau"}], "0.warna", "field ini tidak dikenal"),
        (lambda a, b: [a, b | {"lembap": 101}], "1.lembap", "paling besar 100"),
        (lambda a, b: [a | {"ec": -1}], "0.ec", "paling kecil 0"),
        (lambda a, b: [a | {"jarak_m": 0}], "0.jarak_m", "harus lebih dari 0"),
        (lambda a, b: [a | {"jarak_m": float("inf")}], "0.jarak_m", "harus angka biasa"),
        (lambda a, b: [a | {"ph": "asam"}], "0.ph", "harus angka"),
        (lambda a, b: [a | {"id": 1.5}], "0.id", "harus bilangan bulat"),
        (lambda a, b: [a | {"cuaca": "salju"}], "0.cuaca", "pilihannya hanya 'cerah', 'mendung' atau 'hujan'"),
        (lambda a, b: [{k: v for k, v in a.items() if k != "nama"}], "0.nama", "wajib diisi"),
        (lambda a, b: [a | {"nama": ""}], "0.nama", "wajib diisi"),
        (lambda a, b: [a | {"nama": "x" * 41}], "0.nama", "paling banyak 40 huruf"),
        (lambda a, b: [a | {"nama": "A\n23:59:59  palsu"}], "0.nama", "harus satu baris tanpa karakter kendali"),
        (lambda a, b: [{}] * 256, "", "paling banyak 255 node"),
        (lambda a, b: [1], "0", "harus berupa objek"),
        (lambda a, b: a, "", "harus berupa daftar node"),
        (lambda a, b: b"[", "", "bukan JSON yang sah"),
    ],
)
def test_isi_salah_tidak_disimpan(debug, change, lokasi, pesan):
    before = debug.path.read_bytes()
    status, body = put(debug, change(*debug.nodes))
    assert status == 422 and {"lokasi": lokasi, "pesan": pesan} in body["kesalahan"]
    assert debug.path.read_bytes() == before


def test_setelan_berlaku_langsung_dan_menang_atas_env(debug, caplog):
    before, path = debug.path.read_bytes(), debug.path.with_name("setelan.json")
    status, body = debug.call("PUT", "/debug/setelan", b'{"interval_seconds": 60, "battery_speedup": 12}')
    assert (status, body) == (200, {"setelan": {"interval_seconds": 60, "battery_speedup": 12}})
    assert debug.call("PUT", "/debug/setelan", b'{"interval_seconds": 45}')[1]["setelan"]["battery_speedup"] == 12
    assert (debug.settings.interval_seconds, debug.settings.battery_speedup) == (45, 12)
    assert debug.call("GET", "/keadaan", token=None)[1]["interval"] == 45
    assert debug.path.read_bytes() == before and sorted(debug.path.parent.iterdir()) == sorted([debug.path, path])

    restarted = settings(nodes_file=debug.path, interval_seconds=900)
    debug_server._load_settings(restarted)
    assert (restarted.interval_seconds, restarted.battery_speedup) == (45, 12)
    path.write_text('{"interval_seconds": 1}')  # disunting tangan sampai rusak
    restarted = settings(nodes_file=debug.path, interval_seconds=900)
    debug_server._load_settings(restarted)
    assert restarted.interval_seconds == 900 and "setelan.json diabaikan" in caplog.text


@pytest.mark.parametrize(
    "body, lokasi, pesan",
    [
        (b'{"interval_seconds": 14}', "interval_seconds", "paling kecil 15"),
        (b'{"battery_speedup": 25}', "battery_speedup", "paling besar 24"),
        (b'{"interval_seconds": 1e999}', "interval_seconds", "harus angka biasa"),
        (b'{"mqtt_url": "ws://lain/"}', "mqtt_url", "field ini tidak dikenal"),
        (b"[]", "", "harus berupa objek"),
    ],
)
def test_setelan_salah_tidak_disimpan(debug, body, lokasi, pesan):
    status, answer = debug.call("PUT", "/debug/setelan", body)
    assert status == 422 and {"lokasi": lokasi, "pesan": pesan} in answer["kesalahan"]
    assert debug.settings.interval_seconds == 30 and not debug.path.with_name("setelan.json").exists()
    assert debug.call("PUT", "/debug/setelan", b"{}", token="salah")[0] == 401


def test_interval_baru_langsung_dipakai_dan_nodes_json_disalin(tmp_path, monkeypatch):
    clock, sent_at, silent, masters = SimpleNamespace(now=0.0), [], [], []
    used = settings(nodes_file=tmp_path / "nodes.json", interval_seconds=900)  # berkasnya belum ada
    publisher = FakePublisher(connected=True, confirmed=True)

    def sleep(_):
        clock.now += 10
        sent_at.extend([clock.now - 10] * (sum(t != STATUS_TOPIC for t, _ in publisher.sent) - len(sent_at)))
        silent.extend(p["node_diam"] for t, p in publisher.sent if t == STATUS_TOPIC)
        if clock.now == 100:
            used.interval_seconds = 20
        if clock.now == 160:
            raise StopIteration

    monkeypatch.setattr("time.monotonic", lambda: clock.now)
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    monkeypatch.setattr(main, "MqttPublisher", lambda _: publisher)
    monkeypatch.setattr(main, "SimulatedRadio", lambda *_: ScriptedRadio(True, True))
    monkeypatch.setattr(main, "MasterService", lambda *args: masters.append(MasterService(*args)) or masters[0])
    with pytest.raises(StopIteration):
        main.run(used)
    assert masters[0].silent_after == 50
    assert used.nodes_file.read_bytes() == NODES_FILE.read_bytes()
    assert sent_at == [0, 0, 100, 100, 120, 120, 140, 140] and not any(silent)


def simulate_run(monkeypatch, used, sleep, radio=lambda *_: ScriptedRadio(True, True)):
    """Jalankan main.run dengan jam palsu. sleep(putaran ke berapa) dipanggil di akhir tiap putaran."""
    clock, turns = SimpleNamespace(now=0.0), itertools.count(1)
    recorder = debug_server.RecordingPublisher(FakePublisher(connected=True, confirmed=True))
    monkeypatch.setattr("time.monotonic", lambda: clock.now)
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=lambda _: sleep(next(turns))))
    monkeypatch.setattr(main, "MqttPublisher", lambda _: recorder)
    monkeypatch.setattr(main, "SimulatedRadio", radio)
    return clock, recorder


def test_nomor_bekas_tidak_mewarisi_node_lama(tmp_path, monkeypatch):
    healthy = json.loads(NODES_FILE.read_text("utf-8"))[0]
    used = settings(nodes_file=tmp_path / "nodes.json", interval_seconds=900)
    old = healthy | {"id": 3, "lembap": 90, "gangguan": "CHARGER_TEGANGAN_LEBIH"}
    new = healthy | {"id": 3, "lembap": 20}
    states = []

    def sleep(turn):
        states.append(server.state()["nodes"])
        clock.now += 20
        used.nodes_file.write_text(json.dumps([healthy, *([old] if turn < 3 else [new] if turn > 3 else [])]))
        if turn == 5:
            raise StopIteration

    used.nodes_file.write_text(json.dumps([healthy, old]))
    clock, recorder = simulate_run(monkeypatch, used, sleep)
    server = debug_server.DebugServer(("127.0.0.1", 0), TOKEN, used, recorder)
    server.server_close()
    with pytest.raises(StopIteration):
        main.run(used)
    sent = [payload for topic, payload in recorder.publisher.sent if payload.get("id") == 3]
    assert [(payload["seq"], payload["masalah"]) for payload in sent] == [
        (1, ["CHARGER_TEGANGAN_LEBIH", "NODE_NYALA_ULANG"]),
        (1, ["NODE_NYALA_ULANG"]),
    ]
    assert [len(nodes) for nodes in states] == [2, 2, 2, 1, 2] and states[4][1]["lembap"] < 50


def test_interval_diubah_saat_node_mengirim(tmp_path, monkeypatch):
    """Node yang sudah dilewati dengan interval lama tidak boleh dinilai diam memakai interval baru."""
    nodes = json.loads(NODES_FILE.read_text("utf-8"))
    used = settings(nodes_file=tmp_path / "nodes.json", interval_seconds=900)
    used.nodes_file.write_text(json.dumps(nodes))

    def radio(distance, _):
        if distance == 777:
            used.interval_seconds = 15
        return ScriptedRadio(True, True)

    def sleep(turn):
        clock.now += 400
        used.nodes_file.write_text(json.dumps([*nodes, nodes[0] | {"id": 3, "jarak_m": 777}]))
        if turn == 3:
            raise StopIteration

    clock, recorder = simulate_run(monkeypatch, used, sleep, radio)
    with pytest.raises(StopIteration):
        main.run(used)
    assert used.interval_seconds == 15
    assert not any(payload.get("node_diam") for _, payload in recorder.publisher.sent)


@pytest.mark.parametrize("size", [64 * 1024 + 1, 300 * 1024])
def test_isi_terlalu_besar(debug, size):
    before = debug.path.read_bytes()
    assert put(debug, b" " * size)[0] == 413
    assert debug.path.read_bytes() == before


def test_alamat_lain_tidak_ada(debug):
    assert debug.call("GET", "/nodes.json")[0] == 404
    assert debug.call("PUT", "/debug", b"[]")[0] == 404


def test_penulisan_atomik(debug, monkeypatch):
    before, real_replace, failures = debug.path.read_bytes(), debug_server.os.replace, []

    def broken(*_):
        raise OSError("disk penuh")

    monkeypatch.setattr(debug_server.os, "replace", broken)
    assert put(debug, debug.nodes[:1])[0] == 500
    assert debug.path.read_bytes() == before and list(debug.path.parent.iterdir()) == [debug.path]

    def busy_twice(source, target):  # Windows: berkas tujuan sedang dibaca
        assert Path(source).parent == debug.path.parent and debug.path.read_bytes() == before
        if len(failures) < 2:
            failures.append(1)
            raise PermissionError
        real_replace(source, target)

    monkeypatch.setattr(debug_server.os, "replace", busy_twice)
    assert put(debug, debug.nodes[:1])[0] == 200 and len(load_nodes(debug.path)) == 1


def test_simulator_tidak_pernah_membaca_berkas_setengah_jadi(debug):
    done, broken = threading.Event(), []

    def read():
        while not done.wait(0.001):
            try:
                load_nodes(debug.path)
            except OSError:
                pass  # Windows: sedang diganti, simulator memakai isi sebelumnya
            except ValueError as error:
                broken.append(error)

    reader = threading.Thread(target=read)
    reader.start()
    try:
        assert all(put(debug, [debug.nodes[0] | {"id": i} for i in range(1, n)])[0] == 200 for n in range(2, 100, 5))
    finally:
        done.set()
        reader.join()
    assert broken == []


@pytest.mark.parametrize("code", PEMICU)
def test_pemicu_sah_dan_memunculkan_masalahnya(code, tmp_path, monkeypatch):
    """Node sehat berjalan dulu, lalu diubah seperti lewat menu, sampai kodenya terkirim."""
    healthy = json.loads(NODES_FILE.read_text("utf-8"))[0] | {"peluang_hilang": 0}
    changed = healthy | PEMICU[code]
    assert code in json.loads((NODES_FILE.parent / "masalah.json").read_text("utf-8"))
    NodeConfig.model_validate(changed)

    path = tmp_path / "nodes.json"
    path.write_text(json.dumps([healthy]))
    publisher, rng = FakePublisher(connected=True, confirmed=True), random.Random(1)
    clock, before, seen_at = SimpleNamespace(now=0.0, turns=0), [], []

    def sleep(_):
        clock.now, clock.turns = clock.now + 900, clock.turns + 1
        if clock.turns == 5:
            before.extend(publisher.sent)
            path.write_text(json.dumps([changed]))
        elif clock.turns > 5 and not seen_at and found(publisher.sent[len(before) :]):
            seen_at.append(clock.turns - 5)
        if clock.turns == 120:
            raise StopIteration

    monkeypatch.setattr("time.monotonic", lambda: clock.now)
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    monkeypatch.setattr(main, "MqttPublisher", lambda _: publisher)
    monkeypatch.setattr(main, "SimulatedRadio", lambda d, loss: SimulatedRadio(d, loss, rng, lambda _: None))
    monkeypatch.setattr(main, "NodeService", partial(NodeService, sleep=lambda _: None))

    def found(sent):
        codes = [c for _, payload in sent for c in payload["masalah"]]
        return codes.count(code) + sum(code == "NODE_DIAM" and bool(p.get("node_diam")) for _, p in sent)

    used = settings(nodes_file=path, battery_speedup=24)
    with pytest.raises(StopIteration):
        main.run(used)

    server = debug_server.DebugServer(("127.0.0.1", 0), TOKEN, used, None)
    server.server_close()
    assert seen_at[0] <= server.details()["tunggu"].get(code, 1)  # perkiraan yang tampil di menu
    if "baterai" in PEMICU[code]:  # harus muncul di kiriman pertama, bukan karena lama-lama habis sendiri
        assert code in next(payload for _, payload in publisher.sent[len(before) :] if "id" in payload)["masalah"]
    assert code == "NODE_NYALA_ULANG" or found(before) == 0
