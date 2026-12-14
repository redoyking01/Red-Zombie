from datetime import datetime
import json
import os
import uuid
import requests
import yt_dlp
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

app = FastAPI()
templates = Jinja2Templates(directory="templates")

DB_FILE = "videos.json"
MEDIA_DIR = "/tmp/videos"
os.makedirs(MEDIA_DIR, exist_ok=True)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123").strip()


def load_data():
    if not os.path.exists(DB_FILE):
        return {"pending": [], "approved": []}
    with open(DB_FILE, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError:
            return {"pending": [], "approved": []}
    data.setdefault("pending", [])
    data.setdefault("approved", [])

    changed = False
    for item in data["pending"]:
        if isinstance(item, dict) and not item.get("id"):
            item["id"] = str(uuid.uuid4())
            changed = True
    if changed:
        save_data(data)

    return data


def save_data(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def cleanup_temp_files(prefix: str):
    for fname in os.listdir(MEDIA_DIR):
        if fname.startswith(prefix):
            fpath = os.path.join(MEDIA_DIR, fname)
            try:
                if os.path.exists(fpath):
                    os.remove(fpath)
            except Exception as e:
                print(f"CLEANUP ERROR ({fpath}): {e}")


@app.get("/", response_class=HTMLResponse)
async def home(request: Request, submitted: int = 0):
    data = load_data()
    success_msg = "✅ লিংকটি অনুমোদনের জন্য জমা হয়েছে!" if submitted else ""
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "videos": data.get("approved", []),
            "success": success_msg,
        },
    )


@app.post("/submit")
async def submit_link(
    request: Request,
    link: str = Form(...),
    note: str = Form(""),
):
    clean_link = link.strip()
    clean_note = note.strip()
    if clean_link:
        data = load_data()
        data["pending"].append({
            "id": str(uuid.uuid4()),
            "url": clean_link,
            "note": clean_note,
            "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        })
        save_data(data)
    return RedirectResponse(url="/?submitted=1", status_code=303)


@app.api_route("/admin", methods=["GET", "POST"], response_class=HTMLResponse)
async def admin_page(request: Request, password: str = ""):
    if not password and request.method == "POST":
        form = await request.form()
        password = str(form.get("password") or "")
    password = password.strip()

    if not password or password != ADMIN_PASSWORD:
        return templates.TemplateResponse(
            request=request,
            name="admin.html",
            context={
                "authorized": False,
                "pending": [],
                "approved": [],
                "password": "",
            },
        )

    data = load_data()
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "authorized": True,
            "pending": data.get("pending", []),
            "approved": data.get("approved", []),
            "password": password,
        },
    )


async def _handle_approve(item_id: str, password: str):
    password = password.strip()
    if password != ADMIN_PASSWORD:
        return RedirectResponse(url="/admin", status_code=303)

    data = load_data()
    pending = data.get("pending", [])
    target_index = next(
        (i for i, item in enumerate(pending) if str(item.get("id")) == str(item_id)),
        -1,
    )

    if target_index != -1:
        item = pending.pop(target_index)
        url = item.get("url", "")
        note = item.get("note", "")
        vid_id = uuid.uuid4().hex[:10]

        ydl_opts = {
            "format": "best[ext=mp4]/best",
            "outtmpl": os.path.join(MEDIA_DIR, f"{vid_id}.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
        }
        title = note or "Video"
        file_path = None
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                file_path = ydl.prepare_filename(info)
                title = info.get("title") or title
            print(f"YTDLP SUCCESS: {file_path} | title={title}")
        except Exception as e:
            print(f"YTDLP ERROR: {e}")
            file_path = None

        try:
            if file_path and os.path.exists(file_path):
                if BOT_TOKEN and CHANNEL_ID:
                    caption_lines = [f"🎬 {title}"]
                    if note:
                        caption_lines.append(f"📝 {note}")
                    if url:
                        caption_lines.append(f"🔗 {url}")
                    caption = "\n".join(caption_lines)[:1000]

                    try:
                        with open(file_path, "rb") as vid:
                            resp = requests.post(
                                f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo",
                                data={"chat_id": CHANNEL_ID, "caption": caption},
                                files={"video": vid},
                                timeout=180,
                            )
                        print(f"TG STATUS: {resp.status_code} | {resp.text}")
                    except Exception as e:
                        print(f"TG ERROR: {e}")
                else:
                    print("TG SKIPPED: BOT_TOKEN or CHANNEL_ID missing")
        finally:
            cleanup_temp_files(vid_id)

        data.setdefault("approved", []).append({
            "url": url,
            "title": title,
            "note": note,
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        })
        save_data(data)

    return RedirectResponse(url=f"/admin?password={password}", status_code=303)


async def _handle_reject(item_id: str, password: str):
    password = password.strip()
    if password != ADMIN_PASSWORD:
        return RedirectResponse(url="/admin", status_code=303)

    data = load_data()
    pending = data.get("pending", [])
    new_pending = [
        item for item in pending if str(item.get("id")) != str(item_id)
    ]
    if len(new_pending) != len(pending):
        data["pending"] = new_pending
        save_data(data)

    return RedirectResponse(url=f"/admin?password={password}", status_code=303)


@app.post("/admin/approve")
async def admin_approve(item_id: str = Form(...), password: str = Form(...)):
    return await _handle_approve(item_id, password)


@app.post("/approve")
async def approve_alias(item_id: str = Form(...), password: str = Form(...)):
    return await _handle_approve(item_id, password)


@app.post("/admin/reject")
async def admin_reject(item_id: str = Form(...), password: str = Form(...)):
    return await _handle_reject(item_id, password)


@app.post("/reject")
async def reject_alias(item_id: str = Form(...), password: str = Form(...)):
    return await _handle_reject(item_id, password)
