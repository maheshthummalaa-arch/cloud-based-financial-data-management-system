# Cloud-Based Financial Data Management System

A simple base project: a Flask REST API with SQLite storage and a small web
dashboard for managing accounts and income/expense transactions. It is
packaged with Docker so it can be deployed to any cloud platform.

## Features
- User registration and token-based login (passwords hashed, tokens stored hashed)
- Multiple accounts per user with live balances
- Transactions: create, list (with filters), update, delete
- Summary report: totals, expenses by category, monthly income vs expense
- CSV export
- `/health` endpoint for load balancers
- Each user only ever sees their own data

## Project structure
```
app.py              Flask app + API
templates/index.html  Web dashboard
test_app.py         Automated tests
requirements.txt    Dependencies
Dockerfile          Container image for cloud deployment
```

## Run locally
```
pip install -r requirements.txt
python app.py            # http://localhost:5000
python -m pytest -q      # run tests
```

## API
All `/api/*` routes except register and login need the header
`Authorization: Bearer <token>`.

| Method | Route | Purpose |
|--------|-------|---------|
| POST | /api/register | `{username, password}` |
| POST | /api/login | returns `{token}` |
| GET / POST | /api/accounts | list with balances / create `{name, opening, currency}` |
| GET / POST | /api/transactions | list (filters: account_id, type, category, from, to) / create |
| PUT / DELETE | /api/transactions/<id> | update / delete |
| GET | /api/summary | totals, by category, by month |
| GET | /api/export.csv | download all transactions |
| GET | /health | health check |

Create a transaction:
```
curl -X POST http://localhost:5000/api/transactions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"account_id":1,"type":"expense","category":"Food","amount":25.5,"date":"2026-12-06"}'
```

## Deploy to the cloud
```
docker build -t cloud-finance .
docker run -p 8000:8000 -v finance_data:/data cloud-finance
```
The same image works on Render, Railway, Fly.io, AWS (ECS / App Runner), Azure
Container Apps or Google Cloud Run. Mount a persistent volume at `/data`, or
set `DATABASE_PATH` to a persistent location.

## Next steps for production
- Move from SQLite to PostgreSQL / Cloud SQL / RDS
- Serve over HTTPS, add token expiry and rate limiting
- Add role-based access (admin, accountant) and an audit log
- Store backups and exports in cloud object storage (S3 / GCS / Azure Blob)
- Add budgets, recurring transactions and charts
