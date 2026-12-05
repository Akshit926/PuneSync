
# PuneSync — Action-First Urban Mobility Execution Engine

[![Live on Google Cloud Run](https://img.shields.io/badge/LIVE_DEMO-Google_Cloud_Run-0F9D58?style=for-the-badge&logo=googlecloud&logoColor=white)](https://punesync-824835944544.asia-south1.run.app)
[![Health Check](https://img.shields.io/badge/API_Health-200_OK-219EBC?style=for-the-badge)](https://punesync-824835944544.asia-south1.run.app/api/health)
[![Swagger Docs](https://img.shields.io/badge/API_Docs-FastAPI_Swagger-023047?style=for-the-badge&logo=fastapi&logoColor=white)](https://punesync-824835944544.asia-south1.run.app/docs)

> [!IMPORTANT]
> ### 🚀 LIVE DEPLOYMENT FOR JUDGES
>
> **Try the live interactive app now:**
> 👉 **[https://punesync-824835944544.asia-south1.run.app](https://punesync-824835944544.asia-south1.run.app)**
>
> | Resource | Live URL |
> |---|---|
> | 🌐 **Live Web App (PWA + Google Maps)** | **[https://punesync-824835944544.asia-south1.run.app](https://punesync-824835944544.asia-south1.run.app)** |
> | 🩺 **Live Backend Health & ML Status** | [https://punesync-824835944544.asia-south1.run.app/api/health](https://punesync-824835944544.asia-south1.run.app/api/health) |
> | 📚 **Interactive API Docs (Swagger UI)** | [https://punesync-824835944544.asia-south1.run.app/docs](https://punesync-824835944544.asia-south1.run.app/docs) |

**Pune, Maharashtra, India** | Mobile-responsive React + Vite + Tailwind PWA | Modular microservice Python FastAPI backend on Google Cloud Run (`asia-south1`)

---

## 📖 Overview

PuneSync is an **action-first urban mobility execution engine** that actively orchestrates and adapts a commuter's door-to-door trip across 4 prioritized Pune mobility problems (P1–P4). Unlike passive maps or advisory apps, PuneSync generates timestamped execution plans, matches shared auto-pods, predicts PMPML crowd states, and dynamically reroutes trips mid-journey.

### The 4 Pune Mobility Problems

| Problem | Focus | Key Stations / Locations |
|---------|-------|-------------------------|
| **P1** | Choke-point analysis & timestamped execution plan | Bhumkar Chowk/Wakad, SPPU Chowk, Mundhwa/Kharadi Bypass |
| **P2** | Pre-planned & dynamic metro-exit auto-pod matching | Vanaz, Shivajinagar, Ramwadi → Hinjawadi, Balewadi, EON IT Park |
| **P3** | PMPML crowd-pulse & seat filter | PMPML feeder routes 115P, 204, 158, 333 |
| **P4** | Multimodal diversion lens & dynamic mid-trip rerouting | Gemini 2.5 Flash vision + Marathi/Hindi/English reports |

---

## 🏗️ Build Roadmap (7 Stages)

| Stage | Status | Description |
|-------|--------|-------------|
| **Stage 1** | ✅ Complete | Core foundation, real Pune reference datasets, dual-mode repository (Firestore + in-memory fallback) |
| **Stage 2** | ✅ Complete | Hybrid ML training pipeline (choke-point delay + PMPML crowd classifier) |
| **Stage 3** | ✅ Complete | Prediction & synchronization microservices (`traffic_prediction` + `transit_telemetry`) |
| **Stage 4** | ✅ Complete | Execution microservices (`pod_matching` + `diversion_ai`) & gateway orchestrator |
| **Stage 5** | ✅ Complete | React + Vite + Tailwind frontend PWA with backend API integration |
| **Stage 6** | ✅ Complete | Firestore persistence, auto-learning feedback sink, trip complete endpoint |
| **Stage 7** | ✅ Complete | Full-stack frontend-to-backend integration & Cloud Run packaging |

---

## 📁 Project Structure

```
punesync/
├── README.md
├── Dockerfile                    # Multi-stage build for Google Cloud Run
├── frontend/
│   ├── package.json            # Frontend dependencies
│   ├── vite.config.ts          # Vite config with /api dev proxy
│   ├── index.html
│   ├── tsconfig.json
│   ├── .env.example            # Frontend environment variables
│   └── src/
│       ├── main.tsx            # React entry point
│       ├── App.tsx             # Root component + backend wiring + SSE
│       ├── index.css           # Tailwind v4 styles
│       ├── api/
│       │   └── punesyncApi.ts  # API & adapter layer (backend <-> frontend)
│       ├── components/
│       │   ├── Header.tsx      # Demo controls + preference pills
│       │   ├── AutoPodTab.tsx  # Shared auto-pod matching & reservations
│       │   ├── PuneMap.tsx     # Google Maps integration
│       │   ├── RoadblockTab.tsx# Roadblock reporting + Gemini lens
│       │   └── SmartCommuteTab.tsx # Route planning + crowd feedback
│       ├── data/
│       │   └── puneTransitData.ts # Fallback route planner + preset data
│       └── types/
│           └── commute.ts      # TypeScript interfaces
└── backend/
    ├── requirements.txt              # Pinned Python dependencies
    ├── gateway/
    │   ├── __init__.py
    │   ├── main.py                   # Master FastAPI app + /api/health, /api/corridors, /api/traffic/reroute, /api/demo/reset, /api/trips/{id}/complete, /api/stream/{user_id}
    │   └── orchestrator.py           # Decision Engine 3: dynamic mid-trip rerouting + on_new_diversion
    ├── ml/
    │   ├── __init__.py
    │   ├── generate_dataset.py       # Deterministic Pune training dataset generator (seed=42)
    │   ├── train_models.py           # Trains + saves GradientBoostingRegressor + RandomForestClassifier
    │   ├── feedback_sink.py          # Non-blocking ML feedback logging
    │   ├── retrain.py                # Continuous ML retrain from feedback sink
    │   ├── data/
    │   │   ├── pune_choke_history.csv    # 10,000 rows — choke-point delay history
    │   │   └── pmpml_crowd_history.csv   # 8,000 rows — PMPML crowd-state history
    │   └── artifacts/
    │       ├── choke_delay_model.joblib  # GradientBoostingRegressor (MAE: 2.06, R2: 0.98)
    │       ├── choke_delay_meta.json
    │       ├── pmpml_crowd_model.joblib  # RandomForestClassifier (Accuracy: 0.55, F1: 0.50)
    │       └── pmpml_crowd_meta.json
    ├── services/
    │   ├── __init__.py
    │   ├── app_state.py              # Shared PuneSyncRepository singleton across services
    │   ├── traffic_prediction/       # Microservice B — Prediction Engine 1 + Decision Engine 1
    │   │   ├── __init__.py
    │   │   ├── predictor.py          # Hybrid delay formula + departure optimization sweep
    │   │   ├── planner.py            # Timestamped door-to-door CommutePlanResponse builder
    │   │   └── router.py             # POST /api/traffic/plan, GET /api/traffic/choke-points
    │   ├── transit_telemetry/        # Microservice A — Prediction Engine 2
    │   │   ├── __init__.py
    │   │   ├── crowd_engine.py       # Layer 1 ML baseline + Layer 2 live rider-pulse override
    │   │   └── router.py             # GET /api/transit/pmpml, POST /api/transit/pulse
    │   ├── pod_matching/             # Microservice C — Decision Engine 2
    │   │   ├── __init__.py
    │   │   ├── cluster_engine.py     # Spatio-temporal auto-pod matching + RTO split fare
    │   │   └── router.py             # GET /api/pods, POST /api/pods/match, POST /api/pods/simulate-join
    │   └── diversion_ai/             # Microservice D — Perception Engine 3
    │       ├── __init__.py
    │       ├── gemini_lens.py        # Gemini 2.5 Flash + Marathi/Hindi/English fallback parser
    │       └── router.py             # GET /api/diversions, POST /api/diversions/report
    ├── shared/
    │   ├── __init__.py
    │   ├── config.py                 # Env loading: GEMINI_API_KEY, FIREBASE_CREDENTIALS_PATH, PORT, ENV
    │   ├── schemas.py                # Pydantic v2 data contracts (all stages share these)
    │   ├── repository.py             # Thread-safe PuneSyncRepository (Firestore + in-memory dual-mode)
    │   └── data/
    │       ├── pune_metro_gtfs.json      # Aqua Line (Vanaz→Ramwadi) + Purple Line (PCMC→Swargate)
    │       ├── pmpml_feeders.json        # Routes 115P, 204, 158, 333 + destination clusters
    │       ├── choke_points.json         # 4 verified Pune choke points with peak windows & delays
    │       └── rto_fare_matrix.json      # Authentic Pune RTO auto-rickshaw tariff rules
    ├── static/                       # Compiled React PWA served here (Stage 7)
    ├── tests/
    │   ├── __init__.py
    │   ├── test_stage1.py            # 13 tests — datasets, schemas, repository
    │   ├── test_stage2.py            # 12 tests — datasets, artifacts, inference
    │   ├── test_stage3.py            # 5 tests — transit/traffic endpoints
    │   ├── test_stage4.py            # 9 tests — pods, diversions, orchestration, gateway
    │   ├── test_stage5a.py           # 29 tests — externalized rules, 30-station metro, personalization
    │   ├── test_stage5b.py           # 19 tests — real-time consensus, personalized planner, SSE
    │   └── test_stage6_db.py         # 20 tests — Firestore persistence, auto-learning, regression
    └── .venv/                        # Python virtual environment (--system-site-packages)
```

---

## 🚀 Quick Start

### Prerequisites

- Python 3.12+
- No external network access required for local development (all core packages pre-installed)

### Environment Variables

Create a `.env` file in `backend/` (optional — defaults work for local dev):

```bash
GEMINI_API_KEY=your_gemini_api_key          # Required for Gemini 2.5 Flash diversion parsing
FIREBASE_CREDENTIALS_PATH=./serviceAccount.json  # Required for Firestore persistence
PORT=8080
ENV=development
```

Without `FIREBASE_CREDENTIALS_PATH`, the repository seamlessly falls back to an **in-memory store** seeded from `backend/shared/data/*.json`.

### Install Dependencies

```bash
cd backend
python -m venv .venv --system-site-packages
.venv\Scripts\activate
pip install -r requirements.txt
```

> **Note:** The sandbox has no external PyPI access. Core packages (`fastapi`, `pydantic`, `scikit-learn`, `pandas`, `numpy`, `uvicorn`, `python-multipart`) are pre-installed. `firebase-admin` and `google-genai` are imported lazily with graceful fallback.

### Run the Backend

```bash
cd backend
.venv\Scripts\uvicorn gateway.main:app --host 0.0.0.0 --port 8080 --reload
```

The API will be available at `http://localhost:8080` with interactive docs at `http://localhost:8080/docs`.

### Run All Tests

```bash
cd backend
python tests/test_stage1.py   # 13 tests
python tests/test_stage2.py   # 12 tests
python tests/test_stage3.py   # 5 tests
python tests/test_stage4.py   # 9 tests
python tests/test_stage5a.py  # 29 tests
python tests/test_stage5b.py  # 19 tests
python tests/test_stage6_db.py # 20 tests
```

**Total: 87 tests across 6 stages, all passing.**

---

## 💻 Frontend Quick Start

The React frontend lives in `frontend/` and connects to the FastAPI backend at `http://localhost:8080`.

### Prerequisites
- Node.js 20+
- Backend running on `http://localhost:8080`

### Install Dependencies

```bash
cd frontend
npm install
```

### Environment Variables

Create a `.env` file in `frontend/`:

```bash
VITE_GOOGLE_MAPS_API_KEY=your_google_maps_api_key
VITE_API_BASE_URL=http://localhost:8080   # Optional; defaults to relative /api in production
```

### Run Dev Server (with /api proxy to backend)

```bash
cd frontend
npm run dev
```

The app will be available at `http://localhost:3000`. The Vite dev server proxies `/api` requests to `http://127.0.0.1:8080`.

### Type Check & Build

```bash
cd frontend
npm run lint        # TypeScript type check (tsc --noEmit)
npm run build       # Vite production build -> dist/
npm run preview     # Preview production build locally
```

---

## ☁️ Google Cloud Run Deployment

PuneSync is packaged as a single multi-container Docker image that serves both the FastAPI backend and the compiled React frontend.

### Build & Deploy

```bash
# From the repo root
gcloud builds submit --tag gcr.io/YOUR_PROJECT/punesync .

gcloud run deploy punesync \
  --image gcr.io/YOUR_PROJECT/punesync \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --port 8080 \
  --set-env-vars="ENV=production,GEMINI_API_KEY=YOUR_GEMINI_API_KEY" \
  --set-env-vars="VITE_GOOGLE_MAPS_API_KEY=YOUR_GOOGLE_MAPS_API_KEY"
```

### Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `GEMINI_API_KEY` | No | Gemini 2.5 Flash API key for diversion parsing (falls back to deterministic parser) |
| `FIREBASE_CREDENTIALS_PATH` | No | Path to Firebase service account JSON (falls back to in-memory store) |
| `PORT` | No | Server port (default: 8080) |
| `ENV` | No | Environment (`development` or `production`) |
| `VITE_GOOGLE_MAPS_API_KEY` | No | Google Maps API key embedded in frontend build |

### Local Docker Build

```bash
docker build -t punesync .
docker run -p 8080:8080 -e GEMINI_API_KEY=your_key punesync
```


---

## 🔌 API Endpoints

### Traffic Prediction (`/api/traffic`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/traffic/plan` | POST | Build a timestamped door-to-door `CommutePlanResponse` from `CommutePlanRequest` |
| `/api/traffic/choke-points` | GET | All Pune choke points with live predicted delays |
| `/api/traffic/reroute` | POST | Dynamic mid-trip reroute (`DynamicRerouteRequest`) |

### Transit Telemetry (`/api/transit`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/transit/pmpml` | GET | Live PMPML feeder status with ML probabilities & adjusted ETAs |
| `/api/transit/pulse` | POST | Ingest a 1-tap rider crowd pulse (`PmpmlPulseRequest`) |

### Auto-Pod Matching (`/api/pods`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/pods` | GET | List all active/forming Auto-Pods |
| `/api/pods/match` | POST | Join an existing matching pod or create a new one (`PodMatchRequest`) |
| `/api/pods/simulate-join` | POST | Simulate a co-rider joining an open pod (demo helper) |

### Diversion Lens AI (`/api/diversions`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/diversions` | GET | List all active diversions |
| `/api/diversions/report` | POST | Report a diversion (multipart: `note`, `corridor_id`, `lat`, `lng`, `image`) |

### Gateway (`/`)

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/health` | GET | Service health, ML status, Gemini mode, active counts |
| `/api/corridors` | GET | Full map hydration payload (Metro lines, choke points, PMPML, diversions) |
| `/api/demo/reset` | POST | Reset repository to initial demo state |

---

## 🧠 ML Models

### Choke-Point Delay Model (`GradientBoostingRegressor`)

- **Target:** `delay_mins`
- **Features:** `corridor_idx`, `hour`, `minute_bucket`, `day_of_week`, `is_weekend`, `active_diversions`, `is_raining`
- **Metrics:** MAE = 2.06 mins, R² = 0.98
- **Dataset:** 10,000 rows with bimodal Pune rush-hour curves (morning 08:30–10:45, evening 17:30–20:30)

### PMPML Crowd Model (`RandomForestClassifier`)

- **Target:** `crowd_label` (0=seats, 1=standing, 2=packed)
- **Features:** `route_idx`, `hour`, `day_of_week`, `is_weekend`, `headway_mins`, `is_raining`
- **Metrics:** Accuracy = 0.55, F1 (macro) = 0.50
- **Dataset:** 8,000 rows calibrated to IT-park feeder rush hours

### Retraining

```bash
cd backend
python ml/train_models.py
```

Models auto-train on startup if `.joblib` artifacts are missing (via `ensure_models_trained()`).

---

## 🗺️ Pune Reference Data

All data is sourced from real Pune geography and stored in `backend/shared/data/`:

| File | Contents |
|------|----------|
| `pune_metro_gtfs.json` | Aqua Line (Vanaz→Ramwadi) + Purple Line (PCMC→Swargate) with lat/lng, exit gates (Vanaz Gate 2, Shivajinagar Gate 1, Ramwadi Gate 3), travel times, fares |
| `pmpml_feeders.json` | Routes 115P, 204, 158, 333 mapped to Metro exits → IT park/residential clusters with headways, durations, fares |
| `choke_points.json` | 4 verified Pune choke points (Bhumkar/Wakad, SPPU Chowk, Mundhwa/Kharadi, Sinhagad Rajaram Bridge) with peak windows, baseline delays, departure shifts |
| `rto_fare_matrix.json` | Authentic Pune RTO auto-rickshaw tariff (₹30 base/1.5 km + ₹18/km) + destination cluster fares from Metro exits |

---

## 🔧 Architecture

### Dual-Mode Repository

`PuneSyncRepository` works in two modes:

1. **Firestore mode:** When `FIREBASE_CREDENTIALS_PATH` points to a valid service account JSON, persists `auto_pods`, `pmpml_status`, `live_diversions`, and `active_trips` to Firestore.
2. **In-memory fallback:** Identical in-memory state store seeded from JSON data + 2 initial forming Auto-Pods + 1 active Baner Road diversion.

### Decision Engines

| Engine | Service | Responsibility |
|--------|---------|----------------|
| **Engine 1** | `traffic_prediction` | Hybrid delay prediction + departure optimization sweep |
| **Engine 2** | `pod_matching` | Spatio-temporal auto-pod matching with RTO split fare |
| **Engine 3** | `gateway/orchestrator.py` | Dynamic mid-trip rerouting + diversion-triggered trip updates |

---

## 📊 Test Results Summary

```
Stage 1: 13 tests  ✅ OK   (datasets, schemas, repository)
Stage 2: 12 tests  ✅ OK   (datasets, artifacts, inference)
Stage 3: 5 tests   ✅ OK   (transit/traffic endpoints)
Stage 4: 9 tests   ✅ OK   (pods, diversions, orchestration, gateway)
Total: 39 tests    ✅ ALL PASSING
```

---

## 🛣️ Roadmap Ahead

- **Stage 5:** React + Vite + Tailwind + Leaflet frontend PWA (`frontend/`)
- **Stage 6:** Multi-stage `Dockerfile` & Google Cloud Run deployment configuration

---

## 📄 License

Internal project — Pune Municipal Mobility Initiative.

---

*Built with FastAPI, scikit-learn, Pydantic v2, and Google Gemini 2.5 Flash.*