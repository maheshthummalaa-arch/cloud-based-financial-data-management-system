"""
Cloud-Based Financial Data Management System
--------------------------------------------
A simple base project: a REST API + web dashboard for managing financial
accounts and transactions, ready to deploy to any cloud (Docker / Render /
Railway / AWS / Azure / GCP).

Features
  - User registration and token-based login
  - Multiple accounts per user
  - Income / expense transactions (create, list, update, delete)
  - Summary report (totals, by category, by month, account balances)
  - CSV export
  - Health check endpoint for cloud load balancers

Run locally:  python app.py   ->  http://localhost:5000
"""

import csv
import hashlib
import io
import os
import secrets
import sqlite3
from datetime import date, datetime, timezone
from functools import wraps

from flask import Flask, Response, g, jsonify, render_template, request
from werkzeug.security import check_password_hash, generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    token_hash    TEXT
);
CREATE TABLE IF NOT EXISTS accounts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   INTEGER NOT NULL REFERENCES users(id),
    name      TEXT NOT NULL,
    currency  TEXT NOT NULL DEFAULT 'USD',
    opening   REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    account_id  INTEGER NOT NULL REFERENCES accounts(id),
    type        TEXT NOT NULL CHECK (type IN ('income', 'expense')),
    category    TEXT NOT NULL,
    amount      REAL NOT NULL CHECK (amount > 0),
    description TEXT DEFAULT '',
    date        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, date);
"""


def create_app(db_path=None):
    app = Flask(__name__)
    app.config["DATABASE"] = db_path or os.environ.get("DATABASE_PATH", "finance.db")

    # ------------------------------------------------------------ database
    def get_db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"])
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    with app.app_context():
        get_db().executescript(SCHEMA)
        get_db().commit()

    # -------------------------------------------------------------- helpers
    def hash_token(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def error(message, status=400):
        return jsonify({"error": message}), status

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                return error("Missing bearer token", 401)
            token = header[7:].strip()
            user = get_db().execute(
                "SELECT * FROM users WHERE token_hash = ?", (hash_token(token),)
            ).fetchone()
            if user is None:
                return error("Invalid token", 401)
            g.user = user
            return fn(*args, **kwargs)
        return wrapper

    def parse_amount(value):
        try:
            amount = round(float(value), 2)
        except (TypeError, ValueError):
            return None
        return amount if amount > 0 else None

    def parse_date(value):
        if not value:
            return date.today().isoformat()
        try:
            return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None

    def own_account(account_id):
        return get_db().execute(
            "SELECT * FROM accounts WHERE id = ? AND user_id = ?",
            (account_id, g.user["id"]),
        ).fetchone()

    def row_to_dict(row):
        return dict(row) if row is not None else None

    # ---------------------------------------------------------------- pages
    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/health")
    def health():
        get_db().execute("SELECT 1")
        return jsonify({"status": "ok"})

    # ----------------------------------------------------------------- auth
    @app.post("/api/register")
    def register():
        data = request.get_json(silent=True) or {}
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        if len(username) < 3 or len(password) < 6:
            return error("Username needs 3+ chars and password 6+ chars")
        db = get_db()
        try:
            db.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, generate_password_hash(password)),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return error("Username already taken", 409)
        return jsonify({"message": "Registered. Please log in."}), 201

    @app.post("/api/login")
    def login():
        data = request.get_json(silent=True) or {}
        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE username = ?", (data.get("username", ""),)
        ).fetchone()
        if user is None or not check_password_hash(
            user["password_hash"], data.get("password", "")
        ):
            return error("Invalid username or password", 401)
        token = secrets.token_urlsafe(32)
        db.execute(
            "UPDATE users SET token_hash = ? WHERE id = ?",
            (hash_token(token), user["id"]),
        )
        db.commit()
        return jsonify({"token": token, "username": user["username"]})

    # ------------------------------------------------------------- accounts
    @app.get("/api/accounts")
    @login_required
    def list_accounts():
        rows = get_db().execute(
            """
            SELECT a.*, a.opening + COALESCE(SUM(
                       CASE t.type WHEN 'income' THEN t.amount ELSE -t.amount END), 0)
                       AS balance
            FROM accounts a LEFT JOIN transactions t ON t.account_id = a.id
            WHERE a.user_id = ? GROUP BY a.id ORDER BY a.id
            """,
            (g.user["id"],),
        ).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/api/accounts")
    @login_required
    def create_account():
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        if not name:
            return error("Account name is required")
        try:
            opening = round(float(data.get("opening", 0)), 2)
        except (TypeError, ValueError):
            return error("Opening balance must be a number")
        currency = (data.get("currency") or "USD").upper()[:3]
        db = get_db()
        cur = db.execute(
            "INSERT INTO accounts (user_id, name, currency, opening) VALUES (?,?,?,?)",
            (g.user["id"], name, currency, opening),
        )
        db.commit()
        return jsonify({"id": cur.lastrowid, "name": name, "currency": currency,
                        "opening": opening}), 201

    # --------------------------------------------------------- transactions
    @app.get("/api/transactions")
    @login_required
    def list_transactions():
        query = "SELECT * FROM transactions WHERE user_id = ?"
        params = [g.user["id"]]
        for arg, column, op in (("account_id", "account_id", "="),
                                ("type", "type", "="),
                                ("category", "category", "="),
                                ("from", "date", ">="),
                                ("to", "date", "<=")):
            value = request.args.get(arg)
            if value:
                query += f" AND {column} {op} ?"
                params.append(value)
        query += " ORDER BY date DESC, id DESC"
        rows = get_db().execute(query, params).fetchall()
        return jsonify([dict(r) for r in rows])

    def validate_transaction(data):
        account = own_account(data.get("account_id"))
        if account is None:
            return None, "Unknown account_id"
        tx_type = data.get("type")
        if tx_type not in ("income", "expense"):
            return None, "type must be 'income' or 'expense'"
        category = (data.get("category") or "").strip()
        if not category:
            return None, "category is required"
        amount = parse_amount(data.get("amount"))
        if amount is None:
            return None, "amount must be a positive number"
        tx_date = parse_date(data.get("date"))
        if tx_date is None:
            return None, "date must be YYYY-MM-DD"
        return {
            "account_id": account["id"], "type": tx_type, "category": category,
            "amount": amount, "description": (data.get("description") or "").strip(),
            "date": tx_date,
        }, None

    @app.post("/api/transactions")
    @login_required
    def create_transaction():
        clean, problem = validate_transaction(request.get_json(silent=True) or {})
        if problem:
            return error(problem)
        db = get_db()
        cur = db.execute(
            """INSERT INTO transactions
               (user_id, account_id, type, category, amount, description, date, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (g.user["id"], clean["account_id"], clean["type"], clean["category"],
             clean["amount"], clean["description"], clean["date"],
             datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        db.commit()
        return jsonify({"id": cur.lastrowid, **clean}), 201

    def own_transaction(tx_id):
        return get_db().execute(
            "SELECT * FROM transactions WHERE id = ? AND user_id = ?",
            (tx_id, g.user["id"]),
        ).fetchone()

    @app.put("/api/transactions/<int:tx_id>")
    @login_required
    def update_transaction(tx_id):
        existing = own_transaction(tx_id)
        if existing is None:
            return error("Transaction not found", 404)
        merged = {**dict(existing), **(request.get_json(silent=True) or {})}
        clean, problem = validate_transaction(merged)
        if problem:
            return error(problem)
        db = get_db()
        db.execute(
            """UPDATE transactions SET account_id=?, type=?, category=?, amount=?,
               description=?, date=? WHERE id=?""",
            (clean["account_id"], clean["type"], clean["category"], clean["amount"],
             clean["description"], clean["date"], tx_id),
        )
        db.commit()
        return jsonify({"id": tx_id, **clean})

    @app.delete("/api/transactions/<int:tx_id>")
    @login_required
    def delete_transaction(tx_id):
        if own_transaction(tx_id) is None:
            return error("Transaction not found", 404)
        db = get_db()
        db.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        db.commit()
        return jsonify({"message": "Deleted"})

    # -------------------------------------------------------------- reports
    @app.get("/api/summary")
    @login_required
    def summary():
        db, uid = get_db(), g.user["id"]
        totals = {r["type"]: r["total"] for r in db.execute(
            "SELECT type, SUM(amount) AS total FROM transactions "
            "WHERE user_id = ? GROUP BY type", (uid,))}
        income, expense = totals.get("income", 0) or 0, totals.get("expense", 0) or 0
        by_category = [dict(r) for r in db.execute(
            "SELECT category, ROUND(SUM(amount), 2) AS total FROM transactions "
            "WHERE user_id = ? AND type = 'expense' GROUP BY category "
            "ORDER BY total DESC", (uid,))]
        monthly = [dict(r) for r in db.execute(
            """SELECT strftime('%Y-%m', date) AS month,
                      ROUND(SUM(CASE WHEN type='income' THEN amount ELSE 0 END), 2) AS income,
                      ROUND(SUM(CASE WHEN type='expense' THEN amount ELSE 0 END), 2) AS expense
               FROM transactions WHERE user_id = ? GROUP BY month ORDER BY month""",
            (uid,))]
        return jsonify({
            "total_income": round(income, 2),
            "total_expense": round(expense, 2),
            "net": round(income - expense, 2),
            "expense_by_category": by_category,
            "monthly": monthly,
        })

    @app.get("/api/export.csv")
    @login_required
    def export_csv():
        rows = get_db().execute(
            "SELECT id, account_id, type, category, amount, description, date "
            "FROM transactions WHERE user_id = ? ORDER BY date, id",
            (g.user["id"],),
        ).fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["id", "account_id", "type", "category", "amount",
                         "description", "date"])
        writer.writerows([tuple(r) for r in rows])
        return Response(
            buffer.getvalue(), mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=transactions.csv"},
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
