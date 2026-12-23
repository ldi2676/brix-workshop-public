"""Single-process, bounded file job queue. Never changes original inputs."""
import csv
import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import uuid
import time
from pathlib import Path
from nas import archive_name, key_for, digest

GIB = 1024 ** 3
FOLDERS = ("00_SHARED", "01_SORT", "02_MP3", "03_MP4_720P", "04_JPG", "05_RESULTS")
MODES = {
    "01_SORT": "sort", "02_MP3": "mp3", "03_MP4_720P": "video", "04_JPG": "jpg",
}
TYPES = {
    "Images": {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".heic", ".svg", ".psd"},
    "Video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".pptx", ".hwp", ".hwpx", ".ppt", ".txt", ".md", ".csv", ".odt"},
    "Archives": {".zip", ".7z", ".rar", ".gz", ".tar"},
}
MEDIA = TYPES["Video"] | TYPES["Audio"]
IMAGES = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"}

def category(suffix):
    return next((name for name, exts in TYPES.items() if suffix.lower() in exts), "Other")

def stamp(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode):
        raise ValueError("not regular file")
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

def copy_snapshot(source, dest, before):
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns) != before:
            raise ValueError("changed")
        with os.fdopen(fd, "rb", closefd=False) as src, open(dest, "xb") as out:
            h = hashlib.sha256()
            n = 0
            while chunk := src.read(1024*1024):
                n += len(chunk)
                if n > before[2]:
                    raise ValueError("changed size")
                out.write(chunk)
                h.update(chunk)
            out.flush()
            os.fsync(out.fileno())
        if n != before[2] or stamp(source) != before:
            raise ValueError("changed during copy")
        return h.hexdigest()
    finally:
        os.close(fd)

class Workshop:
    def __init__(self, root, max_size=4*GIB, spool_limit=16*GIB, reserve=20*GIB, stable=40):
        self.root = Path(root)
        self.sync = self.root / "sync"
        self.state = self.root / "state"
        self.pending = self.state / "pending"
        self.tmp = self.state / "tmp"
        self.cfg = self.root / "private" / "nas.json"
        self.max_size, self.spool_limit, self.reserve, self.stable = max_size, spool_limit, reserve, stable
        for d in (self.sync, self.state, self.pending, self.tmp, *(self.sync / f for f in FOLDERS)):
            if d.is_symlink():
                raise ValueError(f"symlinked folder: {d}")
            d.mkdir(parents=True, exist_ok=True)
        for d in self.tmp.iterdir():
            if d.is_file() and not d.is_symlink():
                d.unlink()
        self.db = sqlite3.connect(self.state / "queue.sqlite3", timeout=15)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, rel TEXT NOT NULL, sha TEXT NOT NULL, bytes INTEGER NOT NULL,
            mode TEXT NOT NULL, result TEXT NOT NULL DEFAULT 'waiting', backed INTEGER NOT NULL DEFAULT 0,
            created REAL NOT NULL, error TEXT NOT NULL DEFAULT '', attempted REAL NOT NULL DEFAULT 0
        )""")
        self.db.execute("CREATE TABLE IF NOT EXISTS seen (rel TEXT PRIMARY KEY, stamp TEXT NOT NULL, sha TEXT)")
        if "sha" not in {row[1] for row in self.db.execute("PRAGMA table_info(seen)")}:
            self.db.execute("ALTER TABLE seen ADD COLUMN sha TEXT")
        if "archive_error" not in {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}:
            self.db.execute("ALTER TABLE jobs ADD COLUMN archive_error TEXT NOT NULL DEFAULT ''")
        self.db.commit()
        # Remove only orphan staging blobs with our exact generated naming convention.
        import re
        for p in self.pending.iterdir():
            if re.fullmatch(r"[0-9a-f]{64}\.(bin|json)", p.name) and p.is_file() and not p.is_symlink():
                row = self.db.execute("SELECT backed FROM jobs WHERE id=?", (p.stem,)).fetchone()
                if not row or row[0]:
                    p.unlink()
        self.observed = {}
        self.last_nas = 0
        self.last_warn = 0

    def paths(self):
        for folder in FOLDERS:
            base = self.sync / folder
            if not base.is_dir() or base.is_symlink():
                continue
            for directory, dirs, files in os.walk(base, followlinks=False):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(directory)/d).is_symlink())
                for name in sorted(files):
                    if name.startswith(".") or name.endswith((".part", ".partial", ".tmp", ".crdownload")):
                        continue
                    p = Path(directory)/name
                    if not p.is_symlink():
                        yield p

    def enough(self, size):
        used = sum(p.stat().st_size for p in self.pending.glob("*.bin") if p.is_file() and not p.is_symlink())
        return used + size <= self.spool_limit and shutil.disk_usage(self.state).free > self.reserve + size

    def scan(self):
        now = time.monotonic()
        existing = set()
        # Limit expensive copies per polling cycle; other items are revisited.
        staged = 0
        for path in self.paths():
            rel = path.relative_to(self.sync).as_posix()
            existing.add(rel)
            try:
                if path.resolve() != path.absolute():
                    continue
                s = stamp(path)
                sig = json.dumps(s)
                seen = self.db.execute("SELECT stamp,sha FROM seen WHERE rel=?", (rel,)).fetchone()
                if seen and seen[0] == sig and seen[1]:
                    continue
                observation = self.observed.get(rel)
                if not observation or observation[0] != s:
                    self.observed[rel] = (s, now)
                    continue
                if now - observation[1] < self.stable or staged >= 8:
                    continue
                if s[2] > self.max_size or not self.enough(s[2]):
                    if now - self.last_warn >= 60:
                        print("File skipped for now: file/spool/free-space limit")
                        self.last_warn = now
                    continue
                temp = self.tmp / (uuid.uuid4().hex + ".bin")
                try:
                    sha = copy_snapshot(path, temp, s)
                    jid = key_for(rel, sha)
                    old = self.db.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone()
                    if not old:
                        blob = self.pending / (jid + ".bin")
                        meta = self.pending / (jid + ".json")
                        os.replace(temp, blob)
                        mode = MODES.get(rel.split("/")[0], "none")
                        meta.write_text(json.dumps({"relative_path":rel,"sha256":sha,"bytes":s[2],"archive_name":archive_name(rel,sha)},ensure_ascii=False), encoding="utf-8")
                        self.db.execute("INSERT INTO jobs(id,rel,sha,bytes,mode,created) VALUES(?,?,?,?,?,?)", (jid,rel,sha,s[2],mode,time.time()))
                        staged += 1
                    self.db.execute("INSERT OR REPLACE INTO seen(rel,stamp,sha) VALUES(?,?,?)", (rel,sig,sha))
                    self.db.commit()
                finally:
                    temp.unlink(missing_ok=True)
            except (OSError, ValueError) as exc:
                print("Scan deferred:", type(exc).__name__)
        self.observed = {rel:val for rel,val in self.observed.items() if rel in existing}
        removed = [(rel,) for (rel,) in self.db.execute("SELECT rel FROM seen") if rel not in existing]
        if removed:
            self.db.executemany("DELETE FROM seen WHERE rel=?", removed)
            self.db.commit()
        self.write_duplicate_report()

    def write_duplicate_report(self):
        groups = duplicate_groups(self.db)
        if not groups:
            return
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(["SHA-256", "Copies", "File"])
        for group in groups:
            for rel in group["paths"]:
                writer.writerow([group["sha"], len(group["paths"]), rel])
        contents = buffer.getvalue().encode("utf-8-sig")
        report_id = hashlib.sha256(contents).hexdigest()[:20]
        results = self.sync / "05_RESULTS"
        folder = results / "Duplicates"
        if results.is_symlink() or folder.is_symlink():
            return
        try:
            folder.mkdir(exist_ok=True)
            dest = folder / f"BRIX-Duplicates--{report_id}.csv"
            if dest.exists() or dest.is_symlink():
                return
            temp = folder / ("." + uuid.uuid4().hex + ".partial")
            try:
                with temp.open("xb") as stream:
                    stream.write(contents)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(temp, dest)
            finally:
                temp.unlink(missing_ok=True)
            print("Duplicate report created")
        except OSError as exc:
            print("Duplicate report deferred:", type(exc).__name__)

    def result_path(self, rel, sha, mode):
        source = Path(rel)
        if mode == "sort":
            folder, ext = category(source.suffix), source.suffix
        else:
            folder, ext = {"mp3":("MP3",".mp3"),"video":("MP4_720P",".mp4"),"jpg":("JPG",".jpg")}[mode]
        base = self.sync / "05_RESULTS"
        dest = base / folder
        if base.is_symlink() or dest.is_symlink():
            raise ValueError("unsafe results folder")
        dest.mkdir(exist_ok=True)
        # avoid dropping the final identifier through names containing dots
        from nas import safe_name
        import re
        ext = ext if re.fullmatch(r"\.[A-Za-z0-9]{1,12}",ext) else ""
        name = safe_name(source.stem) + "--" + key_for(rel,sha)[:20] + ext
        return dest / name

    def process_one(self):
        row = self.db.execute("SELECT id,rel,sha,mode FROM jobs WHERE result='waiting' ORDER BY created LIMIT 1").fetchone()
        if not row:
            return
        jid, rel, sha, mode = row
        source = self.pending / (jid + ".bin")
        if mode == "none":
            self.db.execute("UPDATE jobs SET result='done' WHERE id=?", (jid,))
            self.db.commit()
            return
        suffix = Path(rel).suffix.lower()
        temp = None
        try:
            if mode == "mp3" and suffix not in MEDIA or mode == "video" and suffix not in TYPES["Video"] or mode == "jpg" and suffix not in IMAGES:
                raise ValueError("unsupported input type")
            if shutil.disk_usage(self.state).free < self.reserve + 2*self.max_size:
                return
            dest = self.result_path(rel,sha,mode)
            if dest.exists() or dest.is_symlink():
                # Existing destination could be a user file. Do not overwrite.
                raise FileExistsError("result already exists")
            temp = self.tmp / (jid + dest.suffix)
            if mode == "sort":
                shutil.copyfile(source,temp)
            else:
                args = ["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-y","-threads","2","-filter_threads","1","-protocol_whitelist","file,pipe","-format_whitelist","mov,matroska,webm,avi,mpegts,mp3,wav,flac,ogg,aac,asf,image2,jpeg_pipe,png_pipe,bmp_pipe,gif,webp_pipe,tiff_pipe","-i",str(source),"-map_metadata","-1"]
                args += {
                    "mp3":["-map","0:a:0","-vn","-c:a","libmp3lame","-b:a","192k"],
                    "video":["-map","0:v:0","-map","0:a:0?","-vf","scale=w='min(1280,iw)':h='min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2","-c:v","libx264","-preset","veryfast","-crf","24","-c:a","aac","-b:a","128k","-movflags","+faststart"],
                    "jpg":["-map","0:v:0","-frames:v","1","-vf","scale=w='min(1920,iw)':h='min(1920,ih)':force_original_aspect_ratio=decrease","-q:v","3"],
                }[mode]
                args += ["-threads","2","-fs",str(self.max_size+1),str(temp)]
                subprocess.run(args,check=True,timeout=3600,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if (mode != "sort" and temp.stat().st_size <= 0) or temp.stat().st_size > self.max_size:
                raise ValueError("empty or output too large")
            # Container mounts may be separate; stage within results dir then use no-overwrite hard link.
            staged = dest.parent / ("." + jid + "." + uuid.uuid4().hex + ".partial")
            created = False
            try:
                with open(temp,"rb") as src, open(staged,"xb") as out:
                    created = True
                    shutil.copyfileobj(src,out,1024*1024)
                    out.flush()
                    os.fsync(out.fileno())
                os.link(staged,dest)
            finally:
                # Only our own staging path; avoid removing a pre-existing item.
                if created and staged.is_file() and not staged.is_symlink():
                    staged.unlink()
            self.db.execute("UPDATE jobs SET result='done',error='' WHERE id=?", (jid,))
            print("Job completed:", mode)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.db.execute("UPDATE jobs SET result='failed',error=? WHERE id=?", (type(exc).__name__ + ": " + str(exc)[:150],jid))
            print("Job failed:",mode,type(exc).__name__)
        finally:
            if temp:
                temp.unlink(missing_ok=True)
            self.db.commit()

    def archive_one(self, interval=30):
        if not self.cfg.is_file() or time.monotonic()-self.last_nas < interval:
            return
        self.last_nas = time.monotonic()
        row = self.db.execute("SELECT id,rel,sha FROM jobs WHERE backed=0 AND result!='waiting' ORDER BY attempted,created LIMIT 1").fetchone()
        if not row:
            return
        jid, rel, sha = row
        try:
            cfg = json.loads(self.cfg.read_text(encoding="utf-8"))
            if not cfg.get("interfaces"):
                with socket.create_connection((cfg["server"],445),timeout=3):
                    pass
            self.db.execute("UPDATE jobs SET attempted=? WHERE id=?", (time.time(),jid))
            self.db.commit()
            proc = subprocess.run([sys.executable,str(Path(__file__).with_name("nas.py")),str(self.cfg),str(self.pending/(jid+".bin")),rel,sha,str(self.pending/(jid+".json"))],timeout=900,capture_output=True,text=True)
            if proc.returncode:
                # nas.py emits an exception class only, never credentials.
                error = proc.stderr.strip()[:100] or "SMB transfer failed"
                self.db.execute("UPDATE jobs SET archive_error=? WHERE id=?", (error, jid))
                self.db.commit()
                print("NAS archive deferred:", error)
                return
            self.db.execute("UPDATE jobs SET backed=1,archive_error='' WHERE id=?", (jid,))
            self.db.commit()
            for ext in (".bin",".json"):
                (self.pending/(jid+ext)).unlink(missing_ok=True)
            print("NAS archive verified")
            return True
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            self.db.execute("UPDATE jobs SET archive_error=? WHERE id=?", (type(exc).__name__, jid))
            self.db.commit()
            print("NAS offline or unavailable; retry later:",type(exc).__name__)

    def status(self):
        return self.db.execute("SELECT result,backed,count(*) FROM jobs GROUP BY result,backed").fetchall()

def duplicate_groups(db):
    rows = db.execute("""SELECT sha, rel FROM seen
        WHERE sha IS NOT NULL AND rel NOT LIKE '05_RESULTS/%'
          AND sha IN (SELECT sha FROM seen WHERE sha IS NOT NULL
              AND rel NOT LIKE '05_RESULTS/%' GROUP BY sha HAVING count(*) > 1)
        ORDER BY sha, rel""")
    groups = {}
    for sha, rel in rows:
        groups.setdefault(sha, []).append(rel)
    return [{"sha": sha, "paths": paths} for sha, paths in groups.items()]


def main():
    w = Workshop(os.environ.get("DATA_ROOT","/data"), int(os.environ.get("MAX_FILE_GIB","4"))*GIB,
        int(os.environ.get("SPOOL_GIB","16"))*GIB, int(os.environ.get("RESERVE_GIB","20"))*GIB,
        int(os.environ.get("STABLE_SECONDS","40")))
    if os.environ.get("WORKSHOP_WEB_PORT"):
        from web import start_web
        start_web(w)
    print("Workshop started. Originals remain untouched.")
    while True:
        w.scan()
        # Drain simple bookkeeping and sorting in a batch, plus one media conversion.
        for _ in range(8):
            row = w.db.execute("SELECT mode FROM jobs WHERE result='waiting' ORDER BY created LIMIT 1").fetchone()
            if not row:
                break
            w.process_one()
            if row[0] in ("mp3", "video", "jpg"):
                break
        for attempt in range(6):
            if not w.archive_one(interval=30 if attempt == 0 else 0):
                break
        time.sleep(int(os.environ.get("POLL_SECONDS","20")))

if __name__ == "__main__":
    main()
