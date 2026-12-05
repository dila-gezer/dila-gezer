import base64
import calendar
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import defaultdict, deque
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker
from sqlalchemy.sql import func

# --- LOGLAMA YAPILANDIRMASI ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("glowcare")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# --- 1. VERİ TABANI AYARLARI (SQLite / PostgreSQL Uyumlu) ---
raw_db_url = os.getenv("DATABASE_URL", "sqlite:///./glowcare_pro.db")
if raw_db_url.startswith("postgres://"):
    raw_db_url = raw_db_url.replace("postgres://", "postgresql://", 1)
SQLALCHEMY_DATABASE_URL = raw_db_url

if SQLALCHEMY_DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        SQLALCHEMY_DATABASE_URL,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
else:
    engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# --- 2. VERİ TABANI MODELLERİ (8 İLİŞKİSEL TABLO) ---
class UserDB(Base):
    __tablename__ = "users"
    user_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    username_norm = Column(String(50), unique=True, index=True, nullable=False)
    ad_soyad = Column(String(100), nullable=False)
    email = Column(String(120), nullable=True)
    sifre_hash = Column(String(255), nullable=False)
    cilt_tipi = Column(String(50), default="Karma", nullable=False)
    hedef = Column(String(100), default="Leke & Aydınlatma", nullable=False)
    yas = Column(Integer, nullable=True)
    kayit_tarihi = Column(DateTime(timezone=True), server_default=func.now())


class IngredientDB(Base):
    __tablename__ = "ingredients"
    ingredient_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    kod = Column(String(40), unique=True, index=True, nullable=False)
    ad = Column(String(80), nullable=False)
    hazard_level = Column(String(20), nullable=False)
    aciklama = Column(Text, nullable=False)


class ConflictRuleDB(Base):
    __tablename__ = "conflict_rules"
    rule_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    ingredient_a_id = Column(Integer, ForeignKey("ingredients.ingredient_id", ondelete="CASCADE"), nullable=False)
    ingredient_b_id = Column(Integer, ForeignKey("ingredients.ingredient_id", ondelete="CASCADE"), nullable=False)
    severity = Column(String(20), nullable=False)
    title = Column(String(120), nullable=False)
    message = Column(Text, nullable=False)


class ProductDB(Base):
    __tablename__ = "products"
    product_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), index=True, nullable=False)
    client_item_id = Column(String(64), nullable=True)
    urun_adi = Column(String(120), nullable=False)
    marka = Column(String(80), default="", nullable=False)
    kategori = Column(String(60), default="Bakım", nullable=False)
    opened_at = Column(String(20), nullable=True)
    pao_ay = Column(Integer, default=12, nullable=False)
    skt = Column(String(20), nullable=True)


class ProductIngredientDB(Base):
    __tablename__ = "product_ingredients"
    product_id = Column(Integer, ForeignKey("products.product_id", ondelete="CASCADE"), primary_key=True)
    ingredient_id = Column(Integer, ForeignKey("ingredients.ingredient_id", ondelete="CASCADE"), primary_key=True)


class RoutineDB(Base):
    __tablename__ = "routines"
    routine_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), index=True, nullable=False)
    client_task_id = Column(String(64), nullable=True)
    rutin_adi = Column(String(30), nullable=False)
    adim_adi = Column(String(120), nullable=False)
    aktif_durum = Column(Boolean, default=True, nullable=False)
    every_n_days = Column(Integer, default=1, nullable=False)
    wait_mins = Column(Integer, default=0, nullable=False)


class SkinLogDB(Base):
    __tablename__ = "skin_logs"
    log_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), index=True, nullable=False)
    tarih = Column(String(30), nullable=False)
    kizariklik_skor = Column(Integer, default=20, nullable=False)
    akne_skor = Column(Integer, default=20, nullable=False)
    nem_skor = Column(Integer, default=70, nullable=False)
    doku_skor = Column(Integer, nullable=True)
    tespit_cilt_tipi = Column(String(50), nullable=True)


class UserStateDB(Base):
    __tablename__ = "user_states"
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True)
    state_json = Column(Text, nullable=False)
    updated_at_ms = Column(BigInteger, default=0, nullable=False)


Base.metadata.create_all(bind=engine)

# --- 3. ETKEN MADDE REFERANSLARI & ÇAKIŞMA KURALLARI ---
INGREDIENT_SEED = [
    ("retinol", "Retinoid", "high", "Hücre yenilenmesini hızlandırır; asit ve benzoil peroksitlerle çakışabilir.", ["retinol", "retinal", "retinoid", "retinil", "retinyl", "a vitamini", "vitamin a", "tretinoin", "adapalen", "adapalene"]),
    ("vitc", "C Vitamini", "medium", "Güçlü antioksidan ve leke karşıtıdır; düşük pH nedeniyle dikkatli kombinlenmelidir.", ["c vitamini", "vitamin c", "askorbik", "ascorbic", "ascorbyl", "askorbil"]),
    ("aha", "AHA", "high", "Glikolik/laktik/mandelik asit türevleri yüzey eksfoliyasyonu sağlar.", ["aha", "glikolik", "glycolic", "laktik", "lactic", "mandelik", "mandelic"]),
    ("bha", "BHA", "high", "Salisilik asit gözenek içi yağı çözer; retinoidlerle iritasyon yaratabilir.", ["bha", "salisilik", "salicylic"]),
    ("bp", "Benzoil Peroksit", "high", "Akne bakterilerini azaltır; retinolü oksitleyebilir.", ["benzoil", "benzoyl"]),
    ("niacinamide", "Niasinamid", "low", "Bariyer destekler ve sebum dengeler.", ["niasinamid", "niacinamide", "niacinamid", "b3"]),
    ("azelaic", "Azelaik Asit", "low", "Kızarıklık ve leke tonunu eşitlemeye yardımcıdır.", ["azelaik", "azelaic"]),
    ("copper", "Bakır Peptit", "medium", "Onarım odaklı peptit kompleksi; güçlü asitlerle ayrılmalıdır.", ["bakır peptit", "copper peptide", "ghk-cu"]),
    ("peptide", "Peptit", "low", "Cilt elastikiyetini ve bariyer onarımını destekler.", ["peptit", "peptide"]),
    ("hyaluronic", "Hyalüronik Asit", "low", "Yüksek su tutma kapasiteli nemlendirici etken maddedir.", ["hyalüronik", "hiyalüronik", "hyaluronic"]),
    ("ceramide", "Seramid", "low", "Cilt bariyer lipitlerini güçlendirir.", ["seramid", "ceramide"]),
    ("centella", "Centella / Cica", "low", "Hassas ve kızarık cildi yatıştırır.", ["centella", "cica"]),
    ("panthenol", "Panthenol", "low", "B5 vitamini ile yatıştırıcı ve nem tutucu etki sunar.", ["panthenol", "pantenol", "b5"]),
    ("spf", "SPF", "low", "Gündüz UV ışınlarına karşı koruyucu bariyer sağlar.", ["spf", "güneş kremi", "güneş koruyucu", "sunscreen"]),
]

CONFLICT_SEED = [
    ("retinol", "aha", "high", "Retinoid + AHA", "Aynı rutinde ciddi tahriş, kızarıklık ve bariyer hasarı yapabilir. Farklı akşamlara ayır."),
    ("retinol", "bha", "high", "Retinoid + BHA", "İkisi birlikte aşırı kuruluk ve soyulmaya neden olur. Dönüşümlü akşamlarda kullan."),
    ("retinol", "bp", "high", "Retinoid + Benzoil Peroksit", "Benzoil peroksit retinolü oksitleyip etkisizleştirebilir; tahriş riski de yükselir. (Adapalen hariç.)"),
    ("retinol", "vitc", "medium", "Retinoid + C Vitamini", "Farklı pH ihtiyaçları ve tahriş riski. C vitaminini sabaha, retinoidi akşama al."),
    ("vitc", "aha", "medium", "C Vitamini + AHA", "İki asidik ürün üst üste tahriş ve C vitamini kaybı yaratabilir. C vitamini sabah, AHA akşam."),
    ("vitc", "bha", "medium", "C Vitamini + BHA", "Asit yükü artar, hassasiyet riski oluşur. Farklı rutinlere ayır."),
    ("vitc", "bp", "medium", "C Vitamini + Benzoil Peroksit", "Benzoil peroksit C vitaminini oksitleyerek etkisini azaltır."),
    ("vitc", "copper", "medium", "C Vitamini + Bakır Peptit", "C vitamini bakır peptitlerin yapısını bozabilir. Ayrı rutinlerde kullan."),
    ("aha", "bha", "low", "AHA + BHA", "Çift eksfoliyasyon aşırı soyulmaya yol açabilir. Hassas ciltte dönüşümlü kullan."),
    ("aha", "copper", "low", "AHA + Bakır Peptit", "Düşük pH peptitlerin etkinliğini azaltabilir."),
    ("bp", "aha", "low", "Benzoil Peroksit + AHA", "Kuruluk ve tahriş birikebilir, nemlendiriciyi ihmal etme."),
    ("niacinamide", "vitc", "info", "Niasinamid + C Vitamini", "Modern formüllerde birlikte kullanılabilir. Kızarıklık olursa ayır."),
]

SEVERITY_PENALTY = {"high": 30, "medium": 15, "low": 5, "info": 0}
ING_BOUNDARY = r"[^a-zçğıöşü0-9]"
ING_PATTERNS: Dict[str, List[re.Pattern]] = {
    kod: [re.compile(rf"(^|{ING_BOUNDARY}){re.escape(kw)}($|{ING_BOUNDARY})") for kw in kws]
    for kod, _, _, _, kws in INGREDIENT_SEED
}


def detect_ingredient_codes(text: str) -> List[str]:
    norm = " " + str(text or "").replace("İ", "i").replace("I", "ı").lower() + " "
    return [kod for kod, patterns in ING_PATTERNS.items() if any(p.search(norm) for p in patterns)]


def norm_username(name: str) -> str:
    cleaned = name.strip().replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
    return unicodedata.normalize("NFC", cleaned)


def seed_reference_data() -> None:
    db = SessionLocal()
    try:
        if not db.query(IngredientDB).first():
            ing_map: Dict[str, IngredientDB] = {}
            for kod, ad, hazard, desc, _ in INGREDIENT_SEED:
                row = IngredientDB(kod=kod, ad=ad, hazard_level=hazard, aciklama=desc)
                db.add(row)
                ing_map[kod] = row
            db.flush()

            for a_kod, b_kod, sev, title, msg in CONFLICT_SEED:
                db.add(
                    ConflictRuleDB(
                        ingredient_a_id=ing_map[a_kod].ingredient_id,
                        ingredient_b_id=ing_map[b_kod].ingredient_id,
                        severity=sev,
                        title=title,
                        message=msg,
                    )
                )
            db.commit()
            logger.info("Etken madde sözlüğü (%d) ve çakışma kuralları (%d) oluşturuldu.", len(INGREDIENT_SEED), len(CONFLICT_SEED))
    finally:
        db.close()


seed_reference_data()

# --- 4. ŞİFRELEME (PBKDF2-SHA256) VE JWT (HS256) ---
PBKDF2_ITERATIONS = 100_000
JWT_SECRET = os.getenv("JWT_SECRET", "glowcare-pro-jwt-secret-2026-prod")
JWT_EXPIRE_SECONDS = int(os.getenv("JWT_EXPIRE_SECONDS", "43200"))  # 12 saat
security = HTTPBearer(auto_error=False)


def hash_password(plain: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        plain.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return f"pbkdf2_sha256${salt}${dk}"


def verify_password(plain: str, stored: str) -> bool:
    parts = (stored or "").split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        plain.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return hmac.compare_digest(dk, expected_hex)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    padding = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + padding)


def create_access_token(user_id: int, username: str) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "uid": user_id,
        "sub": username,
        "iat": now,
        "exp": now + JWT_EXPIRE_SECONDS,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def decode_access_token(token: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Geçersiz token")
    header_b64, payload_b64, sig_b64 = parts
    header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
    if header.get("alg") != "HS256":
        raise ValueError("Desteklenmeyen algoritma")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(_b64url_decode(sig_b64), expected_sig):
        raise ValueError("Token imzası geçersiz")
    payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    if int(payload.get("exp", 0)) <= int(time.time()):
        raise ValueError("Token süresi dolmuş")
    return payload


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: Session = Depends(get_db),
) -> UserDB:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Kimlik doğrulama gerekli.")
    try:
        payload = decode_access_token(credentials.credentials)
    except Exception:
        raise HTTPException(status_code=401, detail="Geçersiz veya süresi dolmuş oturum.")
    user = db.query(UserDB).filter(UserDB.user_id == payload.get("uid")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Kullanıcı oturumu artık geçerli değil.")
    return user


# --- 5. PYDANTIC v2 ŞEMALARI ---
class InitialScanSchema(BaseModel):
    hydration: Optional[int] = Field(70, ge=0, le=100)
    sebum: Optional[int] = Field(55, ge=0, le=100)
    redness: Optional[int] = Field(22, ge=0, le=100)
    texture: Optional[int] = Field(78, ge=0, le=100)


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=50)
    password: str = Field(..., min_length=4, max_length=128)
    skinType: str = Field("Karma", min_length=2, max_length=50)
    goal: str = Field("Leke & Aydınlatma", min_length=2, max_length=100)
    email: Optional[str] = Field(None, max_length=120)
    yas: Optional[int] = Field(None, ge=10, le=110)
    initialScan: Optional[InitialScanSchema] = None


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=128)


class ProfileUpdateRequest(BaseModel):
    skinType: str = Field(..., min_length=2, max_length=50)
    goal: str = Field(..., min_length=2, max_length=100)
    email: Optional[str] = Field(None, max_length=120)
    yas: Optional[int] = Field(None, ge=10, le=110)
    oldPassword: Optional[str] = Field(None, max_length=128)
    newPassword: Optional[str] = Field(None, min_length=4, max_length=128)


class StateSyncPayload(BaseModel):
    state: Dict[str, Any]
    updated_at_ms: Optional[int] = Field(0, ge=0)
    force: bool = False


class ConflictAnalyzeRequest(BaseModel):
    ingredients: List[str] = Field(default_factory=list, max_length=30)
    product_names: List[str] = Field(default_factory=list, max_length=30)


class SkinLogCreateRequest(BaseModel):
    tarih: str = Field(..., min_length=4, max_length=30)
    kizariklik_skor: int = Field(..., ge=0, le=100)
    akne_skor: int = Field(..., ge=0, le=100)
    nem_skor: int = Field(..., ge=0, le=100)
    doku_skor: Optional[int] = Field(None, ge=0, le=100)
    tespit_cilt_tipi: Optional[str] = Field(None, max_length=50)


# --- 6. FASTAPI KURULUMU, RATE LIMITING, LOGLAMA VE CORS ---
app = FastAPI(title="GlowCare Pro API", version="2.0.0")

LOGIN_RATE_LIMIT = int(os.getenv("LOGIN_RATE_LIMIT", "15"))
GLOBAL_RATE_LIMIT = int(os.getenv("GLOBAL_RATE_LIMIT", "120"))
_rate_buckets: dict[tuple[str, str], deque] = defaultdict(deque)
_rate_lock = threading.Lock()


@app.middleware("http")
async def rate_limit_and_logging_middleware(request: Request, call_next):
    start_time = time.perf_counter()
    forwarded = request.headers.get("x-forwarded-for", "")
    client_ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )
    path = request.url.path

    if request.method != "OPTIONS" and path.startswith("/api/") and path != "/api/durum":
        bucket = "auth" if path.startswith("/api/auth/") else "global"
        limit = LOGIN_RATE_LIMIT if bucket == "auth" else GLOBAL_RATE_LIMIT
        now = time.monotonic()
        with _rate_lock:
            q = _rate_buckets[(client_ip, bucket)]
            while q and q[0] <= now - 60.0:
                q.popleft()
            if len(q) >= limit:
                logger.warning("Rate limit aşıldı: ip=%s path=%s", client_ip, path)
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Çok fazla istek gönderildi. Lütfen kısa süre sonra tekrar deneyin."},
                    headers={"Retry-After": "60"},
                )
            q.append(now)

    response = await call_next(request)
    duration_ms = (time.perf_counter() - start_time) * 1000.0
    logger.info("%s %s -> %d (%.1f ms) ip=%s", request.method, path, response.status_code, duration_ms, client_ip)
    return response


allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "*").strip()
allowed_origins = (
    ["*"]
    if allowed_origins_env == "*"
    else [o.strip() for o in allowed_origins_env.split(",") if o.strip()]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=(allowed_origins != ["*"]),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Beklenmeyen sunucu hatası: %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Sunucu içi beklenmeyen bir hata oluştu."},
    )


# --- YARDIMCI İŞLEMLER ---
def _add_months(d: date, months: int) -> date:
    month_idx = d.month - 1 + months
    year = d.year + month_idx // 12
    month = month_idx % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _compute_pao_meta(opened_at: Optional[str], pao_ay: int, skt: Optional[str]) -> Dict[str, Any]:
    expiry_date: Optional[date] = None
    if skt:
        try:
            expiry_date = date.fromisoformat(skt[:10])
        except ValueError:
            expiry_date = None
    if expiry_date is None and opened_at:
        try:
            expiry_date = _add_months(date.fromisoformat(opened_at[:10]), max(1, int(pao_ay or 12)))
        except ValueError:
            expiry_date = None
    if expiry_date is None:
        return {"son_kullanim_tarihi": None, "kalan_gun": None, "skt_uyari": False}
    remaining = (expiry_date - date.today()).days
    return {
        "son_kullanim_tarihi": expiry_date.isoformat(),
        "kalan_gun": remaining,
        "skt_uyari": remaining <= 30,
    }


def _sync_relational_tables(db: Session, user_id: int, state: Dict[str, Any]) -> None:
    ing_by_kod = {row.kod: row.ingredient_id for row in db.query(IngredientDB).all()}

    # 1. Rutinler senkronizasyonu
    db.query(RoutineDB).filter(RoutineDB.user_id == user_id).delete(synchronize_session=False)
    for t in state.get("tasks", []) or []:
        if not isinstance(t, dict):
            continue
        db.add(
            RoutineDB(
                user_id=user_id,
                client_task_id=str(t.get("id", ""))[:64] or None,
                rutin_adi="Akşam" if t.get("time") == "aksam" else "Sabah",
                adim_adi=str(t.get("name", "Adım"))[:120],
                aktif_durum=True,
                every_n_days=max(1, min(30, int(t.get("everyNDays") or 1))),
                wait_mins=max(0, min(120, int(t.get("waitMins") or 0))),
            )
        )

    # 2. Ürünler ve M:N product_ingredients senkronizasyonu
    existing_prod_ids = [
        p.product_id for p in db.query(ProductDB.product_id).filter(ProductDB.user_id == user_id).all()
    ]
    if existing_prod_ids:
        db.query(ProductIngredientDB).filter(ProductIngredientDB.product_id.in_(existing_prod_ids)).delete(
            synchronize_session=False
        )
    db.query(ProductDB).filter(ProductDB.user_id == user_id).delete(synchronize_session=False)
    db.flush()

    for p in state.get("shelf", []) or []:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name", "Ürün"))[:120]
        prod = ProductDB(
            user_id=user_id,
            client_item_id=str(p.get("id", ""))[:64] or None,
            urun_adi=name,
            marka=str(p.get("marka", ""))[:80],
            kategori=str(p.get("kategori", "Bakım"))[:60],
            opened_at=str(p.get("openedAt") or "")[:20] or None,
            pao_ay=max(1, min(60, int(p.get("paoMonths") or 12))),
            skt=str(p.get("skt") or "")[:20] or None,
        )
        db.add(prod)
        db.flush()
        for kod in detect_ingredient_codes(name):
            ing_id = ing_by_kod.get(kod)
            if ing_id:
                db.add(ProductIngredientDB(product_id=prod.product_id, ingredient_id=ing_id))

    # 3. Cilt tarama geçmişini skin_logs ile eşleştir (mevcut manuel kayıtları koru)
    existing_dates = {
        row.tarih for row in db.query(SkinLogDB.tarih).filter(SkinLogDB.user_id == user_id).all()
    }
    for scan in state.get("scans", []) or []:
        if not isinstance(scan, dict):
            continue
        tarih_val = str(scan.get("date") or scan.get("tarih") or "").strip()[:30]
        if not tarih_val or tarih_val in existing_dates:
            continue
        metrics = scan.get("metrics") if isinstance(scan.get("metrics"), dict) else scan
        db.add(
            SkinLogDB(
                user_id=user_id,
                tarih=tarih_val,
                kizariklik_skor=max(0, min(100, int(metrics.get("redness", 20)))),
                akne_skor=max(0, min(100, int(metrics.get("sebum", 20)))),
                nem_skor=max(0, min(100, int(metrics.get("hydration", 70)))),
                doku_skor=max(0, min(100, int(metrics.get("texture", 75)))) if metrics.get("texture") is not None else None,
                tespit_cilt_tipi=str(scan.get("skinType") or "")[:50] or None,
            )
        )
        existing_dates.add(tarih_val)


def _user_public_dict(user: UserDB) -> Dict[str, Any]:
    return {
        "user_id": user.user_id,
        "username": user.username,
        "ad_soyad": user.ad_soyad,
        "email": user.email,
        "skinType": user.cilt_tipi,
        "goal": user.hedef,
        "yas": user.yas,
    }


# --- 7. API UÇ NOKTALARI (14 ENDPOINT) ---

@app.get("/api/durum")
def api_status():
    return {
        "durum": "online",
        "proje": "GlowCare Pro",
        "versiyon": "2.0.0 (Cloud & DB Ready)",
    }


@app.post("/api/auth/register")
def register(veri: RegisterRequest, db: Session = Depends(get_db)):
    uname = veri.username.strip()
    uname_norm = norm_username(uname)
    if len(uname_norm) < 2:
        raise HTTPException(status_code=422, detail="Geçerli bir kullanıcı adı giriniz.")

    if db.query(UserDB).filter(UserDB.username_norm == uname_norm).first():
        raise HTTPException(status_code=409, detail="Bu kullanıcı adı zaten alınmış.")

    user = UserDB(
        username=uname,
        username_norm=uname_norm,
        ad_soyad=uname,
        email=(veri.email or "").strip() or None,
        sifre_hash=hash_password(veri.password),
        cilt_tipi=veri.skinType.strip(),
        hedef=veri.goal.strip(),
        yas=veri.yas,
    )
    db.add(user)
    db.flush()

    if veri.initialScan is not None:
        db.add(
            SkinLogDB(
                user_id=user.user_id,
                tarih=date.today().isoformat(),
                kizariklik_skor=veri.initialScan.redness if veri.initialScan.redness is not None else 22,
                akne_skor=veri.initialScan.sebum if veri.initialScan.sebum is not None else 55,
                nem_skor=veri.initialScan.hydration if veri.initialScan.hydration is not None else 70,
                doku_skor=veri.initialScan.texture,
                tespit_cilt_tipi=veri.skinType.strip(),
            )
        )

    db.commit()
    db.refresh(user)
    token = create_access_token(user.user_id, user.username)
    logger.info("Yeni kullanıcı kaydı: user=%s cilt_tipi=%s", user.username, user.cilt_tipi)
    return {
        "mesaj": "Kayıt başarılı.",
        "access_token": token,
        "token_type": "bearer",
        "user": _user_public_dict(user),
    }


@app.post("/api/auth/login")
def login(veri: LoginRequest, db: Session = Depends(get_db)):
    uname_norm = norm_username(veri.username)
    user = db.query(UserDB).filter(UserDB.username_norm == uname_norm).first()
    if not user or not verify_password(veri.password, user.sifre_hash):
        logger.warning("Başarısız giriş denemesi: username=%s", veri.username.strip())
        raise HTTPException(status_code=401, detail="Hesap bulunamadı veya şifre hatalı.")

    token = create_access_token(user.user_id, user.username)
    logger.info("Başarılı giriş: user=%s", user.username)
    return {
        "mesaj": "Giriş başarılı.",
        "access_token": token,
        "token_type": "bearer",
        "user": _user_public_dict(user),
    }


@app.get("/api/profile")
def get_profile(user: UserDB = Depends(get_current_user), db: Session = Depends(get_db)):
    return {
        **_user_public_dict(user),
        "counts": {
            "routines": db.query(RoutineDB).filter(RoutineDB.user_id == user.user_id).count(),
            "products": db.query(ProductDB).filter(ProductDB.user_id == user.user_id).count(),
            "skin_logs": db.query(SkinLogDB).filter(SkinLogDB.user_id == user.user_id).count(),
        },
    }


@app.put("/api/profile")
def update_profile(
    veri: ProfileUpdateRequest,
    user: UserDB = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if veri.newPassword is not None:
        if not veri.oldPassword or not verify_password(veri.oldPassword, user.sifre_hash):
            raise HTTPException(status_code=400, detail="Mevcut şifre hatalı.")
        user.sifre_hash = hash_password(veri.newPassword)

    user.cilt_tipi = veri.skinType.strip()
    user.hedef = veri.goal.strip()
    if veri.email is not None:
        user.email = veri.email.strip() or None
    if veri.yas is not None:
        user.yas = veri.yas

    db.commit()
    db.refresh(user)
    logger.info("Profil güncellendi: user=%s", user.username)
    return {"mesaj": "Profil güncellendi.", "user": _user_public_dict(user)}


@app.delete("/api/account")
def delete_account(user: UserDB = Depends(get_current_user), db: Session = Depends(get_db)):
    uid = user.user_id
    uname = user.username
    prod_ids = [p.product_id for p in db.query(ProductDB.product_id).filter(ProductDB.user_id == uid).all()]
    if prod_ids:
        db.query(ProductIngredientDB).filter(ProductIngredientDB.product_id.in_(prod_ids)).delete(
            synchronize_session=False
        )
    db.query(ProductDB).filter(ProductDB.user_id == uid).delete(synchronize_session=False)
    db.query(RoutineDB).filter(RoutineDB.user_id == uid).delete(synchronize_session=False)
    db.query(SkinLogDB).filter(SkinLogDB.user_id == uid).delete(synchronize_session=False)
    db.query(UserStateDB).filter(UserStateDB.user_id == uid).delete(synchronize_session=False)
    db.query(UserDB).filter(UserDB.user_id == uid).delete(synchronize_session=False)
    db.commit()
    logger.info("Kullanıcı hesabı silindi: user=%s", uname)
    return {"mesaj": "Hesap ve tüm veriler kalıcı olarak silindi."}


@app.get("/api/state")
def get_state(user: UserDB = Depends(get_current_user), db: Session = Depends(get_db)):
    st = db.query(UserStateDB).filter(UserStateDB.user_id == user.user_id).first()
    parsed_state = None
    if st and st.state_json:
        try:
            parsed_state = json.loads(st.state_json)
        except Exception:
            parsed_state = None
    return {
        "state": parsed_state,
        "updated_at_ms": st.updated_at_ms if st else 0,
        "counts": {
            "routines": db.query(RoutineDB).filter(RoutineDB.user_id == user.user_id).count(),
            "products": db.query(ProductDB).filter(ProductDB.user_id == user.user_id).count(),
            "skin_logs": db.query(SkinLogDB).filter(SkinLogDB.user_id == user.user_id).count(),
        },
    }


@app.put("/api/state")
def sync_state(
    payload: StateSyncPayload,
    user: UserDB = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    existing = db.query(UserStateDB).filter(UserStateDB.user_id == user.user_id).first()
    incoming_ts = int(payload.updated_at_ms or 0)

    if (
        existing
        and not payload.force
        and incoming_ts > 0
        and existing.updated_at_ms > incoming_ts
    ):
        return JSONResponse(
            status_code=409,
            content={
                "detail": "Sunucuda daha güncel bir veri sürümü bulunuyor.",
                "server_state": json.loads(existing.state_json),
                "updated_at_ms": existing.updated_at_ms,
            },
        )

    effective_ts = incoming_ts if incoming_ts > 0 else int(time.time() * 1000)
    serialized = json.dumps(payload.state, ensure_ascii=False)
    if existing:
        existing.state_json = serialized
        existing.updated_at_ms = effective_ts
    else:
        db.add(UserStateDB(user_id=user.user_id, state_json=serialized, updated_at_ms=effective_ts))

    _sync_relational_tables(db, user.user_id, payload.state)
    db.commit()
    return {
        "mesaj": "Durum senkronize edildi.",
        "updated_at_ms": effective_ts,
        "counts": {
            "routines": db.query(RoutineDB).filter(RoutineDB.user_id == user.user_id).count(),
            "products": db.query(ProductDB).filter(ProductDB.user_id == user.user_id).count(),
            "skin_logs": db.query(SkinLogDB).filter(SkinLogDB.user_id == user.user_id).count(),
        },
    }


@app.get("/api/ingredients")
def list_ingredients(db: Session = Depends(get_db)):
    rows = db.query(IngredientDB).order_by(IngredientDB.ingredient_id.asc()).all()
    return [
        {
            "ingredient_id": r.ingredient_id,
            "kod": r.kod,
            "ad": r.ad,
            "hazard_level": r.hazard_level,
            "aciklama": r.aciklama,
        }
        for r in rows
    ]


@app.post("/api/conflicts/analyze")
def analyze_conflicts(req_body: ConflictAnalyzeRequest, db: Session = Depends(get_db)):
    all_ings = db.query(IngredientDB).all()
    by_kod = {i.kod: i for i in all_ings}
    by_id = {i.ingredient_id: i for i in all_ings}

    detected_kods = set()
    for kod in req_body.ingredients:
        k = kod.strip().lower()
        if k in by_kod:
            detected_kods.add(k)
    for name in req_body.product_names:
        for k in detect_ingredient_codes(name):
            detected_kods.add(k)

    detected_ids = {by_kod[k].ingredient_id for k in detected_kods}
    conflicts = []
    penalty = 0

    if len(detected_ids) >= 2:
        rules = db.query(ConflictRuleDB).all()
        for rule in rules:
            if rule.ingredient_a_id in detected_ids and rule.ingredient_b_id in detected_ids:
                penalty += SEVERITY_PENALTY.get(rule.severity, 0)
                conflicts.append(
                    {
                        "severity": rule.severity,
                        "title": rule.title,
                        "message": rule.message,
                        "ingredients": [
                            by_id[rule.ingredient_a_id].ad,
                            by_id[rule.ingredient_b_id].ad,
                        ],
                    }
                )

    uyum_skoru = max(0, 100 - penalty)
    return {
        "detected_ingredients": [
            {"kod": by_kod[k].kod, "ad": by_kod[k].ad, "hazard_level": by_kod[k].hazard_level}
            for k in sorted(detected_kods)
        ],
        "uyum_skoru": uyum_skoru,
        "conflicts": conflicts,
    }


@app.get("/api/routines")
def list_routines(user: UserDB = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(RoutineDB).filter(RoutineDB.user_id == user.user_id).order_by(RoutineDB.routine_id.asc()).all()
    return [
        {
            "routine_id": r.routine_id,
            "rutin_adi": r.rutin_adi,
            "adim_adi": r.adim_adi,
            "aktif_durum": r.aktif_durum,
            "every_n_days": r.every_n_days,
            "wait_mins": r.wait_mins,
        }
        for r in rows
    ]


@app.get("/api/products")
def list_products(user: UserDB = Depends(get_current_user), db: Session = Depends(get_db)):
    prods = db.query(ProductDB).filter(ProductDB.user_id == user.user_id).order_by(ProductDB.product_id.asc()).all()
    ing_by_id = {i.ingredient_id: i for i in db.query(IngredientDB).all()}
    result = []
    for p in prods:
        links = db.query(ProductIngredientDB).filter(ProductIngredientDB.product_id == p.product_id).all()
        pao_meta = _compute_pao_meta(p.opened_at, p.pao_ay, p.skt)
        result.append(
            {
                "product_id": p.product_id,
                "urun_adi": p.urun_adi,
                "marka": p.marka,
                "kategori": p.kategori,
                "opened_at": p.opened_at,
                "pao_ay": p.pao_ay,
                "skt": p.skt,
                **pao_meta,
                "ingredients": [
                    ing_by_id[l.ingredient_id].kod
                    for l in links
                    if l.ingredient_id in ing_by_id
                ],
            }
        )
    return result


@app.get("/api/skin-logs")
def list_skin_logs(user: UserDB = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(SkinLogDB).filter(SkinLogDB.user_id == user.user_id).order_by(SkinLogDB.log_id.desc()).all()
    return [
        {
            "log_id": r.log_id,
            "tarih": r.tarih,
            "kizariklik_skor": r.kizariklik_skor,
            "akne_skor": r.akne_skor,
            "nem_skor": r.nem_skor,
            "doku_skor": r.doku_skor,
            "tespit_cilt_tipi": r.tespit_cilt_tipi,
        }
        for r in rows
    ]


@app.post("/api/skin-logs")
def create_skin_log(
    veri: SkinLogCreateRequest,
    user: UserDB = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = SkinLogDB(
        user_id=user.user_id,
        tarih=veri.tarih.strip(),
        kizariklik_skor=veri.kizariklik_skor,
        akne_skor=veri.akne_skor,
        nem_skor=veri.nem_skor,
        doku_skor=veri.doku_skor,
        tespit_cilt_tipi=(veri.tespit_cilt_tipi or "").strip() or None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"mesaj": "Cilt günlüğü kaydedildi.", "log_id": row.log_id}


# --- 8. GÜVENLİ STATİK DOSYA SUNUMU (ALLOWLIST) ---
SAFE_STATIC_FILES = {
    "index.html",
    "login.html",
    "app.html",
    "qr.html",
    "manifest.json",
    "sw.js",
    "icon-192.png",
    "icon-512.png",
}


@app.get("/")
def home():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


@app.get("/qr", include_in_schema=False)
def qr_landing():
    """QR taraması sonrası YouTube video ve GitHub seçim sayfasını sunar."""
    return FileResponse(os.path.join(BASE_DIR, "qr.html"), media_type="text/html")


@app.get("/{filename}")
def serve_safe_static(filename: str):
    if filename not in SAFE_STATIC_FILES:
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    target = os.path.join(BASE_DIR, filename)
    if not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    return FileResponse(target)


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    logger.info("GlowCare Pro sunucusu başlatılıyor... Port: %d", port)
    uvicorn.run("main:app", host="0.0.0.0", port=port)
