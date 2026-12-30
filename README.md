# ASURA — Auto Surat Reasoning Agent

Asisten AI untuk pengajuan surat administrasi kampus UIN Sunan Kalijaga Yogyakarta. Mahasiswa cukup **mengobrol**; ASURA mengumpulkan data, memvalidasi syarat akademik secara deterministik, menyusun draf surat, lalu **menerbitkan otomatis** PDF resmi bernomor (`/Un.02/...`) dan bertanda tangan elektronik berkode QR (alur persetujuan manual dosen telah dihapus sejak V3 melalui `REQUIRE_MANUAL_APPROVAL=False` dan hanya aktif jika flag tersebut dinyalakan).

- **Laporan teknis tools, arsitektur LLM, dan sinkronisasi SIA:** [`docs/LAPORAN_TEKNIS_ASURA.md`](docs/LAPORAN_TEKNIS_ASURA.md)
- **Versi PDF lengkap (dengan diagram arsitektur & alur):** [`docs/Laporan_Teknis_ASURA.pdf`](docs/Laporan_Teknis_ASURA.pdf)
- **Dokumentasi sistem lengkap:** [`docs/DOKUMENTASI.md`](docs/DOKUMENTASI.md)

---

## Arsitektur Sistem & Struktur Folder

ASURA terdiri dari dua antarmuka klien (**Web React + Vite** di Vercel dan **Aplikasi Desktop Electron**) yang berkomunikasi lewat **REST API + JWT** ke backend **Django 5.2 / Uvicorn** di Render.

### 1. Pemetaan Folder Repositori

| Folder | Peran Utama | File Kunci |
|---|---|---|
| `frontend/` | Aplikasi web React + Vite + Tailwind (chat mahasiswa, arsip dosen, admin, verifikasi publik `/verify`) | `src/App.tsx`, `StudentChatPage.tsx`, `VerifySuratPage.tsx` |
| `desktop-app/` | Aplikasi desktop Windows (Electron) berupa maskot ASURA, sesi terenkripsi, dan print bridge lokal | `main.js`, `renderer.js`, `oauth-link.js` |
| `backend-django/core/` | Konfigurasi Django, ASGI/Uvicorn, dan routing URL utama | `settings.py`, `urls.py`, `asgi.py` |
| `backend-django/accounts/` | Autentikasi JWT, Google OAuth, OTP Brevo, profil akademik, dan sinkronisasi SIA | `models.py`, `google_auth.py`, `student_status.py`, `sia_sync.py` |
| `backend-django/surat/agents/` | Agen penyusun & memori LLM, skema Pydantic, slot memory, dan pipeline eksekusi | `letter_agent.py`, `memory_agent.py`, `schemas.py`, `slot_memory.py`, `execution_tools.py` |
| `backend-django/surat/services/` | Klien multi-provider LLM, alur chat/sesi, routing intent, katalog 13 surat, validasi SKS, penomoran, TTE/QR, PDF aman, dan notifikasi | `llm_client.py`, `chat_workflow.py`, `session_manager.py`, `route_intent.py`, `campus_catalog.py`, `eligibility.py`, `numbering_providers.py`, `tte_service.py`, `pdf_generator_safe.py`, `email_service.py` |
| `backend-django/templates/` | Kerangka dan template HTML surat resmi berformat `/Un.02/` | `kerangka-surat/base_surat.html`, `assets/logo-uin-suka.jpg` |

### 2. Orkestrasi LLM (Harness Native)

ASURA menjalankan orkestrasi LLM secara **native** di backend Django tanpa framework agen pihak ketiga (tidak memakai LangChain, LangGraph, CrewAI, AutoGen, maupun MCP). Seluruh pemanggilan model dan *failover* otomatis lintas penyedia dipusatkan di `surat/services/llm_client.py`:
- **Model Utama (produksi):** Groq `openai/gpt-oss-120b`
- **Model Cadangan (failover):** Gemini `gemini-3.5-flash-lite`, Groq (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`), OpenRouter, dan OpenAI `gpt-4o-mini`
- **Vision (baca lampiran gambar):** Groq `qwen/qwen3.8-27b` → fallback `meta-llama/llama-4-scout-17b-16e-instruct` (suhu `0`)
- **Memory Agent:** Gemini `gemini-3.5-flash` (cadangan `gemini-3.5-flash-lite`)

Orkestrasi LLM terbagi menjadi **4 modul agen**:
1. **Intent Router** (`services/route_intent.py`, `services/detect_intent.py`, suhu `0,1`) — memilah pesan memakai aturan kata kunci lebih dulu lalu klasifikasi LLM (sapaan, daftar surat, jenis surat, revisi).
2. **SuratDraftingAgent** (`agents/letter_agent.py`, suhu `0,2`) — mengekstrak data wajib sesuai skema Pydantic, membaca lampiran gambar (Vision suhu `0`), menyusun draf 13 surat resmi, dan menjalankan *Self-Reflection Loop* maksimal 1 kali bila skor evaluasi mandiri `< 8`.
3. **AgenticMemoryAgent & SlotMemoryManager** (`agents/memory_agent.py`, `agents/slot_memory.py`, suhu `0,1`) — menggabungkan slot data antar giliran chat secara deterministik dan menyimpan aturan gaya bahasa lintas sesi dengan filter anti-PII (jalur suntingan dosen hanya aktif bila `REQUIRE_MANUAL_APPROVAL=True`).
4. **Revisi & Surat Umum** (`services/custom_letter_ai.py`, `services/custom_letter_revision.py`, `services/revision_assistant.py`) — menyusun dan merevisi surat non-kampus/pribadi (`CUSTOM-UMUM`, `CUSTOM-SAKIT`) dengan guardrail anti-placeholder dan pemeriksaan klaim tanpa dasar.

### 3. Tools & Guardrail Deterministik (Bukan LLM)

Keputusan administratif tidak diserahkan ke tebakan LLM, melainkan dijalankan sepenuhnya oleh **6 modul kode deterministik** di `surat/services/` dan `surat/agents/execution_tools.py`:
1. **Validasi & Syarat:** `can_access_campus_documents`, `check_eligibility` (SKS/semester/UKT), `validators`, dan `resolve_official_approver`.
2. **Penomoran Resmi:** `generate_official_number` (`services/number_service.py`, `numbering_providers.py`) menerbitkan nomor sekuensial `/Un.02/...`.
3. **TTE & QR Code:** `generate_tte_and_qr_code` (`services/tte_service.py`, `qrcode`) menghasilkan hash SHA-256 dokumen, token unik, dan QR verifikasi.
4. **Verifikasi Publik:** halaman `/verify` dan `document_integrity` (`pypdf`) untuk memeriksa keaslian PDF yang diunggah.
5. **Notifikasi & Audit Log:** `email_service` (Brevo aktif di deploy; Resend/Telegram Bot opsional) dan `SuratAuditLog`.
6. **Render & Unggah PDF:** `render_pdf_and_upload` (`services/pdf_service.py`, `pdf_generator_safe.py`, WeasyPrint/xhtml2pdf) dengan sanitasi HTML dan pemblokiran sumber jarak jauh.

### 4. Penyimpanan & Layanan Eksternal

- **Penyimpanan:** PostgreSQL (`psycopg2-binary`) untuk data relasional, Cloudinary untuk berkas PDF dan lampiran, serta Redis (`django-redis`) yang konfigurasinya sudah siap di kode namun saat ini belum diaktifkan di deploy sehingga menggunakan **cache memori lokal bawaan server**.
- **Layanan Eksternal Aktif:** Groq & Gemini (LLM), Brevo (OTP email & kirim surat), Google OAuth, serta portal SIA UIN Sunan Kalijaga (sinkronisasi data akademik).

---

## Akun, Akses Surat, dan Hubungan dengan SIA

### 1. Login ASURA Bukan Login SIA / SSO
Autentikasi ke ASURA menggunakan **akun internal ASURA** (email/kata sandi dengan verifikasi OTP melalui Brevo) atau **Google OAuth** berbasis token JWT. ASURA **tidak** terhubung ke SSO maupun Active Directory kampus.
- **Akun Umum (misal `@gmail.com`, role `PUBLIC`):** Hanya dapat membuat surat non-kampus/pribadi (`CUSTOM-UMUM`, `CUSTOM-SAKIT`) dan **diblokir (`403 Forbidden`)** dari fitur sinkronisasi SIA maupun 13 surat resmi kampus.
- **Akun Mahasiswa UIN (`@student.uin-suka.ac.id`, role `STUDENT`):** Dapat mengakses 13 surat resmi kampus serta fitur sinkronisasi data akademik dari SIA.

### 2. Sinkronisasi Langsung ke Portal SIA (`accounts/sia_sync.py`)
Hubungan ASURA dengan portal resmi `https://akademik.uin-suka.ac.id/` bersifat **on-demand setelah mahasiswa login ke ASURA** dan berjalan dalam 3 tahap:
1. `POST /api/accounts/me/sia/captcha/` — backend mengambil gambar CAPTCHA resmi langsung dari SIA dan menyimpan cookie sesi sementara di cache (TTL 180 detik, terikat ke `user_id` yang login).
2. `POST /api/accounts/me/sia/sync/` — mahasiswa memasukkan **kata sandi SIA dan kode CAPTCHA** sendiri (NIM otomatis dikunci dari akun mahasiswa yang sedang login, tidak dapat diubah bebas untuk NIM lain).
3. Backend masuk sementara ke sesi HTTP SIA untuk melakukan **HTML parsing satu arah** pada 6 halaman resmi (**Riwayat IP, KHS Kumulatif, KRS Aktif, Riwayat Pembayaran, Tagihan, dan Riwayat Beasiswa**), lalu menyimpannya ke profil `Student` (`sia_synced_at`).
- **Jaminan Keamanan:** Sinkronisasi hanya membaca data (tidak mengubah apa pun di SIA), backend **selalu memanggil `/logout` pada blok `finally`** begitu selesai, dan **kata sandi SIA tidak pernah disimpan** di database, cache, maupun log.

### 3. Verifikasi OTP & Google OAuth
- **OTP Email:** Menggunakan Brevo (`BREVO_API_KEY`, aktif di deploy; mendukung juga `RESEND_API_KEY` / SMTP dan `DEFAULT_FROM_EMAIL`). Kode berlaku 5 menit, dibatasi percobaan dan laju kirim, serta disimpan sebagai digest.
- **Google OAuth:** Atur `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI`, `GOOGLE_OAUTH_FRONTEND_URL`, dan `GOOGLE_OAUTH_DESKTOP_REDIRECT_URI` pada backend. Desktop membuka Google di browser sistem lalu kembali melalui protokol `asura://` dengan tiket sekali pakai (PKCE), bukan JWT di URL. Untuk pengujian lokal dengan `.\run-local.ps1 -Web`, gunakan `http://localhost:5173` secara konsisten (jangan berganti ke `127.0.0.1`).

### 4. Dashboard ADMIN
Dashboard web `/admin` hanya dapat diakses oleh role `ADMIN` dengan pemeriksaan role pada setiap API. Provision admin secara operasional setelah akun Google terverifikasi ada:

```powershell
python manage.py provision_asura_admin --email admin@example.com
```

CMS mengelola data dosen/penandatangan per fakultas, menampilkan surat terbit, ringkasan penggunaan, dan penolakan kelayakan tanpa menampilkan isi chat pengguna.

---

## Jenis Surat & Penandatangan

Katalog surat dikelola di `surat/services/campus_catalog.py`:
- **13 Jenis Surat Resmi Kampus** (`SK-*`, `SI-*`, `SR-PNL`): diterbitkan otomatis setelah lolos validasi syarat akademik, dengan penandatangan pejabat fakultas yang ditentukan secara deterministik oleh `resolve_official_approver` (**Dekan, Wakil Dekan I, atau Wakil Dekan III**).
- **2 Jenis Surat Kustom** (`CUSTOM-UMUM`, `CUSTOM-SAKIT`): bersifat pribadi/umum, tanpa kop resmi `/Un.02/` dan tanpa nomor surat kampus.

---

## Menjalankan secara Lokal (Windows, PowerShell)

Prasyarat: Python 3.11+, Node.js 20+.

```powershell
cd backend-django
copy .env.example .env      # isi GROQ_API_KEY / GEMINI_API_KEY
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

Hanya mengisi ulang data master: `backend-django\seed-master.ps1` (`python manage.py seed_master_data`; opsi `--wipe` hanya untuk DB lokal, **jangan** pada database produksi).

---

## Variabel Lingkungan (`backend-django/.env`)

`DJANGO_SECRET_KEY`, `DEBUG`, `DATABASE_URL` (Postgres/Supabase; kosong = SQLite), `REDIS_URL`, `AI_PROVIDER` (`auto`), `GROQ_API_KEY`, `GROQ_MODEL_NAME`, `GEMINI_API_KEY`, `GEMINI_MODEL_NAME`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `AGENT_TIMEOUT_SECONDS`, `AGENT_MAX_REVISIONS`, `AGENT_CRITIQUE_MIN_SCORE`, `REQUIRE_MANUAL_APPROVAL` (default `False`), `CLOUDINARY_*`, `BREVO_API_KEY` / `RESEND_API_KEY`, `DEFAULT_FROM_EMAIL`, `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_FROM_NUMBER` (opsional SMS OTP), `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `GOOGLE_OAUTH_*`.
Frontend: `VITE_API_BASE_URL`. Desktop: `ASURA_API_BASE_URL`.

---

## Deploy Ringkas

1. **Backend:** Render (Docker, `backend-django/Dockerfile`, port 8000) + Supabase Postgres. Set env di atas, lalu jalankan sekali: `python manage.py migrate && python manage.py seed_master_data --skip-if-seeded`.
2. **Frontend:** build `npm run build` dengan `VITE_API_BASE_URL` menunjuk ke backend; host di Vercel. Tambahkan domainnya ke `CORS_ALLOWED_ORIGINS`.
3. **Desktop:** set `ASURA_API_BASE_URL` ke backend produksi lalu jalankan `npm run dist`.
4. **Verifikasi QR:** diarahkan ke halaman `/verify` pada frontend (dengan pengecekan integritas PDF melalui backend).
