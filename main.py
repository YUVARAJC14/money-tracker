import datetime as dt
import hmac
import os
import time
from decimal import Decimal
from contextlib import asynccontextmanager
from urllib.parse import quote
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import select
from starlette.middleware.sessions import SessionMiddleware

import balance
import crud
import importer
from database import Base, SessionLocal, engine
from models import Account

load_dotenv()

APP_PASSWORD = os.getenv("APP_PASSWORD")
SECRET_KEY = os.getenv("SECRET_KEY")
if not APP_PASSWORD or not SECRET_KEY:
    raise RuntimeError("Set APP_PASSWORD and SECRET_KEY in your .env file.")

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_ACCOUNTS = ["GPay/Bank", "Cash", "Supermoney"]


def today() -> dt.date:
    return dt.datetime.now(IST).date()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        for name in DEFAULT_ACCOUNTS:
            if db.scalar(select(Account).where(Account.name == name)) is None:
                db.add(Account(name=name))
        db.commit()
    yield


app = FastAPI(lifespan=lifespan, title="Money Tracker")
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    max_age=60 * 60 * 24 * 30,
    same_site="lax",
    https_only=os.getenv("HTTPS_ONLY", "0") == "1",
)
app.mount("/static", StaticFiles(directory="static"), name="static")

ICONS = {
    "home": '<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    "users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.4c2.4.7 3.5 2.6 3.5 5.6"/>',
    "chart": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15" rx="3"/><path d="M8 3v4M16 3v4M3.5 10h17"/>',
    "left": '<path d="M15 5l-7 7 7 7"/>',
    "right": '<path d="M9 5l7 7-7 7"/>',
    "wallet": '<path d="M4 7a2 2 0 0 1 2-2h11v4"/><rect x="3" y="7" width="18" height="13" rx="3"/><circle cx="16.5" cy="13.5" r="1.2"/>',
}
CAT_ICON = {
    "food": "🍽️", "travel": "🚌", "movies": "🎬", "shopping": "🛍️", "recharge": "📱",
    "medical": "💊", "gym": "🏋️", "sports": "🏏", "loans": "🏦", "family": "🏠",
    "friends": "🤝", "other": "✦",
}


def icon(name: str, size: int = 22) -> Markup:
    return Markup(
        f'<svg class="ic" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>'
    )


templates = Jinja2Templates(directory="templates")
templates.env.filters["inr"] = lambda v: f"{v:,.2f}"
templates.env.globals["icon"] = icon
templates.env.globals["cat_icon"] = lambda c: CAT_ICON.get(c, "✦")
templates.env.globals["today_iso"] = lambda: today().isoformat()
templates.env.globals["INPUT"] = (
    "w-full rounded-lg bg-slate-800 border border-slate-700 px-3 py-2 "
    "text-slate-100 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
)


# ---------- helpers ----------

class NotLoggedIn(Exception):
    pass


@app.exception_handler(NotLoggedIn)
async def redirect_to_login(request: Request, exc: NotLoggedIn):
    return RedirectResponse("/login", status_code=303)


def require_login(request: Request):
    if not request.session.get("auth"):
        raise NotLoggedIn()


def get_db():
    with SessionLocal() as db:
        yield db


def parse_date(raw: str) -> dt.date:
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        raise HTTPException(status_code=404, detail="Bad date")


def safe_back(path: str, fallback: str) -> str:
    """Only allow redirects to paths inside this app (no open redirect)."""
    if path.startswith("/") and not path.startswith("//"):
        return path
    return fallback


# ---------- security for a public URL ----------

FAILED_LOGINS: dict[str, list[float]] = {}
MAX_FAILS, LOCK_SECONDS = 5, 600


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def locked_out(ip: str) -> bool:
    now = time.time()
    recent = [t for t in FAILED_LOGINS.get(ip, []) if now - t < LOCK_SECONDS]
    FAILED_LOGINS[ip] = recent
    return len(recent) >= MAX_FAILS


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-store"   # nothing private is kept in the browser cache
    return response


@app.get("/healthz")
def healthz():
    return {"status": "ok"}          # no data, no login: safe for uptime checks


@app.get("/robots.txt")
def robots():
    return Response("User-agent: *\nDisallow: /\n", media_type="text/plain")


# ---------- login ----------

@app.get("/login")
def login_page(request: Request, error: str = ""):
    return templates.TemplateResponse(request, "login.html", {"error": error})


@app.post("/login")
def login(request: Request, password: str = Form(...)):
    ip = _ip(request)
    if locked_out(ip):
        return RedirectResponse("/login?error=Too+many+attempts.+Try+again+in+10+minutes", status_code=303)
    ok = hmac.compare_digest(password.encode(), APP_PASSWORD.encode())
    if not ok:
        FAILED_LOGINS.setdefault(ip, []).append(time.time())
        return RedirectResponse("/login?error=Wrong+password", status_code=303)
    FAILED_LOGINS.pop(ip, None)
    request.session["auth"] = True
    return RedirectResponse("/", status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------- day view ----------

@app.get("/", dependencies=[Depends(require_login)])
def home():
    return RedirectResponse(f"/day/{today().isoformat()}", status_code=303)


@app.get("/day/{day}", dependencies=[Depends(require_login)])
def day_view(request: Request, day: str, msg: str = "", undo: int | None = None,
             db=Depends(get_db)):
    d = parse_date(day)
    accounts = crud.list_accounts(db)
    checks = [balance.day_check(db, a, d) for a in accounts]
    checks = [c for c in checks if c["relevant"] or c["account"].name == DEFAULT_ACCOUNTS[0]]
    txns = crud.list_transactions(db, d)

    counts = crud.day_counts(db, d - dt.timedelta(days=30), d + dt.timedelta(days=30))
    strip = [
        {"date": x, "selected": x == d, "today": x == today(), "count": counts.get(x, 0)}
        for x in (d + dt.timedelta(days=i) for i in range(-30, 31))
    ]
    zero = Decimal("0.00")
    totals = {
        key: sum((t["amount"] for t in txns if t["direction"] == key), zero)
        for key in ("in", "out", "none")
    }
    totals["out_mine"] = sum((t["amount"] for t in txns if t["direction"] == "out" and not t["person"]), zero)
    totals["out_others"] = totals["out"] - totals["out_mine"]
    return templates.TemplateResponse(request, "day.html", {
        "day": d, "is_today": d == today(), "strip": strip, "totals": totals,
        "checks": checks, "txns": txns, "accounts": accounts,
        "people": crud.list_people_names(db), "top_people": crud.top_people(db),
        "msg": msg, "undo": undo, "note": crud.get_day_note(db, d),
    })


@app.post("/add", dependencies=[Depends(require_login)])
def add(
    day: str = Form(...), amount: str = Form(...), direction: str = Form(...),
    account: str = Form(""), account_other: str = Form(""), person: str = Form(""),
    why: str = Form(""), note: str = Form(""), category: str = Form(""),
    mine: str = Form(""), db=Depends(get_db),
):
    d = parse_date(day)
    try:
        if direction == "spent":              # real cash spent for myself
            direction, account_name = "out", "Cash"
        elif account == "__other__":          # an account/app I typed myself
            account_name = crud.get_or_create_account(db, account_other).name
        else:
            account_name = account
        if mine.strip():                      # part of it was for me, the rest for the person
            crud.add_split(
                db, date=d, total=amount, mine=mine, direction=direction,
                account_name=account_name, person_name=person,
                category=category or None, note=why or note,
            )
        else:
            crud.add_transaction(
                db, date=d, amount=amount, direction=direction, account_name=account_name,
                person_name=person, category=category or None, note=why or note,
            )
        db.commit()
    except ValueError as err:
        db.rollback()
        return RedirectResponse(f"/day/{d}?msg={quote(str(err))}", status_code=303)
    return RedirectResponse(f"/day/{d}", status_code=303)


@app.post("/note", dependencies=[Depends(require_login)])
def save_note(day: str = Form(...), text: str = Form(""), db=Depends(get_db)):
    d = parse_date(day)
    try:
        crud.set_day_note(db, d, text)
        db.commit()
    except ValueError as err:
        db.rollback()
        return RedirectResponse(f"/day/{d}?msg={quote(str(err))}", status_code=303)
    return RedirectResponse(f"/day/{d}", status_code=303)


@app.post("/balance", dependencies=[Depends(require_login)])
def save_balance(
    day: str = Form(...), account_id: int = Form(...), actual: str = Form(""),
    db=Depends(get_db),
):
    d = parse_date(day)
    try:
        crud.set_actual_balance(db, d, account_id, actual)
        db.commit()
    except ValueError as err:
        db.rollback()
        return RedirectResponse(f"/day/{d}?msg={quote(str(err))}", status_code=303)
    return RedirectResponse(f"/day/{d}", status_code=303)


@app.post("/delete/{txn_id}", dependencies=[Depends(require_login)])
def delete(txn_id: int, back: str = Form("/"), db=Depends(get_db)):
    deleted = crud.soft_delete(db, txn_id)
    db.commit()
    target = safe_back(back, "/")
    if deleted and target.startswith("/day/"):
        target += ("&" if "?" in target else "?") + f"undo={txn_id}"
    return RedirectResponse(target, status_code=303)


@app.post("/restore/{txn_id}", dependencies=[Depends(require_login)])
def restore(txn_id: int, back: str = Form("/trash"), db=Depends(get_db)):
    crud.restore(db, txn_id)
    db.commit()
    return RedirectResponse(safe_back(back, "/trash"), status_code=303)


# ---------- other pages ----------

@app.post("/trash/empty", dependencies=[Depends(require_login)])
def trash_empty(db=Depends(get_db)):
    crud.empty_trash(db)
    db.commit()
    return RedirectResponse("/trash", status_code=303)


@app.post("/trash/{txn_id}/forever", dependencies=[Depends(require_login)])
def trash_forever(txn_id: int, db=Depends(get_db)):
    crud.delete_forever(db, txn_id)
    db.commit()
    return RedirectResponse("/trash", status_code=303)


@app.get("/journal", dependencies=[Depends(require_login)])
def journal(request: Request, q: str = "", page: int = 1, db=Depends(get_db)):
    notes, has_more = crud.list_journal(db, q, page)
    return templates.TemplateResponse(request, "journal.html", {
        "notes": notes, "q": q, "page": max(page, 1), "has_more": has_more,
    })



@app.get("/trash", dependencies=[Depends(require_login)])
def trash(request: Request, db=Depends(get_db)):
    return templates.TemplateResponse(request, "trash.html", {"txns": crud.list_trash(db)})


@app.get("/people", dependencies=[Depends(require_login)])
def people(request: Request, db=Depends(get_db)):
    return templates.TemplateResponse(request, "people.html", {"ledger": crud.people_ledger(db)})


@app.get("/people/{person_id}", dependencies=[Depends(require_login)])
def person_page(request: Request, person_id: int, page: int = 1, db=Depends(get_db)):
    person = crud.get_person(db, person_id)
    if person is None:
        raise HTTPException(status_code=404, detail="No such person")
    entries, has_more = crud.list_person_entries(db, person_id, page)
    return templates.TemplateResponse(request, "person.html", {
        "person": person, "summary": crud.person_summary(db, person),
        "entries": entries, "page": max(page, 1), "has_more": has_more,
    })


@app.get("/unlisted", dependencies=[Depends(require_login)])
def unlisted_page(request: Request, db=Depends(get_db)):
    return templates.TemplateResponse(request, "unlisted.html", {"entries": crud.list_unlisted(db)})


@app.post("/fix", dependencies=[Depends(require_login)])
def fix_difference(day: str = Form(...), account_id: int = Form(...), db=Depends(get_db)):
    """Make a day match by adding the missing money as an unlisted bank credit/debit."""
    d = parse_date(day)
    account = db.get(Account, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="No such account")
    check = balance.day_check(db, account, d)
    if check["diff"] is not None and check["diff"] != 0 and check["has_opening"]:
        diff = check["diff"]
        crud.add_transaction(
            db, date=d, amount=abs(diff), direction="in" if diff > 0 else "out",
            account_name=account.name, category="other",
            note="Unlisted bank credit (to check)" if diff > 0 else "Unlisted bank debit (to check)",
        )
        db.commit()
    return RedirectResponse(f"/day/{d}", status_code=303)


@app.get("/month", dependencies=[Depends(require_login)])
def month_now():
    t = today()
    return RedirectResponse(f"/month/{t.year}-{t.month:02d}", status_code=303)


@app.get("/month/{ym}", dependencies=[Depends(require_login)])
def month_view(request: Request, ym: str, db=Depends(get_db)):
    try:
        year, month = (int(x) for x in ym.split("-"))
        first = dt.date(year, month, 1)
    except ValueError:
        raise HTTPException(status_code=404, detail="Bad month")
    prev_m = (first - dt.timedelta(days=1)).replace(day=1)
    next_m = (first + dt.timedelta(days=32)).replace(day=1)
    summary = crud.month_summary(db, year, month)
    return templates.TemplateResponse(request, "month.html", {
        "first": first, "summary": summary, "unlisted": crud.count_unlisted(db),
        "prev_ym": prev_m.strftime("%Y-%m"), "next_ym": next_m.strftime("%Y-%m"),
    })


@app.get("/export.csv", dependencies=[Depends(require_login)])
def export_csv(db=Depends(get_db)):
    return Response(
        importer.export_csv_text(db), media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=money-tracker-export.csv"},
    )


# ---------- import ----------

MAX_IMPORT_BYTES = 900_000


def _import_text(csv_file: UploadFile | None, csv_text: str) -> str:
    if csv_file is not None and csv_file.filename:
        data = csv_file.file.read(MAX_IMPORT_BYTES + 1)
        text = data.decode("utf-8-sig", errors="replace")
    else:
        text = csv_text
    if len(text.encode()) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="File too large. Import it in smaller parts.")
    return text


@app.get("/import", dependencies=[Depends(require_login)])
def import_page(request: Request, imported: int | None = None, skipped: int | None = None):
    return templates.TemplateResponse(request, "import.html", {
        "errors": [], "more": 0, "preview": None, "mismatches": [],
        "csv_text": "", "imported": imported, "skipped": skipped,
    })


@app.get("/import/template.csv", dependencies=[Depends(require_login)])
def import_template():
    return Response(importer.TEMPLATE, media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=import-template.csv"})


@app.post("/import/preview", dependencies=[Depends(require_login)])
def import_preview(request: Request, csv_file: UploadFile | None = File(None),
                   csv_text: str = Form(""), db=Depends(get_db)):
    text = _import_text(csv_file, csv_text)
    rows, errors = importer.parse_csv(text)
    result = None
    if not errors:
        result = importer.apply_rows(db, rows)
        errors = result["errors"]
    mismatches = [] if errors else importer.find_mismatches(db)
    db.rollback()  # preview only: nothing is saved yet
    return templates.TemplateResponse(request, "import.html", {
        "errors": errors[:25], "more": max(0, len(errors) - 25),
        "preview": None if errors else result, "mismatches": mismatches,
        "csv_text": text, "imported": None, "skipped": None,
    })


@app.post("/import/confirm", dependencies=[Depends(require_login)])
def import_confirm(csv_text: str = Form(...), db=Depends(get_db)):
    rows, errors = importer.parse_csv(csv_text)
    if errors:
        raise HTTPException(status_code=400, detail=errors[0])
    result = importer.apply_rows(db, rows)
    if result["errors"]:
        db.rollback()
        raise HTTPException(status_code=400, detail=result["errors"][0])
    db.commit()
    stats = result["stats"]
    return RedirectResponse(
        f"/import?imported={stats.get('added', 0)}&skipped={stats.get('skipped', 0)}",
        status_code=303,
    )


@app.get("/sw.js")
def service_worker():
    return FileResponse("static/sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/"})
