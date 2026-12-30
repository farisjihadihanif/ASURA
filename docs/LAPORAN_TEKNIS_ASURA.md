# Daftar Tools dan Teknologi ASURA

> **Tanggal:** 20 Desember 2026  
> **Versi PDF (dengan diagram visual lengkap):** [`Laporan_Teknis_ASURA.pdf`](./Laporan_Teknis_ASURA.pdf)

---

## 1. Ringkasan

ASURA memakai LLM hanya untuk memahami bahasa dan menulis teks, sedangkan keputusan penting dijalankan tool di kode yang hasilnya pasti. Ada tiga tool eksekusi yang berjalan berurutan (nomor surat, TTE dan QR, PDF), satu tool revisi surat umum, dan beberapa guardrail yang berjalan sebelum surat dibuat.

Sejak 26 November 2026 approval dosen dihapus (commit `"remove approval workflow"`). Surat kini terbit otomatis setelah lolos cek aturan; antrean approval hanya aktif bila opsi `REQUIRE_MANUAL_APPROVAL` dinyalakan.

---

## 2. Tools Eksekusi Agen

Tiga tool inti berjalan berantai di `execute_approval_pipeline`: nomor dibuat dulu, QR memakai nomor itu, dan PDF memakai keduanya. Kegagalan di satu tahap menghentikan pipeline lewat error khusus, sehingga tidak ada surat setengah jadi yang terbit.

| Tool | Fungsi | Lokasi kode | Bergantung pada |
| --- | --- | --- | --- |
| `generate_official_number` | Nomor surat resmi sekuensial (`/Un.02/...`) | `agents/execution_tools.py` → `services/number_service.py` | Tidak ada (tahap pertama) |
| `generate_tte_and_qr_code` | Hash dokumen, token TTE, QR Code verifikasi | `agents/execution_tools.py` → `services/tte_service.py` | Nomor surat |
| `render_pdf_and_upload` | Render PDF resmi atau umum, lalu unggah | `agents/execution_tools.py` → `services/pdf_service.py` | Nomor surat dan QR |
| `execute_approval_pipeline` | Menjalankan ketiganya berurutan dan menyimpan URL PDF | `agents/execution_tools.py` | Ketiga tool di atas |
| `revise_latest_custom_letter` | Revisi surat umum lewat bahasa biasa di thread yang sama | `services/custom_letter_revision.py` | Surat umum final di thread itu |

**Error per tahap:** `SuratNumberGenerationError`, `TteGenerationError`, `PdfRenderUploadError`.

---

## 3. Guardrail dan Aturan Deterministik

Guardrail dijalankan di kode, bukan oleh LLM, sehingga hasilnya konsisten pada input yang sama.

| Guardrail | Fungsi | Lokasi kode |
| --- | --- | --- |
| `can_access_campus_documents` | Hanya akun mahasiswa terverifikasi yang boleh membuat surat resmi | `accounts/student_status.py` |
| `check_eligibility` | Syarat SKS dan semester per jenis surat (contoh: `SK-HT` minimal 138 SKS lulus) | `services/eligibility.py` |
| `route_intent` dan `detect_intent` | Memilah pesan: aturan kata kunci dulu (sapaan, daftar surat, TTE, jenis surat), pesan lain diklasifikasi LLM | `services/route_intent.py`, `services/detect_intent.py` |
| `validators` | Validasi kelengkapan dan format data surat | `services/validators.py` |
| `campus_catalog` dan `resolve_official_approver` | 13 jenis surat, field wajib, dan penandatangan (Dekan, Wadek I, Wadek III) | `services/campus_catalog.py` |
| Pemeriksaan klaim tanpa dasar | Membuang isi karangan pada surat umum | `services/custom_letter_ai.py` |
| Sanitasi PDF dan HTML | Membersihkan karakter aneh, escape HTML, memblokir pengambilan sumber jarak jauh | `services/pdf_generator_safe.py`, `services/pdf_service.py` |

---

## 4. Layanan dan Pustaka Backend

| Kebutuhan | Pustaka / layanan | Dipakai untuk |
| --- | --- | --- |
| Kerangka | Django 5.2, Django REST Framework, Uvicorn | API dan logika bisnis |
| Autentikasi | `djangorestframework-simplejwt`, `google-auth`, OTP email | Login JWT, Google OAuth, registrasi |
| Email | Brevo (dipakai di deploy), Resend | OTP dan pengiriman surat |
| Notifikasi | `telegram_service` (aktif bila token bot diisi), `notifications` | Pesan Telegram dan notifikasi dalam aplikasi |
| PDF | WeasyPrint, xhtml2pdf | Render surat resmi dan umum |
| QR dan TTE | `qrcode`, `tte_service` | QR verifikasi dan token TTE |
| Integritas | `pypdf`, `document_integrity` | Mencocokkan PDF unggahan dengan isi di database |
| Skema data | Pydantic | Kontrak keluaran agen LLM |
| LLM | `google-genai`, `requests` (REST Groq) | Pemanggilan model |
| Database | `psycopg2-binary`, `dj-database-url` | Driver PostgreSQL |
| Cache | `django-redis` (aktif bila `REDIS_URL` diisi; di deploy memakai cache memori) | Cache dan pembatasan laju |
| File | `cloudinary`, `django-cloudinary-storage` | Penyimpanan berkas |
| Dokumentasi API | `drf-spectacular` | Skema OpenAPI |

---

## 5. Model LLM dan Penyedia

Penyedia dipilih otomatis (`AI_PROVIDER=auto`) dan berpindah ke cadangan bila gagal. Tool dipanggil sebagai fungsi Python internal; MCP tidak dipakai.

| Peran | Model | Lokasi kode |
| --- | --- | --- |
| Utama (produksi) | Groq `openai/gpt-oss-120b` | `services/llm_client.py` |
| Cadangan (produksi) | Gemini `gemini-3.5-flash-lite` | `agents/letter_agent.py` |
| Cadangan di kode | Groq `llama-3.3-70b-versatile`, `llama-3.1-8b-instant` | `services/llm_client.py` |
| Cadangan di kode | Gemini 2.5 Flash dan Flash-Lite, OpenRouter, OpenAI `gpt-4o-mini` | `services/llm_client.py`, `agents/letter_agent.py` |
| Baca lampiran gambar | Model vision Groq, dicoba berurutan: `qwen/qwen3.8-27b`, lalu `meta-llama/llama-4-scout-17b-16e-instruct` (`GROQ_VISION_MODEL` tidak diisi di deploy) | `services/llm_client.py` |

Ekstraksi data memakai suhu rendah (`0–0,2`) agar hasil konsisten (vision: `0`; routing intent dan memory agent: `0,1`; ekstraksi dan penyusunan draf: `0,2`). Memory agent memakai Gemini `gemini-3.5-flash`, cadangannya `gemini-3.5-flash-lite` (`agents/memory_agent.py`).

---

## 6. Harness dan Kerangka Agen

ASURA memakai harness buatan sendiri (*native* atau *custom*), tanpa framework agen. LangChain, LangGraph, CrewAI, AutoGen, dan MCP tidak dipakai; ini sudah dicek pada daftar dependensi dan kode backend.

Komponennya: `services/llm_client.py` memilih model dan berpindah ke cadangan bila gagal (Groq, lalu Gemini). Agen berupa class Python biasa di folder `agents/` (`SuratDraftingAgent`, `AgenticMemoryAgent`, `SlotMemoryManager`). Keluaran model dipaksa mengikuti skema Pydantic. Tool berupa fungsi Python biasa yang dipanggil berurutan oleh alur workflow di kode. Pustaka pihak ketiga untuk LLM hanya `google-genai`, `requests` (REST Groq), dan `pydantic`.

---

## 7. Frontend, Desktop, dan Infrastruktur

| Lapisan | Teknologi | Catatan |
| --- | --- | --- |
| Web | React, Vite, axios, `react-router-dom`, `lucide-react` | Hosting di Vercel; juga memuat halaman `/verify` |
| Desktop | Electron | Maskot ASURA, sesi terenkripsi, IPC cetak terbatas |
| Backend | Django di Render | Terhubung ke web dan desktop lewat REST dan JWT |
| Data akademik | Sinkron SIA UIN Suka (`accounts/sia_sync.py`) | Akses langsung portal `akademik.uin-suka.ac.id` (CAPTCHA + sesi sementara, bukan SSO login ASURA) untuk sinkronisasi NIM, prodi, IPK, SKS, semester, dan status akademik |

---

## 8. Peta Tools per Tahap Alur

| Tahap alur | Tools yang dipakai |
| --- | --- |
| Pesan mahasiswa | React chat UI, axios, REST API dengan JWT |
| Cek akun | `can_access_campus_documents`, `student_status`, `sia_sync` |
| Routing intent | `route_intent`, `detect_intent` |
| Klasifikasi jenis surat | `llm_client`, `campus_catalog`, `SuratDraftingAgent` |
| Baca lampiran gambar | Model vision Groq |
| Ekstraksi data dan memori | `SuratDraftingAgent`, `AgenticMemoryAgent`, `SlotMemoryManager`, Pydantic |
| Cek kelengkapan | `evaluate_draft_readiness`, `validators` |
| Cek syarat | `check_eligibility`, `resolve_official_approver` |
| Susun isi surat | Template `Un.02`, `custom_letter_ai`, pemeriksaan klaim tanpa dasar |
| Nomor surat | `generate_official_number`, `number_service` |
| TTE dan QR | `generate_tte_and_qr_code`, `tte_service`, `qrcode` |
| PDF | `render_pdf_and_upload`, WeasyPrint, xhtml2pdf, `pdf_generator_safe` |
| Notifikasi | `email_service` (Brevo di deploy; Resend opsional), `telegram_service`, `SuratAuditLog` |
| Verifikasi publik | Halaman `/verify`, `document_integrity` (`pypdf`) |

---

## 9. Diagram Arsitektur dan Alur Sistem

> Diagram visual untuk **9.1 Alur Agentic ASURA**, **9.2 Arsitektur ASURA**, dan **9.4 Alur Lama dan Alur Baru** tersedia pada dokumen PDF lengkap: [`Laporan_Teknis_ASURA.pdf`](./Laporan_Teknis_ASURA.pdf) (halaman 6–9).

### 9.3 Keterangan Arsitektur Terbaru

#### A. Komponen dan Layanan Eksternal
- **Klien & Backend:** Mahasiswa, dosen, dan admin mengakses ASURA melalui Web React + Vite (Vercel) atau aplikasi Desktop Electron. Keduanya berkomunikasi dengan REST API Django/Uvicorn (Render) memakai autentikasi JWT. Halaman persetujuan dosen (`/approvals`) masih ada di kode, tetapi tidak aktif di deploy karena `REQUIRE_MANUAL_APPROVAL` bernilai `False`.
- **Penyimpanan:** PostgreSQL untuk data relasional (akun, surat, memori AI, audit log) dan Cloudinary untuk penyimpanan lampiran/berkas.
- **Layanan Eksternal Aktif:** Groq & Gemini (LLM), SIA UIN Sunan Kalijaga (sinkronisasi data akademik), Brevo (email OTP & kirim surat), serta Google OAuth.
- **Layanan Opsional (ada di kode, belum aktif di deploy):** Redis (saat ini fallback ke cache memori lokal), Telegram Bot, dan Resend.

#### B. Orkestrasi LLM (Harness Native)
ASURA menjalankan orkestrasi LLM secara native di dalam backend Django (tanpa LangChain/MCP). Seluruh pemanggilan model dan failover lintas penyedia dipusatkan pada `surat/services/llm_client.py` (detail daftar model dan cadangan merujuk Bagian 5). Orkestrasi terbagi menjadi empat komponen:
- **Intent Router & Slot Memory** (`services/route_intent.py`, `services/detect_intent.py`, `agents/slot_memory.py`): memilah pesan memakai aturan kata kunci lebih dulu lalu klasifikasi LLM (suhu `0,1`), serta menggabungkan parameter percakapan multi-turn secara deterministik.
- **SuratDraftingAgent** (`agents/letter_agent.py`): mengekstrak parameter terstruktur sesuai skema Pydantic (suhu `0,2`), membaca lampiran gambar melalui model vision Groq (suhu `0`), menyusun draf surat resmi, dan menjalankan *Self-Reflection Loop* bila skor evaluasi mandiri `< 8`.
- **Revision Assistant & Custom Letter AI** (`services/revision_assistant.py`, `services/custom_letter_ai.py`, `services/custom_letter_revision.py`): menyusun dan merevisi surat umum/pribadi langsung lewat chat dengan aturan anti-placeholder dan anti-klaim tanpa dasar.
- **AgenticMemoryAgent** (`agents/memory_agent.py`): membandingkan draf asli AI dengan suntingan dosen (suhu `0,1` + filter anti-PII) untuk menyimpan aturan gaya bahasa ke `AgentFeedbackMemory`. Jalur ini bergantung pada alur persetujuan dosen yang hanya tersedia lewat flag `REQUIRE_MANUAL_APPROVAL` dan tidak aktif di deploy.

**Batas Tanggung Jawab:** LLM hanya menangani pemahaman bahasa, ekstraksi parameter, dan penyusunan teks; sementara validasi akun/SKS, penomoran resmi (`/Un.02/`), TTE/QR Code, render PDF, dan notifikasi dijalankan sepenuhnya oleh tool deterministik di kode Python.

#### C. Struktur Folder Repositori

| Folder | Peran Utama | File Kunci |
| --- | --- | --- |
| `frontend/` | Aplikasi web React + Vite (chat, arsip dosen, admin, verifikasi `/verify`) | `src/App.tsx`, `StudentChatPage.tsx`, `VerifySuratPage.tsx` |
| `desktop-app/` | Aplikasi desktop Electron (maskot ASURA, sesi terenkripsi, print bridge lokal) | `main.js`, `renderer.js`, `oauth-link.js` |
| `backend-django/core/` | Konfigurasi Django, ASGI/Uvicorn, dan routing URL utama | `settings.py`, `urls.py`, `asgi.py` |
| `backend-django/accounts/` | Autentikasi JWT, Google OAuth, OTP Brevo, profil akademik, dan sinkronisasi SIA | `models.py`, `google_auth.py`, `student_status.py`, `sia_sync.py` |
| `backend-django/surat/agents/` | Agen penyusun & memori LLM, skema Pydantic, slot memory, dan pipeline eksekusi | `letter_agent.py`, `memory_agent.py`, `schemas.py`, `slot_memory.py`, `execution_tools.py` |
| `backend-django/surat/services/` | Klien multi-provider LLM, alur chat/sesi, routing intent, katalog 13 surat, validasi SKS, penomoran siap-colok, TTE/QR, PDF aman, dan notifikasi | `llm_client.py`, `chat_workflow.py`, `session_manager.py`, `route_intent.py`, `campus_catalog.py`, `eligibility.py`, `numbering_providers.py`, `tte_service.py`, `pdf_generator_safe.py`, `email_service.py` |
| `backend-django/templates/` | Kerangka dan template HTML surat resmi berformat `/Un.02/` | `kerangka-surat/base_surat.html`, `assets/logo-uin-suka.jpg` |

#### D. Kepastian Koneksi dan Sinkronisasi SIA
- **Login ASURA Bukan Login SIA / SSO:** Autentikasi akun ASURA menggunakan akun internal (email/kata sandi + OTP via Brevo) atau Google OAuth berbasis token JWT, tidak terhubung ke SSO maupun Active Directory kampus.
- **Sinkronisasi Langsung ke Portal SIA (`accounts/sia_sync.py`):** Setelah mahasiswa terverifikasi login ke ASURA, sistem terhubung langsung ke `https://akademik.uin-suka.ac.id/` khusus untuk fitur Sinkronisasi Data Akademik dalam tiga tahap:
  1. `POST /api/accounts/me/sia/captcha/` mengambil gambar CAPTCHA asli dari SIA dan menyimpan cookie sesi sementara di cache selama 180 detik;
  2. Mahasiswa mengisi kata sandi SIA dan kode CAPTCHA sendiri melalui `POST /api/accounts/me/sia/sync/`;
  3. Backend masuk ke sesi HTTP sementara SIA untuk mem-parsing enam halaman resmi (Riwayat IP, KHS Kumulatif, KRS Aktif, Riwayat Pembayaran, Tagihan, dan Beasiswa) guna menyinkronkan semester, IPK, total SKS lulus, status UKT, KRS skripsi, dan status beasiswa ke profil `Student` (ditandai timestamp `sia_synced_at`). Sinkronisasi ini satu arah: ASURA hanya membaca data dari SIA dan tidak mengubah apa pun di SIA, serta hanya berjalan ketika mahasiswa sendiri memulainya.
- **Jaminan Keamanan:** Backend selalu memanggil `/logout` pada blok `finally` begitu sinkronisasi selesai, dan kata sandi SIA tidak pernah disimpan di database, log, maupun cache.
