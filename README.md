# Loratani IoT

Simulator jaringan sensor tanah sawah berbasis LoRa dan MQTT. Dua node sensor mengirim data ke satu master lewat LoRa, lalu master meneruskannya ke server lewat MQTT.

Bagian LoRa dan sensornya ditiru di software, sedangkan pengiriman MQTT ke broker sungguhan. Dengan begitu backend dan aplikasi bisa dikembangkan sebelum alatnya selesai dirakit. Proyek ini bagian dari Loratani, sistem pemantauan kondisi tanah sawah.

## Daftar isi
- [Fitur](#fitur)
- [Cara kerja](#cara-kerja)
- [Mulai cepat](#mulai-cepat)
- [Konfigurasi](#konfigurasi)
- [Protokol LoRa](#protokol-lora)
- [Data MQTT](#data-mqtt)
- [Menghubungkan backend](#menghubungkan-backend)
- [Memasang broker di server](#memasang-broker-di-server)
- [Struktur proyek](#struktur-proyek)
- [Pengembangan](#pengembangan)
- [Batasan](#batasan)

## Fitur

- Node mengirim data, menunggu ACK, dan mengirim ulang bila paketnya hilang.
- Radio tiruan menghitung lama paket di udara, kuat sinyal menurut jarak, dan paket yang hilang.
- Paket 19 byte dienkripsi AES-128, dengan susunan yang sama untuk firmware ESP32 nanti.
- Kondisi node bisa diubah saat simulator berjalan: dimatikan, dijauhkan, atau baterainya dilemahkan.
- Broker Mosquitto siap pakai dengan akun terpisah untuk pengirim dan pembaca, beserta halaman statusnya.

## Cara kerja

```mermaid
sequenceDiagram
    participant N as Node (simulasi)
    participant M as Master (simulasi)
    participant B as Broker MQTT
    participant S as Backend
    N->>M: paket LoRa 32 byte (AES-128)
    M->>B: publish loratani/node/{id}/telemetry (QoS 1)
    B-->>M: konfirmasi
    M-->>N: ACK
    B->>S: data sensor
    Note over N,M: Tanpa ACK dalam 1 detik, node mengirim ulang paling banyak 2 kali
```

## Mulai cepat

Butuh Python 3.11+ dan Docker. Di Windows, jalankan perintah berikut lewat Git Bash.

```bash
git clone https://github.com/rbwtech/loratani-iot.git
cd loratani-iot

# 1. Broker
docker network create loratani-ai-net
cd broker
bash buat-akun.sh                  # di Linux pakai sudo. Sandi hanya tampil sekali, simpan
docker compose up -d
cd ..

# 2. Simulator
python3 -m venv .venv              # Git Bash: python -m venv .venv
source .venv/bin/activate          # Git Bash: source .venv/Scripts/activate
python -m pip install -r requirements.txt
cp .env.example .env               # isi MQTT_PASSWORD dengan sandi akun master
python -m app.main
```

Pengaturan contoh ini mengirim tiap 30 detik. Bila berhasil, tiap kiriman tampil seperti ini:

```text
13:53:35  Node A  seq 1  kirim ke-1: ACK diterima (RSSI -82 dBm, SNR 10 dB)
13:53:36  Node B  seq 1  kirim ke-1: paket hilang di jalan
13:53:37  Node B  seq 1  kirim ke-2: ACK diterima (RSSI -93 dBm, SNR 10 dB)
```

## Konfigurasi

Sambungan diatur di `.env`:

| Variabel | Wajib | Default | Keterangan |
|---|---|---|---|
| `MQTT_URL` | Ya | - | Alamat broker, diawali `ws://` atau `wss://` |
| `MQTT_USER` | Ya | - | Akun pengirim, yaitu `master` |
| `MQTT_PASSWORD` | Ya | - | Sandi akun tersebut |
| `INTERVAL_SECONDS` | Tidak | `900` | Jarak antar kiriman tiap node |

Kondisi tiap node diatur di `nodes.json`. Berkas ini dibaca ulang terus, jadi cukup ubah lalu simpan tanpa menghentikan simulator. Bila isinya salah, simulator menampilkan peringatan dan tetap memakai pengaturan sebelumnya.

| Ubah | Yang terjadi |
|---|---|
| `"aktif": false` | Node mati, datanya berhenti |
| `"jarak_m": 9000` | Node di luar jangkauan, kirim ulang 2 kali lalu gagal |
| `"peluang_hilang": 0.5` | Sinyal buruk, sering kirim ulang |
| `"vbat": 3.0` | Mode hemat, interval menjadi empat kali lebih lama |
| `"ph"`, `"lembap"`, dan lainnya | Nilai sensor berubah di kiriman berikutnya |

Jalankan satu simulator saja untuk satu broker, supaya nomor node tidak bentrok.

## Protokol LoRa

| Parameter | Nilai |
|---|---|
| Frekuensi | 433 MHz |
| Spreading factor, bandwidth, coding rate | SF9, 125 kHz, 4/5 |
| Daya pancar | +17 dBm |
| Interval kirim | 15 menit, atau 60 menit bila baterai di bawah 3,10 V |
| Tunggu ACK | 1 detik |
| Kirim ulang | Maksimal 2 kali |
| Enkripsi | AES-128 CBC, IV 16 byte nol, padding PKCS7, 19 byte menjadi 32 byte |

Isi paket sebelum dienkripsi, little-endian:

| Byte | Field | Ukuran | Isi |
|---|---|---|---|
| 0 | id | 1 | Nomor node |
| 1 | seq | 2 | Nomor urut kiriman |
| 3 | pH | 2 | nilai × 100 |
| 5 | kelembapan | 2 | % × 10 |
| 7 | suhu | 2 | °C × 10 |
| 9 | EC | 2 | µS/cm |
| 11 | N | 2 | mg/kg |
| 13 | P | 2 | mg/kg |
| 15 | K | 2 | mg/kg |
| 17 | VBAT | 2 | mV |

ACK berisi `id` (1 byte) dan `seq` (2 byte) dari paket yang diterima, juga dienkripsi.

## Data MQTT

Topiknya `loratani/node/{id}/telemetry` dengan QoS 1. Untuk membaca semua node, langganan ke `loratani/node/+/telemetry`.

```json
{"id": 1, "seq": 12, "ph": 6.31, "lembap": 62.8, "suhu": 27.9, "ec": 409, "n": 39, "p": 21, "k": 96,
 "vbat": 3.29, "rssi": -85, "snr": 10, "ts": 1798181350, "simulasi": true}
```

| Key | Satuan | Keterangan |
|---|---|---|
| `id` | - | Nomor node |
| `seq` | - | Nomor urut kiriman, mulai dari 1 lagi bila simulator atau alatnya dinyalakan ulang |
| `ph` | - | pH tanah |
| `lembap` | % | Kelembapan tanah |
| `suhu` | °C | Suhu tanah |
| `ec` | µS/cm | Konduktivitas tanah |
| `n`, `p`, `k` | mg/kg | Estimasi sensor berbasis EC, belum divalidasi laboratorium |
| `vbat` | volt | Tegangan baterai node |
| `rssi`, `snr` | dBm, dB | Kualitas sinyal LoRa |
| `ts` | detik (Unix, UTC) | Waktu master pertama kali menerima data, tetap sama bila pesannya terkirim ulang |
| `simulasi` | - | `true` selama data berasal dari simulator |

## Menghubungkan backend

1. **Berlangganan dengan QoS 1** memakai akun `backend`, yang hanya bisa membaca. Tulis path `/loratani` di pengaturan koneksinya, karena sebagian library MQTT memakai `/mqtt` bila path tidak diisi. Pakai client ID tetap dan `clean session = false`, supaya data yang masuk saat backend mati tetap dikirim setelah hidup lagi. Lakukan subscribe di dalam callback `on_connect`, bukan sekali di awal.
2. **Pasangkan node dengan lahan.** Data MQTT hanya membawa nomor node, jadi backend perlu menyimpan node mana dipasang di lahan atau zona mana.
3. **Cegah data ganda** dengan kunci unik `(id, seq, ts)`. QoS 1 boleh mengirim pesan yang sama lebih dari sekali, dan `seq` saja tidak cukup karena bisa mulai dari 1 lagi.
4. **Simpan pembacaan sensor di tabel sendiri**, terpisah dari catatan yang diisi petani seperti fase tanaman dan warna daun.
5. **Tandai data lama dan data simulasi** di aplikasi memakai `ts` dan `simulasi`. Node dianggap mati bila tidak ada data baru selama dua kali interval kirimnya. Interval itu empat kali lebih lama bila `vbat` terakhir di bawah 3,10 V. Buat angkanya bisa diatur, karena saat demo biasanya lebih pendek.

Di API backend Loratani (repo terpisah), `lembap`, `suhu`, `n`, `p`, dan `k` menjadi `humidity`, `temperature`, `nitrogen`, `fosfor`, dan `kalium`.

## Memasang broker di server

Broker hanya membuka port di `127.0.0.1`. Untuk diakses dari internet, letakkan di belakang tunnel atau reverse proxy yang menyediakan TLS dan mendukung WebSocket.

```bash
docker network create loratani-ai-net   # lewati bila sudah ada
cd loratani-iot/broker
sudo bash buat-akun.sh
docker compose up -d
docker compose ps                  # tunggu sampai healthy
```

Contoh dengan Cloudflare Tunnel, bila `cloudflared` berjalan di jaringan Docker `loratani-ai-net`. Urutannya penting, jalur `/loratani` harus di atas:

| Urutan | Hostname | Path | Service |
|---|---|---|---|
| 1 | domain broker | `loratani` | `http://loratani-mqtt:9001` |
| 2 | domain broker | kosong | `http://loratani-mqtt-web:8080` |

Alamat broker menjadi `wss://<domain>/loratani`. Alamat tanpa `/loratani` membuka halaman status, bukan broker. Halaman status hanya bisa dijangkau dari jaringan Docker tersebut, jadi tunnel atau reverse proxy-nya juga harus berjalan di sana.

Setelah `git pull` atau mengganti sandi, jalankan `docker compose up -d --force-recreate` dari folder `broker/`. Tanpa `--force-recreate`, broker tetap memakai pengaturan dan sandi lama.

## Struktur proyek

```text
app/
  domain/              Aturan inti, tidak bergantung ke bagian lain
    telemetry.py         Isi satu kiriman dan batas nilai yang masuk akal
    packet.py            Susunan byte paket LoRa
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
broker/                Mosquitto dan halaman statusnya dengan Docker
nodes.json             Kondisi tiap node
```

Arah ketergantungan: `main` → `adapters` dan `services` → `domain`. Mulai baca dari `app/main.py`, lalu `services/node.py` dan `services/master.py`.

Kalau alatnya sudah ada, firmware ESP32 menggantikan `app/`. Susunan paket, topik, dan isi JSON tetap, jadi backend tidak perlu berubah. Bedanya hanya firmware mengirim `"simulasi": false`.

## Pengembangan

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

Jangan commit `.env` dan `broker/passwd`. Keduanya sudah ada di `.gitignore`.

## Batasan

- Data sensor, RSSI, SNR, dan paket hilang berasal dari simulasi, bukan hasil uji jangkauan, keandalan LoRa, atau kondisi sawah.
- Rumus pelemahan sinyal memakai asumsi (`PATH_LOSS_EXPONENT` dan `SHADOWING_DB`) yang belum diukur di lahan.
- Tabrakan paket antar node belum ditiru.
- Pustaka MQTT di ESP32 nanti harus mendukung WebSocket dengan TLS (`wss`), misalnya `esp-mqtt` dari ESP-IDF.
- Enkripsi belum punya kode autentikasi pesan, dan belum menolak paket lama yang direkam lalu dikirim ulang (replay). Perlu diganti ke AES-CCM sebelum dipasang di lahan. Jangan memakai `seq` sebagai nonce, karena nomornya terulang setelah node dinyalakan ulang.
