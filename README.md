# BreatheWise
### Clear Air Window — Know your air. Plan your day.

**Team:** we bear bears  
**Hackathon:** AWS Builder Center — Winter Hacks 2026  
**Repository:** https://github.com/darshika2911/breathewise

BreatheWise helps people plan outdoor practice during changing winter air-quality and weather conditions. It combines environmental information, hourly forecasts, nearby sports-ground discovery and ground-comparison functionality.

## Features

### Environmental dashboard
- Location search with provider-supplied **US AQI** and category.
- Available pollutant readings: **PM2.5, PM10, CO, NO2, SO2 and O3**.
- Weather context including temperature, humidity, wind and UV index.

### Hourly forecast and clear-window insight
- Hourly US AQI forecast supplied by Open-Meteo.
- A transparent heuristic ranks candidate time windows using forecast AQI and available weather factors.

### Nearby sports-ground discovery
- Nearby mapped sports facilities retrieved using OpenStreetMap/Overpass.
- Interactive map and list with available names, sport tags, facility types and distances.

### Ground comparison
- FastAPI comparison endpoint and scoring services in the repository.
- Compares air quality, data confidence, weather suitability and accessibility.
- Sport-specific weights are hackathon heuristics; missing and insufficient data are surfaced.

## AWS architecture

React frontend on **AWS Amplify** → **Amazon API Gateway** → **AWS Lambda** → external environmental and ground-data APIs.

| AWS service | Role |
|---|---|
| AWS Amplify | Hosts the React frontend |
| API Gateway | Exposes backend routes |
| AWS Lambda | Runs serverless backend functions |
| DynamoDB | Tables provisioned for stations, observations and predictions |

## Data sources

- **Open-Meteo:** Air-quality estimates, hourly forecast, weather and geocoding. https://open-meteo.com/
- **OpenStreetMap / Overpass:** Mapped sports facilities. https://www.openstreetmap.org/copyright · https://overpass-api.de/
- **CPCB / data.gov.in:** CPCB real-time air-quality resource supported by the repository backend. https://data.gov.in/

Open-Meteo AQI is labelled **US AQI** in the dashboard. CPCB observations are kept distinct from model estimates.

## Technology

- **Frontend:** React, Vite, JavaScript, React Leaflet, Leaflet, Lucide React
- **Backend:** Python, FastAPI, HTTPX, Boto3, Mangum
- **Cloud:** AWS Amplify, API Gateway, Lambda, DynamoDB

## AI tools used

ChatGPT, Claude and GitHub Copilot.

## Testing

The repository backend passed **280 automated tests locally** at the time of this write-up.

## Run locally

### Frontend

```bash
cd frontend
npm install
npm run dev
```

### FastAPI backend

```bash
cd backend
python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
pip install -r requirements-dev.txt

uvicorn app.main:app --reload --port 8000
```

**API documentation:** `http://127.0.0.1:8000/docs`

**Run tests:**
```bash
pytest -q
```

Create a local `.env` from `.env.example` and configure required settings. Never commit API keys or secrets.

## Team

**we bear bears** — AWS Builder Center Winter Hacks 2026.

BreatheWise is an informational planning tool; forecasts and scores do not guarantee that outdoor activity is safe.
