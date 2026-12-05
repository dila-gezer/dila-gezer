# GlowCare Pro — Akıllı Cilt Bakım Takip, Yüz Analizi ve Tavsiye Sistemi

Tokat Gaziosmanpaşa Üniversitesi — Bilgisayar Teknolojileri Bölümü **Mesleki Çözümleme (BP207)** dersi kapsamında geliştirilmiş; etken madde çakışma analizi, PAO raf ömrü takibi, kamera destekli cilt analizi ve canlı UV endeksi uyarıları sunan bulut senkronizasyonlu cilt bakım asistanıdır.

- **Geliştirici:** Dila Gezer (`254309045`)
- **GitHub Deposu:** `https://github.com/dila-gezer/dila-gezer`

---

## Temel Özellikler

- **Kamera Destekli Yüz & Cilt Taraması:** Kayıt sırasında ve uygulama içinde ön kamera veya fotoğraf yükleme ile cilt tipi (Kuru, Yağlı, Karma, Hassasiyet) ve nem/sebum/kızarıklık/doku skorları analizi.
- **Akıllı Etken Madde Çakışma Motoru:** Retinoid, C Vitamini, AHA, BHA, Benzoil Peroksit, Niasinamid, Bakır Peptit vb. 14 etken madde ve 12 dermatolojik çakışma kuralı ile rutin uyum skoru (`0–100`) hesaplama.
- **PAO (Kapak Açılış) & SKT Takibi:** Ürünlerin açılış tarihine göre son kullanma tarihi hesaplama ve 30 gün kala otomatik `SKT Uyarısı`.
- **Canlı UV İndeksi & Güneş Kremi Sayacı:** Konum bazlı Open-Meteo UV endeksi takibi ve yenileme hatırlatıcıları.
- **Offline-First PWA & Android APK Uyumu:** Ağ varken arka plan veritabanıyla eşzamanlı çalışan, çevrimdışı/APK ortamında `localStorage` + `Service Worker v3` önbelleklemesiyle kesintisiz devam eden mimari.

---

## Arka Plan (Backend) Mimarisi ve Güvenlik

- **Çatı & ORM:** Python, **FastAPI**, **SQLAlchemy**, **Pydantic v2**, **Uvicorn**.
- **Veritabanı Taşınabilirliği:** Varsayılan olarak `SQLite` (`glowcare_pro.db`, `PRAGMA foreign_keys=ON`), `DATABASE_URL` ortam değişkeni tanımlandığında ise `PostgreSQL` (`pool_pre_ping=True`) destekler.
- **Güvenlik Önlemleri:**
  - **PBKDF2-HMAC-SHA256** (100.000 iterasyon + 16 bayt rastgele tuz) parola hashleme.
  - Sunucu taraflı **HS256 JWT (`Authorization: Bearer <token>`)** oturum doğrulaması.
  - **Statik Dosya İzin Listesi (`SAFE_STATIC_FILES`):** `main.py`, `.db`, `.gitignore` gibi sunucu/konfigürasyon dosyalarının HTTP üzerinden indirilmesini engelleyen allowlist (`404`).
  - **Eşzamanlılık Koruması:** `updated_at_ms` kontrolü ile eski istemci verisinin güncel bulut verisini ezmesini (`409 Conflict`) önleyen kilit mekanizması.
  - Kayan pencereli IP bazlı **Rate Limiting** (`429 + Retry-After`), en dış katman **CORS**, global `ExceptionHandler` ve yapısal loglama (`logging`).

---

## Veritabanı Şeması (8 İlişkisel Tablo)

1. `users`: Kullanıcı profili, Türkçe normalize kullanıcı adı, PBKDF2 parola hash'i, cilt tipi ve hedef.
2. `ingredients`: 14 dermatolojik etken madde tanımı.
3. `conflict_rules`: 12 etken madde çakışma kuralı ve şiddet düzeyi.
4. `products`: Kullanıcının kozmetik rafı (`opened_at`, `pao_ay`, `skt`).
5. `product_ingredients`: Ürün–etken madde M:N ilişki ara tablosu.
6. `routines`: Sabah / Akşam bakım adımları (`every_n_days`, `wait_mins`).
7. `skin_logs`: Cilt analizi günlüğü (`kizariklik_skor`, `akne_skor`, `nem_skor`, `doku_skor`).
8. `user_states`: İstemci tam durum senkronizasyonu ve `updated_at_ms` zaman damgası.

---

## API Uç Noktaları (14 Endpoint)

| Metot | Uç Nokta | Yetki | Açıklama |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/durum` | Herkese Açık | Servis sağlık ve sürüm kontrolü |
| `POST` | `/api/auth/register` | Herkese Açık | Yeni kullanıcı kaydı, ilk tarama kaydı ve JWT üretimi |
| `POST` | `/api/auth/login` | Herkese Açık | Kimlik doğrulama ve HS256 JWT üretimi |
| `GET` | `/api/profile` | JWT (`Bearer`) | Kullanıcı profili ve kayıt sayıları |
| `PUT` | `/api/profile` | JWT (`Bearer`) | Cilt tipi/hedef ve şifre güncelleme |
| `DELETE` | `/api/account` | JWT (`Bearer`) | Hesabı ve tüm ilişkili verileri kalıcı silme |
| `GET` | `/api/state` | JWT (`Bearer`) | Kullanıcının güncel bulut durumunu getirme |
| `PUT` | `/api/state` | JWT (`Bearer`) | Durumu ve ilişkisel tabloları eşzamanlama (`409` korumalı) |
| `GET` | `/api/ingredients` | Herkese Açık | 14 etken madde referans listesi |
| `POST` | `/api/conflicts/analyze` | Herkese Açık | Etken madde çakışma ve uyum skoru (`0–100`) analizi |
| `GET` | `/api/routines` | JWT (`Bearer`) | İlişkisel sabah/akşam rutin adımları |
| `GET` | `/api/products` | JWT (`Bearer`) | Raf ürünleri ve hesaplanmış PAO / `skt_uyari` durumu |
| `GET` | `/api/skin-logs` | JWT (`Bearer`) | Cilt tarama geçmişi kayıtları |
| `POST` | `/api/skin-logs` | JWT (`Bearer`) | Yeni cilt günlüğü skoru ekleme |

---

## Klasör Yapısı

```text
glowcare_pro/
├── main.py              # FastAPI backend, 8 SQLAlchemy tablosu, JWT, PBKDF2, Rate Limiting
├── requirements.txt     # Python bağımlılıkları (fastapi, uvicorn, sqlalchemy)
├── .gitignore           # Geçici ve .db dosyaları için Git hariç tutma listesi
├── README.md            # Proje dokümantasyonu
├── index.html           # Karşılama ve özellik tanıtım sayfası
├── login.html           # Giriş / kayıt ve kamera destekli ön cilt taraması
├── app.html             # Ana panel (Rutin, Raf/PAO, Çakışma Analizi, UV, Profil)
├── manifest.json        # PWA yapılandırması
├── sw.js                # Offline-First Service Worker (v3, /api/ bypass)
├── icon-192.png         # PWA ikonu (192x192)
└── icon-512.png         # PWA ikonu (512x512)
```

---

## Yerel Kurulum ve Çalıştırma

```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Ardından tarayıcıdan `http://127.0.0.1:8000` (uygulama) veya `http://127.0.0.1:8000/docs` (Swagger API dokümantasyonu) adresine gidebilirsiniz.

### İsteğe Bağlı Ortam Değişkenleri

| Değişken | Varsayılan | Açıklama |
| :--- | :--- | :--- |
| `DATABASE_URL` | `sqlite:///./glowcare_pro.db` | PostgreSQL veya SQLite bağlantı adresi |
| `JWT_SECRET` | Yerleşik varsayılan anahtar | JWT imzalama gizli anahtarı |
| `JWT_EXPIRE_SECONDS` | `43200` | Token geçerlilik süresi (12 saat) |
| `ALLOWED_ORIGINS` | `*` | İzin verilen CORS kaynakları |
| `LOGIN_RATE_LIMIT` | `15` | IP başına dakikadaki maks. `/api/auth/*` isteği |
| `GLOBAL_RATE_LIMIT` | `120` | IP başına dakikadaki maks. genel `/api/*` isteği |
