FROM rust:1.85-bookworm AS cfgen-builder
ARG NOSNITCHES_SHA=4689f297a7c10fa0faa6c59337371d07f8798c26
RUN git clone https://github.com/delusssion/nosnitches-cashflow.git /src/nosnitches \
    && git -C /src/nosnitches checkout "$NOSNITCHES_SHA"
WORKDIR /src/nosnitches/engine
RUN cargo build --locked --release -p cfgen

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY backend /app
RUN pip install --no-cache-dir .
COPY --from=cfgen-builder /src/nosnitches/engine/target/release/cfgen /opt/cfgen/cfgen
RUN useradd --create-home --uid 10001 npv && mkdir -p /app/artifacts && chown -R npv:npv /app /opt/cfgen
USER npv
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
