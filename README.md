# El Topup — IF3141 K01 G04

| Identitas | Keterangan |
| --- | --- |
| Nama dan nomor kelompok | Kelompok G04 |
| Kelas | K01 |
| Nama sistem | Sistem Koordinasi Layanan dan Persetujuan Operasional El Topup |
| Perusahaan | PT Artha Buana Wiraniaga (El Topup) |

## Anggota kelompok

| NIM | Nama |
| --- | --- |
| 13523097 | Shanice Feodora Tjahjono |
| 13524022 | Ishak Palentino Napitupulu |
| 13524043 | Emilio Justin |
| 13524046 | Farrell Limjaya |
| 13524136 | Neswa Eka Anggara |

## Deskripsi sistem

El Topup menggunakan sistem ini untuk mencatat tindak lanjut pesanan Itemku, mengoordinasikan penyerahan item in-game, menangani keluhan, serta mendokumentasikan keputusan operasional. Setiap pekerjaan memiliki penanggung jawab, status, dan riwayat aktivitas. Manajer Operasional dan Owner dapat melihat pekerjaan yang memerlukan tindak lanjut melalui satu daftar pemantauan.

Implementasi menggunakan **Odoo 17 Community dan PostgreSQL 16 melalui Docker**, dengan modul custom **el_topup_ops**. Pengajuan memiliki satu penyetuju utama dan pengganti opsional. Eskalasi keluhan membuat pengajuan terkait tiket, dan keputusan diterapkan kembali pada tiket. Data transaksi serta keluhan dimasukkan manual berdasarkan informasi Itemku. Transaksi, pembayaran, komunikasi pelanggan, dan penyerahan produk dilaksanakan melalui kanal operasional perusahaan.

## Kredensial akun uji

Akun berikut dibuat melalui langkah inisialisasi di bawah. Semua akun baru menggunakan kata sandi awal **`TestEltopup`** dan ditujukan untuk pengujian lokal. Akun yang sudah ada tetap menggunakan kata sandi sebelumnya.

| Peran | Login | Verifikasi dua faktor (2FA) |
| --- | --- | --- |
| Admin Itemku | `itemku@eltopup.test` | Tidak |
| Admin Customer Service | `cs@eltopup.test` | Tidak |
| Manajer Operasional | `manajer@eltopup.test` | Ya |
| Owner sekaligus administrator pengguna | `owner@eltopup.test` | Ya |
| Admin Itemku kedua | `itemku2@eltopup.test` | Tidak |
| Manajer pengganti | `manajer2@eltopup.test` | Ya |
| Owner pengganti | `owner2@eltopup.test` | Ya |

## Cara menjalankan sistem

Siapkan **Docker Desktop yang sudah aktif** dan **Python 3** untuk mengambil kode 2FA akun uji. Jalankan seluruh perintah dari folder repository. Panduan menggunakan database `odoo_app` dan port `8069`; jika nilainya diubah pada `.env`, sesuaikan perintah dan alamat browser.

### 1. Inisialisasi pertama kali

Salin konfigurasi jika `.env` belum tersedia, lalu isi `POSTGRES_PASSWORD` pada `.env` sebelum menjalankan database pertama kali.

```bash
cp -n .env.example .env
```

`POSTGRES_PASSWORD` adalah kata sandi koneksi PostgreSQL, berbeda dari kata sandi akun aplikasi `TestEltopup`.

Setelah konfigurasi siap, jalankan seluruh perintah berikut secara berurutan untuk memasang modul, membuat akun dan data uji, lalu menyalakan aplikasi. Jalankan perintah berikutnya hanya jika perintah sebelumnya berhasil.

```bash
docker compose up -d db
docker compose run --rm -T web odoo -d odoo_app -i el_topup_ops --without-demo=all --stop-after-init --no-http
mkdir -p dump
docker compose run --rm -T --no-deps -v "$PWD/dump:/mnt/eltopup-setup" web odoo shell -d odoo_app --no-http < scripts/setup_el_topup.py
docker compose up -d web
```

**Penyiapan akun wajib dijalankan:** pemasangan modul saja belum membuat akun `itemku@eltopup.test` dan akun peran lainnya. Terminal harus menampilkan **Akun dan data uji El Topup siap** sebelum melanjutkan ke login.

**Hasil yang diharapkan:** setelah Odoo siap, buka [halaman login](http://localhost:8069/web/login?db=odoo_app). Formulir login ditampilkan seperti berikut.

![Hasil langkah 1: halaman login Odoo](docs/odoo-screenshots/01-login.png)

### 2. Masuk sebagai Admin Itemku

Buka halaman login, masukkan `itemku@eltopup.test` dan kata sandi pada tabel kredensial, lalu klik **Log in**. Buka **El Topup → Pesanan** jika daftar pesanan belum tampil.

Skrip penyiapan pada langkah 1 dapat dijalankan kembali dan mempertahankan akun serta data contoh yang sudah dibuat, termasuk perubahan statusnya. Skrip tidak mereset kata sandi akun lama.

**Hasil yang diharapkan:** daftar pesanan berisi data contoh `IK-UJI-001` dan `IK-UJI-002`. Gambar berikut juga memuat pesanan tambahan dari pengujian sebelumnya; jumlah baris dan status dapat berbeda.

![Hasil langkah 2: daftar pesanan Admin Itemku](docs/odoo-screenshots/04-pesanan.png)

### 3. Coba akun dengan 2FA dan peran lainnya

Keluar dari akun sebelumnya, lalu masuk sebagai `owner@eltopup.test` dengan kata sandi yang sama.

**Hasil yang diharapkan:** Odoo meminta kode verifikasi enam digit.

![Hasil langkah 3: formulir verifikasi dua faktor](docs/odoo-screenshots/03-verifikasi-2fa.png)

Ambil kode melalui terminal, lalu masukkan pada formulir dan klik **Log in**:

```bash
python3 scripts/totp_code.py owner@eltopup.test
```

Kode berubah setiap 30 detik. Untuk akun Manajer atau akun pengganti, ganti alamat login pada perintah tersebut. Data 2FA akun uji dibuat pada mesin masing-masing dan disimpan di `dump/el_topup_2fa.json`.

**Hasil setelah verifikasi:** Owner dapat membuka **El Topup → Administrasi → Pengguna** dan melihat akun beserta Peran El Topup, seperti contoh berikut.

![Hasil setelah verifikasi: akun Owner dan Peran El Topup](docs/odoo-screenshots/02-akun-uji.png)

Untuk mencoba peran lainnya, keluar lalu masuk menggunakan akun pada tabel kredensial. Gunakan jendela browser atau profil terpisah jika ingin mencoba beberapa peran secara bersamaan.

| Peran | Menu dan fungsi utama |
| --- | --- |
| Admin Itemku | **Pesanan** untuk pencatatan pesanan dan jadwal penyerahan, serta **Pengajuan** untuk permintaan persetujuan. |
| Admin Customer Service | **Keluhan** untuk pencatatan, tindak lanjut, dan eskalasi tiket. |
| Manajer Operasional | **Pemantauan** untuk meninjau pekerjaan dan **Pengajuan** untuk memberikan keputusan sesuai kewenangan. |
| Owner | **Pemantauan**, **Pengajuan**, **Konfigurasi**, dan **Administrasi** untuk pengawasan, keputusan, dan pengelolaan pengguna. |

### Menyalakan kembali sistem

Setelah inisialisasi berhasil, untuk penggunaan berikutnya cukup jalankan:

```bash
docker compose up -d
```

**Hasil yang diharapkan:** aplikasi dapat dibuka kembali di [localhost:8069](http://localhost:8069/web/login?db=odoo_app), dengan akun dan data sebelumnya tetap tersimpan. Tidak perlu mengulang pemasangan modul atau penyiapan akun.

### Reset dari nol (opsional)

**Perintah berikut menghapus seluruh database dan filestore Odoo, termasuk akun, pesanan, keluhan, serta pengajuan yang sudah dibuat.** Gunakan hanya jika memang ingin mengulang dari kondisi kosong.

```bash
docker compose down -v
```

Setelah itu, ulangi **langkah 1 mulai dari `docker compose up -d db`**, termasuk pemasangan modul dan penyiapan akun. Hasil akhirnya kembali seperti langkah 1–2: akun uji baru memakai kata sandi `TestEltopup` dan data contoh awal tersedia.

## Kesimpulan dan saran

Modul El Topup menyediakan pencatatan internal yang menghubungkan pesanan, penyerahan item, keluhan, dan keputusan operasional. Pembagian peran serta riwayat aktivitas membantu petugas melanjutkan pekerjaan dan manajemen meninjau kasus yang perlu ditindaklanjuti.

Sebelum dipakai secara operasional, perusahaan perlu memvalidasi batas waktu respons, matriks kewenangan, serta prosedur pencatatan bersama pengguna setiap peran. Perbaikan berikutnya dapat ditentukan dari hasil uji penerimaan dan beban pencatatan selama penggunaan.
