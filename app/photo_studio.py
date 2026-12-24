"""Owner-scoped immutable photo library."""
import uuid
from pathlib import Path
from fastapi import APIRouter, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from . import studio_casting as db, phase2_studio as p
from .avatar_studio import validate_photo

router = APIRouter()
CATEGORIES = ("All", "Characters", "Locations", "Thumbnails")
LIMIT = 10 * 1024 * 1024


def owner(request):
    if not getattr(request.state, "user", None):
        raise HTTPException(401, "Login required")
    return p._owner(request)


def schema():
    with db._connect() as c:
        c.execute("CREATE TABLE IF NOT EXISTS photo_albums (id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL)")
        c.execute("""CREATE TABLE IF NOT EXISTS photo_assets (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL,
            category TEXT NOT NULL, path TEXT NOT NULL, mime TEXT NOT NULL,
            album TEXT, favorite INTEGER DEFAULT 0, trash INTEGER DEFAULT 0,
            parent TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")


def root():
    path = db._db_path().parent / "photo_studio"
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_name(name):
    if not name or "/" in name or chr(92) in name or ".." in name:
        raise HTTPException(415, "Unsafe filename")
    return name


def photo_row(c, user, ident):
    row = c.execute("SELECT * FROM photo_assets WHERE id=? AND owner=?", (ident, user)).fetchone()
    if not row:
        raise HTTPException(404, "Photo not found")
    return row


def save_photo(user, raw, mime, title, category="All", parent=None):
    validate_photo(raw, mime)
    if category not in CATEGORIES:
        raise HTTPException(422, "Invalid category")
    schema()
    ident = uuid.uuid4().hex
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[mime]
    path = root() / (ident + ext)
    with path.open("xb") as out:
        out.write(raw)
    try:
        with db._connect() as c:
            if parent:
                photo_row(c, user, parent)
            c.execute("INSERT INTO photo_assets(id,owner,title,category,path,mime,parent) VALUES(?,?,?,?,?,?,?)",
                      (ident,user,title[:200],category,path.name,mime,parent))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return ident


@router.get("/photos", include_in_schema=False)
def page(request: Request):
    if not getattr(request.state, "user", None):
        return RedirectResponse("/login", status_code=303)
    return FileResponse(Path(__file__).parent / "static/photo_studio.html")


@router.get("/api/photos")
def listing(request: Request):
    user = owner(request)
    schema()
    with db._connect() as c:
        rows = c.execute("SELECT id,title,category,album,favorite,trash,parent,created FROM photo_assets WHERE owner=? ORDER BY created DESC", (user,)).fetchall()
        albums = c.execute("SELECT id,name FROM photo_albums WHERE owner=?", (user,)).fetchall()
    return {"photos": [dict(r) for r in rows], "albums": [dict(r) for r in albums]}


@router.post("/api/photos")
async def upload(request: Request, photo: UploadFile = File(...),
                 title: str = Form("Photo"), category: str = Form("All"),
                 parent: str = Form("")):
    user = owner(request)
    safe_name(photo.filename)
    raw = await photo.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise HTTPException(413, "Photo too large")
    return {"id": save_photo(user, raw, photo.content_type, title, category, parent or None)}


@router.get("/api/photos/{ident}/file")
def file(ident: str, request: Request):
    user = owner(request)
    schema()
    with db._connect() as c:
        row = photo_row(c, user, ident)
    path = root() / row["path"]
    if path.resolve().parent != root().resolve() or not path.is_file():
        raise HTTPException(404, "File missing")
    return FileResponse(path, media_type=row["mime"])


@router.post("/api/photos/albums")
async def album(request: Request):
    user = owner(request)
    data = await request.json()
    name = str(data.get("name", "")).strip()[:100]
    if not name and not data.get("delete"):
        raise HTTPException(422, "Album name required")
    schema()
    ident = data.get("id") or uuid.uuid4().hex
    with db._connect() as c:
        if data.get("id"):
            if data.get("delete"):
                c.execute("UPDATE photo_assets SET album=NULL WHERE owner=? AND album=?", (user,ident))
                c.execute("DELETE FROM photo_albums WHERE owner=? AND id=?", (user,ident))
            else:
                c.execute("UPDATE photo_albums SET name=? WHERE owner=? AND id=?", (name,user,ident))
        else:
            c.execute("INSERT INTO photo_albums VALUES(?,?,?)", (ident,user,name))
    return {"id": ident}


@router.post("/api/photos/{ident}/update")
async def update(ident: str, request: Request):
    user = owner(request)
    data = await request.json()
    schema()
    with db._connect() as c:
        row = photo_row(c, user, ident)
        if "album" in data:
            aid = data["album"]
            if aid and not c.execute("SELECT 1 FROM photo_albums WHERE id=? AND owner=?", (aid,user)).fetchone():
                raise HTTPException(404, "Album not found")
            c.execute("UPDATE photo_assets SET album=? WHERE id=?", (aid or None,ident))
        for field in ("favorite", "trash"):
            if field in data:
                c.execute("UPDATE photo_assets SET " + field + "=? WHERE id=?", (int(bool(data[field])),ident))
        if "category" in data:
            if data["category"] not in CATEGORIES:
                raise HTTPException(422, "Invalid category")
            c.execute("UPDATE photo_assets SET category=? WHERE id=?", (data["category"],ident))
        if data.get("permanent"):
            if not row["trash"]:
                raise HTTPException(409, "Move to trash first")
            c.execute("DELETE FROM photo_assets WHERE id=?", (ident,))
            path = root() / row["path"]
            if path.resolve().parent == root().resolve():
                path.unlink(missing_ok=True)
    return {"ok": True}
