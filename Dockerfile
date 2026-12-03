# =============================================================================
# PuneSync — Multi-stage Dockerfile for Google Cloud Run
# =============================================================================
# Stage 1: Build the React frontend (Vite + Tailwind)
# =============================================================================
FROM node:20-alpine AS frontend

WORKDIR /app/frontend

# Install frontend dependencies
COPY frontend/package.json frontend/bun.lock* ./
RUN npm install

# Copy frontend source
COPY frontend/ .

# Build the frontend (Vite embeds VITE_GOOGLE_MAPS_API_KEY if provided)
ARG VITE_GOOGLE_MAPS_API_KEY
ENV VITE_GOOGLE_MAPS_API_KEY=$VITE_GOOGLE_MAPS_API_KEY
RUN npm run build

# =============================================================================
# Stage 2: Python backend + serve compiled frontend
# =============================================================================
FROM python:3.11-slim AS backend

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy backend source
COPY backend/ ./backend/

# Copy compiled frontend into backend/static for single-container serving
COPY --from=frontend /app/frontend/dist ./backend/static/

# Train ML artifacts (bakes choke-delay + PMPML crowd models)
RUN python backend/ml/train_models.py

# Port for Cloud Run
ENV PORT=8080
ENV ENV=production

# Start the FastAPI gateway (serves API + static frontend)
CMD exec uvicorn backend.gateway.main:app --host 0.0.0.0 --port ${PORT:-8080}
