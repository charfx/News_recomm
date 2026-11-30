import csv
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent     # News_recomm/
ENV = ROOT / ".env"
OUT = ROOT / "data" / "videos_clean.csv"

API = "https://www.googleapis.com/youtube/v3/"
CHANNEL_ID = "UCQfwfsi5VrQ8yKZ-UWmAEFg"           # FRANCE 24 English
MAX_FETCH = 50      # on en lit 50, il en restera ~40 après filtres
MIN_DURATION = 60   # on ignore les Shorts

# Lignes de bruit : à partir de la première, on coupe la description
NOISE_START = ("read more", "🔔", "🔴", "🌍", "http", "subscribe", "like us", "follow us")


def read_key():
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("YOUTUBE_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit("YOUTUBE_API_KEY introuvable dans .env")


def get(endpoint, key, **params):
    params["key"] = key
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        print("ERREUR", e.code, e.read().decode())
        raise SystemExit(1)


def parse_duration(iso):
    """'PT1H5M19S' -> 3919 secondes"""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso)
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def clean_title(title):
    return title.split(" • ")[0].strip()


def clean_description(desc):
    kept = []
    for line in desc.splitlines():
        low = line.strip().lower()
        if low.startswith(NOISE_START):
            break                      # tout le reste = bruit
        if low.startswith("#"):
            continue                   # lignes de hashtags
        if low:
            kept.append(line.strip())
    return " ".join(kept)


def clean_tags(tags):
    seen, out = set(), []
    for t in tags or []:
        t = t.lstrip("#").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return "|".join(out)


def main():
    key = read_key()

    # 1) playlist "uploads"
    ch = get("channels", key, part="contentDetails", id=CHANNEL_ID)
    uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

    # 2) les derniers videoId
    pl = get("playlistItems", key, part="contentDetails",
             playlistId=uploads, maxResults=MAX_FETCH)
    ids = [it["contentDetails"]["videoId"] for it in pl["items"]]

    # 3) détails
    vids = get("videos", key, part="snippet,contentDetails", id=",".join(ids))

    rows, skipped = [], 0
    for v in vids["items"]:
        sn, cd = v["snippet"], v["contentDetails"]
        duration = parse_duration(cd["duration"])
        if sn.get("liveBroadcastContent", "none") != "none" or duration < MIN_DURATION:
            skipped += 1
            continue
        rows.append({
            "id": v["id"],
            "title": clean_title(sn["title"]),
            "description": clean_description(sn.get("description", "")),
            "tags": clean_tags(sn.get("tags")),
            "duration_s": duration,
            "thumbnail_url": sn["thumbnails"]["high"]["url"],
            "embed_url": f"https://www.youtube.com/embed/{v['id']}",
            "published_at": sn["publishedAt"],
        })

    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"{len(rows)} vidéos écrites dans {OUT} ({skipped} ignorées : live/Shorts)")
    print("Exemple :", rows[0]["title"], "|", rows[0]["description"][:120])


if __name__ == "__main__":
    main()