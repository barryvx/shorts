import json, os, subprocess, time, pathlib, requests

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
AGNES_KEY = os.environ["AGNES_API_KEY"]
TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT = os.environ["TELEGRAM_CHAT_ID"]
GEMINI_MODEL = os.environ.get("GEMINI_MODEL") or "gemini-flash-latest"
FIXES = os.environ.get("POPRAWKI", "").strip()

AGNES = "https://apihub.agnes-ai.com"
MODEL = "agnes-video-2.5-flash"
LAST, HISTORY = pathlib.Path("last.json"), pathlib.Path("history.json")


def tg(method, **kwargs):
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", timeout=300, **kwargs)
    if not r.ok:
        raise RuntimeError(f"Telegram: {r.status_code} {r.text}")


def scenario(history):
    rules = """Tworzysz 15-sekundowe shorty w stylu Robloxa dla dzieci. Treści bezpieczne: bez krwi,
straszenia, broni i niebezpiecznych wyzwań do naśladowania. Pierwsze 2 sekundy to mocny haczyk.
Spójna historia z puentą. Zwróć JSON: {"tytul": str, "opis": str, "scenariusz": str (po polsku),
"prompt1": str, "prompt2": str}. prompt1 (8 s) i prompt2 (7 s) po angielsku, pionowo 9:16, z czasami ujęć,
dokładnym wyglądem i ubraniem postaci (identyczny opis w obu), otoczeniem, kamerą, dźwiękami i muzyką.
prompt2 zaczyna się dokładnie tam, gdzie kończy prompt1. Każdy prompt ma być samodzielny."""
    if FIXES and LAST.exists():
        task = f"Popraw ten scenariusz i prompty:\n{LAST.read_text()}\nUwagi: {FIXES}"
    else:
        task = f"Wymyśl nowy scenariusz. Nie powtarzaj tych tematów: {history[-30:]}"
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        headers={"x-goog-api-key": GEMINI_KEY},
        json={"system_instruction": {"parts": [{"text": rules}]},
              "contents": [{"parts": [{"text": task}]}],
              "generationConfig": {"responseMimeType": "application/json"}},
        timeout=180)
    if not r.ok:
        raise RuntimeError(f"Gemini: {r.status_code} {r.text[:500]}")
    return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])


def clip(prompt, seconds, path):
    head = {"Authorization": f"Bearer {AGNES_KEY}"}
    body = {"model": MODEL, "prompt": prompt, "mode": "text", "seconds": str(seconds),
            "size": "720P", "aspect_ratio": "9:16", "n": 1}
    for _ in range(150):  # kolejka bywa pełna: ponawiaj co minutę
        r = requests.post(f"{AGNES}/v1/videos", headers=head, json=body, timeout=120)
        if r.status_code not in (429, 503):
            break
        time.sleep(60)
    if not r.ok:
        raise RuntimeError(f"Agnes: {r.status_code} {r.text[:500]}")
    video_id = r.json()["video_id"]
    for _ in range(120):
        time.sleep(15)
        r = requests.get(f"{AGNES}/agnesapi", headers=head,
                         params={"video_id": video_id, "model_name": MODEL}, timeout=120)
        if not r.ok:
            continue
        d = r.json()
        if d.get("status") == "failed":
            raise RuntimeError(f"Agnes: {d.get('error')}")
        if d.get("status") == "completed":
            url = (d.get("metadata") or {}).get("url") or d.get("url") or d.get("remixed_from_video_id")
            path.write_bytes(requests.get(url, timeout=600).content)
            return
    raise RuntimeError("Agnes: przekroczony czas oczekiwania")


def main():
    history = json.loads(HISTORY.read_text()) if HISTORY.exists() else []
    s = scenario(history)
    a, b, out = pathlib.Path("a.mp4"), pathlib.Path("b.mp4"), pathlib.Path("short.mp4")
    clip(s["prompt1"], 8, a)
    clip(s["prompt2"], 7, b)
    pathlib.Path("list.txt").write_text("file 'a.mp4'\nfile 'b.mp4'\n")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "list.txt",
                    "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart", str(out)], check=True)
    with out.open("rb") as f:
        tg("sendVideo", data={"chat_id": TG_CHAT, "caption": s["tytul"][:1000]}, files={"video": f})
    tg("sendMessage", data={"chat_id": TG_CHAT,
                            "text": f"{s['tytul']}\n\n{s['opis']}\n\n{s['scenariusz']}"[:4000]})
    LAST.write_text(json.dumps(s, ensure_ascii=False, indent=2))
    if not FIXES:
        history.append(s["tytul"])
    HISTORY.write_text(json.dumps(history, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        tg("sendMessage", data={"chat_id": TG_CHAT, "text": f"Błąd: {e}"[:4000]})
        raise
