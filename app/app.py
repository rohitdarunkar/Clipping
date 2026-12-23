import base64, json, os, re, shutil, subprocess, threading, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from typing import Optional
from urllib.parse import urlparse

import imageio_ffmpeg
import requests
from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

BASE = Path(__file__).parent
JOBS_DIR = BASE / "jobs"
JOBS_DIR.mkdir(exist_ok=True)
API = "https://api.groq.com/openai/v1"
LLM = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
app = FastAPI()
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", os.getenv("CLIPPER_IP", "127.0.0.1")])


@app.middleware("http")
async def phone_pin(request, call_next):
    """Other devices on the Wi-Fi need the PIN (any username)."""
    if request.client.host != "127.0.0.1":
        try:
            sent = base64.b64decode(request.headers["authorization"].split()[1]).decode().split(":", 1)[1]
        except Exception:
            sent = ""
        pin = os.getenv("CLIPPER_PIN")
        if not pin or sent != pin:
            time.sleep(0.5)
            return Response("PIN needed", 401, {"WWW-Authenticate": 'Basic realm="Clipper PIN"'})
    return await call_next(request)

jobs = {}
for f in JOBS_DIR.glob("*/job.json"):
    j = json.loads(f.read_text(encoding="utf-8"))
    if j["status"] not in ("done", "failed"):
        j.update(status="failed", error="Stopped when the app was closed.")
    jobs[j["id"]] = j


def ffmpeg(*args, cwd=None):
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", *map(str, args)], check=True, cwd=cwd)


def groq(path, **kwargs):
    headers = {"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"}
    for _ in range(8):
        for f in kwargs.get("files", {}).values():
            f[1].seek(0)
        r = requests.post(API + path, headers=headers, timeout=300, **kwargs)
        if r.status_code != 429:
            break
        time.sleep(min(float(r.headers.get("retry-after", 20)), 90))
    if not r.ok:
        raise RuntimeError(f"Groq error {r.status_code}: {r.text[:300]}")
    return r.json()


def transcribe(video, folder):
    # 10-minute mono chunks stay well under the free tier's file size limit
    ffmpeg("-i", video, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
           "-f", "segment", "-segment_time", "600", folder / "audio%03d.mp3")
    segments, words = [], []
    for i, chunk in enumerate(sorted(folder.glob("audio*.mp3"))):
        with chunk.open("rb") as f:
            data = groq("/audio/transcriptions",
                        files={"file": (chunk.name, f)},
                        data={"model": "whisper-large-v3-turbo",
                              "response_format": "verbose_json",
                              "timestamp_granularities[]": ["word", "segment"]})
        for s in data.get("segments", []):
            segments.append((s["start"] + i * 600, s["end"] + i * 600, s["text"].strip()))
        words += [(w["start"] + i * 600, w["end"] + i * 600, w["word"].strip()) for w in data.get("words", [])]
    return segments, words


def find_moments(segments, span="20-60"):
    blocks, block = [], ""
    for start, end, text in segments:
        block += f"[{start:.0f}-{end:.0f}] {text}\n"
        if len(block) > 8000:
            blocks.append(block)
            block = ""
    if block:
        blocks.append(block)

    found = []
    for block in blocks:
        prompt = (
            "You pick clips for YouTube Shorts and Reels. From this timestamped "
            "transcript (seconds), choose up to 3 self-contained moments of " + span + " "
            "seconds with a strong opening line and a clear payoff. Skip weak material. "
            'Reply as JSON: {"clips":[{"start":0,"end":30,"score":1-100,'
            '"title":"...","reason":"...","mood":"motivational|confident|reflective|cheerful"}]}\n\n' + block
        )
        data = groq("/chat/completions", json={
            "model": LLM,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "reasoning_effort": "low",
            "max_completion_tokens": 2000,
        })
        found += json.loads(data["choices"][0]["message"]["content"]).get("clips", [])

    best = []
    for c in sorted(found, key=lambda c: -float(c.get("score", 0))):
        s, e = float(c["start"]), float(c["end"])
        if 5 < e - s <= 90 and all(e <= b["start"] or s >= b["end"] for b in best):
            best.append({**c, "start": s, "end": e})
    return best[:6]


def stamp(t):
    c = int(round(max(t, 0) * 100))
    return f"{c // 360000}:{c // 6000 % 60:02}:{c // 100 % 60:02}.{c % 100:02}"


def subtitles(words, start, end, path, colour="&H00FFFF&", margin=420):
    groups = []
    for w in (w for w in words if w[1] > start and w[0] < end):
        g = groups[-1] if groups else None
        if g and len(g) < 3 and w[0] - g[-1][1] < 0.6:
            g.append(w)
        else:
            groups.append([w])
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
        "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,Bold,Outline,Alignment,MarginL,MarginR,MarginV",
        "Style: Default,Arial,84,&H00FFFFFF,&H00000000,-1,6,2,80,80," + str(margin),
        "[Events]", "Format: Layer,Start,End,Style,Text",
    ]
    for n, g in enumerate(groups):
        limit = groups[n + 1][0][0] if n + 1 < len(groups) else end
        for i, w in enumerate(g):
            stop = g[i + 1][0] if i + 1 < len(g) else min(w[1] + 0.3, limit)
            text = " ".join(
                (r"{\c" + colour + "}" + t + r"{\c&HFFFFFF&}") if j == i else t
                for j, t in enumerate(x[2].replace("{", "").replace("}", "") for x in g))
            fade = r"{\fad(100,0)}" if i == 0 else ""
            lines.append(f"Dialogue: 0,{stamp(w[0] - start)},{stamp(stop - start)},Default,{fade}{text}")
    path.write_text("\n".join(lines), encoding="utf-8")


def save(job):
    (JOBS_DIR / job["id"] / "job.json").write_text(json.dumps(job), encoding="utf-8")


def pick_encoder():
    for enc in (["h264_nvenc", "-preset", "fast", "-cq", "23"],
                ["h264_qsv", "-global_quality", "23"],
                ["h264_amf"]):
        try:
            ffmpeg("-f", "lavfi", "-i", "color=s=1080x1920:d=0.2", "-c:v", *enc, "-f", "null", "-")
            return enc
        except subprocess.CalledProcessError:
            pass
    return ["libx264", "-preset", "superfast", "-crf", "23"]


ENCODER = pick_encoder()


def face_x(video, start, end):
    """Median horizontal face position (0-1), or None if rarely seen."""
    import cv2
    finder = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap, found = cv2.VideoCapture(str(video)), []
    for i in range(10):
        cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end - start) * (i + 0.5) / 10) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = finder.detectMultiScale(gray, 1.15, 5, minSize=(40, 40))
        if len(faces):
            x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
            found.append((x + w / 2) / frame.shape[1])
    cap.release()
    return median(found) if len(found) >= 4 else None


def look(video, start=0.0, end=90.0, cuts=False):
    """Average saturation and brightness, plus seconds per shot when cuts=True."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    fps = fps if 1 <= fps <= 120 else 30
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    every, last, sats, vals, changes, i = max(1, int(fps / 5)), None, [], [], 0, 0
    while i < (end - start) * fps and cap.grab():
        if i % every == 0:
            ok, frame = cap.retrieve()
            if ok:
                hsv = cv2.cvtColor(cv2.resize(frame, (90, 160)), cv2.COLOR_BGR2HSV)
                sats.append(float(hsv[:, :, 1].mean()))
                vals.append(float(hsv[:, :, 2].mean()))
                hist = cv2.normalize(cv2.calcHist([hsv], [0, 2], None, [16, 16], [0, 180, 0, 256]), None)
                if cuts and last is not None and cv2.compareHist(last, hist, cv2.HISTCMP_CORREL) < 0.6:
                    changes += 1
                last = hist
        i += 1
    cap.release()
    if not sats:
        raise RuntimeError("Could not read the video frames.")
    length = i / fps
    return {"sat": sum(sats) / len(sats), "val": sum(vals) / len(vals),
            "length": length, "shot": length / (changes + 1) if changes else 0}


def render(job, clip):
    folder, n = JOBS_DIR / job["id"], clip["n"]
    video, start, length = folder / job["source"], clip["start"], clip["end"] - clip["start"] + 0.5
    x = face_x(video, start, clip["end"]) if job["fill"] else None
    if x is not None:
        graph = ("[0:v]fps=30,scale=-2:1920,"
                 f"crop='min(iw,1080)':1920:'max(0,min(iw-ow,iw*{x:.3f}-ow/2))':0,"
                 "pad=1080:1920:(ow-iw)/2:0,setsar=1")
    else:  # blur a tiny copy, then enlarge it: much faster than blurring at full size
        graph = ("[0:v]fps=30,split[a][b];"
                 "[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6,scale=1080:1920[bg];"
                 "[b]scale=1080:1920:force_original_aspect_ratio=decrease[fg];"
                 "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    style = job.get("style", {})
    ref = style.get("ref")
    if ref:
        own = look(video, start, clip["end"])
        sat = max(0.8, min(1.3, ref["sat"] / max(own["sat"], 1)))
        bright = max(-0.08, min(0.08, (ref["val"] - own["val"]) / 255))
        graph += f",eq=saturation={sat:.2f}:brightness={bright:.3f}"
        if ref["shot"]:  # punch in and out at the template's pace
            shot = max(1.0, min(8.0, ref["shot"]))
            graph += (",split[p][q];[q]scale=1210:2150,crop=1080:1920[z];"
                      f"[p][z]overlay=enable='eq(mod(floor(t/{shot:.2f}),2),1)'")
    if job["subs"]:
        subtitles(clip["words"], start, start + length, folder / f"clip{n}.ass",
                  style.get("colour", "&H00FFFF&"), style.get("margin", 420))
        graph += f",ass=clip{n}.ass"
    graph += "[v]"
    inputs, audio = ["-ss", start, "-t", length, "-i", video], "0:a"
    if job["music"]:
        inputs += ["-stream_loop", "-1", "-i", folder / job["music"]]
        graph += ";[1:a]volume=0.12[m];[0:a][m]amix=inputs=2:duration=first:normalize=0[s]"
        audio = "[s]"
    ffmpeg(*inputs, "-filter_complex", graph, "-map", "[v]", "-map", audio, "-t", length,
           "-c:v", *ENCODER, "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-movflags", "+faststart", f"clip{n}.mp4", cwd=folder)
    clip.update(ready=True, version=clip.get("version", 0) + 1)


def download(job, url):
    folder = JOBS_DIR / job["id"]
    tool = str(BASE / "bin" / "yt-dlp.exe") if os.name == "nt" else "yt-dlp"
    r = subprocess.run(
        [tool, "--no-playlist", "-f", "bv*[height<=1080]+ba/b", "--merge-output-format", "mp4",
         "--ffmpeg-location", str(BASE / "bin"), "-o", str(folder / "source.%(ext)s"), "--", url],
        capture_output=True, text=True, errors="replace")
    if r.returncode or not (folder / "source.mp4").exists():
        raise RuntimeError("YouTube download failed: " + r.stderr.strip()[-300:])
    job["source"] = "source.mp4"


def process(job, url):
    began = mark = time.time()

    def stage(text):
        nonlocal mark
        if job["status"] != "Starting":
            job["timings"].append([job["status"], round(time.time() - mark)])
        job["status"], mark = text, time.time()
        save(job)

    try:
        if url:
            stage("Downloading")
            download(job, url)
        stage("Transcribing")
        segments, words = transcribe(JOBS_DIR / job["id"] / job["source"], JOBS_DIR / job["id"])
        if not segments:
            raise RuntimeError("No speech found in this video.")
        job["duration"] = segments[-1][1]
        span = "20-60"
        template = job["style"].get("template")
        if template:
            stage("Reading template")
            ref = job["style"]["ref"] = look(JOBS_DIR / job["id"] / template, cuts=True)
            target = max(12, min(75, ref["length"]))
            span = f"{int(target * 0.8)}-{int(target * 1.2)}"
        stage("Picking moments")
        moments = find_moments(segments, span)
        if not moments:
            raise RuntimeError("No strong moments found. Try a longer video.")
        for n, m in enumerate(moments, 1):
            near = [w for w in words if w[1] > m["start"] and w[0] < m["end"] + 0.5]
            job["clips"].append({**m, "n": n, "words": near, "ready": False})
        stage("Editing clips")
        with ThreadPoolExecutor(2) as pool:
            for _ in pool.map(lambda c: (render(job, c), save(job)), job["clips"]):
                pass
        stage("done")
    except Exception as e:
        job.update(status="failed", error=str(e))
    job["seconds"] = round(time.time() - began)
    save(job)


def find(job_id, n=None):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Project not found.")
    if n is None:
        return job
    for c in job["clips"]:
        if c["n"] == n:
            return job, c, JOBS_DIR / job_id / f"clip{n}.mp4"
    raise HTTPException(404, "Clip not found.")


@app.get("/")
def home():
    return FileResponse(BASE / "index.html")


@app.get("/trending")
def trending():
    return FileResponse(BASE / "trending.json")


@app.post("/jobs")
def create_job(file: Optional[UploadFile] = File(None), url: str = Form(""), subs: bool = Form(False),
               fill: bool = Form(False), music: Optional[UploadFile] = File(None),
               template: Optional[UploadFile] = File(None), colour: str = Form("yellow"),
               position: str = Form("low")):
    url = url.strip()
    host = (urlparse(url).hostname or "").lower()
    if url and not re.fullmatch(r"(.+\.)?(youtube\.com|youtu\.be)", host):
        raise HTTPException(400, "Paste a full YouTube link, starting with https://")
    if not url and not (file and file.filename):
        raise HTTPException(400, "Choose a video or paste a YouTube link.")
    job_id = uuid.uuid4().hex
    folder = JOBS_DIR / job_id
    folder.mkdir()

    def keep(upload, stem):
        name = stem + Path(upload.filename).suffix
        with (folder / name).open("wb") as out:
            shutil.copyfileobj(upload.file, out)
        return name

    job = {"id": job_id, "name": url or file.filename, "created": time.time(), "status": "Starting",
           "subs": subs, "fill": fill, "clips": [], "timings": [], "duration": 0,
           "source": "" if url else keep(file, "source"),
           "music": keep(music, "music") if music and music.filename else ""}
    job["style"] = {
        "colour": {"yellow": "&H00FFFF&", "green": "&H66FF66&", "pink": "&HB469FF&"}.get(colour, "&H00FFFF&"),
        "margin": 850 if position == "middle" else 420,
        "template": keep(template, "template") if template and template.filename else ""}
    jobs[job_id] = job
    save(job)
    threading.Thread(target=process, args=(job, url), daemon=True).start()
    return {"id": job_id}


# DOWNLOADER
@app.post("/download")
def fetch_video(url: str = Body(...), owned: bool = Body(...)):
    url = url.strip()
    host = (urlparse(url).hostname or "").lower()
    if not re.fullmatch(r"(.+\.)?(youtube\.com|youtu\.be|instagram\.com)", host) or not url.startswith("https://"):
        raise HTTPException(400, "Paste a full YouTube or Instagram link.")
    if not owned:
        raise HTTPException(400, "Tick the box to confirm you may download this video.")
    folder = JOBS_DIR / "downloads"
    folder.mkdir(exist_ok=True)
    for old in folder.iterdir():
        if time.time() - old.stat().st_mtime > 3600:
            old.unlink()
    name = uuid.uuid4().hex + ".mp4"
    tool = str(BASE / "bin" / "yt-dlp.exe") if os.name == "nt" else "yt-dlp"
    r = subprocess.run(
        [tool, "--no-playlist", "--no-mtime", "-f", "bv*[height<=1920]+ba/b", "-S", "vcodec:h264",
         "--merge-output-format", "mp4", "--remux-video", "mp4",
         "--ffmpeg-location", str(BASE / "bin"), "-o", str(folder / name), "--", url],
        capture_output=True, text=True, errors="replace")
    if r.returncode or not (folder / name).exists():
        raise HTTPException(502, "Download failed. Private or login-only posts won't work. " + r.stderr.strip()[-200:])
    return {"file": "/download/" + name}


@app.get("/download/{name}")
def get_download(name: str):
    path = JOBS_DIR / "downloads" / name
    if not re.fullmatch(r"[0-9a-f]{32}\.mp4", name) or not path.exists():
        raise HTTPException(404, "File not found.")
    return FileResponse(path, filename="video.mp4")
# END DOWNLOADER


@app.get("/jobs")
def history():
    return [{"id": j["id"], "name": j["name"], "status": j["status"]}
            for j in sorted(jobs.values(), key=lambda j: -j["created"])]


@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    return find(job_id)


@app.delete("/jobs/{job_id}")
def delete_job(job_id: str):
    if find(job_id)["status"] not in ("done", "failed"):
        raise HTTPException(409, "Wait for this project to finish.")
    shutil.rmtree(JOBS_DIR / job_id, ignore_errors=True)
    del jobs[job_id]
    return {}


@app.get("/clips/{job_id}/{n}")
def get_clip(job_id: str, n: int):
    return FileResponse(find(job_id, n)[2], filename=f"clip{n}.mp4")


@app.post("/clips/{job_id}/{n}/subtitles")
def edit_subtitles(job_id: str, n: int, text: str = Body(..., embed=True)):
    job, clip, _ = find(job_id, n)
    words, new = clip["words"], text.split()
    if not new or not words:
        raise HTTPException(400, "Subtitle text can't be empty.")
    if len(new) == len(words):
        clip["words"] = [[w[0], w[1], t] for w, t in zip(words, new)]
    else:
        a, step = words[0][0], (words[-1][1] - words[0][0]) / len(new)
        clip["words"] = [[a + i * step, a + (i + 1) * step, t] for i, t in enumerate(new)]
    job["subs"] = True
    render(job, clip)
    save(job)
    return clip


def to_youtube(path, title, caption):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    scopes, token = ["https://www.googleapis.com/auth/youtube.upload"], BASE / "youtube_token.json"
    creds = Credentials.from_authorized_user_file(str(token), scopes) if token.exists() else None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:
            creds = None
    if not creds or not creds.valid:
        secret = BASE / "client_secret.json"
        if not secret.exists():
            raise HTTPException(400, "YouTube isn't set up. See README, 'Connect YouTube'.")
        creds = InstalledAppFlow.from_client_secrets_file(str(secret), scopes).run_local_server(port=0)
    token.write_text(creds.to_json())
    res = build("youtube", "v3", credentials=creds).videos().insert(
        part="snippet,status",
        body={"snippet": {"title": title[:100], "description": caption},
              "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False}},
        media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True)).execute()
    return "Uploaded to YouTube as private. Publish it in YouTube Studio: " + res["id"]


def to_instagram(path, caption):
    cfg = BASE / "instagram.json"
    if not cfg.exists():
        raise HTTPException(400, "Instagram isn't set up. See README, 'Connect Instagram'.")
    c = json.loads(cfg.read_text())
    graph, token = "https://graph.facebook.com/v25.0", c["access_token"]
    auth = {"Authorization": "OAuth " + token}

    def call(method, url, **kw):
        kw.setdefault("headers", auth)
        r = requests.request(method, url, timeout=300, **kw)
        if not r.ok:
            raise HTTPException(502, "Instagram: " + r.text[:300])
        return r.json()

    box = call("POST", f"{graph}/{c['user_id']}/media",
               data={"media_type": "REELS", "upload_type": "resumable", "caption": caption})["id"]
    call("POST", f"https://rupload.facebook.com/ig-api-upload/v25.0/{box}", data=path.read_bytes(),
         headers={**auth, "offset": "0", "file_size": str(path.stat().st_size)})
    for _ in range(60):
        state = call("GET", f"{graph}/{box}", params={"fields": "status_code"})["status_code"]
        if state == "FINISHED":
            call("POST", f"{graph}/{c['user_id']}/media_publish", data={"creation_id": box})
            return "Posted to Instagram."
        if state == "ERROR":
            break
        time.sleep(5)
    raise HTTPException(502, "Instagram could not process this video.")


@app.post("/clips/{job_id}/{n}/publish")
def publish(job_id: str, n: int, platform: str = Body(...), caption: str = Body("")):
    _, clip, path = find(job_id, n)
    if platform == "youtube":
        return {"message": to_youtube(path, clip["title"], caption)}
    return {"message": to_instagram(path, caption)}
