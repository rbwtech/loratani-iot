"""Menu debug: baca keadaan simulator, ubah nodes.json dan setelan lewat HTTP. Hanya hidup bila DEBUG_PORT diisi."""

import hashlib
import json
import logging
import math
import os
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pydantic import ValidationError

from app.config import NODE_INTERVAL_HOURS, LiveSettings, NodeConfig, Settings, load_nodes, parse_nodes
from app.domain.diagnosis import FROZEN_CYCLES, UNCHARGED_HOURS
from app.domain.ports import Publisher
from app.domain.telemetry import SOIL

logger = logging.getLogger("loratani-iot")

ROOT = Path(__file__).parents[2]
MAX_BODY_BYTES = 64 * 1024
DRAIN_BYTES = 16 * MAX_BODY_BYTES
WRONG_TOKEN_SECONDS = 1
WRONG_TOKEN_SLOTS = 4
MAX_CONNECTIONS = 32
REQUEST_SECONDS = 10

# Perkiraan jumlah kiriman sampai kodenya muncul. Yang tidak disebut muncul di kiriman berikutnya.
SENDS_NEEDED = {"SENSOR_MACET": FROZEN_CYCLES, "SINYAL_LEMAH": 8, "NODE_DIAM": 3, "KUNCI_BEDA": 2}
# Kode yang tetap ada sesudah gangguannya dicabut, dan kode yang menghapusnya.
CLEARED_BY = {"CHARGER_TEGANGAN_LEBIH": "NODE_NYALA_ULANG"}

ERRORS = {
    "json_invalid": "bukan JSON yang sah",
    "list_type": "harus berupa daftar node",
    "model_type": "harus berupa objek",
    "missing": "wajib diisi",
    "extra_forbidden": "field ini tidak dikenal",
    "finite_number": "harus angka biasa",
    "literal_error": "pilihannya hanya {expected}",
    "greater_than": "harus lebih dari {gt}",
    "greater_than_equal": "paling kecil {ge}",
    "less_than_equal": "paling besar {le}",
    "too_long": "paling banyak {max_length} node",
    "string_too_short": "wajib diisi",
    "string_too_long": "paling banyak {max_length} huruf",
    "string_pattern_mismatch": "harus satu baris tanpa karakter kendali",
}
# Awalan jenis kesalahan tipe data, misalnya float_type dan float_parsing.
TYPE_ERRORS = {
    "int": "harus bilangan bulat",
    "float": "harus angka",
    "bool": "harus true atau false",
    "string": "harus teks",
}


class RecordingPublisher:
    """Meneruskan kiriman ke broker dan mengingat pesan terakhir yang sudah dikonfirmasi."""

    def __init__(self, publisher: Publisher):
        self.publisher = publisher
        self.nodes: dict[int, dict] = {}
        self.master: dict = {"masalah": [], "node_diam": [], "ts": None}

    def is_connected(self) -> bool:
        return self.publisher.is_connected()

    def publish(self, topic: str, payload: dict) -> bool:
        sent = self.publisher.publish(topic, payload)
        if sent and "id" in payload:
            self.nodes[payload["id"]] = payload
        elif sent:
            self.master = payload
        return sent


class DebugServer(ThreadingHTTPServer):
    # Di Windows, SO_REUSEADDR membolehkan proses lain ikut memakai port yang sama.
    allow_reuse_address = os.name != "nt"
    request_queue_size = MAX_CONNECTIONS  # bawaannya 5, jadi beberapa pengunjung sekaligus sudah ada yang ditolak

    def __init__(self, address: tuple[str, int], token: str, settings: Settings, recorder: RecordingPublisher):
        super().__init__(address, _Handler)
        self.token = token.encode()
        self.settings, self.nodes_file, self.recorder = settings, settings.nodes_file, recorder
        self.last_nodes = load_nodes(self.nodes_file)
        self.titles = {code: entry["judul"] for code, entry in _read_data("masalah.json").items()}
        self.write_lock = threading.Lock()
        self.wrong_slots = threading.BoundedSemaphore(WRONG_TOKEN_SLOTS)
        self.active: dict[socket.socket, float] = {}  # koneksi yang sedang dilayani dan kapan mulainya

    def process_request(self, request, client_address):
        # Bila penuh, yang tertua diputus. Kalau yang baru ditolak, koneksi lambat bisa menutup jalan semua orang.
        if len(self.active) >= MAX_CONNECTIONS:
            self._hang_up(next(iter(list(self.active)), None))
        self.active[request] = time.monotonic()
        super().process_request(request, client_address)

    def service_actions(self):
        # Dipanggil serve_forever terus-menerus. Batas waktu di _Handler hanya per pembacaan, bukan per permintaan.
        for request, started in list(self.active.items()):
            if time.monotonic() > started + REQUEST_SECONDS:
                self._hang_up(request)

    def _hang_up(self, request) -> None:
        if self.active.pop(request, None) is not None:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # sudah ditutup lebih dulu

    def shutdown_request(self, request):
        self.active.pop(request, None)
        super().shutdown_request(request)

    def handle_error(self, request, client_address):
        if not isinstance(sys.exception(), OSError):  # pengunjung yang pergi sebelum dijawab tidak perlu dicatat
            super().handle_error(request, client_address)

    def authorized(self, header: str) -> bool:
        scheme, _, token = header.partition(" ")
        return scheme == "Bearer" and secrets.compare_digest(token.encode(), self.token)

    def state(self) -> dict:
        """Isi GET /keadaan: pengaturan node sekarang ditambah nilai dari pesan MQTT terakhir."""
        try:
            self.last_nodes = load_nodes(self.nodes_file)
        except (OSError, ValueError):
            pass  # sedang disunting: seperti simulator, pakai isi sah yang terakhir
        for gone in self.recorder.nodes.keys() - {config.id for config in self.last_nodes}:
            self.recorder.nodes.pop(gone, None)  # nomornya bisa dipakai lagi oleh node baru
        master = self.recorder.master
        nodes = []
        for config in self.last_nodes:
            sent = self.recorder.nodes.get(config.id, {})
            # Status master menyusul paling lama semenit, jadi kiriman yang lebih baru berarti node sudah pulih.
            silent = config.id in master["node_diam"] and sent.get("ts", 0) < master["ts"]
            nodes.append(
                {"id": config.id, "nama": config.nama, "aktif": config.aktif, "cuaca": config.cuaca}
                | {name: sent.get(name) for name in (*SOIL, "vbat", "rssi", "snr", "ts")}
                | {"masalah": sent.get("masalah", []), "diam": silent}
            )
        return {
            "simulasi": True,
            "interval": self.settings.interval_seconds,
            "nodes": nodes,
            "master": {"masalah": master["masalah"], "ts": master["ts"]},
            "judul": self.titles,  # supaya label di halaman terbaca tanpa token
        }

    def details(self) -> dict:
        """Isi GET /debug: semua yang dibutuhkan menu untuk menyusun formulirnya."""
        content = self.nodes_file.read_bytes()
        hours = NODE_INTERVAL_HOURS * self.settings.battery_speedup
        return {
            "versi": hashlib.sha256(content).hexdigest(),
            "nodes": [node.model_dump() for node in parse_nodes(content.decode("utf-8-sig"))],
            "skema": NodeConfig.model_json_schema(),
            "masalah": _read_data("masalah.json"),
            "pemicu": _read_data("pemicu.json"),
            "tunggu": SENDS_NEEDED | {"PANEL_TIDAK_MENGISI": math.ceil(UNCHARGED_HOURS / hours) + 1},
            "menetap": CLEARED_BY,
            "setelan": self.live_settings(),
            "skema_setelan": LiveSettings.model_json_schema(),
        }

    def live_settings(self) -> dict:
        return self.settings.model_dump(include=set(LiveSettings.model_fields))

    def save_settings(self, body: bytes) -> tuple[int, dict]:
        """Ubah setelan yang sedang dipakai dan simpan untuk start berikutnya. Yang tidak dikirim tetap."""
        try:
            changed = LiveSettings.model_validate_json(body).model_dump(exclude_unset=True)
        except ValueError as error:
            return 422, {"kesalahan": _describe(error)}
        with self.write_lock:
            saved = self.live_settings() | changed
            _replace(_settings_file(self.settings), (json.dumps(saved, indent=2) + "\n").encode())
            _apply(self.settings, saved)
        logger.info("Menu debug: setelan disimpan, %s", saved)
        return 200, {"setelan": saved}

    def save_nodes(self, body: bytes, version: str) -> tuple[int, dict]:
        """Ganti isi nodes.json bila versinya masih sama. Return status HTTP dan isi jawabannya."""
        with self.write_lock:
            if version != hashlib.sha256(self.nodes_file.read_bytes()).hexdigest():
                return 409, {"pesan": "nodes.json sudah diubah di tempat lain. Muat ulang lalu coba lagi."}
            try:
                nodes = parse_nodes(body)
            except ValueError as error:
                return 422, {"kesalahan": _describe(error)}
            saved = [node.model_dump() for node in nodes]
            content = (json.dumps(saved, ensure_ascii=False, indent=2) + "\n").encode()
            _replace(self.nodes_file, content)
        logger.info("Menu debug: %s disimpan, %d node", self.nodes_file.name, len(saved))
        return 200, {"versi": hashlib.sha256(content).hexdigest(), "nodes": saved}


class _Handler(BaseHTTPRequestHandler):
    server: DebugServer
    timeout = REQUEST_SECONDS  # koneksi yang diam tidak boleh menahan thread selamanya
    unread = 0  # isi PUT yang belum dibaca
    server_version, sys_version = "loratani", ""

    def do_GET(self):
        if self.path == "/keadaan":
            self._answer(lambda: (200, self.server.state()))
        elif self.path != "/debug":
            self._reply(404, {"pesan": "Alamat tidak ada."})
        elif self._authorized():
            self._answer(lambda: (200, self.server.details()))

    def do_PUT(self):
        declared = self.headers.get("Content-Length", "")
        if not declared.isdecimal() or len(declared) > 10:  # int() menolak angka ribuan digit
            return self._reply(411, {"pesan": "Panjang isi permintaan harus disebutkan."})
        length = int(declared)
        self.unread = min(length, DRAIN_BYTES)
        if not self._authorized():
            return None
        if self.path not in ("/debug/nodes", "/debug/setelan"):
            return self._reply(404, {"pesan": "Alamat tidak ada."})
        if length > MAX_BODY_BYTES:
            return self._reply(413, {"pesan": "Isi terlalu besar, paling banyak 64 KB."})
        body, self.unread = self.rfile.read(length), 0
        if self.path == "/debug/setelan":
            return self._answer(lambda: self.server.save_settings(body))
        return self._answer(lambda: self.server.save_nodes(body, self.headers.get("If-Match", "")))

    def log_message(self, *args):
        pass  # /keadaan dibaca tiap 5 detik, catatannya hanya menenggelamkan log simulator

    def _authorized(self) -> bool:
        if self.server.authorized(self.headers.get("Authorization", "")):
            return True
        # Hanya token salah yang ditahan, dan yang ditahan dibatasi. Token benar tidak boleh ikut antre di belakangnya.
        if self.server.wrong_slots.acquire(blocking=False):
            try:
                time.sleep(WRONG_TOKEN_SECONDS)
            finally:
                self.server.wrong_slots.release()
            self._reply(401, {"pesan": "Token salah."})
        else:
            self._reply(429, {"pesan": "Token salah. Terlalu banyak percobaan, coba lagi sebentar lagi."})
        return False

    def _answer(self, action):
        try:
            status, content = action()
        except (OSError, ValueError) as error:
            logger.warning("Menu debug: %s", error)
            status, content = 500, {"pesan": "Berkas simulator tidak bisa dibaca atau ditulis. Lihat log simulator."}
        self._reply(status, content)

    def _reply(self, status: int, content: dict):
        # Isi yang ditolak dibuang tanpa disimpan. Menutup koneksi dengan data belum terbaca bisa menghilangkan jawaban.
        while self.unread > 0 and (chunk := self.rfile.read(min(self.unread, MAX_BODY_BYTES))):
            self.unread -= len(chunk)
        body = json.dumps(content, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _read_data(name: str) -> dict:
    return json.loads((ROOT / name).read_text("utf-8-sig"))


def _settings_file(settings: Settings) -> Path:
    return settings.nodes_file.with_name("setelan.json")


def _apply(settings: Settings, changed: dict) -> None:
    for name, value in changed.items():
        setattr(settings, name, value)  # objek yang sama dipakai perulangan di main.py


def _load_settings(settings: Settings) -> None:
    """Pakai setelan terakhir dari menu debug, yang menang atas .env."""
    path = _settings_file(settings)
    try:
        _apply(settings, LiveSettings.model_validate_json(path.read_bytes()).model_dump(exclude_unset=True))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        logger.warning("%s diabaikan, setelan dari .env dipakai: %s", path.name, error)


def _describe(error: ValueError) -> list[dict]:
    """Kesalahan isi dalam bahasa Indonesia. lokasi "0.lembap" untuk node, "interval_seconds" untuk setelan."""
    if not isinstance(error, ValidationError):  # id kembar
        return [{"lokasi": "id", "pesan": str(error)}]
    found = []
    for item in error.errors():
        template = ERRORS.get(item["type"]) or TYPE_ERRORS.get(item["type"].partition("_")[0], "nilai tidak valid")
        context = {
            key: format(value, "g") if isinstance(value, float) else str(value).replace(" or ", " atau ")
            for key, value in item.get("ctx", {}).items()
        }
        found.append({"lokasi": ".".join(map(str, item["loc"])), "pesan": template.format(**context)})
    return found


def _replace(path: Path, content: bytes) -> None:
    """Tulis utuh atau tidak sama sekali, supaya simulator tidak pernah membaca berkas setengah jadi."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if path.exists():
            shutil.copymode(path, temporary)  # mkstemp membuat berkas yang hanya bisa dibaca pemiliknya
        for attempt in range(1, 11):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:  # Windows menolak selama berkas tujuan sedang dibaca
                if attempt == 10:
                    raise
                time.sleep(0.05)
    finally:
        Path(temporary).unlink(missing_ok=True)


def start_debug_server(settings: Settings, publisher: Publisher) -> DebugServer:
    """Jalankan menu debug di thread terpisah. Publisher pengganti ada di atribut recorder."""
    token = settings.debug_token.get_secret_value() if settings.debug_token else secrets.token_urlsafe(24)
    _load_settings(settings)
    server = DebugServer((settings.debug_host, settings.debug_port), token, settings, RecordingPublisher(publisher))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if not settings.debug_token:
        logger.warning("Menu debug: DEBUG_TOKEN kosong, token untuk kali ini: %s", token)
    logger.info("Menu debug di http://%s:%d", settings.debug_host, settings.debug_port)
    return server
