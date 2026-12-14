import json
import os
import requests
import yt_dlp
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

app = FastAPI()
templates = Jinja2Templates(directory="templates")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
DATA_FILE = "videos.json"


def load_data():
    if not os.path.exists(DATA_FILE):
        return {"pending": [], "approved": []}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    data = load_data()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"approved": data.get("approved", [])},
    )


@app.post("/submit")
async def submit_link(request: Request, url: str = Form(...)):
    url = url.strip()
    data = load_data()
    if url:
        data["pending"].append({"url": url})
        save_data(data)
    return RedirectResponse(url="/", status_code=303)


@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, password: str = ""):
    if password != ADMIN_PASSWORD:
        return templates.TemplateResponse(
            request=request,
            name="admin.html",
            context={"authenticated": False, "pending": [], "password": ""},
        )
    data = load_data()
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "authenticated": True,
            "pending": data.get("pending", []),
            "password": password,
        },
    )


@app.post("/approve")
async def approve_video(index: int = Form(...), password: str = Form(...)):
    if password != ADMIN_PASSWORD:
        return RedirectResponse(url="/admin", status_code=303)

    data = load_data()
    pending = data.get("pending", [])
    if 0 <= index < len(pending):
        item = pending.pop(index)
        url = item["url"]

        ydl_opts = {
            "format": "best[ext=mp4]/best",
            "outtmpl": "/tmp/video.%(ext)s",
            "noplaylist": True,
            "quiet": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            file_path = ydl.prepare_filename(info)
            title = info.get("title", "Video")

        if BOT_TOKEN and CHANNEL_ID and os.path.exists(file_path):
            with open(file_path, "rb") as vid:
                requests.post(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo",
                    data={"chat_id": CHANNEL_ID, "caption": title[:1000]},
                    files={"video": vid},
                    timeout=120,
                )
            os.remove(file_path)

        data.setdefault("approved", []).append({"url": url, "title": title})
        save_data(data)

    return RedirectResponse(url=f"/admin?password={password}", status_code=303)


@app.post("/reject")
async def reject_video(index: int = Form(...), password: str = Form(...)):
    if password != ADMIN_PASSWORD:
        return RedirectResponse(url="/admin", status_code=303)

    data = load_data()
    pending = data.get("pending", [])
    if 0 <= index < len(pending):
        pending.pop(index)
        save_data(data)

    return RedirectResponse(url=f"/admin?password={password}", status_code=303)
