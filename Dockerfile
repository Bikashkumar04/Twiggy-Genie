FROM node:22-bookworm-slim AS web-build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GENIE_STATIC_DIR=/app/frontend/dist
WORKDIR /app
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt && useradd --create-home --uid 10001 twiggy
COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY alembic.ini ./
COPY twiggy_genie_v1/restaurants.json twiggy_genie_v1/dishes.json ./twiggy_genie_v1/
COPY --from=web-build /build/dist ./frontend/dist
USER twiggy
EXPOSE 8000
CMD ["sh", "scripts/start_web.sh"]
