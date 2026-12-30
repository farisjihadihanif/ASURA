# ASURA — Auto Surat Reasoning Agent

Asisten AI untuk pengajuan surat administrasi kampus. Mahasiswa cukup **mengobrol**; ASURA mengumpulkan data, menyusun draf surat, mengirimkannya ke pejabat yang berwenang (Kaprodi/Dekan) untuk disetujui, lalu menerbitkan PDF bertanda tangan elektronik berkode QR.

Dokumentasi lengkap (latar belakang, definisi, teknologi, struktur, alur): [`docs/DOKUMENTASI.md`](docs/DOKUMENTASI.md)

Laporan teknis tools, arsitektur LLM, dan sinkronisasi SIA: [`docs/LAPORAN_TEKNIS_ASURA.md`](docs/LAPORAN_TEKNIS_ASURA.md) · versi PDF lengkap dengan diagram: [`docs/Laporan_Teknis_ASURA.pdf`](docs/Laporan_Teknis_ASURA.pdf)

## Komponen

| Folder | Isi |
|---|---|
| `backend-django/` | REST API Django + DRF, agen AI (Gemini), PDF, approval, notifikasi |
| `frontend/` | Web React + Vite + Tailwind (mahasiswa & dosen) |
| `desktop-app/` | Aplikasi desktop Windows (Electron) berupa maskot/widget chat |

## Menjalankan secara lokal (Windows, PowerShell)

Prasyarat: Python 3.11+, Node.js 20+.

```powershell
cd backend-django
copy .env.example .env      # isi GEMINI_API_KEY (opsional untuk uji tanpa AI)
.\run-local.ps1             # venv, migrate, seed_master_data, jalankan server :8000
```

Web:
```powershell
cd frontend
npm install
npm run dev                 # http://localhost:5173
```

Desktop:
```powershell
cd desktop-app
npm install
npm start                   # build portable: npm run dist  -> ASURA-Portable.exe
```

Hanya mengisi ulang data master: `backend-django\seed-master.ps1`
(`python manage.py seed_master_data` ; `--wipe` hanya untuk DB lokal, **jangan** pada database bersama/produksi).

## Akun & akses surat

Pendaftaran baru menyediakan jalur **Umum** (verifikasi OTP melalui email atau nomor HP) dan **Mahasiswa** (OTP ke email dengan domain persis `student.uin-suka.ac.id`). Akun baru baru disimpan setelah OTP valid. Masuk Google tetap tersedia; identitas Google yang email-nya sudah terverifikasi dapat ditautkan ke akun dengan email yang sama. Domain email/OTP menentukan kategori akun, bukan bukti status akademik aktif.

Mahasiswa dan akun umum dapat membuat surat non-kampus/pribadi, meski penggunaannya tidak disarankan karena data tersimpan dapat diakses administrasi universitas. Surat kampus tetap ditolak sampai provider SIS/akademik tepercaya memverifikasi status dan profil mahasiswa; email student, OTP, Google, dan workbook Excel tidak membuktikan kelayakan surat. Penolakan kelayakan dicatat terpisah dari permohonan/terbitan.

### Verifikasi OTP

Email OTP memakai layanan email ASURA yang telah dikonfigurasi (`RESEND_API_KEY`, `BREVO_API_KEY`, atau SMTP, serta `DEFAULT_FROM_EMAIL`). SMS OTP memerlukan `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, dan `TWILIO_FROM_NUMBER`; nomor harus berformat internasional E.164. Jika provider tujuan belum siap, pendaftaran mengembalikan error dan akun tidak dibuat. Kode berlaku lima menit, dibatasi percobaan dan laju kirim, disimpan sebagai digest, dan tidak dikirim balik ke aplikasi. Gunakan Redis/cache bersama untuk deployment multi-worker.

### Dashboard ADMIN

Dashboard web `/admin` hanya dapat dipakai oleh role `ADMIN`, dengan pemeriksaan role pada setiap API. Tidak ada pendaftaran/role assignment publik. Provision admin secara operasional setelah akun Google terverifikasi ada:

```powershell
python manage.py provision_asura_admin --email admin@example.com
```

CMS mengelola nama/jabatan dosen dan penandatangan per fakultas, menampilkan surat terbit/riwayat, akun terbaru dengan email disamarkan, ringkasan event penggunaan, pola pengajuan berulang, dan penolakan eligibility. Dashboard menyediakan sidebar responsif, pencarian/filter lokal, dan badge provenance: akun app, seed/demo, atau asal tidak diketahui. Akun lama tidak diklasifikasikan berdasarkan nama/email; verifikasi email student OTP juga bukan validasi akademik. Dashboard tidak menampilkan isi chat. Admin mesti merupakan satu akun yang sudah tertaut Google.

### Konfigurasi Google dan data akademik

Atur `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI`, `GOOGLE_OAUTH_FRONTEND_URL`, dan `GOOGLE_OAUTH_DESKTOP_REDIRECT_URI` pada backend. Daftarkan kedua callback URI backend di Google OAuth Client; jangan pernah menaruh client secret di frontend atau aplikasi desktop. Desktop membuka Google di browser sistem dan kembali melalui protocol `asura://`; callback mengirim tiket sekali pakai yang ditukar backend dengan PKCE, bukan JWT di URL.
Untuk pengujian lokal dengan `.\run-local.ps1 -Web`, buka `http://localhost:5173` dan jangan berganti ke `127.0.0.1`; sesi OAuth harus dimulai dan diselesaikan pada hostname yang sama. Aplikasi desktop dan web mendukung login Google. Pendaftaran student OTP dan Google tidak otomatis menghubungkan profil akademik; profil dan status resmi masih harus dipetakan oleh adapter SIS.

Surat kampus tetap ditolak sampai `STUDENT_STATUS_PROVIDER` menunjuk ke class Python tepercaya yang mengimplementasikan `accounts.student_status.StudentStatusProvider.get_student_status(google_sub, email)`. Adapter harus memetakan identitas Google ke NIM tanpa mengandalkan suffix email, lalu mengembalikan `StudentStatus` terverifikasi dari sumber akademik resmi, termasuk nama resmi, status akademik/UKT, semester, SKS, disiplin/beasiswa, KRS bila diperlukan, serta nama prodi dan fakultas kanonis. NIM dan nama prodi/fakultas provider harus cocok dengan profil `Student` dan referensi lokal. Data Excel seed bukan sumber status resmi; adapter/provisioning SIS tersebut belum tersedia di repository ini. Tanpa adapter dan profil yang cocok, seluruh pengguna tetap dapat membuat surat non-kampus, tetapi pengajuan surat kampus ditolak.

## Jenis surat & penyetuju

Katalog surat dikelola di `surat/services/campus_catalog.py`. **Dekan** hanya menyetujui `SK-MK` (aktif kuliah) dan `SK-UKT` (pembayaran UKT); **semua surat lain** disetujui **Kaprodi**. Surat kustom (`CUSTOM-UMUM`, `CUSTOM-SAKIT`) bersifat pribadi: tanpa kop, tanpa approval.

## Variabel lingkungan (`backend-django/.env`)

`DJANGO_SECRET_KEY`, `DEBUG`, `DATABASE_URL` (Postgres/Supabase; kosong = SQLite), `REDIS_URL`, `GEMINI_API_KEY`, `GEMINI_MODEL_NAME`, `AGENT_TIMEOUT_SECONDS`, `AGENT_MAX_REVISIONS`, `AGENT_CRITIQUE_MIN_SCORE`, `CLOUDINARY_*`, `RESEND_API_KEY` / `BREVO_API_KEY`, `DEFAULT_FROM_EMAIL`, `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_FROM_NUMBER` (SMS OTP), `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `GOOGLE_OAUTH_*`, `STUDENT_STATUS_PROVIDER`, `DEMO_ONE_STEP_APPROVAL` (default `False`).
Frontend: `VITE_API_BASE_URL`. Desktop: `ASURA_API_BASE_URL`.
Konfigurasi lama `LOCAL_STUDENT_DEMO_MODE` sudah dihapus dan tidak dapat mengaktifkan pencocokan seed. Pendaftaran baru tidak menggunakan Excel atau seed sebagai sumber klasifikasi mahasiswa. Email pengirim OTP tetap memakai konfigurasi email yang sama dengan notifikasi ASURA; nama tampilannya `Auto Surat Reasoning Agent Asura`, sementara alamat pengirim tetap berasal dari konfigurasi.

Desktop OAuth state dan tiket sementara disimpan di cache Django. Cache lokal satu proses bekerja untuk development; deployment multi-worker harus memakai cache bersama seperti Redis melalui `REDIS_URL`.

## Deploy ringkas

1. **Backend**: Render (Docker, `backend-django/Dockerfile`, port 8000) + Supabase Postgres. Set env di atas, lalu jalankan sekali: `python manage.py migrate && python manage.py seed_master_data --skip-if-seeded`.
2. **Frontend**: build `npm run build` dengan `VITE_API_BASE_URL` menunjuk ke backend; host di Vercel/Netlify/Render Static. Tambahkan domainnya ke `CORS_ALLOWED_ORIGINS`.
3. **Desktop**: set `ASURA_API_BASE_URL` ke backend produksi lalu `npm run dist`.
4. URL verifikasi QR memakai `https://auto-surat-backend.onrender.com/surat/verify/<token>/`; sesuaikan bila domain backend berubah.
