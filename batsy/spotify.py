"""Spotify control through the Spotify Web API (Spotify Connect).

Music plays on another device (the iPad); the iPad's Spotify app doesn't accept LAN remote control,
so Batsy talks to Spotify's servers, which relay commands to whichever device is running Spotify.
Needs Spotify Premium and a one-time `batsy spotify-login`.

Common commands ("play X", "pause", "next", "what's playing") are parsed here locally, so they
cost no Claude tokens at all. The `spotify` tool covers anything fancier.
"""
import base64
import hashlib
import http.server
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from batsy import moods
from batsy.config import CONFIG_DIR, DATA_DIR

log = logging.getLogger("batsy.spotify")

API = "https://api.spotify.com/v1"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
TOKEN_FILE = CONFIG_DIR / "spotify_token.json"
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "playlist-read-private user-library-read user-library-modify user-top-read user-read-recently-played "
          "playlist-modify-private playlist-modify-public")  # the weekly Batsy Discovery playlist (discover.py)
INDEX_FILE = DATA_DIR / "music_index.json"  # your saved songs, playlists and artists, for matching what you say
CATALOG_FILE = DATA_DIR / "music_catalog.json"  # + popular songs of your artists and of big Tamil/English names
# Spotify no longer lets new apps browse genres or other people's playlists, but search still works: the catalogue
# is these artists' most popular songs (plus your own artists'), refreshed weekly.
CATALOG_ARTISTS = [
    "A.R. Rahman", "Ilaiyaraaja", "Anirudh Ravichander", "Yuvan Shankar Raja", "Harris Jayaraj", "G. V. Prakash",
    "D. Imman", "Santhosh Narayanan", "Sid Sriram", "Hiphop Tamizha", "Sean Roldan", "Ghibran", "Devi Sri Prasad",
    "Vidyasagar", "Deva", "S. P. Balasubrahmanyam", "K. S. Chithra", "Shreya Ghoshal", "Shankar Mahadevan",
    "Dhanush", "Thalapathy Vijay", "Sai Abhyankkar", "Thaman S", "Hariharan", "Karthik", "Chinmayi",
    "Pradeep Kumar", "Govind Vasantha", "Justin Prabhakaran", "Leon James", "Sam C.S.", "Vijay Antony",
    "Benny Dayal", "Haricharan", "Andrea Jeremiah", "Jonita Gandhi", "Dhee", "Arivu", "Sushin Shyam", "Vedan",
    "Anirudh", "Taylor Swift", "The Weeknd", "Ed Sheeran", "Arijit Singh", "Imagine Dragons", "Billie Eilish"]
TAMIL = set(CATALOG_ARTISTS[:41])  # the Tamil composers and singers above: a Tamil song carries on with Tamil music
SURE = 0.75  # a match this close to what you said plays straight away; below it, Batsy asks first
# "play it on my iPad": a device, not a song name
DEVICE_WORDS = r"(ipad|laptop|computer|pc|phone|mobile|desktop|this computer|here|speaker|tv)"
GENERIC = re.compile(r"^(it|this|that|music|some music|spotify|the music|my music|the song|this song|that song|"
                     r"the current song|current song|whatever was playing|what was playing|something|the track)$")
MOODS = re.compile(r"\b(chill|relax\w*|calm|focus|study\w*|work(ing|out)?|gym|sad|happy|party|lo-?fi|sleep\w*|"
                   r"romantic|mood|vibes?|coding|morning|night|rainy|energetic|hype|acoustic|instrumental)\b")
NOT_MUSIC = re.compile(r"\b(youtube|video|movie|netflix|film|episode|game|chess)\b")



# One kept-open HTTPS connection to Spotify per thread: a new TLS connection for every call cost 0.3-0.8 s, and a
# play/pause makes two or three calls.
_conns = threading.local()


def _send(method: str, url: str, data: bytes | None, headers: dict) -> bytes:
    """The request over the kept-open connection; HTTPError / URLError like urllib, so callers don't change."""
    import http.client
    import io

    u = urllib.parse.urlsplit(url)
    path = u.path + ("?" + u.query if u.query else "")
    for attempt in (0, 1):
        conn = getattr(_conns, u.netloc, None)
        if conn is None:
            conn = http.client.HTTPSConnection(u.netloc, timeout=10)
            setattr(_conns, u.netloc, conn)
        try:
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            body = r.read()
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            setattr(_conns, u.netloc, None)
            if attempt:  # the kept connection had gone stale: one fresh try, then give up
                raise urllib.error.URLError(e)
            continue
        if r.status >= 400:
            raise urllib.error.HTTPError(url, r.status, r.reason, r.headers, io.BytesIO(body))
        return body
    raise urllib.error.URLError("no connection")

class SpotifyError(Exception):
    pass


def _post_form(url: str, data: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SpotifyError(f"Spotify login failed: {e.read().decode(errors='replace')[:200]}")


def _save_token(tok: dict, old: dict | None = None) -> None:
    tok["expires_at"] = time.time() + tok.get("expires_in", 3600)
    if old and "refresh_token" not in tok:
        tok["refresh_token"] = old["refresh_token"]
    TOKEN_FILE.write_text(json.dumps(tok))
    os.chmod(TOKEN_FILE, 0o600)


def login(cfg) -> None:
    """One-time authorization (PKCE, no client secret). Opens the browser on this laptop."""
    client_id = cfg.get("spotify.client_id")
    if not client_id:
        raise SystemExit("Set [spotify] client_id in ~/.config/batsy/config.toml first (see README).")
    port = cfg.get("spotify.redirect_port")
    redirect = f"http://127.0.0.1:{port}/callback"
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": redirect, "scope": SCOPES,
        "code_challenge_method": "S256", "code_challenge": challenge, "state": state,
    })
    got: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h2>Batsy is connected to Spotify. You can close this tab.</h2>")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
    print(f"Opening Spotify login in your browser. If it doesn't open, visit:\n{url}\n")
    webbrowser.open(url)
    while "code" not in got and "error" not in got:
        srv.handle_request()
    srv.server_close()
    if got.get("state") != state or "code" not in got:
        raise SystemExit(f"Spotify login failed: {got.get('error', 'state mismatch')}")
    tok = _post_form(TOKEN_URL, {"grant_type": "authorization_code", "code": got["code"], "redirect_uri": redirect,
                                 "client_id": client_id, "code_verifier": verifier})
    _save_token(tok)
    print("Spotify connected.")


class Spotify:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client_id = cfg.get("spotify.client_id")
        self.device_hint = (cfg.get("spotify.device") or "").lower()
        self.pending: list[tuple] = []  # candidates Batsy asked about ("Is it X by Y?"), best first
        self.radio: dict | None = None  # keeps the music going after the song you asked for (see _radio_loop)
        self.last: list[tuple] = []     # what the last play chose from, for "not that one"
        self._indexing = False

    def ready(self) -> bool:
        return bool(self.client_id) and TOKEN_FILE.exists()

    # --- HTTP -------------------------------------------------------------
    def _token(self) -> str:
        tok = json.loads(TOKEN_FILE.read_text())
        if tok["expires_at"] - 60 < time.time():
            new = _post_form(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                         "client_id": self.client_id})
            _save_token(new, tok)
            tok = json.loads(TOKEN_FILE.read_text())
        return tok["access_token"]

    def _req(self, method: str, path: str, params: dict | None = None, body: dict | None = None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
        if time.time() < getattr(self, "_blocked_until", 0):  # Spotify told us to wait: don't ask again, that only extends it
            raise SpotifyError(f"Spotify is rate limiting me. It lets me back in about {int((self._blocked_until - time.time()) / 60) + 1} min.")
        headers = {"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"}
        try:
            raw = _send(method, url, data, headers)
            try:
                return json.loads(raw) if raw.strip() else None
            except ValueError:  # some player commands answer 200 with a non-JSON body: that's still success
                return None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                self._devs = (0.0, [])  # a device went away: look again next time
            try:
                err = json.loads(e.read()).get("error", {})
            except ValueError:
                err = {}
            reason, msg = err.get("reason", ""), err.get("message", "")
            if e.code == 404 and ("NO_ACTIVE_DEVICE" in reason or "device" in msg.lower()):
                raise SpotifyError("I can't see the iPad in Spotify. Open the Spotify app on it and try again.")
            if e.code == 403 and "PREMIUM" in reason:
                raise SpotifyError("Spotify Premium is needed for remote control.")
            if e.code == 403 and "volume" in path:
                raise SpotifyError("That device doesn't allow remote volume control. iPads usually don't.")
            if e.code == 429:
                try:
                    wait = int(e.headers.get("Retry-After") or 60)
                except ValueError:
                    wait = 60
                self._blocked_until = time.time() + wait
                log.warning("spotify: rate limited, waiting %d s (%s)", wait, reason or msg)
                raise SpotifyError(f"Spotify is rate limiting me. It lets me back in about {wait // 60 + 1} min.")
            raise SpotifyError(f"Spotify said: {msg or e.code}")
        except urllib.error.URLError:
            raise SpotifyError("I can't reach Spotify. Check the internet connection.")

    # --- devices ----------------------------------------------------------
    def devices(self, fresh: bool = False) -> list[dict]:
        """Spotify's devices, remembered for 30 s (a play/pause shouldn't have to look them up every time)."""
        t, devs = getattr(self, "_devs", (0.0, []))
        if fresh or not devs or time.time() - t > 30:
            devs = (self._req("GET", "/me/player/devices") or {}).get("devices", [])
            self._devs = (time.time(), devs)
        return devs

    def device(self) -> dict:
        devs = self.devices()
        if not devs:
            raise SpotifyError("No Spotify devices are online. Open Spotify on the iPad.")
        # spotify.device: where you like it, in order ("ipad, phone": the iPad, or else your phone). A word matches a
        # device's name ("ipad", "a50") or its kind ("phone", "computer").
        kinds = {"phone": "smartphone", "mobile": "smartphone", "laptop": "computer", "computer": "computer",
                 "speaker": "speaker", "tv": "tv"}
        for want in [w.strip() for w in self.device_hint.split(",") if w.strip()]:
            hit = [d for d in devs if want in d["name"].lower() or kinds.get(want) == d.get("type", "").lower()]
            if hit:
                return sorted(hit, key=lambda d: not d.get("is_active"))[0]
        active = [d for d in devs if d.get("is_active")]
        return (active or devs)[0]

    def _dev_params(self) -> dict:
        return {"device_id": self.device()["id"]}

    def find_device(self, word: str) -> dict:
        """'ipad' -> the iPad; 'laptop' / 'computer' / 'here' -> this computer's Spotify (desktop app or web player)."""
        devs = self.devices()
        if not devs:
            raise SpotifyError("No Spotify devices are online. Open Spotify on the device you want.")
        word = word.lower()
        if word in ("laptop", "computer", "pc", "desktop", "this computer", "here"):
            hits = [d for d in devs if d.get("type", "").lower() == "computer"]
        elif word in ("phone", "mobile"):
            hits = [d for d in devs if d.get("type", "").lower() == "smartphone"]
        else:
            hits = [d for d in devs if word in d["name"].lower() or word == d.get("type", "").lower()]
        if not hits:
            names = ", ".join(d["name"] for d in devs)
            raise SpotifyError(f"I can't see your {word} in Spotify. Online now: {names}. Open Spotify on it first.")
        return sorted(hits, key=lambda d: not d.get("is_active"))[0]

    def _playing_on(self, device: dict, wait: float) -> bool:
        time.sleep(wait)
        st = self._req("GET", "/me/player") or {}
        return st.get("device", {}).get("id") == device["id"] and bool(st.get("is_playing"))

    def transfer(self, word: str) -> str:
        """Move whatever is playing (or was last playing) to another device, and check it really started."""
        target = self.find_device(word)
        self._req("PUT", "/me/player", body={"device_ids": [target["id"]], "play": True})
        if self._playing_on(target, 1.5):
            return f"Playing on {target['name']} now."
        return (f"Spotify didn't start on {target['name']}. Open the Spotify app on it, make sure it's awake, "
                f"and ask again.")

    # --- playback ---------------------------------------------------------
    def now_playing(self) -> str:
        st = self._req("GET", "/me/player")
        if not st or not st.get("item"):
            return "Nothing is playing on Spotify."
        it = st["item"]
        who = ", ".join(a["name"] for a in it.get("artists", [])) or it.get("show", {}).get("name", "")
        state = "Playing" if st.get("is_playing") else "Paused on"
        return f"{state} {it['name']}" + (f" by {who}" if who else "") + f", on {st['device']['name']}."

    def pause(self) -> str:
        self._req("PUT", "/me/player/pause", self._dev_params())
        return ""

    def resume(self) -> str:
        dev = self.device()
        if not dev.get("is_active"):  # the music is on another device (the MacBook): moved here and started in one go
            self._req("PUT", "/me/player", body={"device_ids": [dev["id"]], "play": True})  # (a plain play was refused)
            self._devs = (0.0, [])
            return ""
        try:
            self._req("PUT", "/me/player/play", self._dev_params())
        except SpotifyError as e:
            if "Restriction violated" not in str(e):
                raise
            now = self._req("GET", "/me/player") or {}  # Spotify refuses "play" when it's already playing
            if now.get("is_playing"):
                item = now.get("item") or {}
                artists = ", ".join(a["name"] for a in item.get("artists", [])[:2])
                return f"It's already playing{': ' + item['name'] if item.get('name') else ''}" + \
                    (f" by {artists}." if artists else ".")
            last = ((self._req("GET", "/me/player/recently-played", {"limit": 1}) or {}).get("items") or [{}])[0]
            ctx, track = (last.get("context") or {}).get("uri"), (last.get("track") or {}).get("uri")
            if ctx or track:  # nothing loaded here: what you last listened to, carried on
                body = {"context_uri": ctx, "offset": {"uri": track}} if ctx and track else \
                    ({"context_uri": ctx} if ctx else {"uris": [track]})
                try:
                    self._req("PUT", "/me/player/play", self._dev_params(), body=body)
                except SpotifyError:  # (a playlist that won't take the offset: just the track)
                    self._req("PUT", "/me/player/play", self._dev_params(), body={"uris": [track]} if track else body)
                return ""
            raise SpotifyError("Spotify won't resume that. Pick something to play, like: play Anirudh.")
        return ""

    def next(self) -> str:
        self._req("POST", "/me/player/next", self._dev_params())
        return ""

    def previous(self) -> str:
        self._req("POST", "/me/player/previous", self._dev_params())
        return ""

    def volume(self, percent: int) -> str:
        self._req("PUT", "/me/player/volume", {"volume_percent": max(0, min(100, percent)), **self._dev_params()})
        return f"Music volume {percent}."

    def shuffle(self, on: bool) -> str:
        self._req("PUT", "/me/player/shuffle", {"state": str(on).lower(), **self._dev_params()})
        return f"Shuffle {'on' if on else 'off'}."

    def repeat(self, mode: str) -> str:
        self._req("PUT", "/me/player/repeat", {"state": mode, **self._dev_params()})
        return f"Repeat {mode}."

    def like_current(self) -> str:
        st = self._req("GET", "/me/player/currently-playing")
        if not st or not st.get("item"):
            return "Nothing is playing."
        self._req("PUT", "/me/tracks", {"ids": st["item"]["id"]})
        return f"Saved {st['item']['name']} to your liked songs."

    def search(self, query: str, kinds: str, limit: int = 5, offset: int = 0) -> dict:
        return self._req("GET", "/search", {"q": query, "type": kinds, "limit": limit, "offset": offset}) or {}

    def _my_playlist(self, name: str) -> dict | None:
        name = name.lower()
        res = self._req("GET", "/me/playlists", {"limit": 50}) or {}
        items = [p for p in res.get("items", []) if p]
        return next((p for p in items if p["name"].lower() == name), None) or \
            next((p for p in items if name in p["name"].lower()), None)

    def resolve(self, query: str, kind: str = "auto") -> tuple[dict, str]:
        """Find what to play. Returns (play body, spoken description)."""
        q = query.strip()
        if kind == "track_by":
            title, artist = q.split("|", 1)
            items = self.search(f"track:{title} artist:{artist}", "track", 1).get("tracks", {}).get("items", [])
            if not items:
                return self.resolve(f"{title} {artist}", "track")
            t = items[0]
            return {"uris": [t["uri"]]}, f"{t['name']} by {t['artists'][0]['name']}"
        if kind == "playlist":
            mine = self._my_playlist(q)
            if mine:
                return {"context_uri": mine["uri"]}, f"your playlist {mine['name']}"
        if kind == "auto" and MOODS.search(q):
            kind = "playlist"
        kinds = "track,artist,album,playlist" if kind == "auto" else kind
        res = self.search(q, kinds, 3)
        pick = lambda k: [x for x in res.get(k + "s", {}).get("items", []) if x]  # noqa: E731
        if kind in ("auto", "artist"):
            artists = pick("artist")
            if artists and (kind == "artist" or _same(artists[0]["name"], q)):
                return {"context_uri": artists[0]["uri"]}, f"songs by {artists[0]['name']}"
        if kind in ("auto", "track") and pick("track"):
            t = pick("track")[0]
            return {"uris": [t["uri"]]}, f"{t['name']} by {t['artists'][0]['name']}"
        if kind in ("auto", "album") and pick("album"):
            a = pick("album")[0]
            return {"context_uri": a["uri"]}, f"the album {a['name']} by {a['artists'][0]['name']}"
        if kind in ("auto", "playlist") and pick("playlist"):
            p = pick("playlist")[0]
            return {"context_uri": p["uri"]}, f"the playlist {p['name']}"
        raise SpotifyError(f"I couldn't find {query} on Spotify.")

    # --- your library: matching what you said against what you actually listen to ----------------------
    def library(self) -> dict:
        try:
            idx = json.loads(INDEX_FILE.read_text())
        except (OSError, ValueError):
            idx = {}
        if time.time() - idx.get("t", 0) > 86400 and not self._indexing and time.time() > getattr(self, "_index_after", 0):  # refresh daily, in the background
            import threading

            self._indexing = True
            threading.Thread(target=self._build_library, daemon=True, name="music-index").start()
        return idx

    def _build_library(self) -> None:
        try:
            tracks, counts, uris = [], {}, {}
            for offset in range(0, 500, 50):
                page = self._req("GET", "/me/tracks", {"limit": 50, "offset": offset}) or {}
                for it in page.get("items", []):
                    t = it.get("track") or {}
                    if t.get("uri"):
                        artist = t["artists"][0]["name"] if t.get("artists") else ""
                        tracks.append([t["name"], artist, t["uri"]])
                        counts[artist] = counts.get(artist, 0) + 1
                        if t.get("artists"):
                            uris[artist] = t["artists"][0].get("uri", "")
                if not page.get("next"):
                    break
            for path in ("/me/player/recently-played", "/me/top/tracks"):  # need the newer login scopes
                try:
                    for it in (self._req("GET", path, {"limit": 50}) or {}).get("items", []):
                        t = it.get("track", it)
                        if t.get("uri"):
                            artist = t["artists"][0]["name"] if t.get("artists") else ""
                            tracks.append([t["name"], artist, t["uri"]])
                            counts[artist] = counts.get(artist, 0) + 2
                            if t.get("artists"):
                                uris[artist] = t["artists"][0].get("uri", "")
                except SpotifyError:
                    pass
            artists = {}
            try:
                for a in (self._req("GET", "/me/top/artists", {"limit": 30}) or {}).get("items", []):
                    artists[a["name"]] = [a["name"], a["uri"], counts.get(a["name"], 0) + 5]
            except SpotifyError:
                pass
            playlists = [[p["name"], p["uri"]] for p in
                         ((self._req("GET", "/me/playlists", {"limit": 50}) or {}).get("items", [])) if p]
            seen, unique = set(), []
            for t in tracks:
                if t[2] not in seen:
                    seen.add(t[2])
                    unique.append(t)
            for name, n in counts.items():
                if name and name not in artists:
                    artists[name] = [name, uris.get(name, ""), n]
            idx = {"t": time.time(), "tracks": unique, "playlists": playlists,
                   "artists": sorted(artists.values(), key=lambda a: -a[2])}
            INDEX_FILE.write_text(json.dumps(idx))
            self.build_catalog()
        except Exception as e:
            self._index_after = time.time() + 3600  # it failed: not again for an hour (it used to retry on every call)
            log.warning("spotify: library index failed, retrying in an hour: %s", e)
        finally:
            self._indexing = False

    def build_catalog(self) -> None:
        """Weekly: the most popular songs of your artists and CATALOG_ARTISTS, so Batsy recognises them when
        you say them (voice/topics.py) and can match a misheard title by how it sounds."""
        try:
            if time.time() - json.loads(CATALOG_FILE.read_text()).get("t", 0) < 7 * 86400:
                return
        except (OSError, ValueError):
            pass
        lib = self.library()
        names = [a[0] for a in lib.get("artists", [])[:40]] + CATALOG_ARTISTS
        tracks, artists, seen = [], [], set()
        for name in dict.fromkeys(names):  # unique, in order
            try:
                for offset in range(0, 60, 10):  # Spotify allows 10 results per search now
                    items = (self.search(name, "track", 10, offset=offset) or {}).get("tracks", {}).get("items", [])
                    for t in items:
                        by = [a["name"] for a in t.get("artists", [])] if t else []
                        if t and t.get("uri") and t["uri"] not in seen and any(_same(a, name) or name.lower() in a.lower()
                                                                               for a in by):
                            seen.add(t["uri"])
                            tracks.append([t["name"], by[0], t["uri"]])
                    if len(items) < 10:
                        break
                    time.sleep(0.12)
                artists.append(name)
            except SpotifyError:
                time.sleep(2)
            time.sleep(0.15)  # be gentle with the API
        CATALOG_FILE.write_text(json.dumps({"t": time.time(), "tracks": tracks, "artists": artists}))

    def catalog_matches(self, said: str, limit: int = 5) -> list[tuple]:
        """Catalogue songs that SOUND like what was said (Tamil spellings vary): (score, body, desc)."""
        try:
            data = json.loads(CATALOG_FILE.read_text())
        except (OSError, ValueError):
            return []
        from rapidfuzz import fuzz, process

        from batsy.voice.topics import sound_key

        tracks = data.get("tracks", [])
        if not tracks:
            return []
        keys = [sound_key(_clean(t[0]) or t[0]) for t in tracks]  # bare title: no '(From "Master")', ' - Remix'...
        out = []
        def close(a, b, **_):  # whole titles, any word order; a few shared words alone isn't a match
            return (fuzz.ratio(a, b) + fuzz.token_sort_ratio(a, b)) / 2

        for _, score, i in process.extract(sound_key(said), keys, scorer=close, limit=limit):
            name, artist, uri = tracks[i]
            out.append((round(score / 100 * 0.95, 3), {"uris": [uri]}, f"{name} by {artist}"))
        return out

    def candidates(self, query: str, kind: str = "auto") -> list[tuple]:
        """Everything that could be meant, scored by how closely it matches the words: (score, body, desc)."""
        q = query.strip()
        title, _, artist = q.partition("|") if kind == "track_by" else (q, "", "")
        out: list[tuple] = []
        lib = self.library()
        if kind in ("auto", "track", "track_by"):
            for name, art, uri in lib.get("tracks", []):
                sc = _score(title, name, art, artist)
                if sc > 0.5:
                    out.append((sc + 0.05, {"uris": [uri]}, f"{name} by {art}"))  # yours: a small bonus
        if kind in ("auto", "playlist"):
            for name, uri in lib.get("playlists", []):
                sc = _score(q, name)
                if sc > 0.5:
                    out.append((sc + 0.05, {"context_uri": uri}, f"your playlist {name}"))
        if kind in ("auto", "artist"):
            for name, uri, plays in lib.get("artists", []):
                if uri:
                    sc = _score(q, name)
                    if set(_clean(q).split()) <= set(_clean(name).split()):  # "rahman" -> A.R. Rahman, whom you play
                        sc = max(sc, 0.97)
                    if sc > 0.6:
                        out.append((sc + 0.05 + min(0.1, plays * 0.01), {"context_uri": uri}, f"songs by {name}"))
        if kind in ("auto", "track"):
            out += self.catalog_matches(title)  # by sound: "sarasara sara karthi" -> Sara Sara Saara Kathu
        search_q = f"track:{title} artist:{artist}" if kind == "track_by" else q
        kinds = {"auto": "track,artist,album,playlist", "track_by": "track"}.get(kind, kind)
        res = self.search(search_q, kinds, 5)
        if kind == "track_by" and not res.get("tracks", {}).get("items"):
            res = self.search(f"{title} {artist}", "track", 5)
        for t in [x for x in res.get("tracks", {}).get("items", []) if x]:
            out.append((_score(title, t["name"], t["artists"][0]["name"], artist), {"uris": [t["uri"]]},
                        f"{t['name']} by {t['artists'][0]['name']}"))
        for a in [x for x in res.get("artists", {}).get("items", []) if x][:3]:
            out.append((_score(q, a["name"]), {"context_uri": a["uri"]}, f"songs by {a['name']}"))
        for a in [x for x in res.get("albums", {}).get("items", []) if x][:2]:
            out.append((_score(q, a["name"], a["artists"][0]["name"]) - 0.05, {"context_uri": a["uri"]},
                        f"the album {a['name']} by {a['artists'][0]['name']}"))
        for p in [x for x in res.get("playlists", {}).get("items", []) if x][:2]:
            out.append((_score(q, p["name"]) - 0.05, {"context_uri": p["uri"]}, f"the playlist {p['name']}"))
        # "Malare from Premam" (a song from a film): the mic hears "malary from fremont", and searching the whole phrase
        # finds nothing. Search the song alone and with the film; rank by the song's name, plus the film's sound.
        m = re.match(r"(?P<t>.+?) from (?:the )?(?:movie |film |album )?(?P<f>.+?)(?: movie| film| album)?$", q, re.I) \
            if kind in ("auto", "track") else None
        if m:
            from rapidfuzz import fuzz

            song, film = m.group("t").strip(), m.group("f").strip()
            for sq in (f"{song} {film}", song):
                for t in [x for x in self.search(sq, "track", 5).get("tracks", {}).get("items", []) if x]:
                    album = (t.get("album") or {}).get("name", "")
                    film_bonus = 0.25 * max(fuzz.partial_ratio(film.lower(), album.lower()),
                                            fuzz.partial_ratio(film.lower(), t["name"].lower())) / 100
                    out.append((_score(song, t["name"], t["artists"][0]["name"]) + film_bonus, {"uris": [t["uri"]]},
                                f"{t['name']} by {t['artists'][0]['name']}"))
        # One entry per song: other releases of it ("- From the film", "Remastered") and playlists or albums that
        # merely share its title aren't rivals, so they mustn't make Batsy unsure.
        seen, titles, films, ranked = set(), set(), set(), []
        for c in sorted(out, key=lambda c: -c[0]):
            title, _, by = re.sub(r"^(the playlist|your playlist|the album|songs by) ", "", c[2]).rpartition(" by ")
            title = _clean(title or by)
            if "uris" in c[1]:
                key = (title, _clean(by))
                film = 'From "' in c[2] or title in films  # film songs are credited to the composer or the singer
                if film and title in titles:
                    continue
                if 'From "' in c[2]:
                    films.add(title)
                titles.add(title)
            else:
                key = c[1]["context_uri"]
                if title in titles:
                    continue
            if key not in seen:
                seen.add(key)
                ranked.append(c)
        return ranked

    def play(self, query: str, kind: str = "auto", device: str | None = None) -> str:
        want = moods.wanted(query) if kind == "auto" else None
        if want:  # "something sad", "chill tamil songs", "some kuthu": a song in that mood, and a radio of the mood
            picks = moods.similar(want, self._pool(), set(), 30)
            if picks:
                names = {t[2]: f"{t[0]} by {t[1]}" for t in self._pool()}
                return self._start((1.0, {"uris": picks[:1]}, names.get(picks[0], "a song")), device,
                                   mood=want, more=picks[1:])
            moods.tag_missing(self._pool(), self.cfg)  # not tagged yet (first run): a playlist this time
        if kind == "auto" and MOODS.search(query):  # "something chill": any good playlist will do, no questions
            body, what = self.resolve(query, "playlist")
            return self._start((1.0, body, what), device)
        ranked = self.candidates(query, kind)
        if not ranked:
            raise SpotifyError(f"I couldn't find {query} on Spotify.")
        best = ranked[0]
        clear_winner = len(ranked) > 1 and best[0] >= 0.6 and best[0] - ranked[1][0] >= 0.25
        if best[0] >= SURE or clear_winner or len(ranked) == 1 and best[0] >= 0.6:
            self.last, self.pending = ranked, []
            return self._start(best, device)
        self.pending, self.pending_device = ranked[:3], device  # not sure: ask rather than play the wrong thing
        return self._ask()

    def _ask(self) -> str:
        first = self.pending[0][2]
        if len(self.pending) > 1:
            return f"I'm not sure which one you mean. Is it {first}, or {self.pending[1][2]}?"
        return f"I'm not sure that's right. Is it {first}?"

    def _start(self, cand: tuple, device: str | None = None, mood: dict | None = None, more: list | None = None) -> str:
        """Play one candidate on the chosen device, and check it really started there."""
        target = self.find_device(device) if device else self.device()
        body = cand[1]
        if len(body.get("uris", [])) == 1:  # one song: keep going afterwards, forever (radio), in its mood
            seed = body["uris"][0]
            mood = mood or moods.of(seed)
            if more is None:
                more = moods.similar(mood, self._pool(), {seed}, 40, cand[2].rpartition(" by ")[2]) if mood else []
                if not more:  # not tagged yet: a few by the same artist now; the mood takes over in seconds
                    more = self._more_like(cand[2], seed, n=3)
            body = {"uris": body["uris"] + more}
            self._radio_start(cand[2], body["uris"], mood)
        else:
            self.radio = None  # an album / playlist / artist: Spotify plays the whole thing itself
        self._req("PUT", "/me/player/play", {"device_id": target["id"]}, body)
        if self._playing_on(target, 1.2):
            return f"Playing {cand[2]}."
        # Spotify accepted it, but the device didn't start (asleep, app in the background): hand it over explicitly
        self._req("PUT", "/me/player", body={"device_ids": [target["id"]], "play": True})
        if self._playing_on(target, 1.5):
            return f"Playing {cand[2]} on {target['name']}."
        return (f"Spotify didn't start {cand[2]} on {target['name']}. Open the Spotify app on it, "
                f"make sure it's awake, and ask again.")

    # --- radio: the music never runs out ---------------------------------------------------------------------------
    def _radio_start(self, desc: str, queued: list[str], mood: dict | None = None) -> None:
        artist = desc.rpartition(" by ")[2].strip()
        self.radio = {"artist": artist, "tamil": any(_same(artist, a) or a.lower() in artist.lower() for a in TAMIL),
                      "known": set(queued), "paused_since": None, "mood": mood, "list": list(queued)}
        if mood is None and queued:  # a song nobody has tagged: tag it now, then queue songs in its mood
            import threading

            threading.Thread(target=self._mood_for_seed, args=(self.radio, desc, queued[0]), daemon=True,
                             name="seed-mood").start()
        moods.tag_missing(self._pool(), self.cfg)  # whatever isn't tagged yet, in the background (only the first time)
        if not getattr(self, "_radio_thread", None):
            import threading

            self._radio_thread = threading.Thread(target=self._radio_loop, daemon=True, name="spotify-radio")
            self._radio_thread.start()

    def _radio_loop(self) -> None:
        """Every 20 s while a radio is on: if fewer than 5 songs are left, queue about 10 more like it. Stops when
        you play something else yourself, or after 30 minutes paused."""
        while True:
            time.sleep(20)
            r = self.radio
            if not r:
                continue
            try:
                q = self._req("GET", "/me/player/queue") or {}
                now = (q.get("currently_playing") or {}).get("uri")
                if now and now not in r["known"]:  # you chose something else: step aside
                    self.radio = None
                    continue
                st = self._req("GET", "/me/player") or {}
                if (st.get("context") or {}).get("type") in ("playlist", "album", "artist", "show"):
                    self.radio = None  # you started a playlist / album yourself: it plays as it is, Batsy keeps out
                    continue
                if not st.get("is_playing"):
                    r["paused_since"] = r["paused_since"] or time.time()
                    if time.time() - r["paused_since"] > 1800:
                        self.radio = None
                    continue
                r["paused_since"] = None
                lst = r.get("list") or []
                pos = lst.index(now) if now in lst else -1
                item = st.get("item") or {}
                ending = (item.get("duration_ms") or 0) - (st.get("progress_ms") or 0) < 25000
                if lst and pos >= len(lst) - 2 and ending:  # the list is nearly done: the next batch, at the song's end
                    picks = self._radio_next(r, 40)
                    if picks:
                        time.sleep(max(0, ((item.get("duration_ms") or 0) - (st.get("progress_ms") or 0)) / 1000 - 1))
                        self._req("PUT", "/me/player/play", None, {"uris": picks})
                        r["known"].update(picks)
                        r["list"] = picks
            except SpotifyError:
                pass
            except Exception:
                pass

    def _pool(self) -> list:
        """Every song Batsy knows: your library, then the catalogue. [(title, artist, uri), ...]"""
        try:
            cat = json.loads(CATALOG_FILE.read_text()).get("tracks", [])
        except (OSError, ValueError):
            cat = []
        return [tuple(t[:3]) for t in self.library().get("tracks", []) + cat]

    def taste_history(self) -> dict:
        """What this person listens to, for their taste profile (moods.build_profile): Spotify's history and top
        songs (needs the user-top-read / user-read-recently-played login), saved songs, and Batsy play requests."""
        name = lambda t: f"{t['name']} by {', '.join(a['name'] for a in t.get('artists', [])[:2])}"  # noqa: E731
        out: dict[str, list[str]] = {}
        for label, path, params in [("Recently played", "/me/player/recently-played", {"limit": 50}),
                                    ("Top songs, last 4 weeks", "/me/top/tracks", {"limit": 50, "time_range": "short_term"}),
                                    ("Top songs, last 6 months", "/me/top/tracks", {"limit": 50, "time_range": "medium_term"}),
                                    ("Top songs, all time", "/me/top/tracks", {"limit": 50, "time_range": "long_term"})]:
            try:
                items = (self._req("GET", path, params) or {}).get("items", [])
                out[label] = list(dict.fromkeys(name(it.get("track") or it) for it in items if (it.get("track") or it).get("name")))
            except SpotifyError as e:
                log.info("taste: %s unavailable (%s)", label, e)
        try:
            items = (self._req("GET", "/me/top/artists", {"limit": 30, "time_range": "long_term"}) or {}).get("items", [])
            out["Top artists, all time"] = [a["name"] for a in items]
        except SpotifyError:
            pass
        out["Saved songs"] = [f"{t[0]} by {t[1]}" for t in self.library().get("tracks", [])]
        try:
            import sqlite3

            db = sqlite3.connect(DATA_DIR / "requests.db")
            asked = [r[0] for r in db.execute("SELECT text FROM requests WHERE norm LIKE 'play %' AND norm NOT IN "
                                              "('play spotify', 'play music', 'play') ORDER BY rowid DESC LIMIT 60")]
            out["Asked Batsy to play"] = list(dict.fromkeys(asked))
        except Exception:
            pass
        return out

    def find_song(self, said: str) -> tuple | None:
        """'raja raja chozhan' -> (title, artist, uri) from the songs Batsy knows, if it clearly is one."""
        from rapidfuzz import fuzz, process

        pool = self._pool()
        if not pool:
            return None
        titles = [_clean(t[0]) or t[0].lower() for t in pool]
        best = process.extractOne(_clean(said) or said, titles, scorer=fuzz.ratio)
        return pool[best[2]] if best and best[1] >= 82 else None

    def _mood_for_seed(self, r: dict, desc: str, seed: str) -> None:
        title, _, artist = desc.rpartition(" by ")
        mood = moods.of(seed) or moods.tag_now(title or desc, artist, seed, self.cfg)
        if not mood or self.radio is not r:
            return
        r["mood"] = mood
        try:  # swap the list for songs in its mood (same song, same spot); never Spotify's queue, which can't be cleared
            picks = moods.similar(mood, self._pool(), r["known"], 40, r["artist"])
            st = self._req("GET", "/me/player") or {}
            item = st.get("item") or {}
            if picks and item.get("uri") == seed:
                self._req("PUT", "/me/player/play", None, {"uris": [seed] + picks, "position_ms": st.get("progress_ms", 0)})
                r["known"].update(picks)
                r["list"] = [seed] + picks
                log.info("radio: the mood of %s: %s", desc, mood)
        except SpotifyError:
            pass

    def _radio_next(self, r: dict, n: int) -> list[str]:
        """Songs not played yet that feel like what you asked for (its mood); without moods: the same artist,
        then similar music (Tamil after Tamil), then anything."""
        import random

        if r.get("mood"):
            picks = moods.similar(r["mood"], self._pool(), r["known"], n, r["artist"])
            if picks:
                return picks

        try:
            cat = json.loads(CATALOG_FILE.read_text()).get("tracks", [])
        except (OSError, ValueError):
            cat = []
        lib = self.library().get("tracks", [])
        by_artist = lambda a: _same(a, r["artist"]) or r["artist"].lower() in a.lower()  # noqa: E731
        in_group = lambda a: (a in TAMIL or any(t.lower() in a.lower() for t in TAMIL)) == r["tamil"]  # noqa: E731
        fresh = lambda pool: [t[2] for t in pool if t[2] not in r["known"]]  # noqa: E731
        for pool in ([t for t in lib + cat if by_artist(t[1])], [t for t in cat + lib if in_group(t[1])], lib + cat):
            picks = list(dict.fromkeys(fresh(pool)))
            if picks:
                random.shuffle(picks)
                return picks[:n]
        r["known"] = set()  # heard everything: start over
        return []

    def _more_like(self, desc: str, first: str, n: int = 25) -> list[str]:  # by artist: before moods are known
        """Songs to play after the one you asked for: more by the same artist (your saved ones, the catalogue,
        then Spotify search), shuffled, so the music carries on."""
        import random

        artist = desc.rpartition(" by ")[2].strip()
        if not artist:
            return []
        same = lambda a: _same(a, artist) or artist.lower() in a.lower()  # noqa: E731
        songs = [(t[2], t[0]) for t in self.library().get("tracks", []) if same(t[1])]  # (uri, title)
        try:
            songs += [(t[2], t[0]) for t in json.loads(CATALOG_FILE.read_text()).get("tracks", []) if same(t[1])]
        except (OSError, ValueError):
            pass
        if len(songs) < 10:
            try:
                for offset in (0, 10):
                    items = self.search(artist, "track", 10, offset=offset).get("tracks", {}).get("items", [])
                    songs += [(t["uri"], t["name"]) for t in items if t and any(same(a["name"]) for a in t.get("artists", []))]
            except SpotifyError:
                pass
        # one of each song: other releases of the same title ("From the film", "Remix") and the song you asked
        # for itself don't count as more
        playing = _clean(desc.rpartition(" by ")[0])
        seen, rest = {playing}, []
        for uri, title in songs:
            key = _clean(title) or title.lower()
            if uri != first and key not in seen:
                seen.add(key)
                rest.append(uri)
        random.shuffle(rest)
        return rest[:n]

    def choose(self, n: str) -> str | None:
        """Answers to "Is it X, or Y?" and "not that one" after a play. None if n isn't one."""
        if self.pending:
            pick = {"yes": 0, "yeah": 0, "yep": 0, "yup": 0, "correct": 0, "that one": 0, "the first one": 0,
                    "first": 0, "the first": 0, "the second one": 1, "second": 1, "the second": 1, "the other one": 1,
                    "the other": 1, "the third one": 2, "third": 2, "the third": 2}.get(re.sub(r"^(it'?s|its) ", "", n))
            if pick is not None and pick < len(self.pending):
                cand, device = self.pending[pick], self.pending_device
                self.last, self.pending = self.pending[pick:] + self.pending[:pick], []
                return self._start(cand, device)
            if re.fullmatch(r"(no|nope|neither|neither of them|no it'?s not|not those|none of them)", n):
                self.pending = self.pending[2:] if len(self.pending) > 2 else []
                return self._ask() if self.pending else "Okay. Say the song name and the artist, like: play Numb by Linkin Park."
            self.pending = []  # they moved on to something else
            return None
        if self.last and re.fullmatch(r"(no )?(not (that|this) (one|song)|wrong song|that'?s the wrong song|that'?s not it|"
                                      r"that'?s not the (right )?song|play the other one|different song)", n):
            self.last = self.last[1:]
            if not self.last:
                return "That was the last match I had. Say the song name and the artist."
            return self._start(self.last[0])
        return None


    def queue(self, query: str) -> str:
        body, what = self.resolve(query, "track")
        self._req("POST", "/me/player/queue", {"uri": body["uris"][0], **self._dev_params()})
        return f"Queued {what}."


def _clean(s: str) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]| [-\u2013\u2014] .*$|feat\..*$", "", s.lower())  # "(feat. X)", " - Remastered 2011"
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def _score(said: str, name: str, artist: str = "", said_artist: str = "") -> float:
    """0..1: how well a title (and artist) matches what was said."""
    from difflib import SequenceMatcher

    q, nm, ar = _clean(said), _clean(name), _clean(artist)
    if not q or not nm:
        return 0.0
    forms = [nm, f"{nm} {ar}".strip(), f"{ar} {nm}".strip()]
    ratio = max(SequenceMatcher(None, q, f).ratio() for f in forms)
    words = set(q.split())
    overlap = len(words & (set(nm.split()) | set(ar.split()))) / len(words)
    score = max(ratio, 0.95 * overlap if len(words) > 1 or q == nm else 0)
    if said_artist:  # "X by Y": the artist has to match too
        score = 0.6 * score + 0.4 * SequenceMatcher(None, _clean(said_artist), ar).ratio()
    return round(score, 3)


def _same(a: str, b: str) -> bool:
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    return norm(a) == norm(b)


def parse_play(q: str) -> tuple[str, str]:
    """'the album x' -> (album, x); 'x by y' -> (track_by, 'x|y'); 'songs by y' -> (artist, y) ..."""
    q = re.sub(r"^(some|a|the song|song)\s+", "", q.strip())
    for pattern, kind in [
        (r"^(?:the )?album (.+)$", "album"),
        (r"^(?:my )?playlist (.+)$", "playlist"),
        (r"^(?:my |the )?(.+?) playlist$", "playlist"),
        (r"^(?:songs|music|tracks|something) (?:by|from) (.+)$", "artist"),
        (r"^(?:the )?artist (.+)$", "artist"),
    ]:
        m = re.match(pattern, q)
        if m:
            return kind, m.group(1)
    m = re.match(r"^(.+?) by (.+)$", q)
    if m:
        return "track_by", f"{m.group(1)}|{m.group(2)}"
    return "auto", q


LEARN_TASTE = re.compile(r"^(?:please )?(?:learn|study|understand|figure out|update|relearn)(?: my)? (?:music )?(?:taste|"
                         r"taste in music|music|listening(?: history)?)(?: again)?$")
CORRECT_THIS = re.compile(r"^(?:no )?(?:this|this song|that song|that|it|the song|this one)(?: is|'s| was) (?:a |an |more of a |"
                          r"more like a |more like an |actually a |actually an )?(?P<what>.+?)(?: song| one| track| number)?$")
CORRECT_NAMED = re.compile(r"^(?P<song>.+?) is (?:a |an |actually a |actually an )(?P<what>.+?)(?: song| one| track| number)$")


def taste_command(sp: Spotify, n: str) -> str | None:
    """Teaching Batsy how YOU hear your music. None if n isn't about that."""
    if LEARN_TASTE.match(n):
        def learn():
            summary = moods.build_profile(sp.taste_history(), sp.cfg)
            if summary:
                moods.tag_missing(sp._pool(), sp.cfg, everything=True)  # every song again, the way you hear them
        import threading

        threading.Thread(target=learn, daemon=True, name="learn-taste").start()
        return ("Learning your taste from your Spotify history. Then I'll re-tag your songs to match, "
                "which takes about fifteen minutes in the background.")
    m = CORRECT_THIS.match(n)
    if m and moods.wanted(m["what"]):
        now = sp._req("GET", "/me/player") or {}
        item = now.get("item") or {}
        if not item.get("uri"):
            return "Nothing's playing, so I don't know which song you mean."
        song = (item["name"], ", ".join(a["name"] for a in item.get("artists", [])[:2]), item["uri"])
    else:
        m = CORRECT_NAMED.match(n)
        if not (m and moods.wanted(m["what"])):
            return None
        song = sp.find_song(m["song"])
        if not song:
            return None  # not a song Batsy knows: not this command
    new = moods.correct(song[2], song[0], song[1], m["what"])
    if not new:
        return None
    if sp.radio and sp.radio.get("known") and song[2] in sp.radio["known"]:
        sp.radio["mood"] = new  # the radio playing it follows the correction from now on
    era = f"{new['y']}s " if new.get("y") else ""
    return f"Got it. {song[0]} is {era}{' and '.join(new['m']) or 'that'}, and I'll treat songs like it the same way."


_volume_t = 0.0  # the last volume command: "keep it at 50" soon after means the music


def speaker_volume(change: int | None, to: int | None = None) -> str | None:
    """The Bluetooth speaker's own level (the laptop sends it 40% by default: Spotify at 100% was still quiet).
    None when no Bluetooth speaker is connected (then it's Spotify's volume)."""
    import json as _json
    import subprocess

    sinks = _json.loads(subprocess.run(["pactl", "-f", "json", "list", "sinks"], capture_output=True, text=True,
                                       timeout=10).stdout or "[]")
    bt = next((x for x in sinks if x.get("name", "").startswith("bluez_output.")), None)
    if not bt:
        return None
    now = round(sum(int(v["value_percent"].rstrip("%")) for v in bt["volume"].values()) / max(1, len(bt["volume"])))
    new = max(0, min(100, to if to is not None else now + change))
    subprocess.run(["pactl", "set-sink-volume", bt["name"], f"{new}%"], timeout=10)
    return f"Speaker at {new} percent." if new < 100 or now < 100 else "The speaker's already at full volume."


def handle_local(sp: Spotify, n: str) -> str | None:
    """Zero-token handling of a normalised utterance. Returns the reply ('' = silent), or None if not music."""
    said = sp.choose(n)  # "yes" / "the second one" / "not that one"
    if said is not None:
        return said
    m = re.fullmatch(rf"(?:please )?(?:play|move|switch|transfer|put|continue|resume|send)(?: it| this| that| the music| music|"
                     rf" spotify| the song| this song| playback| the current song)?(?: (?:on|to|onto|in|over to|on to)"
                     rf" (?:my |the )?{DEVICE_WORDS})(?: instead| please| now)?", n)
    if m:
        return sp.transfer(m.group(1))
    if re.fullmatch(r"(pause|stop)( the)?( music| song| spotify| playback)?", n) and n != "stop":
        return sp.pause()
    said = taste_command(sp, n)  # "this song is an old feel-good song", "learn my music taste"
    if said is not None:
        return said
    if re.fullmatch(r"(resume|unpause|continue|play)( the)?( music| song| spotify)?( please)?|(resume|continue) playing", n):
        return sp.resume()
    if re.fullmatch(r"(next|skip)( song| track| this| this song| it)?( please)?|play the next song", n):
        return sp.next()
    if re.fullmatch(r"(previous|last|go back)( song| track)?|play the (previous|last) song", n):
        return sp.previous()
    if re.fullmatch(r"what('s| is) (playing|this song|the song|this)|what song is (this|playing)|"
                    r"who (sings|is singing) this( song)?|what am i listening to|which song is this", n):
        return sp.now_playing()
    if re.fullmatch(r"(like|save|love|heart) (this|the|this) song|add this( song)? to (my )?(liked songs|likes|library)", n):
        return sp.like_current()
    # "set the music volume to 60", "keep the music volume at 58", "music at 40", and right after a volume change
    # "keep it at 50" / "make it 30" (those went to the AI, which can't touch the speaker)
    m = re.fullmatch(r"(?:please )?(?:(?:set|keep|put|make|turn|bring|change|leave)(?: the)? )?(?:music|spotify|ipad|speaker|"
                     r"song|sound)(?: volume)? (?:to |at |on )?(\d{1,3})(?: percent| %)?(?: please)?", n) or \
        re.fullmatch(r"(?:please )?(?:set|keep|put|make|turn|bring|change|leave)(?: the)? volume (?:to |at )?(\d{1,3})"
                     r"(?: percent| %)?(?: please)?", n) or \
        (time.time() - _volume_t < 180 and re.fullmatch(
            r"(?:please )?(?:set|keep|put|make|turn|bring|change|leave)? ?(?:it|that) (?:to |at |down to |up to )?(\d{1,3})"
            r"(?: percent| %)?(?: please)?", n))
    if m:
        globals()["_volume_t"] = time.time()
        to = int(m.group(1))
        return speaker_volume(None, to) or sp.volume(to)
    up = re.fullmatch(r"(?:please )?(?:(?:increase|raise|turn up|bump up|pump up|crank up)(?: the)? (?:music|song|spotify|volume|"
                      r"music volume|speaker)(?: volume)?(?: up)?|(?:turn )?(?:the )?(?:music|song|spotify|volume|music volume) up|"
                      r"(?:make )?(?:the )?(?:music|song|it) louder|louder|volume up)(?: a (?:bit|little|lot))?(?: please)?", n)
    down = re.fullmatch(r"(?:please )?(?:(?:decrease|lower|reduce|turn down)(?: the)? (?:music|song|spotify|volume|"
                        r"music volume|speaker)(?: volume)?(?: down)?|(?:turn )?(?:the )?(?:music|song|spotify|volume|music volume) down|"
                        r"(?:make )?(?:the )?(?:music|song|it) (?:quieter|softer)|quieter|softer|volume down)(?: a (?:bit|little|lot))?(?: please)?", n)
    if up or down:  # ("increase the music volume" went to the slow AI: 3 minutes, then "say yes or no")
        globals()["_volume_t"] = time.time()  # ("keep it at 50" right after is about this)
        step = 25 if "lot" in n else 8 if re.search(r"\b(bit|little)\b", n) else 15
        said = speaker_volume(step if up else -step)  # on the Bluetooth speaker, its level is the one that counts
        if said:
            return said
        dev = (sp._req("GET", "/me/player") or {}).get("device") or {}
        now = dev.get("volume_percent")
        if now is None:
            return "Nothing's playing, so there's no music volume to change."
        return sp.volume(max(0, min(100, now + (step if up else -step))))
    m = re.fullmatch(r"(turn )?shuffle (on|off)", n)
    if m:
        return sp.shuffle(m.group(2) == "on")
    if re.fullmatch(r"(play )?(something else|another (one|song)|a different (one|song)|some other song)( please)?", n):
        return sp.choose("not that one") or sp.next()  # the next best match for the last request, or just skip
    m = re.fullmatch(r"(play|put on|queue|add) (.+?)( on spotify)?( to the queue| next)?( please)?", n)
    if m and not NOT_MUSIC.search(m.group(2)):
        what, device = m.group(2), None
        d = re.search(rf"\s+(?:on|in|to|onto) (?:my |the )?{DEVICE_WORDS}(?: not .*| instead)?$", what)
        if d:  # "play numb on my ipad": a device, not part of the song name
            what, device = what[:d.start()].strip(), d.group(1)
        what = re.sub(r"\s+(?:on|in) spotify\b.*$", "", what).strip()
        if not what or GENERIC.match(what):  # "play spotify on my ipad", "play the current song"
            return sp.transfer(device) if device else sp.resume()
        if m.group(1) in ("queue", "add") or m.group(4):
            if m.group(1) == "add" and not m.group(4):
                return None  # "add X" without "to the queue" is ambiguous; let Claude handle it
            return sp.queue(what)
        kind, query = parse_play(what)
        return sp.play(query, kind, device)
    return None
