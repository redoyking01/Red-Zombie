import json
import os
import tempfile
from datetime import datetime
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
import requests
import yt_dlp

app = FastAPI()
templates = Jinja2Templates(directory="templates")

DB_FILE = "videos.json"
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "changeme123")


def load_db():
    default_db = {"pending": [], "approved": []}
    if not os.path.exists(DB_FILE):
        return default_db
    with open(DB_FILE, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
            if isinstance(data, list):
                return {"pending": [], "approved": data}
            return {
                "pending": data.get("pending", []),
                "approved": data.get("approved", []),
            }
        except json.JSONDecodeError:
            return default_db


def save_db(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def send_to_telegram(file_path: str, caption: str):
    if not BOT_TOKEN or not CHANNEL_ID:
        raise ValueError("BOT_TOKEN বা CHANNEL_ID সেট করা হয়নি।")
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo"
    with open(file_path, "rb") as video_file:
        response = requests.post(
            url,
            data={"chat_id": CHANNEL_ID, "caption": caption},
            files={"video": video_file},
            timeout=300,
        )
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result.get('description')}")


def process_and_save_video(clean_link: str):
    with tempfile.TemporaryDirectory() as tmpdir:
        out_template = os.path.join(tmpdir, "video.%(ext)s")
        ydl_opts = {
            "outtmpl": out_template,
            "format": "best[ext=mp4]/best",
            "noplaylist": True,
            "quiet": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_link, download=True)
            title = info.get("title") or "Untitled Video"
            downloaded_file = ydl.prepare_filename(info)
            if not os.path.exists(downloaded_file):
                for fname in os.listdir(tmpdir):
                    downloaded_file = os.path.join(tmpdir, fname)
                    break

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        tg_caption = f"🎬 {title}\n🔗 মূল লিংক: {clean_link}\n🕒 সময়: {now_str}"
        send_to_telegram(downloaded_file, tg_caption)

        return {
            "title": title,
            "url": clean_link,
            "saved_at": now_str,
        }


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    db = load_db()
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "videos": list(reversed(db["approved"])),
        },
    )


@app.post("/submit", response_class=HTMLResponse)
async def submit_link(
    request: Request,
    link: str = Form(...),
    note: str = Form(""),
):
    clean_link = link.strip()
    db = load_db()

    new_item = {
        "id": str(int(datetime.now().timestamp() * 1000)),
        "url": clean_link,
        "note": note.strip(),
        "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    db["pending"].append(new_item)
    save_db(db)

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "videos": list(reversed(db["approved"])),
            "success": "আপনার লিংকটি অনুমোদনের জন্য পাঠানো হয়েছে। অ্যাডমিন অনুমোদন দিলে এটি সংরক্ষিত হবে।",
        },
    )


@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, password: str = ""):
    db = load_db()
    authorized = password == ADMIN_PASSWORD
    return templates.TemplateResponse(
        "admin.html",
        {
            "request": request,
            "authorized": authorized,
            "password": password,
            "pending": list(reversed(db["pending"])),
            "approved": list(reversed(db["approved"])),
        },
    )


@app.post("/admin/approve")
async def approve_item(
    item_id: str = Form(...),
    password: str = Form(...),
):
    if password != ADMIN_PASSWORD:
        return RedirectResponse(url="/admin", status_code=303)

    db = load_db()
    target = next((x for x in db["pending"] if x["id"] == item_id), None)
    if target:
        try:
            saved_record = process_and_save_video(target["url"])
            db["approved"].append(saved_record)
            db["pending"] = [x for x in db["pending"] if x["id"] != item_id]
            save_db(db)
            return RedirectResponse(
                url=f"/admin?password={password}&msg=approved", status_code=303
            )
        except Exception as e:
            return RedirectResponse(
                url=f"/admin?password={password}&err={str(e)}", status_code=303
            )

    return RedirectResponse(url=f"/admin?password={password}", status_code=303)


@app.post("/admin/reject")
async def reject_item(
    item_id: str = Form(...),
    password: str = Form(...),
):
    if password != ADMIN_PASSWORD:
        return RedirectResponse(url="/admin", status_code=303)

    db = load_db()
    db["pending"] = [x for x in db["pending"] if x["id"] != item_id]
    save_db(db)
    return RedirectResponse(
        url=f"/admin?password={password}&msg=rejected", status_code=303
    )
