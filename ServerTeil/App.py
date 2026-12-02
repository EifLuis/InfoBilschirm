import json
import os
import subprocess
import uuid
from functools import wraps
from pathlib import Path
from flask import (
    Flask, flash, jsonify, redirect, render_template,
    render_template_string, request, send_from_directory, session, url_for
)
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "schule-infobildschirm-secret")
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100 MB Upload-Limit
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "schule123")

DATA_DIR = Path("/app/data")
MEDIA_DIR = DATA_DIR / "media"
PAGES_DIR = DATA_DIR / "pages"
CONFIG_FILE = DATA_DIR / "config.json"

for d in (DATA_DIR, MEDIA_DIR, PAGES_DIR):
    d.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG = {
    "version": 1,
    "intro": {"enabled": False, "duration": 2, "filename": ""},
    "vplan": {"enabled": True, "url": "", "duration": 30},
    "events": {"enabled": True, "url": "", "duration": 20},
    "news": [],
}


def load_config():
    if not CONFIG_FILE.exists():
        save_config(DEFAULT_CONFIG.copy())
        return json.loads(json.dumps(DEFAULT_CONFIG))
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    merged["version"] = data.get("version", 1)
    for key in ("intro", "vplan", "events"):
        merged[key].update(data.get(key, {}))
    merged["news"] = data.get("news", [])
    return merged


def save_config(cfg):
    cfg["version"] = cfg.get("version", 0) + 1
    tmp = CONFIG_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_FILE)


def build_playlist(cfg):
    items = []
    v = cfg["version"]

    intro = cfg["intro"]
    if intro.get("enabled") and intro.get("filename") and intro.get("duration", 0) > 0:
        if (MEDIA_DIR / intro["filename"]).exists():
            items.append({
                "type": "intro",
                "label": "Intro-Video",
                "url": f"/view/intro?v={v}",
                "duration": int(intro["duration"]),
            })

    vplan = cfg["vplan"]
    if vplan.get("enabled") and vplan.get("url", "").strip() and vplan.get("duration", 0) > 0:
        items.append({
            "type": "web",
            "label": "Vertretungsplan",
            "url": vplan["url"].strip(),
            "duration": int(vplan["duration"]),
        })

    events = cfg["events"]
    if events.get("enabled") and events.get("url", "").strip() and events.get("duration", 0) > 0:
        items.append({
            "type": "web",
            "label": "Veranstaltungen",
            "url": events["url"].strip(),
            "duration": int(events["duration"]),
        })

    for n in cfg.get("news", []):
        if n.get("enabled") and int(n.get("duration", 0)) > 0:
            for idx, page in enumerate(n.get("pages", []), start=1):
                if (PAGES_DIR / page).exists():
                    items.append({
                        "type": "image",
                        "label": f"{n['name']} (Seite {idx})",
                        "url": f"/view/image/{page}",
                        "duration": int(n["duration"]),
                    })
    return items


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


@app.route("/")
def index():
    return redirect(url_for("admin"))


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        if request.form.get("password") == ADMIN_PASSWORD:
            session["logged_in"] = True
            return redirect(url_for("admin"))
        error = "Falsches Passwort."
    return render_template_string("""
    <!DOCTYPE html><html lang="de"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Infobildschirm Login</title>
    <style>
      body{font-family:system-ui,sans-serif;background:#0f172a;color:#f8fafc;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}
      .box{background:#1e293b;padding:2rem;border-radius:12px;width:100%;max-width:340px;box-shadow:0 10px 25px rgba(0,0,0,.4)}
      h1{margin:0 0 1.2rem;font-size:1.3rem}
      input{width:100%;padding:.7rem;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#fff;box-sizing:border-box;margin-bottom:1rem;font-size:1rem}
      button{width:100%;padding:.75rem;border:0;border-radius:8px;background:#3b82f6;color:#fff;font-weight:600;cursor:pointer;font-size:1rem}
      button:hover{background:#2563eb}
      .err{color:#fca5a5;margin-bottom:1rem;font-size:.9rem}
    </style></head><body><form class="box" method="post">
      <h1>Infobildschirm Login</h1>
      {% if error %}<div class="err">{{ error }}</div>{% endif %}
      <input type="password" name="password" placeholder="Passwort" autofocus required>
      <button type="submit">Anmelden</button>
    </form></body></html>
    """, error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/admin")
@login_required
def admin():
    cfg = load_config()
    playlist = build_playlist(cfg)
    return render_template("admin.html", cfg=cfg, playlist=playlist)


@app.route("/admin/settings", methods=["POST"])
@login_required
def update_settings():
    cfg = load_config()

    cfg["intro"]["enabled"] = "intro_enabled" in request.form
    cfg["intro"]["duration"] = max(1, int(request.form.get("intro_duration") or 2))

    if request.form.get("delete_intro") == "1" and cfg["intro"].get("filename"):
        old = MEDIA_DIR / cfg["intro"]["filename"]
        if old.exists():
            old.unlink()
        cfg["intro"]["filename"] = ""
        cfg["intro"]["enabled"] = False

    video = request.files.get("intro_file")
    if video and video.filename:
        ext = Path(secure_filename(video.filename)).suffix.lower()
        if ext in (".mp4", ".webm", ".ogg", ".mov"):
            if cfg["intro"].get("filename"):
                old = MEDIA_DIR / cfg["intro"]["filename"]
                if old.exists():
                    old.unlink()
            new_name = f"intro_{uuid.uuid4().hex[:8]}{ext}"
            video.save(MEDIA_DIR / new_name)
            cfg["intro"]["filename"] = new_name
            cfg["intro"]["enabled"] = True
        else:
            flash("Bitte ein gültiges Video hochladen (.mp4, .webm).", "error")

    cfg["vplan"]["enabled"] = "vplan_enabled" in request.form
    cfg["vplan"]["url"] = request.form.get("vplan_url", "").strip()
    cfg["vplan"]["duration"] = max(1, int(request.form.get("vplan_duration") or 30))

    cfg["events"]["enabled"] = "events_enabled" in request.form
    cfg["events"]["url"] = request.form.get("events_url", "").strip()
    cfg["events"]["duration"] = max(1, int(request.form.get("events_duration") or 20))

    save_config(cfg)
    flash("Einstellungen gespeichert – alle Bildschirme aktualisieren sich automatisch.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/news/upload", methods=["POST"])
@login_required
def upload_news():
    file = request.files.get("news_file")
    duration = max(1, int(request.form.get("news_duration") or 15))
    if not file or not file.filename:
        flash("Keine Datei ausgewählt.", "error")
        return redirect(url_for("admin"))

    orig_name = secure_filename(file.filename)
    ext = Path(orig_name).suffix.lower()
    item_id = uuid.uuid4().hex[:10]
    pages = []

    if ext == ".pdf":
        tmp_pdf = DATA_DIR / f"tmp_{item_id}.pdf"
        file.save(tmp_pdf)
        try:
            prefix = str(PAGES_DIR / item_id)
            subprocess.run(
                ["pdftoppm", "-png", "-r", "180", str(tmp_pdf), prefix],
                check=True,
                capture_output=True,
            )
            generated = list(PAGES_DIR.glob(f"{item_id}-*.png"))
            generated.sort(key=lambda p: int(p.stem.rsplit("-", 1)[-1]))
            pages = [p.name for p in generated]
        except Exception as e:
            flash(f"PDF konnte nicht verarbeitet werden: {e}", "error")
            return redirect(url_for("admin"))
        finally:
            if tmp_pdf.exists():
                tmp_pdf.unlink()
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        target_name = f"{item_id}-1{ext}"
        file.save(PAGES_DIR / target_name)
        pages = [target_name]
    else:
        flash("Nur PDF, PNG, JPG oder WEBP erlaubt.", "error")
        return redirect(url_for("admin"))

    if not pages:
        flash("Keine Seiten in der Datei gefunden.", "error")
        return redirect(url_for("admin"))

    cfg = load_config()
    cfg["news"].append({
        "id": item_id,
        "name": orig_name,
        "enabled": True,
        "duration": duration,
        "pages": pages,
    })
    save_config(cfg)
    flash(f"'{orig_name}' ({len(pages)} Seite(n)) erfolgreich hinzugefügt.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/news/<item_id>/update", methods=["POST"])
@login_required
def update_news(item_id):
    cfg = load_config()
    for item in cfg["news"]:
        if item["id"] == item_id:
            item["duration"] = max(1, int(request.form.get("duration") or 15))
            item["enabled"] = "enabled" in request.form
            break
    save_config(cfg)
    flash("News-Eintrag aktualisiert.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/news/<item_id>/move/<direction>", methods=["POST"])
@login_required
def move_news(item_id, direction):
    cfg = load_config()
    news = cfg["news"]
    idx = next((i for i, x in enumerate(news) if x["id"] == item_id), None)
    if idx is not None:
        if direction == "up" and idx > 0:
            news[idx - 1], news[idx] = news[idx], news[idx - 1]
            save_config(cfg)
        elif direction == "down" and idx < len(news) - 1:
            news[idx + 1], news[idx] = news[idx], news[idx + 1]
            save_config(cfg)
    return redirect(url_for("admin"))


@app.route("/admin/news/<item_id>/delete", methods=["POST"])
@login_required
def delete_news(item_id):
    cfg = load_config()
    kept = []
    for item in cfg["news"]:
        if item["id"] == item_id:
            for p in item.get("pages", []):
                fp = PAGES_DIR / p
                if fp.exists():
                    fp.unlink()
        else:
            kept.append(item)
    cfg["news"] = kept
    save_config(cfg)
    flash("News-Eintrag gelöscht.", "ok")
    return redirect(url_for("admin"))


# --- API & Vollbild-Ansichten für die 3 Bildschirme ---

@app.route("/api/playlist")
def api_playlist():
    cfg = load_config()
    return jsonify({"version": cfg["version"], "items": build_playlist(cfg)})


@app.route("/view/intro")
def view_intro():
    cfg = load_config()
    fname = cfg["intro"].get("filename", "")
    return render_template_string("""
    <!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><style>
      *{margin:0;padding:0;box-sizing:border-box}
      html,body{width:100vw;height:100vh;overflow:hidden;background:#000}
      video{width:100vw;height:100vh;object-fit:contain;display:block}
    </style></head><body>
      {% if fname %}
      <video src="/media/intro/{{ fname }}" autoplay muted playsinline></video>
      {% endif %}
    </body></html>
    """, fname=fname)


@app.route("/view/image/<path:filename>")
def view_image(filename):
    return render_template_string("""
    <!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><style>
      *{margin:0;padding:0;box-sizing:border-box}
      html,body{width:100vw;height:100vh;overflow:hidden;background:#000;display:flex;align-items:center;justify-content:center}
      img{max-width:100vw;max-height:100vh;width:100%;height:100%;object-fit:contain;display:block}
    </style></head><body>
      <img src="/media/pages/{{ filename }}" alt="">
    </body></html>
    """, filename=filename)


@app.route("/view/empty")
def view_empty():
    return render_template_string("""
    <!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><style>
      body{margin:0;width:100vw;height:100vh;background:#0f172a;color:#cbd5e1;font-family:system-ui,sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}
      h1{font-size:2.2rem;margin-bottom:.5rem;color:#fff}
    </style></head><body>
      <h1>Infobildschirm bereit</h1>
      <p>Bitte Inhalte im Admin-Panel unter <strong>/admin</strong> konfigurieren.</p>
    </body></html>
    """)


@app.route("/media/intro/<path:filename>")
def media_intro(filename):
    return send_from_directory(MEDIA_DIR, filename)


@app.route("/media/pages/<path:filename>")
def media_pages(filename):
    return send_from_directory(PAGES_DIR, filename)