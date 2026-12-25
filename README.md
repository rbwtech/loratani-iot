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
- [Deteksi kerusakan](#deteksi-kerusakan)
- [Menghubungkan backend](#menghubungkan-backend)
- [Memasang broker di server](#memasang-broker-di-server)
- [Struktur proyek](#struktur-proyek)
- [Pengembangan](#pengembangan)
- [Batasan](#batasan)

## Fitur

- Node mengirim data, menunggu ACK, dan mengirim ulang bila paketnya hilang.
- Radio tiruan menghitung lama paket di udara, kuat sinyal menurut jarak, dan paket yang hilang.
- Paket 21 byte dienkripsi AES-128, dengan susunan yang sama untuk firmware ESP32 nanti.
- Baterai dan panel surya ditiru: terisi siang hari menurut cuaca, terpakai tiap kiriman, dan bisa habis.
- Node dan master memeriksa dirinya sendiri lalu mengirim kode masalah. Langkah perbaikan tiap kode ada di `masalah.json`.
- Kondisi node bisa diubah saat simulator berjalan: dimatikan, dijauhkan, cuacanya diganti, atau alatnya dirusak.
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
13:53:35  Node 1  hari 1 pukul 06.00, cerah, baterai 80% (3.35 V), masalah: NODE_NYALA_ULANG
13:53:35  Node 1  seq 1  kirim ke-1: ACK diterima (RSSI -82 dBm, SNR 10 dB)
13:53:35  Node 2  hari 1 pukul 06.00, cerah, baterai 75% (3.34 V), masalah: NODE_NYALA_ULANG
13:53:36  Node 2  seq 1  kirim ke-1: paket hilang di jalan
13:53:37  Node 2  seq 1  kirim ke-2: ACK diterima (RSSI -93 dBm, SNR 10 dB)
```

## Konfigurasi

Sambungan diatur di `.env`:

| Variabel | Wajib | Default | Keterangan |
|---|---|---|---|
| `MQTT_URL` | Ya | - | Alamat broker, diawali `ws://` atau `wss://` |
| `MQTT_USER` | Ya | - | Akun pengirim, yaitu `master` |
| `MQTT_PASSWORD` | Ya | - | Sandi akun tersebut |
| `INTERVAL_SECONDS` | Tidak | `900` | Jarak antar kiriman tiap node, minimal 15 |
| `BATTERY_SPEEDUP` | Tidak | `1` | Percepatan baterai, 1 sampai 24. `1` berarti satu kiriman dihitung 15 menit, `24` berarti 6 jam |
| `DEBUG_PORT` | Tidak | kosong | Port [menu debug](#menu-debug). Kosong berarti mati |
| `DEBUG_HOST` | Tidak | `127.0.0.1` | Alamat yang didengarkan menu debug |
| `DEBUG_TOKEN` | Tidak | acak | Token menu debug, minimal 16 karakter tanpa spasi. Bila kosong, dibuat acak tiap mulai dan ditulis di log |
| `NODES_FILE` | Tidak | `nodes.json` | Letak berkas kondisi node. Bila belum ada, disalin dari `nodes.json` bawaan |

Kondisi tiap node diatur di `nodes.json`. Berkas ini dibaca ulang terus, jadi cukup ubah lalu simpan tanpa menghentikan simulator. Bila isinya salah, simulator menampilkan peringatan dan tetap memakai pengaturan sebelumnya.

| Ubah | Yang terjadi |
|---|---|
| `"aktif": false` | Node mati, master melaporkannya diam |
| `"jarak_m": 9000` | Node di luar jangkauan, kirim ulang 2 kali lalu gagal |
| `"peluang_hilang": 0.5` | Sinyal buruk, sering kirim ulang |
| `"cuaca": "mendung"` | Panel menghasilkan lebih sedikit. Pilihannya `cerah`, `mendung`, `hujan` |
| `"panel": false` | Panel rusak atau tertutup, baterai hanya terpakai |
| `"baterai": 4` | Isi baterai langsung menjadi 4%, node masuk mode hemat. Tambahkan `"panel": false` supaya tidak langsung terisi lagi |
| `"gangguan": "SENSOR_DIAM"` | Meniru kerusakan, lihat [Deteksi kerusakan](#deteksi-kerusakan). `null` berarti normal |
| `"ph"`, `"lembap"`, dan lainnya | Nilai sensor berubah di kiriman berikutnya |

Di bawah 3,10 V (sekitar 5%) node masuk mode hemat, sehingga intervalnya empat kali lebih lama. Hari simulasi dimulai pukul 06.00.

Jalankan satu simulator saja untuk satu broker, supaya nomor node tidak bentrok.

### Menu debug

Menu debug mengubah `nodes.json`, `INTERVAL_SECONDS`, dan `BATTERY_SPEEDUP` lewat HTTP saat simulator berjalan, dipakai oleh halaman web. Untuk menyalakannya, isi `.env` lalu jalankan simulator seperti biasa:

```bash
DEBUG_PORT=5192
DEBUG_TOKEN=
```

Bila `DEBUG_TOKEN` kosong, simulator membuat token acak tiap mulai dan menulisnya di log. Untuk token tetap, isi dengan hasil perintah berikut, bukan kata buatan sendiri, karena percobaan token tidak dibatasi per alamat:

```bash
python -c "import secrets; print(secrets.token_urlsafe(24))"
```

| Permintaan | Token | Isi |
|---|---|---|
| `GET /keadaan` | Tidak | Nama, cuaca, nilai, masalah, dan status diam tiap node, keadaan master, serta judul tiap kode masalah. Nilainya dari pesan MQTT terakhir yang terkirim, `null` bila belum ada |
| `GET /debug` | Ya | `versi`, isi `nodes.json`, `setelan`, skema isian keduanya, `masalah.json`, `pemicu.json`, `tunggu` (perkiraan jumlah kiriman sampai kodenya muncul), dan `menetap` (kode yang bertahan sesudah gangguannya dicabut, beserta kode yang menghapusnya) |
| `PUT /debug/nodes` | Ya | Mengganti daftar node. Kirim `versi` di header `If-Match`. Jawaban 409 berarti berkasnya sudah berubah, 422 berarti isinya salah, 413 berarti lebih dari 64 KB |
| `PUT /debug/setelan` | Ya | Mengubah `interval_seconds` dan `battery_speedup`, misalnya `{"interval_seconds": 60}`. Langsung berlaku, disimpan di `setelan.json` di folder `NODES_FILE`, dan menang atas `.env` selama menu debug menyala |

Token dikirim lewat header `Authorization: Bearer <token>`. Token salah dijawab 401 setelah satu detik, atau 429 bila lebih dari empat percobaan berjalan bersamaan. [`pemicu.json`](pemicu.json) berisi perubahan pada satu node yang memunculkan tiap kode masalah, sebagian baru muncul setelah beberapa kiriman. `CHARGER_TEGANGAN_LEBIH` tetap ada sesudah gangguannya dicabut, sampai node menyala ulang.

Menu debug tidak memakai TLS. Biarkan `DEBUG_HOST` di `127.0.0.1`, kecuali jaringannya tertutup seperti jaringan Docker. Bila di Docker, isi `DEBUG_HOST=0.0.0.0` dan arahkan `NODES_FILE` ke folder yang boleh ditulis, misalnya `/data/nodes.json`. Pasang foldernya, bukan berkasnya, karena berkasnya diganti utuh tiap disimpan. Sambungan MQTT tidak pernah dikirim ke menu debug dan tidak bisa diubah dari sana.

## Protokol LoRa

| Parameter | Nilai |
|---|---|
| Frekuensi | 433 MHz |
| Spreading factor, bandwidth, coding rate | SF9, 125 kHz, 4/5 |
| Daya pancar | +17 dBm |
| Interval kirim | 15 menit, atau 60 menit bila baterai di bawah 3,10 V |
| Tunggu ACK | 1 detik |
| Kirim ulang | Maksimal 2 kali |
| Enkripsi | AES-128 CBC, IV 16 byte nol, padding PKCS7, 21 byte menjadi 32 byte |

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
| 19 | masalah | 2 | Satu bit per kode, urutannya di [Deteksi kerusakan](#deteksi-kerusakan) |

Nilai tanah yang tidak bisa dibaca dikirim sebagai `0xFFFF`.

ACK berisi `id` (1 byte) dan `seq` (2 byte) dari paket yang diterima, juga dienkripsi.

## Data MQTT

Ada dua topik.

### Data sensor: `loratani/node/{id}/telemetry`

Untuk membaca semua node, langganan ke `loratani/node/+/telemetry`.

```json
{"id": 1, "seq": 12, "ph": 6.31, "lembap": 62.8, "suhu": 27.9, "ec": 409, "n": 39, "p": 21, "k": 96,
 "vbat": 3.29, "masalah": [], "rssi": -85, "snr": 10, "ts": 1798181350, "simulasi": true}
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
| `masalah` | - | Daftar kode masalah node saat ini. Kosong berarti normal |
| `rssi`, `snr` | dBm, dB | Kualitas sinyal LoRa |
| `ts` | detik (Unix, UTC) | Waktu master pertama kali menerima data, tetap sama bila pesannya terkirim ulang |
| `simulasi` | - | `true` selama data berasal dari simulator |

`ph` sampai `k` bernilai `null` bila sensornya tidak bisa dibaca. Alasannya ada di `masalah`.

### Keadaan master: `loratani/master/status`

Dikirim tiap menit, atau tiap `INTERVAL_SECONDS` bila lebih pendek.

```json
{"masalah": [], "node_diam": [2], "ts": 1798181350, "simulasi": true}
```

`masalah` berisi kode masalah master, sedangkan `node_diam` berisi nomor node yang berhenti mengirim data.

## Deteksi kerusakan

Judul, langkah untuk petani, langkah untuk teknisi, dan suku cadang tiap kode ada di [`masalah.json`](masalah.json). Backend atau aplikasi cukup menyalin berkas itu dan mencocokkan kodenya. `tingkat` bernilai `info`, `peringatan`, atau `kritis`.

Kode dari node, di `masalah` pada data sensor:

| Bit | Kode | Muncul bila | Cara mencobanya |
|---|---|---|---|
| 0 | `SENSOR_DIAM` | Sensor tidak menjawab | `gangguan` |
| 1 | `SENSOR_DATA_RUSAK` | Sensor menjawab tetapi datanya cacat (CRC salah) | `gangguan` |
| 2 | `SENSOR_NILAI_MUSTAHIL` | Nilai di luar batas sensor, semuanya nol, atau EC nol padahal tanahnya basah | `gangguan` |
| 3 | `SENSOR_LEPAS` | Kelembapan di bawah 5% dan EC paling besar 10 µS/cm | `gangguan` |
| 4 | `SENSOR_MACET` | Semua nilai persis sama 24 kiriman berturut-turut | `gangguan` |
| 5 | `BATERAI_LEMAH` | Di bawah 3,10 V, hilang setelah 3,20 V | `"baterai": 4, "panel": false` |
| 6 | `BATERAI_KRITIS` | Di bawah 2,90 V, menggantikan `BATERAI_LEMAH` | `"baterai": 2, "panel": false` |
| 7 | `PANEL_TIDAK_MENGISI` | Tegangan tidak naik selama 72 jam | `"panel": false`, tunggu 13 kiriman bila `BATTERY_SPEEDUP=24` |
| 8 | `CHARGER_TEGANGAN_LEBIH` | Di atas 3,75 V. Ditahan sampai node menyala ulang, karena chargernya tetap berbahaya walaupun tegangannya turun | `gangguan` |
| 9 | `UKUR_BATERAI_RUSAK` | Tegangan terbaca di luar 2,5-4,3 V padahal node hidup | `gangguan` |
| 10 | `NODE_NYALA_ULANG` | Node baru mendapat daya, `seq` mulai dari 1 lagi. Dikirim sampai ada ACK | `gangguan`, atau jalankan ulang simulator |
| 11 | `NODE_KURANG_DAYA` | Node menyala ulang karena tegangan jatuh (brownout) | `gangguan` |
| 12 | `NODE_MACET` | Node menyala ulang karena programnya macet | `gangguan` |
| 13 | `SAKLAR_SENSOR_MACET` | Sensor masih menjawab setelah catunya dimatikan. Baterai cepat habis | `gangguan` |

Kode dari master:

| Kode | Muncul bila | Letak | Cara mencobanya |
|---|---|---|---|
| `SINYAL_LEMAH` | Median 8 paket terakhir di bawah -121 dBm atau SNR di bawah -7,5 dB. Hilang setelah -118 dBm dan -5 dB | `masalah` pada data sensor | `"jarak_m": 2500`, tunggu 5-8 kiriman |
| `NODE_DIAM` | Tidak ada paket selama 2,5 kali interval node itu, atau 10 kali bila belum pernah terdengar sejak master menyala | nomor node di `node_diam` | `"aktif": false` saat simulator berjalan |
| `SEMUA_NODE_DIAM` | Semua node diam bersamaan | `masalah` pada status master | `"aktif": false` di semua node |
| `KUNCI_BEDA` | 3 paket tidak bisa dibuka dalam 10 kali interval | `masalah` pada status master | `gangguan` |
| `MASTER_NYALA_ULANG` | Master baru menyala | `masalah` pada status master | Jalankan ulang simulator |
| `RADIO_MASTER_RUSAK`, `MASTER_KURANG_DAYA` | Modul LoRa master rusak, atau adaptornya lemah | `masalah` pada status master | Belum ditiru, hanya untuk firmware |

`MASTER_DIAM` ditentukan backend: `ts` terakhir dari `loratani/master/status` sudah lebih dari 5 menit.

Yang tidak bisa dideteksi dengan rangkaian sekarang: pH yang bergeser dan perlu kalibrasi, antena node yang putus (hanya terlihat sebagai sinyal lemah atau node diam), air di dalam kotak, baterai yang menua, dan bagian mana di jalur panel yang rusak. Karena itu `masalah.json` berisi urutan pemeriksaan, bukan satu penyebab pasti.

## Menghubungkan backend

Backend Loratani (repo terpisah) membaca `loratani/node/+/telemetry` dengan akun `backend`, yang hanya bisa membaca. Sambungannya lewat WebSocket, jadi `mqtt.host` di backend diisi `wss://<domain broker>/loratani` dan `mqtt.port` diisi `443`.

Tiap data yang masuk memperbarui condition hari ini (WIB) di semua zona yang memakai node itu dan belum panen. Bila hari ini belum ada, condition tanggal terakhir disalin dulu. Zona yang belum punya condition sama sekali tidak terisi, jadi buat satu dulu dari aplikasi.

| MQTT | Backend |
|---|---|
| `id` | `device_nodes.simulator_id` |
| `lembap` | `humidity` |
| `suhu` | `temperature` |
| `ph` | `ph` |
| `n`, `p`, `k` | `nitrogen`, `fosfor`, `kalium` |

### Menambah node

Node 1 dan 2 sudah terdaftar. Data dari nomor lain diabaikan backend sampai didaftarkan:

1. Tambahkan node di `nodes.json` atau di menu debug, misalnya dengan `id` 3.
2. Admin mendaftarkannya lewat `POST /api/admin/device-nodes`. `simulator_id` harus sama dengan `id` node.

   ```json
   {"name": "Node 3", "topic": "loratani/node/3/telemetry", "simulator_id": 3}
   ```

3. Pemilik zona menghubungkannya lewat `POST /api/zones/{zone_id}/device-node`, memakai `id` dari jawaban langkah 2.

   ```json
   {"device_node_id": "<id device node>"}
   ```

### Yang perlu dijaga di sisi backend

1. **Subscribe di setiap `on_connect`**, bukan sekali di awal. Broker melupakan langganan tiap sambungan putus, kecuali backend memakai client ID tetap dan `clean session = false`. Pakai QoS 1 untuk data sensor, dan QoS 0 untuk `loratani/master/status` supaya status lama tidak memenuhi antrean (5.000 pesan) saat backend mati.
2. **Lewati nilai tanah bila `masalah` memuat kode berawalan `SENSOR_`.** Nilainya `null`, atau angka yang bukan kondisi tanah, misalnya kelembapan mendekati 0 karena sensornya tercabut.
3. **Cegah data ganda** dengan kunci unik `(id, seq, ts)` bila pembacaan disimpan satu per satu. QoS 1 boleh mengirim pesan yang sama lebih dari sekali, dan `seq` saja tidak cukup karena bisa mulai dari 1 lagi.
4. **Tandai data lama dan data simulasi** di aplikasi memakai `ts` dan `simulasi`.
5. **Simpan `masalah` terakhir tiap node dan master** apa adanya. Kode yang baru muncul menjadi notifikasi, dan kode yang hilang berarti sudah pulih. Pakai `ts`, bukan waktu terima, supaya data lama yang baru masuk tidak menjadi notifikasi. Judul dan langkahnya diambil dari `masalah.json`.
6. **Node mati tidak perlu dihitung sendiri**, cukup baca `node_diam`. Anggap node pulih hanya bila data sensornya masuk lagi, karena daftar itu kosong setelah master menyala ulang. Yang perlu dihitung hanya `MASTER_DIAM`. Selama master diam, jangan tampilkan notifikasi node, karena kabarnya sudah usang.

## Memasang broker di server

Broker punya dua jalur dengan akun yang sama:

| Jalur | Port | Dipakai oleh | Dari internet |
|---|---|---|---|
| MQTT biasa | 1883 | Klien yang tidak bisa WebSocket | Langsung ke server, tanpa TLS |
| WebSocket | 9001 | Simulator dan backend | Lewat tunnel atau reverse proxy, karena portnya hanya terbuka di `127.0.0.1` |

Port 1883 tidak dienkripsi, jadi sandi dan datanya bisa disadap di jalan. Pakai hanya untuk akun `backend` yang cuma bisa membaca, jangan untuk akun `master`.

```bash
docker network create loratani-ai-net   # lewati bila sudah ada
cd loratani-iot/broker
sudo bash buat-akun.sh
docker compose up -d
docker compose ps                  # tunggu sampai healthy
```

Cloudflare Tunnel dan proxy Cloudflare (awan oranye) tidak meneruskan port 1883. Karena itu kedua jalur butuh hostname berbeda:

| Hostname | DNS di Cloudflare | Alamat |
|---|---|---|
| domain broker | `A` ke IP server, DNS only (awan abu-abu) | `mqtt://<domain broker>:1883` |
| domain WebSocket | dibuat otomatis oleh tunnel | `wss://<domain WebSocket>/loratani` |

Contoh dengan Cloudflare Tunnel, bila `cloudflared` berjalan di jaringan Docker `loratani-ai-net`. Urutannya penting, jalur `/loratani` harus di atas:

| Urutan | Hostname | Path | Service |
|---|---|---|---|
| 1 | domain WebSocket | `loratani` | `http://loratani-mqtt:9001` |
| 2 | domain WebSocket | kosong | `http://loratani-mqtt-web:8080` |

Alamat tanpa `/loratani` membuka halaman status, bukan broker. Halaman status hanya bisa dijangkau dari jaringan Docker tersebut, jadi tunnel atau reverse proxy-nya juga harus berjalan di sana.

Setelah `git pull` atau mengganti sandi, jalankan `docker compose up -d --force-recreate` dari folder `broker/`. Tanpa `--force-recreate`, broker tetap memakai pengaturan dan sandi lama.

## Struktur proyek

```text
app/
  domain/              Aturan inti, tidak bergantung ke bagian lain
    telemetry.py         Isi satu kiriman dan batas nilai yang masuk akal
    diagnosis.py         Pemeriksaan mandiri node dan kode masalahnya
    packet.py            Susunan byte paket LoRa
    ports.py             Kontrak radio, enkripsi, dan pengirim data
  services/            Alur kerja, hanya memakai domain
    node.py              Kirim, tunggu ACK, kirim ulang
    master.py            Terima, periksa, teruskan ke MQTT, balas ACK, laporkan node diam
  adapters/            Penghubung ke dunia luar
    simulated_radio.py   LoRa tiruan      -> nanti modul RA-01
    simulated_sensor.py  Sensor tiruan    -> nanti sensor 7-in-1 RS485
    simulated_battery.py Baterai tiruan   -> nanti tegangan dari GPIO34
    aes_cipher.py        AES-128
    mqtt_publisher.py    Koneksi ke broker (sungguhan)
    debug_server.py      HTTP untuk menu debug
  config.py            Isi .env dan nodes.json
  main.py              Merangkai semuanya
broker/                Mosquitto dan halaman statusnya dengan Docker
nodes.json             Kondisi tiap node
masalah.json           Penjelasan dan langkah perbaikan tiap kode masalah
pemicu.json            Perubahan node yang memunculkan tiap kode, dipakai menu debug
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
- Hasil panel saat mendung (55%) dan hujan (25%) serta kurva tegangan baterai adalah perkiraan dari literatur. Pemakaian dayanya dari perhitungan rancangan, belum diukur di alat.
- Ambang deteksi kerusakan belum diuji di alat. Kalibrasi pembacaan tegangan tiap node dengan multimeter sebelum memakainya.
- Tabrakan paket antar node belum ditiru.
- Pustaka MQTT di ESP32 nanti harus mendukung WebSocket dengan TLS (`wss`), misalnya `esp-mqtt` dari ESP-IDF.
- Enkripsi belum punya kode autentikasi pesan, dan belum menolak paket lama yang direkam lalu dikirim ulang (replay). Perlu diganti ke AES-CCM sebelum dipasang di lahan. Jangan memakai `seq` sebagai nonce, karena nomornya terulang setelah node dinyalakan ulang.
