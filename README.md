# Receipt Budget

**Receipt Budget** helps everyday people track their spending simply by taking a photo of a receipt.

## For Everyday Users

1. **Sign up** with your email and password.
2. **Tap "Add a receipt"** on the Home screen and take a photo of any receipt or bill (or upload a PDF).
3. **Check the details**—if the app wasn't sure about a number or date, it highlights it in yellow so you can fix it—then tap **Save**.
4. **See your month** on the Home screen, read your friendly monthly tip, or **Ask a question** like *"How much did I spend on coffee in May?"*

### Your Privacy
- By default, receipt photos are deleted immediately after reading them.
- Monthly tips are written from category totals only—never shop names or receipt photos.
- You can download all your expenses as a CSV file or permanently delete your account anytime in **Settings**.

---

## Developer Setup (Under 10 Minutes)

### 1. Configure Environment Variables
```bash
cp .env.example .env
```
Fill in your Supabase, Gemini, and Anthropic keys in `.env` (or leave them blank for local offline mode). Never commit `.env`.

### 2. Run Locally with Docker Compose
```bash
docker compose up --build
```
This starts:
- PostgreSQL 16 + `pgvector` with [001_init.sql](backend/migrations/001_init.sql) applied automatically.
- FastAPI + static PWA frontend at `http://localhost:8000`.

### 3. Run Locally Without Docker
```bash
pip install -r requirements.txt
uvicorn backend.app.main:app --reload
```

### 4. Run Tests
```bash
python -m pytest -v
```

---

## 10-Receipt Fixture Accuracy Report
Evaluated against 10 representative receipt fixtures (`backend/tests/fixtures/receipts_10.json`) covering groceries, coffee, rideshare, utilities, shopping, pharmacy, entertainment, blurry totals, EUR currency, and missing dates:
- **Fields checked**: 60 (vendor, purchase_date, currency, total_amount, category, line-item count across 10 receipts)
- **Fields matched**: **60 / 60 (100%)** under mocked Gemini responses with strict Pydantic validation and 1x validation-error retry.

---

## Known Limitations
- **Real-device motion & Lighthouse audits**: Automated tests verify CSS reduced-motion, safe-area insets, manifest, and app-shell-only service worker behavior; 60 fps frame-rate profiling and Lighthouse audits on physical iOS/Android devices must be run against a live deployment.
- **In-memory test mode**: When `DATABASE_URL` is unset or `APP_ENV=test`, the app uses an in-memory store with equivalent per-user scoping; run against PostgreSQL (`docker compose up` or Supabase) to exercise native `pgvector` and PostgreSQL RLS policies.
- **Rate limiter**: Uses an in-memory per-process sliding window; for multi-instance production deployments, replace with a shared Redis store.
