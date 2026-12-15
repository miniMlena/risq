# Risq — integrated IRRBB prototype

Risq combines **QuantumTeam** (MOEX yield curves and Basel stress scenarios), **nosnitches-cashflow** (Rust cashflow generation) and **npv-analytics** (portfolio generation, PV/NPV and scenario attribution) behind one React interface. The integration is an educational prototype. The input portfolios are synthetic.

## Pinned source modules (verified 2026-12-15)

| Module | GitHub | Commit |
|---|---|---|
| Curves | https://github.com/miniMlena/QuantumTeam | `b2ba2d72308e2e12385041ad3582c22c6cd1eef9` |
| Cashflows | https://github.com/delusssion/nosnitches-cashflow | `23bbcb18969c74f45579c2dea962bc70bb56af96` |
| Analytics | https://github.com/nikitapantyukhin/npv-analytics | `6836b5be7a0c12f946e6aec47781e571f5fdacae` |
| External reference | https://github.com/F14my/cashflow-rs | `46e53d23a4e0dff6c26b1d3f4ce3f1a21d72248d` (review only) |

No business calculations have been replaced with F14my's algorithm. The new official archive is a new independent numerical acceptance dataset.

## Fresh installation (Windows + WSL2 / Linux)

Requirements: Git, Python 3.10+, Docker Desktop with Linux container support and working access to GitHub/Docker Hub. Start in the root of `risq`:

```bash
git clone https://github.com/miniMlena/risq.git
cd risq
python3 scripts/bootstrap.py
cp .env.example .env
# Change POSTGRES_PASSWORD and QUANTUM_POSTGRES_PASSWORD in .env.
python3 scripts/doctor.py
docker compose config
docker compose up -d --build
docker compose ps
```

Open **http://localhost:3000**. For backend diagnostics:

```bash
docker compose logs --tail=150 backend worker quantum frontend
docker compose exec backend python -c 'import urllib.request; print(urllib.request.urlopen("http://quantum:8000/health").status)'
```

`docker compose down` stops services without deleting PostgreSQL. **Do not use `docker compose down -v`** unless explicitly planning to erase all saved portfolios and curve snapshots.

### Upgrade an existing Risq checkout

Earlier `bootstrap.py` wrote modified source files directly into generated `modules/analytics` and even replaced the native QuantumTeam editor. The new bootstrap is deliberately conservative: it refuses to discard dirty tracked files without explicit opt-in.

```bash
git pull --ff-only
# Back up any manual edits under modules/ first!
python3 scripts/bootstrap.py --replace-generated
# Compare your existing .env with .env.example, update QUANTUM_SHA and NOSNITCHES_SHA.
python3 scripts/doctor.py
docker compose up -d --build
```

`--replace-generated` resets **tracked modifications inside generated module checkouts**, not changes in `risq/overlays`. Do not use this flag if you manually changed upstream modules without a backup.

## UI sections

- **Calculator:** portfolios, deal cashflows, payments and validation errors.
- **Synthetic deal generator:** fixed seed, mixed credit/deposit portfolio, ANN/RGM/SIMPLE schedules.
- **Curves:** actual QuantumTeam editor, base/stress curves, saved historical dates, source MOEX parameters, CSV import, user scenarios, assistant.
- **Analytics:** PV/NPV, discount detail, scenario attribution, historical comparison. Full nonlinear factor ML and LLM explanations are not yet finished upstream.
- **Integrations:** sources, runs, logs and verification.

## Official 2026-12-14 60-deal cashflow acceptance data

The ZIP from the experts contains two semicolon-delimited tables: **60 deals (63 columns)** and **3,069 output records (176 columns)**. The output is a reference for cashflow schedules, not NPV: both `pv_amt` and `pv_discount_amt` are empty. Some source flags are not in the 48-field calculator contract, so full exact matching cannot be assumed without further requirements.

Normalize the archive **without inventing unsupported values**:

```bash
python3 reference/official_reference.py \
  reference/fixtures/official_2026-12-14.zip \
  --output reference/out
cat reference/out/profile.json
```

Outputs:

- `reference/out/deals_cfgen.csv`: 48-column comma-delimited ISO-dated contract for cfgen;
- `reference/out/golden_events.csv`: comparable reference payment events (2,712 rows);
- `reference/out/manual_review.csv`: deals with source fields that have no clear contract equivalent;
- `reference/out/profile.json`: coverage and data-quality summary.

### Run the real Rust engine on the expert sample

**Important:** the archive does not contain a full historical `CBKEY1M` file, although 36 deals are FLOAT. The `cfgen` testdata history is not automatically an identical source. Only compare numerical results with the correct rate history for 2022 (or explicitly mark the result exploratory).

Copy the generated input and a reviewed history CSV into the backend container:

```bash
docker compose exec backend mkdir -p /tmp/risq-ref
# docker compose cp is supported in modern Compose:
docker compose cp reference/out/deals_cfgen.csv backend:/tmp/risq-ref/deals.csv
# Replace this source with an expert-approved history when available:
docker compose cp modules/cashflow/testdata/rates/key_rate.csv backend:/tmp/risq-ref/rates.csv

docker compose exec backend /opt/cfgen/cfgen run \
  --deals /tmp/risq-ref/deals.csv \
  --rates /tmp/risq-ref/rates.csv \
  --report-date 2022-08-31 \
  --out-dir /tmp/risq-ref/out

docker compose cp backend:/tmp/risq-ref/out/cashflow.csv reference/out/cashflow.csv
python3 reference/compare_cashflows.py \
  --actual reference/out/cashflow.csv --exclude-unsupported \
  --report reference/out/comparison.json
```

The comparator exits nonzero on discrepancies and reports examples. `--exclude-unsupported` excludes 10 deals with critical extra flags; omit it to compare all 60. Amount tolerance is 0.01 RUB by default. No comparison outcome should be claimed as validated until the actual output and history source are checked.

Run Python tests:

```bash
python3 -m pytest tests -q
```

## Financial methodology and limitations

See [`docs/AUDIT_2026-12-15.md`](docs/AUDIT_2026-12-15.md), [`docs/GAPS_AND_LIMITS.md`](docs/GAPS_AND_LIMITS.md) and the calculator's [`docs/CONTRACT.md`](https://github.com/delusssion/nosnitches-cashflow/blob/main/docs/CONTRACT.md).

**Do not** present the QuantumTeam `calculator-demo.csv` as a real forecast of the central-bank key rate. Historical and scenario NPV calculations must use clearly identified zero-rate curves, cashflow inputs and documented discount conventions. The F14my project uses `NPV = discounted CF`, whereas the current analytics service uses `NPV = discounted CF − signed balance`; these two numbers must not be compared without defining the metric.

### HTTP smoke-check after deployment

```bash
python3 scripts/smoke.py --url http://localhost:3000
```

This checks that the analytics and Quantum API, native curve editor and assistant assets are reachable through the same Nginx. It does **not** depend on MOEX availability and does not validate financial calculations.
