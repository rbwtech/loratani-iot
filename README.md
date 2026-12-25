# Loratani IoT

Simulator dua node sensor dan satu master Loratani, beserta broker MQTT-nya. Bagian LoRa ditiru di software karena alatnya belum tersedia, sedangkan pengiriman MQTT ke server sungguhan. Protokolnya mengikuti Blueprint Loratani lembar 02 dan 08.

Untuk backend, cukup baca [Kontrak MQTT](#kontrak-mqtt) dan [Yang dikerjakan backend](#yang-dikerjakan-backend).

## Daftar isi
- [Alur kerja](#alur-kerja)
- [Kontrak MQTT](#kontrak-mqtt)
- [Yang dikerjakan backend](#yang-dikerjakan-backend)
- [Struktur proyek](#struktur-proyek)
- [Menjalankan di laptop](#menjalankan-di-laptop)
- [Memasang broker di VPS](#memasang-broker-di-vps)
- [Mengatur demo](#mengatur-demo)
- [Test](#test)
- [Keterbatasan](#keterbatasan)

## Alur kerja

```mermaid
sequenceDiagram
    participant N as Node (simulasi)
    participant M as Master (simulasi)
    participant B as Broker MQTT
    participant L as Backend Loratani
    N->>M: paket LoRa 32 byte (AES-128)
    M->>B: publish loratani/node/{id}/telemetry (QoS 1)
    B-->>M: konfirmasi
    M-->>N: ACK
    B->>L: data sensor
    Note over N,M: Tanpa ACK dalam 1 detik, node mengirim ulang paling banyak 2 kali
```

## Kontrak MQTT

| Hal | Nilai |
|---|---|
| Alamat | `wss://mqtt.rbwtech.io` (MQTT di atas WebSocket, port 443) |
| Akun | `backend`, hanya bisa membaca. Sandinya dikirim lewat jalur pribadi |
| Topik | `loratani/node/{id}/telemetry`, langganan semua node: `loratani/node/+/telemetry` |
| QoS | 1 |
| Isi | JSON |

```json
{"id": 1, "seq": 12, "ph": 6.31, "lembap": 62.8, "suhu": 27.9, "ec": 409, "n": 39, "p": 21, "k": 96,
 "vbat": 3.29, "rssi": -85, "snr": 10, "ts": 1798181350, "simulasi": true}
```

| Key | Satuan | Field di `Condition` | Keterangan |
|---|---|---|---|
| `id` | - | - | Nomor node: 1 = Node A, 2 = Node B |
| `seq` | - | - | Nomor urut kiriman, mulai dari 1 lagi bila node dinyalakan ulang |
| `ph` | - | `ph` | pH tanah |
| `lembap` | % | `humidity` | Kelembapan tanah |
| `suhu` | °C | `temperature` | Suhu tanah |
| `ec` | µS/cm | belum ada | Konduktivitas tanah |
| `n`, `p`, `k` | mg/kg | `nitrogen`, `fosfor`, `kalium` | Estimasi sensor berbasis EC, belum divalidasi laboratorium |
| `vbat` | volt | - | Tegangan baterai node |
| `rssi`, `snr` | dBm, dB | - | Kualitas sinyal LoRa |
| `ts` | detik (Unix, UTC) | - | Waktu master menerima data |
| `simulasi` | - | - | `true` selama data berasal dari simulator |

## Yang dikerjakan backend

1. **Berlangganan** ke `loratani/node/+/telemetry` dengan QoS 1. Pakai client ID tetap dan `clean session = false`, supaya data yang masuk saat backend mati tetap dikirim setelah hidup lagi. Lakukan subscribe di dalam callback `on_connect`, bukan sekali di awal.
2. **Pasangkan node dengan zona.** Data MQTT hanya membawa nomor node, jadi backend perlu menyimpan node mana dipasang di zona mana.
3. **Simpan di tabel sendiri**, misalnya `sensor_readings`. Jangan langsung menjadi `Condition`, karena `Condition` mewajibkan `phase`, `leaf_color`, dan `leaf_condition` yang tidak bisa diukur sensor.
4. **Cegah data ganda** dengan kunci unik `(id, seq, ts)`. QoS 1 boleh mengirim pesan yang sama lebih dari sekali, dan `seq` saja tidak cukup karena bisa mulai dari 1 lagi.
5. **Sediakan endpoint data sensor terakhir per zona**, supaya form "Catat kondisi" di web terisi otomatis. Sertakan `ts` dan `simulasi` agar web bisa menandai data lama dan data simulasi.

Node dianggap mati bila tidak ada data baru selama dua kali interval kirim.

## Struktur proyek

```text
app/
  domain/              Aturan inti, tidak bergantung ke bagian lain
    telemetry.py         Isi satu kiriman dan batas nilai yang masuk akal
    packet.py            Susunan byte paket LoRa (sama dengan firmware ESP32)
    ports.py             Kontrak radio, enkripsi, dan pengirim data
  services/            Alur kerja, hanya memakai domain
    node.py              Kirim, tunggu ACK, kirim ulang
    master.py            Terima, periksa, teruskan ke MQTT, balas ACK
  adapters/            Penghubung ke dunia luar
    simulated_radio.py   LoRa tiruan      -> nanti modul RA-01
    simulated_sensor.py  Sensor tiruan    -> nanti sensor 7-in-1 RS485
    aes_cipher.py        AES-128
    mqtt_publisher.py    Koneksi ke broker (sungguhan)
  config.py            Isi .env dan nodes.json
  main.py              Merangkai semuanya
broker/                Mosquitto dengan Docker
nodes.json             Pengaturan tiap node, bisa diubah saat berjalan
```

Arah ketergantungan: `main` → `adapters` dan `services` → `domain`. Mulai baca dari `app/main.py`, lalu `services/node.py` dan `services/master.py`.

Kalau alatnya sudah ada, firmware ESP32 menggantikan `app/` dan ditaruh di folder `firmware/`. Susunan paket, topik, dan isi JSON tetap, jadi backend tidak perlu berubah selain `simulasi` menjadi `false`.

## Menjalankan di laptop

Butuh Python 3.11+ dan Docker. Di Windows, jalankan `buat-akun.sh` lewat Git Bash.

```bash
docker network create loratani-ai-net
cd broker
bash buat-akun.sh                  # sandi hanya tampil sekali, simpan
docker compose up -d
cd ..

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
cp .env.example .env               # isi MQTT_PASSWORD dengan sandi akun master
python -m app.main
```

## Memasang broker di VPS

```bash
git clone https://github.com/rbwtech/loratani-iot.git /opt/loratani-mqtt
cd /opt/loratani-mqtt/broker
bash buat-akun.sh                  # sebagai root
docker compose up -d
docker compose ps                  # tunggu sampai healthy
```

Lalu di Cloudflare Tunnel yang sudah dipakai `loratani-ai`, tambahkan public hostname `mqtt.rbwtech.io` dengan service `http://loratani-mqtt:9001`. Broker memakai jaringan Docker `loratani-ai-net` yang sama dengan `cloudflared`, jadi tidak ada port yang dibuka ke internet.

Simulator tetap dijalankan dari laptop dengan `MQTT_URL=wss://mqtt.rbwtech.io`. Jalankan satu simulator saja pada satu waktu.

## Mengatur demo

`nodes.json` dibaca ulang terus, jadi cukup ubah lalu simpan tanpa menghentikan simulator.

| Ubah | Yang terjadi |
|---|---|
| `"aktif": false` | Node mati, datanya berhenti |
| `"jarak_m": 9000` | Node di luar jangkauan, kirim ulang 2 kali lalu gagal |
| `"peluang_hilang": 0.5` | Sinyal buruk, sering kirim ulang |
| `"vbat": 3.0` | Mode hemat, interval menjadi empat kali lebih lama |
| `"ph"`, `"lembap"`, dan lainnya | Nilai sensor berubah di kiriman berikutnya |

## Test

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

## Keterbatasan

- Data sensor, RSSI, SNR, dan paket hilang berasal dari simulasi. Jangan dilaporkan sebagai hasil uji jangkauan, keandalan LoRa, atau kondisi sawah.
- Rumus pelemahan sinyal memakai asumsi (`PATH_LOSS_EXPONENT` dan `SHADOWING_DB`), belum diukur di lahan.
- Tabrakan paket antar node belum ditiru.
- Blueprint menulis MQTT TLS port 8883. Di sini dipakai WebSocket TLS port 443 lewat Cloudflare Tunnel supaya tidak membuka port VPS. Pustaka MQTT di ESP32 nanti harus mendukung `wss`, misalnya `esp-mqtt` dari ESP-IDF.
- Enkripsi mengikuti blueprint (AES-128, 32 byte) dan belum punya kode autentikasi pesan. Perlu diganti ke AES-CCM sebelum dipasang di lahan.
