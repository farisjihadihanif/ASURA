# Dokumentasi ASURA — Auto Surat Reasoning Agent

## 1. Latar Belakang

Pengurusan surat di kampus (surat aktif kuliah, keterangan UKT, rekomendasi, izin kegiatan, dan sejenisnya) umumnya masih manual: mahasiswa harus tahu format dan syarat tiap surat, mengisi formulir, menunggu tanda tangan basah, lalu mengambil surat secara fisik. Akibatnya:

- mahasiswa sering salah format atau kurang data sehingga bolak-balik revisi;
- staf dan dosen menghabiskan waktu menyusun dan memeriksa surat yang bentuknya berulang;
- status pengajuan tidak transparan, dan keaslian surat sulit diverifikasi pihak luar.

ASURA dibuat untuk menyederhanakan alur itu: pemohon cukup berbicara dengan asisten, AI menyusun naskah resmi, pejabat hanya meninjau dan menyetujui, dan surat terbit sebagai PDF dengan tanda tangan elektronik yang bisa diverifikasi lewat QR.

## 2. Definisi dan Fungsi

**ASURA (Auto Surat Reasoning Agent)** adalah sistem layanan surat administrasi kampus berbasis percakapan dan agen AI.

Fungsi utama:
1. **Pengajuan lewat chat** — AI mengenali jenis surat, menanyakan data yang kurang (slot filling), dan memvalidasi kelayakan (mis. semester, SKS).
2. **Penyusunan draf otomatis** — agen AI (Gemini) menyusun naskah sesuai tata naskah dinas, menilai dirinya sendiri (self-critique) dan merevisi bila skor rendah.
3. **Approval berjenjang** — draf masuk antrean pejabat: Dekan untuk SK-MK dan SK-UKT, Kaprodi untuk surat lain. Pejabat dapat menyetujui, menolak, atau meminta revisi.
4. **Revisi** — catatan pejabat diterjemahkan AI menjadi panduan bagi mahasiswa; setelah mahasiswa melengkapi lewat chat, draf disusun ulang dan dikirim kembali.
5. **Pembelajaran dari suntingan dosen** — hasil suntingan dosen yang disetujui dijadikan contoh gaya (tanpa data pribadi) untuk draf berikutnya.
6. **Penerbitan** — PDF dengan nomor surat, tanda tangan elektronik, dan QR; dapat diunduh, dicetak, atau dikirim lewat email.
7. **Verifikasi keaslian** — memindai QR membuka halaman verifikasi publik.
8. **Surat kustom pribadi** — surat umum/sakit tanpa kop dan tanpa approval, tidak terlihat oleh dosen.
9. **Notifikasi** — lonceng notifikasi di web/desktop, juga email dan Telegram bila dikonfigurasi.
10. **Pendaftaran dan administrasi akun** — pengguna mendaftar melalui OTP sesuai jalur Umum atau Mahasiswa; administrator mengelola akun dan data penandatangan melalui dashboard terproteksi.

Peran aplikasi: **Umum**, **Mahasiswa**, **Dosen/Pejabat**, dan **ADMIN**. Peran ADMIN hanya dapat diberikan melalui provisioning operator; tidak ada pendaftaran ADMIN publik.

## 3. Teknologi

| Lapisan | Teknologi |
|---|---|
| Backend | Python 3.11, Django 5, Django REST Framework, SimpleJWT, Google OAuth/OIDC, drf-spectacular |
| AI | Google Gemini (`google-genai`, model flash dengan fallback), skema Pydantic untuk keluaran terstruktur |
| PDF & QR | xhtml2pdf, pypdf, `qrcode` |
| Data | PostgreSQL (Supabase) produksi; SQLite untuk lokal; Redis/`django-redis` untuk state chat; Cloudinary untuk berkas |
| Notifikasi | Resend / Brevo (email), Telegram |
| Web | React 19, Vite, TypeScript, Tailwind CSS v4, axios, react-router-dom 7, lucide-react |
| Desktop | Electron 35 (widget maskot frameless, selalu di atas), electron-builder (portable `.exe`) |
| Deploy | Docker (python:3.11-slim, uvicorn ASGI), Render, Supabase |

## 4. Struktur Proyek

```
ASURA/
├── README.md
├── docs/DOKUMENTASI.md
├── data-master-kampus.xlsx        # daftar NIM/NIP/mata kuliah hasil seed
├── backend-django/
│   ├── Dockerfile, requirements.txt, .env.example
│   ├── run-local.ps1, seed-master.ps1
│   ├── core/                      # settings, urls, asgi
│   ├── accounts/                  # User, Faculty, Department, Course, Lecturer, Student, StudentCourse
│   │   ├── campus_master.py       # aturan NIM, fakultas/prodi, nama, mata kuliah dummy
│   │   ├── register_views.py      # lookup & aktivasi akun
│   │   ├── backends.py            # login (menolak akun belum diaktivasi)
│   │   └── management/commands/seed_master_data.py
│   └── surat/
│       ├── models.py              # SuratType, SuratRequest, SuratApproval, ChatThread/Message,
│       │                          # Notification, TteSignature, AuditLog, AgentFeedbackMemory, ...
│       ├── views.py, views_extra.py, urls.py
│       ├── agents/                # letter_agent, memory_agent, prompts, schemas, slot_memory,
│       │                          # backend_bridge, execution_tools
│       └── services/              # chat_workflow, detect_intent, campus_catalog, manual_handlers,
│                                  # workflow_service, revision_assistant, custom_letter_ai,
│                                  # pdf_generator_safe, conversational_ai
├── frontend/src/                  # pages, components, hooks, services (axios)
└── desktop-app/                   # main.js (IPC/API), preload.js, renderer.js, index.html
```

Model data: `Faculty → Department → Course`; `User ↔ Student/Lecturer`; `Student ↔ Course` lewat `StudentCourse`. Pejabat ditandai lewat jabatan dosen (Ketua Program Studi / Dekan Fakultas).

## 5. Alur

### 5.1 Masuk dan verifikasi akun
Pengguna memulai Google OAuth → backend membuat dan memeriksa `state`, `nonce`, dan PKCE verifier → backend menukar authorization code dan memvalidasi tanda tangan, audience, issuer, expiry, email terverifikasi, serta nonce ID token → akun aplikasi dibuat/diperbarui.

Akun umum masuk sebagai `GENERAL` dan hanya dapat membuat surat pribadi/non-kampus. Mahasiswa hanya mendapat role `STUDENT` jika provider status akademik menghubungkan Google `sub` ke NIM; suffix email tidak pernah dipakai sebagai bukti mahasiswa. Setiap pengajuan surat kampus mengambil status akademik terkini dari provider dan menjalankan eligibility server-side sebelum record dibuat. Perubahan UI atau request API langsung tidak dapat melewati pemeriksaan tersebut.

Login NIM/NIP dan aktivasi lama tetap dipertahankan untuk kompatibilitas, tetapi akun tanpa identitas Google yang ditautkan dan sumber status akademik resmi tidak dapat membuat surat kampus.

### 5.2 Pengajuan surat (alur utama)
```
Mahasiswa chat
  → deteksi intent (jenis surat)
  → slot filling + validasi kelayakan
  → agen AI menyusun draf + self-critique
  → status SUBMITTED → PENDING_APPROVAL
  → approver ditentukan (Dekan: SK-MK/SK-UKT, selain itu Kaprodi; fallback antar-pejabat)
  → pejabat: Setujui / Tolak / Minta revisi
  → APPROVED → nomor surat + TTE + QR → PDF
  → SENT (email) atau PRINTED
```
Status: `SUBMITTED, PENDING_APPROVAL, APPROVED, SENT, PRINTED, REVISION_REQUIRED, REJECTED, FAILED`.

### 5.3 Revisi
Pejabat memilih "Perlu revisi" + catatan → status `REVISION_REQUIRED`, mahasiswa menerima notifikasi dan panduan AI → mahasiswa membalas di chat → draf disusun ulang, antrean lama dibersihkan, pejabat diberi tahu → kembali ke persetujuan.

### 5.4 Pembelajaran dari suntingan dosen
Saat surat disetujui dengan isi berbeda dari draf AI, versi final disanitasi dari data pribadi dan dipakai sebagai contoh gaya pada pembuatan draf surat sejenis berikutnya.

### 5.5 Verifikasi QR
Pindai QR → `GET /surat/verify/<token>/` → menampilkan keabsahan, nomor surat, penandatangan, dan tanggal.

### 5.6 Endpoint utama (`/api/surat/`)
`types/`, `request/`, `requests/`, `requests/<id>/`, `requests/<id>/preview-pdf|download-pdf|mark-printed|deliver-email|re-draft/`, `approval/<id>/action/`, `verify/<token>/`, `chat/init/`, `chat/threads/`, `chat/<thread_id>/`, `notifications/` (+ `unread-count/`, `<id>/read/`, `read-all/`). Dokumentasi interaktif tersedia lewat drf-spectacular.

## 6. Data Master (dummy, bukan sumber status resmi)

Dataset pengembangan berisi 3 fakultas, 24 prodi, 576 mata kuliah, 120 dosen, dan data mahasiswa sintetis. Workbook `data-master-kampus.xlsx` yang ditinjau memuat 540 baris mahasiswa dengan kolom NIM, nama, fakultas, prodi, angkatan, semester, IPK, dan dosen PA, serta katalog mata kuliah; workbook tidak menyediakan status aktif/cuti, pembayaran UKT, pelanggaran, beasiswa, atau KRS per mahasiswa. `run-local.ps1` menjalankan `seed_master_data` dari kode `campus_master.py`, bukan mengimpor workbook. Pada salinan ini semua 540 NIM workbook ada di himpunan NIM hasil seed (seed memiliki satu profil sintetis tambahan); ini hanya mencocokkan NIM, bukan semua nilai akademik. Perubahan workbook tidak otomatis masuk ke database. Workbook dan status database seed tetap hanya untuk pengembangan, bukan bukti kelayakan produksi.

### Integrasi status mahasiswa yang dibutuhkan

Implementasikan class tepercaya yang memenuhi `accounts.student_status.StudentStatusProvider.get_student_status(google_sub, email)` lalu set `STUDENT_STATUS_PROVIDER` ke dotted path class tersebut. Provider wajib mengembalikan instance `StudentStatus` dari sumber resmi kampus dengan `verified=True`, NIM dan nama resmi, nama prodi/fakultas kanonis yang cocok dengan profil Student lokal, serta status akademik, semester, SKS, UKT, disiplin, beasiswa, dan data KRS bila diperlukan. Pengajuan resmi memanggil provider setiap kali; jika provider tidak dikonfigurasi, gagal, atau tidak dapat memverifikasi identitas, surat kampus ditolak. Repository ini belum memiliki connector/API resmi atau adapter SIS, sehingga verifikasi produksi belum tersedia.

Pencocokan NIM/Google terhadap seed Excel sudah dinonaktifkan. `LOCAL_STUDENT_DEMO_MODE` tidak lagi dipakai oleh aplikasi; data seed hanya merupakan fixture katalog/pengembangan, bukan gate registrasi, sumber identitas, atau sumber kelayakan surat.

Konfigurasikan `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI`, `GOOGLE_OAUTH_FRONTEND_URL`, dan `GOOGLE_OAUTH_DESKTOP_REDIRECT_URI`; kedua callback backend harus terdaftar persis pada Google OAuth Client. Client secret hanya berada di backend. Aplikasi desktop memakai browser sistem, protocol callback `asura://auth/callback`, tiket satu kali di fragment, dan penukaran PKCE ke backend—JWT tidak dikirim lewat URL. Bila backend berjalan multi-worker, gunakan cache bersama (`REDIS_URL`) untuk state/tiket OAuth.

Pendaftaran baru menyediakan jalur Umum (OTP email atau HP) dan Mahasiswa (OTP email dengan domain persis `student.uin-suka.ac.id`). Backend hanya membuat atau mengubah akun setelah kode benar, belum kedaluwarsa, dan belum digunakan. Email OTP memakai konfigurasi email ASURA (`RESEND_API_KEY` atau `BREVO_API_KEY`/SMTP dan `DEFAULT_FROM_EMAIL`); SMS membutuhkan `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, dan `TWILIO_FROM_NUMBER` dengan nomor format E.164. Provider yang tidak dikonfigurasi menghasilkan error dan tidak membuat akun. Akun tersimpan langsung dapat dibaca lewat `GET /api/accounts/me/`. Google login menautkan akun dengan email yang sama yang sudah diverifikasi; Google domain sendiri tidak menaikkan role menjadi mahasiswa.

Jika login Google berhasil tetapi mahasiswa tidak dapat mengajukan surat kampus, email OTP menetapkan kategori akun saja. Akses kampus memerlukan profil `Student` yang cocok, provider SIS yang memverifikasi Google subject/email ke NIM, dan status akademik resmi terkini untuk eligibility; repository belum menyediakan konektor tersebut. Tanpa sumber itu, permohonan surat kampus ditolak—jangan memakai data seed/Excel atau nilai/status sintetis sebagai pengganti. Pengguna Umum maupun Mahasiswa tetap dapat memakai surat non-kampus/pribadi, tetapi penggunaan tersebut tidak disarankan karena data tersimpan dapat diakses administrasi universitas.

### Akun ADMIN dan dashboard administrasi

Tidak ada self-signup atau endpoint publik untuk menaikkan role. Operator mempromosikan satu akun Google yang sudah ada melalui `python manage.py provision_asura_admin --email <email-terverifikasi>`. Dashboard web `/admin` dan setiap API administrasi memeriksa role `ADMIN`. Fitur meliputi pengelolaan akun dan dosen dengan nonaktifkan alih-alih hapus permanen, pengaturan penandatangan per fakultas, daftar surat terbit/riwayat, event penggunaan, pola pengajuan berulang, serta percobaan yang ditolak oleh eligibility. Navigasi modul berada di sidebar responsif; tabel dapat dicari dan difilter secara lokal. Data dosen dikelompokkan per fakultas. Event penolakan disimpan terpisah dari permohonan/terbitan; dashboard tidak membaca isi percakapan. Perubahan admin dan tindakan siklus hidup surat dicatat dalam audit trail. Surat terbit tidak dihapus atau ditulis ulang: tindakan void/arsip/pemulihan membutuhkan alasan dan mempertahankan nomor serta riwayat asli.

API administrasi menyertakan `account_origin`: `APP_REGISTRATION` untuk akun baru yang dibuat melalui OTP/Google ASURA, `ADMIN_CREATED` untuk akun yang dibuat operator melalui dashboard, `SEED_IMPORT` untuk akun yang dibuat oleh seed, dan `UNKNOWN` untuk akun lama atau akun yang asalnya tidak dapat dipastikan. Migrasi awal mempertahankan baris lama sebagai `UNKNOWN`; data yang ada dapat diperiksa dengan `python manage.py backfill_seed_provenance` (dry-run). Tambahkan `--apply` hanya untuk memperbarui baris yang cocok dengan fingerprint seed struktural yang spesifik: ID akun mengikuti `U-<NIM>`, password marker unusable `!`, dan profil Student atau Lecturer terkait memiliki ID/NIM yang cocok. Perintah tidak memakai nama, email, atau role, dan membiarkan baris ambigu tetap `UNKNOWN`. Seeder memberi label seed hanya pada akun yang dibuat olehnya dan tidak mengubah provenance akun aplikasi.

### Bukti template surat kampus

Folder yang ditinjau berisi 16 PDF (delapan jenis surat, masing-masing dua salinan). Teks yang terbaca mendukung field/isi untuk: surat keterangan aktif (NIM, semester, prodi, pernyataan aktif/tidak cuti); pindah studi (identitas dan rentang semester/tahun akademik); tidak sedang menerima beasiswa (identitas dan pernyataan beasiswa); berkelakuan baik (identitas dan pernyataan perilaku); izin magang (NIM, semester, tujuan); izin observasi dan izin penelitian mata kuliah (konteks mata kuliah, mahasiswa, tujuan, waktu); serta rekomendasi penelitian (identitas, tujuan, metode pengumpulan data, waktu).

Template adalah contoh keluaran, bukan spesifikasi eligibility lengkap. Nomor atau semester pada satu contoh tidak menetapkan batas minimal, dan teks yang terpotong tidak dipakai untuk menambah syarat. Syarat rinci seperti semester/SKS magang, KRS/mata kuliah, catatan etik, atau status beasiswa harus bersumber dari aturan kebijakan yang dikonfirmasi, bukan disimpulkan dari satu surat hasil.

### Penomoran surat ASURA

Mode lokal memakai counter database ASURA per kode surat, fakultas, prodi, bulan, dan tahun, dengan format yang sudah ada `<urutan>/<kode surat>/<kode fakultas>/<bulan>/<tahun>`. Sumber dicatat sebagai `ASURA_LOCAL`; angka ini tidak berasal dari PTIPD. Fallback otomatis dari provider API akademik dinonaktifkan secara default agar kegagalan koneksi tidak mencampur ruang nomor. Pengakuan format ini sebagai nomor surat resmi universitas belum dikonfirmasi dan perlu persetujuan tata naskah/administrasi sebelum produksi.

Surat pribadi/non-kampus tidak disarankan; data yang disimpan dapat diakses oleh administrasi universitas. Notice ini ditampilkan terus-menerus pada halaman chat.

## 7. Batasan Saat Ini
- Kode fakultas 70/80 dan pemetaan Dekan/Kaprodi bersifat asumsi, perlu disesuaikan dengan kebijakan kampus.
- Connector status akademik resmi dan provisioning/pemetaan profil mahasiswa belum tersedia; local demo provider hanya boleh dipakai dengan data seed sintetis dalam `DEBUG=True`.
- Penggunaan Gemini dibatasi kuota; saat terbatas, AI memakai fallback.
- Tanda tangan elektronik bersifat internal ASURA (bukan sertifikat TTE tersertifikasi BSrE).
