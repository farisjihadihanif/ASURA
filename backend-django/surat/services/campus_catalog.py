from typing import List, Dict, Any

# Pembagian kewenangan penandatangan resmi tingkat Fakultas UIN Sunan Kalijaga (autosurat.uin-suka.ac.id):
# - DEKAN   : Surat Keterangan Masih Kuliah, Pindah Studi, Lulus, serta Izin Magang & PKL/PPL/KP
# - WADEK_3 : Surat bidang Kemahasiswaan (Tidak Sedang Menerima Beasiswa & Berkelakuan Baik) — a.n. Dekan
# - WADEK_1 : Surat bidang Akademik & Penelitian (Habis Teori, Tugas Lapangan, Penelitian, Studi Pendahuluan) — a.n. Dekan
DEKAN_SURAT_CODES = {"SK-MK", "SK-PS", "SK-LL", "SI-MAG", "SI-PKL"}
WADEK_3_SURAT_CODES = {"SK-TB", "SK-BB"}
WADEK_1_SURAT_CODES = {"SK-HT", "SI-TL", "SI-PMK", "SI-SP", "SI-PTA", "SR-PNL"}

# Tepat 13 jenis surat resmi sesuai menu "Surat Keluar Mahasiswa -> Buat Surat" di autosurat.uin-suka.ac.id
CAMPUS_SURAT_CATALOG: List[Dict[str, Any]] = [
    # 1-6: Surat Keterangan
    {
        "kode_surat": "SK-MK",
        "nama_surat": "Surat Keterangan Masih Kuliah",
        "kategori": "Surat Keterangan",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "keperluan_surat", "label": "Keperluan Surat", "type": "string"},
        ],
    },
    {
        "kode_surat": "SK-BB",
        "nama_surat": "Surat Keterangan Berkelakuan Baik",
        "kategori": "Surat Keterangan",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "keperluan_surat", "label": "Keperluan Surat", "type": "string"},
        ],
    },
    {
        "kode_surat": "SK-HT",
        "nama_surat": "Surat Keterangan Habis Teori",
        "kategori": "Surat Keterangan",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "keperluan_surat", "label": "Keperluan Surat", "type": "string"},
        ],
    },
    {
        "kode_surat": "SK-TB",
        "nama_surat": "Surat Keterangan Tidak Sedang Menerima Beasiswa",
        "kategori": "Surat Keterangan",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "nama_beasiswa", "label": "Nama Beasiswa yang Dilamar", "type": "string"},
        ],
    },
    {
        "kode_surat": "SK-PS",
        "nama_surat": "Surat Keterangan Pindah Studi",
        "kategori": "Surat Keterangan",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Perguruan Tinggi / Prodi Tujuan", "type": "string"},
            {"field": "alasan_pindah", "label": "Alasan Pindah Studi", "type": "string"},
        ],
    },
    {
        "kode_surat": "SK-LL",
        "nama_surat": "Surat Keterangan Lulus",
        "kategori": "Surat Keterangan",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "tanggal_yudisium", "label": "Tanggal Yudisium / Sidang", "type": "date"},
            {"field": "keperluan_surat", "label": "Keperluan Surat", "type": "string"},
        ],
    },
    # 7-13: Surat Permohonan Izin & Rekomendasi
    {
        "kode_surat": "SI-TL",
        "nama_surat": "Surat Permohonan Izin Tugas Lapangan",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi / Lokasi Tujuan", "type": "string"},
            {"field": "keperluan_surat", "label": "Topik / Mata Kuliah Tugas Lapangan", "type": "string"},
            {"field": "tanggal_mulai", "label": "Tanggal Pelaksanaan", "type": "date"},
        ],
    },
    {
        "kode_surat": "SI-PKL",
        "nama_surat": "Surat Permohonan Izin PPL/PLP/PKL/KP/PPS",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi / Lokasi Tujuan", "type": "string"},
            {"field": "tanggal_mulai", "label": "Tanggal Mulai", "type": "date"},
            {"field": "tanggal_selesai", "label": "Tanggal Selesai", "type": "date"},
        ],
    },
    {
        "kode_surat": "SI-MAG",
        "nama_surat": "Surat Permohonan Izin Magang",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi / Perusahaan Tujuan", "type": "string"},
            {"field": "posisi_magang", "label": "Posisi Magang", "type": "string"},
            {"field": "tanggal_mulai", "label": "Tanggal Mulai", "type": "date"},
            {"field": "tanggal_selesai", "label": "Tanggal Selesai", "type": "date"},
        ],
    },
    {
        "kode_surat": "SI-PMK",
        "nama_surat": "Surat Permohonan Izin Penelitian Mata Kuliah",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi / Objek Penelitian", "type": "string"},
            {"field": "mata_kuliah", "label": "Nama Mata Kuliah", "type": "string"},
            {"field": "judul_penelitian", "label": "Topik / Judul Penelitian", "type": "string"},
        ],
    },
    {
        "kode_surat": "SI-SP",
        "nama_surat": "Surat Permohonan Studi Pendahuluan",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi / Lokasi Tujuan", "type": "string"},
            {"field": "judul_penelitian", "label": "Topik Studi Pendahuluan", "type": "string"},
        ],
    },
    {
        "kode_surat": "SI-PTA",
        "nama_surat": "Surat Permohonan Izin Penelitian Tugas Akhir",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi / Lokasi Penelitian", "type": "string"},
            {"field": "judul_skripsi", "label": "Judul Skripsi / Tugas Akhir", "type": "string"},
        ],
    },
    {
        "kode_surat": "SR-PNL",
        "nama_surat": "Surat Permohonan Rekomendasi Penelitian",
        "kategori": "Surat Izin",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "instansi_tujuan", "label": "Instansi Tujuan Rekomendasi", "type": "string"},
            {"field": "judul_penelitian", "label": "Judul Penelitian", "type": "string"},
        ],
    },
]

# Kategori di luar katalog resmi autosurat.uin-suka.ac.id: Surat Umum (ASURA Created)
CUSTOM_SURAT_TYPES: List[Dict[str, Any]] = [
    {
        "kode_surat": "CUSTOM-UMUM",
        "nama_surat": "Surat Umum (ASURA Created)",
        "kategori": "Surat Umum (ASURA Created)",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "judul_surat", "label": "Jenis / Perihal Surat", "type": "string"},
            {"field": "instansi_tujuan", "label": "Tujuan / Penerima Surat", "type": "string"},
            {"field": "keperluan_surat", "label": "Keperluan / Detail Isi Surat", "type": "string"},
        ],
    },
    {
        "kode_surat": "CUSTOM-SAKIT",
        "nama_surat": "Surat Izin Sakit (ASURA Created)",
        "kategori": "Surat Umum (ASURA Created)",
        "is_auto_approval": True,
        "required_payload_fields": [
            {"field": "dosen_tujuan", "label": "Penerima / Dosen Tujuan", "type": "string"},
            {"field": "mata_kuliah_kegiatan", "label": "Mata Kuliah / Kegiatan", "type": "string"},
            {"field": "tanggal_izin", "label": "Tanggal Izin", "type": "string"},
        ],
    },
]

# Daftar kode katalog resmi kampus (tepat 13 surat sesuai autosurat.uin-suka.ac.id)
CATALOG_CODES = [item["kode_surat"] for item in CAMPUS_SURAT_CATALOG]
ALL_MANAGED_CODES = CATALOG_CODES + [item["kode_surat"] for item in CUSTOM_SURAT_TYPES]

_CATALOG_SYNCED = False


def ensure_campus_surat_types(force: bool = False) -> None:
    global _CATALOG_SYNCED
    from surat.models import SuratType

    if _CATALOG_SYNCED and not force:
        if SuratType.objects.filter(kode_surat__in=ALL_MANAGED_CODES).count() == len(ALL_MANAGED_CODES):
            return

    for item in CAMPUS_SURAT_CATALOG + CUSTOM_SURAT_TYPES:
        SuratType.objects.update_or_create(
            kode_surat=item["kode_surat"],
            defaults={
                "nama_surat": item["nama_surat"],
                "kategori": item["kategori"],
                "is_auto_approval": item["is_auto_approval"],
                "required_payload_fields": item["required_payload_fields"],
            },
        )
    _CATALOG_SYNCED = True
