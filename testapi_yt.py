import json
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

# 1. Lire YOUTUBE_API_KEY dans le .env à la racine du projet
ENV = Path(__file__).resolve().parent / ".env"
key = None
for line in ENV.read_text(encoding="utf-8").splitlines():
    if line.startswith("YOUTUBE_API_KEY="):
        key = line.split("=", 1)[1].strip().strip('"')
if not key:
    raise SystemExit("YOUTUBE_API_KEY introuvable dans .env")
print("Clé lue, longueur :", len(key), "(attendu 39)")

API = "https://www.googleapis.com/youtube/v3/"
CHANNEL_ID = "UCQfwfsi5VrQ8yKZ-UWmAEFg"   # FRANCE 24 English

def get(endpoint, **params):
    params["key"] = key
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        print("ERREUR", e.code, e.read().decode())
        raise SystemExit(1)

# 1) playlist "uploads" de la chaîne
ch = get("channels", part="contentDetails", id=CHANNEL_ID)
uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
print("Playlist uploads :", uploads)

# 2) les 3 dernières vidéos
pl = get("playlistItems", part="contentDetails", playlistId=uploads, maxResults=3)
ids = [it["contentDetails"]["videoId"] for it in pl["items"]]
print("Video IDs :", ids)

# 3) détails complets
vids = get("videos", part="snippet,contentDetails,statistics", id=",".join(ids))

# Afficher la PREMIÈRE vidéo en entier, joliment
print(json.dumps(vids["items"][0], indent=2, ensure_ascii=False))