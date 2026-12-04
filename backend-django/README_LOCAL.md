# Menjalankan Backend ASURA

## Persiapan Windows

```powershell
cd "auto-surat-backend\backend-django"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Isi minimal `.env` sebelum memakai AI dan pengiriman email:

- `DJANGO_SECRET_KEY`
- `GEMINI_API_KEY`
- `DATABASE_URL` (atau gunakan SQLite untuk development jika konfigurasi project mengizinkannya)
- kredensial SMTP/email
- kredensial Cloudinary bila PDF akan disimpan ke Cloudinary

Google sign-in web memerlukan `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`,
`GOOGLE_OAUTH_REDIRECT_URI`, dan `GOOGLE_OAUTH_FRONTEND_URL`. Desktop juga memerlukan
`GOOGLE_OAUTH_DESKTOP_REDIRECT_URI`. Untuk uji lokal,
redirect backend default adalah `http://localhost:8000/api/accounts/google/callback/`
dan `http://localhost:8000/api/accounts/google/desktop/callback/`; halaman callback
frontend adalah `http://localhost:5173/auth/google/callback`. Daftarkan kedua redirect
backend secara persis pada Google OAuth Client. Saat menjalankan
`.\run-local.ps1 -Web`, buka `http://localhost:5173`; jangan berganti antara
`localhost` dan `127.0.0.1` selama login karena browser menyimpan sesi OAuth per host,
dan Google kembali langsung ke backend.

Aplikasi desktop memakai browser sistem dan protocol callback `asura://auth/callback`.
Callback hanya membawa tiket sekali pakai dalam fragment; backend menukarnya dengan
PKCE sebelum mengeluarkan JWT. Jangan menaruh client secret di desktop. Jika backend
berjalan pada beberapa worker, atur `REDIS_URL` ke cache bersama agar state/tiket
sementara dapat dibaca oleh worker callback dan exchange.

Pendaftaran akun baru menggunakan OTP. Email OTP memakai konfigurasi email ASURA
yang sudah ada (`RESEND_API_KEY` atau `BREVO_API_KEY`, SMTP bila disediakan, dan
`DEFAULT_FROM_EMAIL`). SMS OTP memerlukan `TWILIO_ACCOUNT_SID`,
`TWILIO_AUTH_TOKEN`, dan `TWILIO_FROM_NUMBER`; nomor harus berformat E.164.
Tanpa provider pengiriman yang siap, API mengembalikan error dan akun tidak
dibuat. Kode berlaku lima menit, dibatasi percobaan/laju kirim, dan tidak pernah
dikirim dalam respons API. Setelah verifikasi, akun tersimpan di backend dan
langsung dapat dibaca oleh endpoint `/api/accounts/me/`.

Jalur Umum menerima OTP email atau HP. Jalur Mahasiswa hanya menerima email
berdomain persis `student.uin-suka.ac.id` (case-insensitive setelah trim).
Verifikasi domain menetapkan kategori akun, bukan bukti status akademik aktif
atau kelayakan surat. Akun Umum dan Mahasiswa tetap dapat memakai surat
non-kampus/pribadi. Penggunaan surat non-kampus tidak disarankan karena data
tersimpan dapat diakses administrasi universitas.

Surat kampus dinonaktifkan sampai `STUDENT_STATUS_PROVIDER` menunjuk ke adapter
`accounts.student_status.StudentStatusProvider` yang memverifikasi Google subject
dan/atau email terverifikasi ke NIM melalui sumber akademik resmi terkini. Adapter
harus mengembalikan `StudentStatus` lengkap dan NIM, nama, serta prodi/fakultas
kanonisnya harus cocok dengan profil Student lokal.
Data seed/Excel bukan sumber status resmi dan tidak dapat digunakan untuk
menghubungkan NIM atau meloloskan syarat. `LOCAL_STUDENT_DEMO_MODE` adalah
konfigurasi lama yang tidak lagi mengaktifkan akses/eligibility seed. Tanpa
adapter resmi dan profil `Student` yang cocok, seluruh pengguna dapat masuk dan
mengajukan surat non-kampus/pribadi, tetapi surat kampus ditolak dengan alasan
verifikasi akademik yang jelas.
`run-local.ps1` menjalankan `seed_master_data` dari kode dan tidak mengimpor
`data-master-kampus.xlsx`. Pada workbook yang ditinjau, 540 NIM mahasiswa semuanya
tersedia di set NIM hasil seed, yang juga memiliki satu profil sintetis tambahan;
ini bukan validasi bahwa semua nilai profil sama. Perubahan workbook tidak otomatis
masuk ke database. Workbook memuat semester/IPK dan katalog mata kuliah, tetapi
bukan status akademik aktif/cuti maupun KRS individual; data demo tersebut tidak
membuktikan kelayakan riil.

Nomor surat lokal dihasilkan oleh counter ASURA yang atomik per jenis surat,
fakultas, prodi, bulan, dan tahun; format yang dipakai tetap
`<urutan>/<kode surat>/<kode fakultas>/<bulan>/<tahun>`. Sumbernya ditandai
`ASURA_LOCAL`, bukan nomor PTIPD. Fallback dari API akademik dinonaktifkan secara
default supaya kegagalan API tidak mencampur dua ruang nomor; aktifkan fallback
hanya setelah penomoran gabungan disepakati. Nomor ASURA belum dinyatakan diakui
sebagai nomor surat resmi universitas dan perlu persetujuan tata naskah sebelum
dipakai pada dokumen resmi produksi.
Karena repository ini belum memiliki konektor SIS, pemilik sistem perlu menyediakan
endpoint/akses resmi dan pemetaan identitas Google → NIM serta provisioning profil
`Student` lokal sebelum status mahasiswa dapat dinyatakan terverifikasi.

## Dashboard ADMIN

Dashboard web berada di `/admin`; semua API CMS menolak akun selain role `ADMIN`.
Tidak ada alur publik untuk memberi role tersebut. Akun harus lebih dulu dibuat
dan ditautkan dengan Google, lalu operator menjalankan perintah berikut setelah
memverifikasi alamat akun:

```powershell
python manage.py provision_asura_admin --email admin@example.com
```

CMS menyediakan pengelolaan nama/jabatan dosen dan penandatangan per fakultas,
surat terbit dan riwayat, akun terbaru dengan email disamarkan, ringkasan event
penggunaan, pola percobaan berulang, serta penolakan eligibility yang dicatat
terpisah dari penerbitan. Isi percakapan tidak dikumpulkan untuk dashboard.

Lanjutkan:

```powershell
python manage.py migrate
python manage.py seed_master_data
python manage.py runserver 8000
```

Backend tersedia di `http://localhost:8000`. Endpoint chat yang dipakai web dan Windows:

- `POST /surat/chat/init/`
- `GET /surat/chat/`
- `GET /surat/chat/<thread_id>/`
- `POST /surat/chat/<thread_id>/`

Prefix `/api/` juga tersedia untuk web dan desktop baru, misalnya
`POST /api/surat/chat/init/`. Route tanpa `/api/` dipertahankan untuk kompatibilitas.

Reset database lokal tanpa menghapus `db.sqlite3`:

```powershell
.\reset-dev.ps1
```

## Catatan PDF di Windows

WeasyPrint membutuhkan library GTK/Pango native. `manage.py check` tidak memerlukan
library tersebut karena import PDF dibuat lazy, tetapi penerbitan PDF tetap memerlukan
instalasi runtime WeasyPrint/GTK atau deployment backend menggunakan Linux container.
