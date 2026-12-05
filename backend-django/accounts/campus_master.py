"""Master data resmi Fakultas & Program Studi UIN Sunan Kalijaga Yogyakarta.

Format NIM (11 digit):  AA JJ FF PPP UU
  AA  = 2 digit angkatan (23 = masuk 2023)
  JJ  = 2 digit jenjang (10 = Sarjana/S1, 20 = Magister/S2, 30 = Doktor/S3)
  FF  = 2 digit kode fakultas resmi UIN Sunan Kalijaga Yogyakarta:
        10 = Fakultas Adab dan Ilmu Budaya (FADIB)
        20 = Fakultas Dakwah dan Komunikasi (FDK)
        30 = Fakultas Syari'ah dan Hukum (FSH)
        40 = Fakultas Ilmu Tarbiyah dan Keguruan (FITK)
        50 = Fakultas Ushuluddin dan Pemikiran Islam (FUPI)
        60 = Fakultas Sains dan Teknologi (FST)
        70 = Fakultas Ilmu Sosial dan Humaniora (FISHUM)
        80 = Fakultas Ekonomi dan Bisnis Islam (FEBI)
  PPP = 3 digit kode program studi (mis. 500 = Informatika pada FST -> 60500)
  UU  = 2 digit nomor urut mahasiswa
"""
from datetime import datetime

SEMESTER_CODE = {"GANJIL": "10", "GENAP": "20"}
JENJANG_BY_CODE = {
    "10": "Sarjana",
    "20": "Magister",
    "30": "Doktor",
}

FACULTIES = [
    ("10", "FADIB", "Adab dan Ilmu Budaya", [
        ("100", "FADIB-BSA", "Bahasa dan Sastra Arab", "BSA"),
        ("200", "FADIB-SPI", "Sejarah dan Kebudayaan Islam", "SKI"),
        ("400", "FADIB-IP", "Ilmu Perpustakaan", "IP"),
        ("500", "FADIB-SI", "Sastra Inggris", "SI"),
    ]),
    ("20", "FDK", "Dakwah dan Komunikasi", [
        ("100", "FDK-KPI", "Komunikasi dan Penyiaran Islam", "KPI"),
        ("200", "FDK-BKI", "Bimbingan dan Konseling Islam", "BKI"),
        ("300", "FDK-PMI", "Pengembangan Masyarakat Islam", "PMI"),
        ("400", "FDK-MD", "Manajemen Dakwah", "MD"),
        ("500", "FDK-IKS", "Ilmu Kesejahteraan Sosial", "IKS"),
    ]),
    ("30", "FSH", "Syari'ah dan Hukum", [
        ("400", "FSH-IH", "Ilmu Hukum", "IH"),
        ("500", "FSH-HKI", "Hukum Keluarga Islam", "HKI"),
        ("600", "FSH-PM", "Perbandingan Mazhab", "PM"),
        ("700", "FSH-HTN", "Hukum Tata Negara", "HTN"),
        ("800", "FSH-HES", "Hukum Ekonomi Syariah", "HES"),
    ]),
    ("40", "FITK", "Ilmu Tarbiyah dan Keguruan", [
        ("100", "FITK-PAI", "Pendidikan Agama Islam", "PAI"),
        ("200", "FITK-PBA", "Pendidikan Bahasa Arab", "PBA"),
        ("300", "FITK-PIAUD", "Pendidikan Islam Anak Usia Dini", "PIAUD"),
        ("400", "FITK-PMAT", "Pendidikan Matematika", "PMAT"),
        ("500", "FITK-PFIS", "Pendidikan Fisika", "PFIS"),
        ("600", "FITK-PKIM", "Pendidikan Kimia", "PKIM"),
        ("700", "FITK-PBIO", "Pendidikan Biologi", "PBIO"),
        ("800", "FITK-PGMI", "Pendidikan Guru Madrasah Ibtidaiyah", "PGMI"),
        ("900", "FITK-MPI", "Manajemen Pendidikan Islam", "MPI"),
    ]),
    ("50", "FUPI", "Ushuluddin dan Pemikiran Islam", [
        ("100", "FUPI-AFI", "Aqidah dan Filsafat Islam", "AFI"),
        ("200", "FUPI-SAA", "Studi Agama-Agama", "SAA"),
        ("300", "FUPI-IAT", "Ilmu Al-Qur'an dan Tafsir", "IAT"),
        ("400", "FUPI-SA", "Sosiologi Agama", "SA"),
        ("500", "FUPI-ILHA", "Ilmu Hadis", "ILHA"),
    ]),
    ("60", "FST", "Sains dan Teknologi", [
        ("100", "FST-MT", "Matematika", "MT"),
        ("200", "FST-FS", "Fisika", "FS"),
        ("300", "FST-KM", "Kimia", "KM"),
        ("400", "FST-BI", "Biologi", "BI"),
        ("500", "FST-IF", "Informatika", "IF"),
        ("600", "FST-TI", "Teknik Industri", "TI"),
    ]),
    ("70", "FISHUM", "Ilmu Sosial dan Humaniora", [
        ("100", "FISHUM-PSI", "Psikologi", "PSI"),
        ("200", "FISHUM-SOS", "Sosiologi", "SOS"),
        ("300", "FISHUM-IKOM", "Ilmu Komunikasi", "IKOM"),
    ]),
    ("80", "FEBI", "Ekonomi dan Bisnis Islam", [
        ("100", "FEBI-ES", "Ekonomi Syariah", "ES"),
        ("200", "FEBI-PS", "Perbankan Syariah", "PS"),
        ("300", "FEBI-MKS", "Manajemen Keuangan Syariah", "MKS"),
        ("400", "FEBI-AKS", "Akuntansi Syariah", "AKS"),
    ]),
]

FACULTY_META = {
    "FADIB": {"dekan_code": "DA", "tu_code": "TA", "website": "http://adab.uin-suka.ac.id", "telp": "(0274) 513949", "fax": "(0274) 552883"},
    "FDK": {"dekan_code": "DD", "tu_code": "TD", "website": "http://dakwah.uin-suka.ac.id", "telp": "(0274) 515856", "fax": "(0274) 552230"},
    "FSH": {"dekan_code": "DS", "tu_code": "TS", "website": "http://syariah.uin-suka.ac.id", "telp": "(0274) 512840", "fax": "(0274) 545614"},
    "FITK": {"dekan_code": "DT", "tu_code": "TT", "website": "http://tarbiyah.uin-suka.ac.id", "telp": "(0274) 513056", "fax": "(0274) 586117"},
    "FUPI": {"dekan_code": "DU", "tu_code": "TU", "website": "http://ushuluddin.uin-suka.ac.id", "telp": "(0274) 512156", "fax": "(0274) 512156"},
    "FST": {"dekan_code": "DST", "tu_code": "TST", "website": "http://saintek.uin-suka.ac.id", "telp": "(0274) 589621", "fax": "(0274) 586117"},
    "FISHUM": {"dekan_code": "DSH", "tu_code": "TSH", "website": "http://isoshum.uin-suka.ac.id", "telp": "(0274) 585300", "fax": "(0274) 585300"},
    "FEBI": {"dekan_code": "DF", "tu_code": "TF", "website": "http://febi.uin-suka.ac.id", "telp": "(0274) 550821", "fax": "(0274) 550821"},
}


def get_faculty_meta(fakultas_id_or_name: str) -> dict:
    raw = str(fakultas_id_or_name or "").strip().upper()
    if raw in FACULTY_META:
        return FACULTY_META[raw]
    low = str(fakultas_id_or_name or "").strip().lower()
    if "adab" in low:
        return FACULTY_META["FADIB"]
    if "dakwah" in low:
        return FACULTY_META["FDK"]
    if "syari" in low or "hukum" in low:
        return FACULTY_META["FSH"]
    if "tarbiyah" in low or "keguruan" in low:
        return FACULTY_META["FITK"]
    if "ushuluddin" in low:
        return FACULTY_META["FUPI"]
    if "sosial" in low or "humaniora" in low:
        return FACULTY_META["FISHUM"]
    if "ekonomi" in low or "bisnis" in low:
        return FACULTY_META["FEBI"]
    return FACULTY_META["FST"]


SHARED_COURSES = [
    "Studi Al-Qur'an dan Hadis",
    "Bahasa Indonesia",
    "Pendidikan Pancasila dan Kewarganegaraan",
    "Bahasa Inggris Akademik",
    "Islam dan Ilmu Pengetahuan",
    "Metodologi Penelitian",
    "Kuliah Kerja Nyata (KKN)",
    "Skripsi",
]

_EXPLICIT_CORE_COURSES = {
    "FST-IF": [
        "Algoritma dan Pemrograman", "Matematika Diskrit",
        "Struktur Data", "Logika Informatika",
        "Basis Data", "Organisasi dan Arsitektur Komputer",
        "Pemrograman Berorientasi Objek", "Sistem Operasi",
        "Jaringan Komputer", "Rekayasa Perangkat Lunak",
        "Kecerdasan Buatan", "Pemrograman Web",
        "Perancangan Komputasi Interaktif", "Pembelajaran Mesin",
        "Keamanan Informasi", "Manajemen Proyek TI",
    ],
    "FST-MT": [
        "Kalkulus I", "Logika dan Himpunan", "Kalkulus II", "Aljabar Linear Elementer",
        "Statistika Dasar", "Persamaan Diferensial Biasa", "Analisis Real I", "Struktur Aljabar",
        "Analisis Real II", "Pemrograman Komputer", "Teori Peluang", "Metode Numerik",
        "Riset Operasi", "Matematika Keuangan", "Pemodelan Matematika", "Topologi",
    ],
    "FST-FS": [
        "Fisika Dasar I", "Kalkulus Fisika", "Fisika Dasar II", "Mekanika",
        "Gelombang dan Optik", "Termodinamika", "Listrik dan Magnet", "Fisika Matematika",
        "Mekanika Kuantum", "Fisika Zat Padat", "Fisika Inti", "Elektronika Dasar",
        "Fisika Komputasi", "Fisika Material", "Instrumentasi Fisika", "Astrofisika",
    ],
    "FST-KM": [
        "Kimia Dasar I", "Kalkulus Kimia", "Kimia Dasar II", "Kimia Organik I",
        "Kimia Anorganik I", "Kimia Analitik I", "Kimia Fisika I", "Kimia Organik II",
        "Kimia Analitik Instrumen", "Biokimia", "Kimia Polimer", "Kimia Lingkungan",
        "Kimia Komputasi", "Elektrokimia", "Kimia Material", "Kimia Bahan Alam",
    ],
    "FST-BI": [
        "Biologi Sel", "Kimia Dasar untuk Biologi", "Botani Tumbuhan Rendah", "Zoologi Invertebrata",
        "Genetika", "Mikrobiologi", "Fisiologi Tumbuhan", "Ekologi",
        "Biologi Molekuler", "Biostatistika", "Bioteknologi", "Taksonomi Tumbuhan",
        "Fisiologi Hewan", "Biologi Konservasi", "Mikrobiologi Industri", "Bioinformatika",
    ],
    "FST-TI": [
        "Pengantar Teknik Industri", "Kalkulus untuk Teknik", "Fisika Teknik", "Statistika Industri",
        "Gambar Teknik", "Proses Manufaktur", "Ergonomi", "Penelitian Operasional",
        "Perancangan Tata Letak Fasilitas", "Pengendalian Kualitas", "Perencanaan dan Pengendalian Produksi", "Simulasi Sistem",
        "Manajemen Rantai Pasok", "Sistem Manajemen Mutu", "Perancangan Produk", "Ekonomi Teknik",
    ],
}


def _default_courses_for_prodi(prodi_nama: str) -> list[str]:
    return [
        f"Pengantar {prodi_nama}", f"Dasar-Dasar Keilmuan {prodi_nama}",
        f"Teori {prodi_nama} I", f"Sejarah dan Pemikiran {prodi_nama}",
        f"Teori {prodi_nama} II", f"Metode Analisis {prodi_nama}",
        f"Kajian Kontemporer {prodi_nama}", f"Praktikum {prodi_nama} I",
        f"Studi Kasus {prodi_nama}", f"Etika Profesi {prodi_nama}",
        f"Praktikum {prodi_nama} II", f"Inovasi dan Pengembangan {prodi_nama}",
        f"Seminar Proposal {prodi_nama}", f"Isu Strategis {prodi_nama}",
        f"Kapita Selekta {prodi_nama}", f"Tugas Akhir / Kolokium {prodi_nama}",
    ]


CORE_COURSES = {}
for _kf, _fid, _fnama, _prodis in FACULTIES:
    for _kp, _pid, _pnama, _abbr in _prodis:
        CORE_COURSES[_pid] = _EXPLICIT_CORE_COURSES.get(_pid) or _default_courses_for_prodi(_pnama)

FIRST_NAMES = [
    "Ahmad", "Budi", "Citra", "Dewi", "Eko", "Fajar", "Gita", "Hana",
    "Indra", "Joko", "Kartika", "Lukman", "Maya", "Nadia", "Omar", "Putri",
    "Qori", "Rizky", "Siti", "Taufik", "Umar", "Vina", "Wahyu", "Yusuf",
    "Zahra", "Aulia", "Bagas", "Cahya", "Dimas", "Elsa", "Farhan", "Gilang",
    "Hafiz", "Intan", "Jihan", "Khalid", "Laila", "Mirza", "Nabila", "Oki",
]
LAST_NAMES = [
    "Pratama", "Santoso", "Wijaya", "Rahman", "Hidayat", "Saputra", "Nugroho",
    "Lestari", "Kusuma", "Permana", "Firmansyah", "Ramadhan", "Suryani", "Hakim",
    "Setiawan", "Maulana", "Anggraini", "Purnomo", "Fauzi", "Syahputra",
    "Utami", "Wibowo", "Amalia", "Kurniawan", "Hasanah",
]
TITLES = ["Dr.", "Prof. Dr.", "Dr.", "Dr.", ""]
DEGREES = ["M.Kom.", "M.T.", "M.Sc.", "M.Si.", "M.Ag.", "M.Hum.", "M.E.", "Ph.D."]

LECTURERS_PER_PRODI = 3
DEKAN_FST_NIP = "196607312000032001"
DEKAN_FST_NAME = "Prof. Dr. Dra. Hj. Khurul Wardati, M.Si."
KABAG_TU_FST_NIP = "197205132000031002"
KABAG_TU_FST_NAME = "Miftahur Rofi', S.Ag., M.Ag."
JOEL_NIP = DEKAN_FST_NIP
FARIS_NIM = "23106050031"

ANGKATAN_LIST = [23, 24, 25, 26]


def academic_year_and_semester(angkatan_yy: int, now=None):
    now = now or datetime.now()
    y, m = now.year, now.month
    tahun_akademik = f"{y}/{y + 1}" if m >= 8 else f"{y - 1}/{y}"
    tahun_masuk = 2000 + angkatan_yy
    semester = (y - tahun_masuk) * 2 + (1 if m >= 8 else 0)
    return tahun_akademik, tahun_masuk, max(1, min(semester, 14))


def build_nim(angkatan_yy: int, semester_masuk: str, kode_fakultas: str, kode_prodi: str, urut: int) -> str:
    return f"{angkatan_yy:02d}{SEMESTER_CODE[semester_masuk]}{kode_fakultas}{kode_prodi}{urut:02d}"


def parse_nim(nim: str):
    """Pecah NIM 11 digit UIN Sunan Kalijaga -> dict (angkatan, jenjang, fakultas, prodi, urut)."""
    s = str(nim or "").strip()
    if len(s) != 11 or not s.isdigit():
        return None
    kode_jenjang = s[2:4]
    return {
        "angkatan": int(s[0:2]),
        "kode_jenjang": kode_jenjang,
        "jenjang": JENJANG_BY_CODE.get(kode_jenjang, "Sarjana"),
        "semester_masuk": "GANJIL" if kode_jenjang == "10" else ("GENAP" if kode_jenjang == "20" else None),
        "kode_fakultas": s[4:6],
        "kode_prodi": s[6:9],
        "urut": int(s[9:11]),
    }


def detect_jenjang_from_nim(nim: str) -> str:
    parsed = parse_nim(nim)
    return parsed["jenjang"] if parsed else "Sarjana"


def person_name(idx: int, salt: int = 0) -> str:
    f = FIRST_NAMES[(idx * 7 + salt) % len(FIRST_NAMES)]
    l = LAST_NAMES[(idx * 11 + salt * 3) % len(LAST_NAMES)]
    return f"{f} {l}"


def lecturer_nip(idx: int) -> str:
    birth_year = 1968 + (idx * 5) % 22
    month = 1 + (idx * 3) % 12
    day = 1 + (idx * 7) % 28
    tmt_year = birth_year + 27 + (idx % 3)
    gender = 1 + idx % 2
    return f"{birth_year}{month:02d}{day:02d}{tmt_year}{1 + (idx % 12):02d}{gender}{(idx % 900) + 100:03d}"
