#!/usr/bin/env python3
"""select-nostr-feed : prépare une sélection d'articles RSS/Atom à valider, puis publie sur Nostr.

Rien n'est publié sans validation. Le programme lit les flux, applique les filtres et range les
articles retenus dans une liste d'attente. Sur la page web, chaque article est validé (avec ou sans
modification du texte) ou écarté. Les notes validées sont ensuite publiées automatiquement.

La clé du compte Nostr n'est jamais ici : une application de signature (Clave) la garde et signe à
distance chaque note validée (NIP-46, « bunker »). GitHub ne connaît que l'adresse de connexion.

Utilisation :
  python select-nostr-feed.py --collecter   -> applique les choix faits sur la page et lit les flux
       --planifie                              ne lit les flux que si la fréquence choisie est atteinte
       --sans-lecture                          applique seulement les choix
  python select-nostr-feed.py --publier     -> fait signer et publie les notes validées (adresse dans BUNKER_URL)
       --connexion                             vérifie aussi la liaison avec l'application de signature
  python select-nostr-feed.py --analyse     -> liste tous les articles des flux, pour choisir des filtres

Fichiers de réglage (branche main, gérés par la page) :
  feeds.txt     une ligne par flux : adresse-du-flux nom emoji #hashtags dossier=theme
  dossiers.txt   dossiers de flux par thème : hashtags communs, pause (facultatif)
  relays.txt    relais où chercher la liste de relais du compte Nostr
  settings.txt  fréquence de lecture, intervalle entre deux notes, durée de garde, mention client
  filtres.txt   règles d'exclusion et d'inclusion, communes ou propres à un flux

Mémoire (branche « etat », dossier ETAT_DIR) :
  state.json    articles déjà vus, activité ; attente.json : la liste d'articles ; exclus.json : le journal des filtres
  choix/        un fichier par envoi de la page, supprimé une fois appliqué
"""
import asyncio
import base64
import calendar
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlparse, urlunparse

# ---------------------------------------------------------------- réglages
MAX_CATEGORIES = 3     # hashtags tirés des catégories de l'article (« categories=non » sur un flux pour les retirer)
KEEP_SEEN = 500        # ids mémorisés par flux
KEEP_LINKS = 5000      # liens déjà proposés, tous flux confondus
BASE = Path(__file__).resolve().parent
FEEDS_FILE = BASE / "feeds.txt"
GROUPS_FILE = BASE / "dossiers.txt"
SETTINGS_FILE = BASE / "settings.txt"
RELAYS_FILE = BASE / "relays.txt"
FILTERS_FILE = BASE / "filtres.txt"
ETAT = Path(os.environ.get("ETAT_DIR") or BASE / "etat")  # copie de travail de la branche « etat »
STATE_FILE = ETAT / "state.json"
QUEUE_FILE = ETAT / "attente.json"   # la liste d'articles : à valider, validés, écartés, publiés
CHOICES_DIR = ETAT / "choix"         # choix envoyés par la page, pas encore appliqués
CONSERVATION_JOURS = 7               # articles publiés ou écartés : encore visibles sur la page pendant ce temps
PAGES_MAX = 25                       # pages d'articles ouvertes au plus par lecture, pour compléter les aperçus
NOTE_MAX = 10000                     # longueur maximale d'une note personnalisée
EXCLUS_FILE = ETAT / "exclus.json"   # journal des articles écartés (affiché par la page d'administration)
JOURNAL_JOURS = 7                    # durée de conservation du journal
JOURNAL_MAX = 300                    # entrées gardées au plus par flux
# Noms présentés aux sites des flux, essayés dans l'ordre : certains sites (20 Minutes)
# n'acceptent que le premier format, d'autres (France 24) que le second.
USER_AGENTS = [
    "Mozilla/5.0 (compatible; select-nostr-feed/1.0; lecteur RSS pour Nostr)",
    "select-nostr-feed (bot Nostr d'actualités)",
]


def fetch_feed(url):
    """Lit un flux ; si le site le refuse ou le renvoie vide, réessaie avec l'autre nom."""
    import feedparser
    parsed = None
    for agent in USER_AGENTS:
        parsed = feedparser.parse(url, agent=agent)
        if parsed.entries:
            break
    return parsed


# Annuaire de listes de relais, toujours consulté en plus de relays.txt.
INDEX_RELAYS = ["wss://purplepag.es"]


CLIENT_MAX = 50         # longueur de la mention « via … »
CADENCE_WORKFLOW = 10   # le workflow se lance toutes les 10 minutes


def load_settings():
    """settings.txt, une ligne par réglage :
      frequence: 20    minutes entre deux lectures des flux (multiple de 10)
      intervalle: 10   minutes entre deux notes (multiple de 10 ; 0 = sans attendre)
      expiration: 7    jours avant d'écarter un article resté sans réponse (0 = jamais)
      client: Texte    facultatif : tag ["client", "Texte"] joint aux notes (mention « via … »)
    La ligne « jeton_expire: AAAA-MM-JJ » sert seulement à la page d'administration."""
    settings = {"intervalle": 10, "expiration": 7, "client": ""}
    for num, line in enumerate(SETTINGS_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        key, _, value = (part.strip() for part in line.partition(":"))
        key = key.lower().replace("é", "e")
        if key == "jeton_expire":
            continue
        if key == "client":
            if len(value) > CLIENT_MAX:
                sys.exit(f"settings.txt ligne {num} : client, {CLIENT_MAX} caractères au plus")
            settings["client"] = value
            continue
        if key not in ("frequence", "intervalle", "expiration"):
            sys.exit(f"settings.txt ligne {num} : réglage inconnu « {key} »")
        ok = value.isascii() and value.isdigit()
        if ok and key != "expiration":
            ok = int(value) % CADENCE_WORKFLOW == 0 and (key == "intervalle" or int(value) > 0)
        if not ok:
            sys.exit(f"settings.txt ligne {num} : valeur « {value} » invalide pour « {key} »")
        settings[key] = int(value)
    if "frequence" not in settings:
        sys.exit("settings.txt : ligne « frequence: … » manquante")
    return settings


def current_slot(frequence, now=None):
    """Numéro du créneau de lecture en cours (change toutes les « frequence » minutes)."""
    return int((time.time() if now is None else now) // (frequence * 60))


def is_due(state, settings, now=None):
    """Vrai si les flux n'ont pas encore été lus dans le créneau en cours."""
    return state.get("_dernier_creneau") != [settings["frequence"], current_slot(settings["frequence"], now)]


def load_relays():
    """relays.txt : relais où chercher la liste du compte, une adresse wss:// par ligne (# = ligne ignorée)."""
    relays = []
    for num, line in enumerate(RELAYS_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        if not re.match(r"^wss?://\S+$", line):
            sys.exit(f"relays.txt ligne {num} : adresse invalide « {line} » (doit commencer par wss://)")
        relays.append(line.rstrip("/"))
    if not relays:
        sys.exit("relays.txt ne contient aucun relais.")
    return relays

# ------------------------------------------------- Schnorr BIP340 (secp256k1)
P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0] and a[1] != b[1]:
        return None
    if a == b:
        lam = 3 * a[0] * a[0] * pow(2 * a[1], P - 2, P) % P
    else:
        lam = (b[1] - a[1]) * pow(b[0] - a[0], P - 2, P) % P
    x = (lam * lam - a[0] - b[0]) % P
    return (x, (lam * (a[0] - x) - a[1]) % P)


def _mul(pt, k):
    r = None
    while k:
        if k & 1:
            r = _add(r, pt)
        pt = _add(pt, pt)
        k >>= 1
    return r


def _th(tag, msg):
    t = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(t + t + msg).digest()


def _b(x):
    return x.to_bytes(32, "big")


def pubkey(sk):
    return _b(_mul(G, sk)[0])


def sign(msg, sk, aux=None):
    pt = _mul(G, sk)
    d = sk if pt[1] % 2 == 0 else N - sk
    aux = secrets.token_bytes(32) if aux is None else aux
    t = _b(d ^ int.from_bytes(_th("BIP0340/aux", aux), "big"))
    k0 = int.from_bytes(_th("BIP0340/nonce", t + _b(pt[0]) + msg), "big") % N
    r = _mul(G, k0)
    k = k0 if r[1] % 2 == 0 else N - k0
    e = int.from_bytes(_th("BIP0340/challenge", _b(r[0]) + _b(pt[0]) + msg), "big") % N
    return _b(r[0]) + _b((k + e * d) % N)


# ------------------------------------------------------------- bech32 (npub)
CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values):
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    return chk


def _hrp_expand(hrp):
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convert(data, frm, to, pad):
    acc = bits = 0
    out = []
    for v in data:
        acc = (acc << frm) | v
        bits += frm
        while bits >= to:
            bits -= to
            out.append((acc >> bits) & ((1 << to) - 1))
    if pad and bits:
        out.append((acc << (to - bits)) & ((1 << to) - 1))
    return out


def bech32_encode(hrp, raw):
    data = _convert(raw, 8, 5, True)
    pm = _polymod(_hrp_expand(hrp) + data + [0] * 6) ^ 1
    return hrp + "1" + "".join(CHARSET[d] for d in data + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def bech32_decode(text):
    """« npub1… » ou « nprofile1… » -> clé publique (hexadécimal), ou None si le code est faux."""
    hrp, _, rest = text.lower().rpartition("1")
    data = [CHARSET.find(c) for c in rest]
    if hrp not in ("npub", "nprofile") or len(data) < 7 or -1 in data or _polymod(_hrp_expand(hrp) + data) != 1:
        return None
    raw = bytes(_convert(data[:-6], 5, 8, False))
    if hrp == "npub":
        return raw.hex() if len(raw) == 32 else None
    while len(raw) >= 2:  # nprofile : suite de champs type, longueur, valeur ; le type 0 est la clé
        kind, size = raw[0], raw[1]
        if kind == 0 and size == 32 and len(raw) >= 34:
            return raw[2:34].hex()
        raw = raw[2 + size:]
    return None


# ------------------------------------------------------------------- Nostr
def make_event(sk, content, tags, created, kind=1):
    pub = pubkey(sk).hex()
    serial = json.dumps([0, pub, created, kind, tags, content],
                        separators=(",", ":"), ensure_ascii=False)
    eid = hashlib.sha256(serial.encode()).digest()
    return {"id": eid.hex(), "pubkey": pub, "created_at": created, "kind": kind,
            "tags": tags, "content": content, "sig": sign(eid, sk).hex()}


async def send_to_relay(url, events):
    """Envoie les événements à un relais ; renvoie les ids acceptés."""
    import websockets
    ok = set()
    try:
        async with websockets.connect(url, open_timeout=10, close_timeout=5) as ws:
            for ev in events:
                await ws.send(json.dumps(["EVENT", ev], ensure_ascii=False))
            pending = {ev["id"] for ev in events}
            deadline = time.monotonic() + 15
            while pending and time.monotonic() < deadline:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 5))
                except asyncio.TimeoutError:
                    break
                if msg[0] == "OK" and msg[1] in pending:
                    pending.discard(msg[1])
                    if msg[2]:
                        ok.add(msg[1])
                    else:
                        print(color(f"  {url} a refusé : {msg[3] if len(msg) > 3 else ''}", RED))
    except Exception as exc:  # relais injoignable : on continue avec les autres
        print(color(f"  {url} : erreur {exc!r}", RED))
    print(color(f"  {url} : {len(ok)}/{len(events)} accepté(s)", GREEN if ok else RED))
    return ok


async def publish(events, relays, details=None):
    """Envoie à tous les relais ; renvoie les ids acceptés par au moins un relais.
    details (dict facultatif) reçoit, pour chaque relais, les ids qu'il a acceptés."""
    results = await asyncio.gather(*(send_to_relay(r, events) for r in relays))
    if details is not None:
        details.update(zip(relays, results))
    return set().union(*results) if results else set()


# ------------------------------------------------------------ journal des articles écartés
def journal_entry(e, feed_url, motif, regle=""):
    """Une ligne du journal : motif = filtre, selection (hors sélection) ou doublon."""
    return {"t": int(time.time()), "flux": feed_url, "titre": clean_text(e.get("title"))[:200],
            "lien": clean_link((e.get("link") or "").strip()), "motif": motif, "regle": regle}


def save_journal(new_entries):
    """Ajoute les entrées de ce lancement à exclus.json ({adresse du flux: [entrées, la plus récente d'abord]}).
    Une erreur ici ne doit jamais empêcher la publication : on prévient et on continue."""
    if not new_entries:
        return
    try:
        try:
            journal = json.loads(EXCLUS_FILE.read_text(encoding="utf-8")) if EXCLUS_FILE.exists() else {}
            if not isinstance(journal, dict):
                raise ValueError
        except ValueError:
            print(color("exclus.json illisible : journal recommencé", YELLOW))
            journal = {}
        limit = int(time.time()) - JOURNAL_JOURS * 86400
        for account, entries in new_entries.items():
            old = [x for x in journal.get(account, []) if isinstance(x, dict) and x.get("t", 0) >= limit]
            journal[account] = (entries + old)[:JOURNAL_MAX]
        for account in list(journal):  # flux sans entrée récente : retirés
            journal[account] = [x for x in journal[account] if isinstance(x, dict) and x.get("t", 0) >= limit]
            if not journal[account]:
                del journal[account]
        EXCLUS_FILE.write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as err:  # noqa: BLE001 - le journal est secondaire
        print(color(f"journal des articles écartés non enregistré : {err}", YELLOW))


# ------------------------------------------------------------ activité (affichée par la page d'administration)
JOURS_ACTIVITE = 400  # environ 13 mois : de quoi tracer 8 semaines et 12 mois dans la page


def today_paris():
    """Date du jour à l'heure de Paris (AAAA-MM-JJ)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def activity_for(state, account, day):
    """Activité d'un flux : compteurs du jour, dernière note, dernier lancement."""
    act = state.setdefault("_activite", {}).setdefault(account, {})
    jours = act.setdefault("jours", {})
    jours.setdefault(day, {"notes": 0, "retenus": 0, "exclus": 0, "doublons": 0, "max": 0})
    for old in sorted(jours)[:-JOURS_ACTIVITE]:  # on ne garde que les JOURS_ACTIVITE derniers jours
        del jours[old]
    return act


# ------------------------------------------------------------ signature à distance (NIP-46, « bunker »)
# Le bot a sa propre clé, calculée à partir de l'adresse bunker:// (toujours la même pour une même adresse).
# Elle sert seulement à parler à l'application de signature ; celle-ci décide de signer ou non.
def _hmac(key, data):
    return hmac.new(key, data, hashlib.sha256).digest()


def _chacha20(key, nonce, data):
    """ChaCha20 (RFC 8439), compteur à 0."""
    mask = 0xFFFFFFFF
    base = list(struct.unpack("<4I", b"expand 32-byte k") + struct.unpack("<8I", key) + (0,) + struct.unpack("<3I", nonce))
    out = bytearray()
    for block in range((len(data) + 63) // 64):
        base[12] = block
        x = base[:]

        def quarter(a, b, c, d):
            for one, two, three, n in ((a, b, d, 16), (c, d, b, 12), (a, b, d, 8), (c, d, b, 7)):
                x[one] = (x[one] + x[two]) & mask
                v = x[three] ^ x[one]
                x[three] = ((v << n) & mask) | (v >> (32 - n))
        for _ in range(10):
            quarter(0, 4, 8, 12); quarter(1, 5, 9, 13); quarter(2, 6, 10, 14); quarter(3, 7, 11, 15)
            quarter(0, 5, 10, 15); quarter(1, 6, 11, 12); quarter(2, 7, 8, 13); quarter(3, 4, 9, 14)
        stream = struct.pack("<16I", *((a + b) & mask for a, b in zip(x, base)))
        out += bytes(a ^ b for a, b in zip(data[block * 64:block * 64 + 64], stream))
    return bytes(out)


def _lift_x(x):
    """Point de la courbe d'abscisse x et d'ordonnée paire."""
    if not 0 < x < P:
        raise ValueError("clé publique invalide")
    y = pow((pow(x, 3, P) + 7) % P, (P + 1) // 4, P)
    if (y * y - pow(x, 3, P) - 7) % P:
        raise ValueError("clé publique invalide")
    return x, y if y % 2 == 0 else P - y


def conversation_key(sk, pub):
    """Clé partagée NIP-44 entre notre clé privée et une clé publique (hexadécimal)."""
    return _hmac(b"nip44-v2", _b(_mul(_lift_x(int(pub, 16)), sk)[0]))


def _message_keys(conv, nonce):
    out = block = b""
    for i in range(1, 4):
        block = _hmac(conv, block + nonce + bytes([i]))
        out += block
    return out[:32], out[32:44], out[44:76]


def _padded_len(n):
    if n <= 32:
        return 32
    power = 1 << (n - 1).bit_length()
    chunk = 32 if power <= 256 else power // 8
    return chunk * ((n - 1) // chunk + 1)


def nip44_encrypt(text, conv, nonce=None):
    data = text.encode()
    if not 1 <= len(data) <= 65535:
        raise ValueError("message trop long pour être chiffré")
    nonce = nonce or secrets.token_bytes(32)
    key, iv, mac_key = _message_keys(conv, nonce)
    padded = struct.pack(">H", len(data)) + data + bytes(_padded_len(len(data)) - len(data))
    cipher = _chacha20(key, iv, padded)
    return base64.b64encode(b"\x02" + nonce + cipher + _hmac(mac_key, nonce + cipher)).decode()


def nip44_decrypt(payload, conv):
    raw = base64.b64decode(payload, validate=True)
    if len(raw) < 99 or raw[0] != 2:
        raise ValueError("chiffrement inconnu")
    nonce, cipher, mac = raw[1:33], raw[33:-32], raw[-32:]
    key, iv, mac_key = _message_keys(conv, nonce)
    if not hmac.compare_digest(mac, _hmac(mac_key, nonce + cipher)):
        raise ValueError("message altéré")
    padded = _chacha20(key, iv, cipher)
    size = struct.unpack(">H", padded[:2])[0]
    if not size or len(padded) != 2 + _padded_len(size):
        raise ValueError("message mal formé")
    return padded[2:2 + size].decode()


class BunkerError(Exception):
    """etat : adresse, injoignable, silence ou refus (affiché par la page)."""
    def __init__(self, etat, message=""):
        super().__init__(message or etat)
        self.etat, self.message = etat, re.sub(r"\s+", " ", str(message))[:200]


def parse_bunker(url):
    """bunker://<clé publique>?relay=wss://…&secret=… -> (clé publique, relais, code)"""
    parts = urlparse("".join(url.split()))
    query = parse_qsl(parts.query)
    relays = [v.rstrip("/") for k, v in query if k == "relay" and v.startswith("wss://")]
    code = next((v for k, v in query if k == "secret"), "")
    pub = parts.netloc.lower()
    if parts.scheme != "bunker" or not re.fullmatch(r"[0-9a-f]{64}", pub) or not relays:
        raise BunkerError("adresse", "adresse bunker:// incomplète")
    if len(code) < 8:  # sans code, la clé du bot serait devinable
        raise BunkerError("adresse", "l'adresse bunker:// ne contient pas de code secret")
    return pub, relays, code


class Bunker:
    """Dialogue avec l'application de signature, par un relais, en messages chiffrés (kind 24133)."""
    REPONSE = float(os.environ.get("ATTENTE_BUNKER") or 75)  # secondes : le temps de réveiller le téléphone

    def __init__(self, url):
        self.remote, self.relays, self.code = parse_bunker(url)
        digest = hashlib.sha256(b"select-nostr-feed|" + "".join(url.split()).encode()).digest()
        self.sk = int.from_bytes(digest, "big") % (N - 1) + 1
        self.pub = pubkey(self.sk).hex()
        self.conv = conversation_key(self.sk, self.remote)
        self.ws = None

    async def open(self):
        import websockets
        for relay in self.relays:
            try:
                self.ws, self.relay = await websockets.connect(relay, open_timeout=15, close_timeout=5), relay
                await self._subscribe()
                return
            except Exception as exc:  # noqa: BLE001
                print(color(f"  {relay} : {type(exc).__name__}", YELLOW))
        raise BunkerError("injoignable", "relais de l'application de signature injoignable")

    async def close(self):
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:  # noqa: BLE001
                pass

    async def _subscribe(self):
        await self.ws.send(json.dumps(["REQ", "bunker", {"kinds": [24133], "#p": [self.pub], "since": int(time.time()) - 30}]))

    def _read(self, ev, ident):
        """Réponse déchiffrée si l'événement vient bien de l'application et répond à cette demande."""
        try:
            if ev["kind"] != 24133 or not valid_event(ev, self.remote):
                return None
            data = json.loads(nip44_decrypt(ev["content"], self.conv))
            return data if data.get("id") == ident else None
        except Exception:  # noqa: BLE001 - message d'un autre ou illisible
            return None

    async def request(self, method, params):
        ident = secrets.token_hex(8)
        content = nip44_encrypt(json.dumps({"id": ident, "method": method, "params": params}, ensure_ascii=False), self.conv)
        event = json.dumps(["EVENT", make_event(self.sk, content, [["p", self.remote]], int(time.time()), kind=24133)])
        deadline = time.monotonic() + self.REPONSE
        waiting_user = False
        try:
            await self.ws.send(event)
            while time.monotonic() < deadline:
                msg = json.loads(await asyncio.wait_for(self.ws.recv(), max(0.1, deadline - time.monotonic())))
                if msg[0] == "AUTH" and isinstance(msg[1], str):  # relais qui demande de s'identifier (NIP-42)
                    auth = make_event(self.sk, "", [["relay", self.relay], ["challenge", msg[1]]], int(time.time()), kind=22242)
                    await self.ws.send(json.dumps(["AUTH", auth]))
                    await self._subscribe()
                    await self.ws.send(event)
                elif msg[0] == "EVENT" and len(msg) > 2:
                    data = self._read(msg[2], ident)
                    if data is None:
                        continue
                    if data.get("result") == "auth_url":
                        waiting_user = True
                    elif data.get("error"):
                        raise BunkerError("refus", data["error"])
                    else:
                        return data.get("result")
        except asyncio.TimeoutError:
            pass
        except BunkerError:
            raise
        except Exception as exc:  # noqa: BLE001 - relais coupé en cours de route
            raise BunkerError("injoignable", type(exc).__name__) from None
        raise BunkerError("silence", "accord attendu dans l'application" if waiting_user else "pas de réponse de l'application")

    async def pair(self, known):
        """Se fait reconnaître et renvoie la clé publique du compte. known : ce qu'on sait du dernier lancement."""
        if known.get("client") == self.pub and re.fullmatch(r"[0-9a-f]{64}", known.get("compte", "")):
            return known["compte"]
        try:
            answer = await self.request("connect", [self.remote, self.code, "sign_event:1"])
            if answer not in ("ack", self.code):
                raise BunkerError("refus", "réponse de connexion inattendue")
        except BunkerError as err:
            if err.etat != "refus":
                raise
            print("  code déjà utilisé ? vérification de la liaison existante")
            try:
                await self.request("ping", [])
            except BunkerError:
                raise err from None
        user = await self.request("get_public_key", [])
        if not isinstance(user, str) or not re.fullmatch(r"[0-9a-f]{64}", user):
            raise BunkerError("refus", "clé publique du compte non reçue")
        return user

    async def sign_note(self, user, text, tags):
        """Fait signer une note, puis vérifie qu'elle est exactement celle qui a été validée."""
        draft = {"kind": 1, "content": text, "tags": tags, "created_at": int(time.time())}
        answer = await self.request("sign_event", [json.dumps(draft, ensure_ascii=False)])
        try:
            ev = json.loads(answer) if isinstance(answer, str) else answer
            ok = (valid_event(ev, user) and ev["kind"] == 1 and ev["content"] == text and ev["tags"] == tags
                  and abs(ev["created_at"] - draft["created_at"]) <= 600)
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            raise BunkerError("refus", "la note signée ne correspond pas à la note validée : non publiée")
        return {k: ev[k] for k in ("id", "pubkey", "created_at", "kind", "tags", "content", "sig")}


# ------------------------------------------------------------ relais du compte (NIP-65, kind 10002)
# La liste de relais appartient au compte : elle se règle dans une appli Nostr. Le bot la lit avant
# chaque publication et ne la publie ni ne la modifie jamais.
def valid_event(ev, pub):
    """Vrai si l'événement est bien signé par cette clé (id et signature BIP340)."""
    try:
        if ev["pubkey"] != pub or ev["created_at"] > time.time() + 3600:
            return False
        serial = json.dumps([0, pub, ev["created_at"], ev["kind"], ev["tags"], ev["content"]],
                            separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(serial.encode()).digest()
        sig = bytes.fromhex(ev["sig"])
        if digest.hex() != ev["id"] or len(sig) != 64:
            return False
        r, sv = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
        if r >= P or sv >= N:
            return False
        e = int.from_bytes(_th("BIP0340/challenge", sig[:32] + bytes.fromhex(pub) + digest), "big") % N
        point = _add(_mul(G, sv), _mul(_lift_x(int(pub, 16)), N - e))
        return point is not None and point[1] % 2 == 0 and point[0] == r
    except Exception:  # noqa: BLE001 - événement mal formé
        return False


def write_relays(ev):
    """Relais d'écriture de la liste : ceux marqués « write » ou sans marque."""
    relays = []
    for tag in ev["tags"]:
        if not isinstance(tag, list) or len(tag) < 2 or tag[0] != "r" or not isinstance(tag[1], str):
            continue
        url = tag[1].strip().rstrip("/")
        if (len(tag) < 3 or tag[2] in ("", "write")) and re.match(r"^wss://[^\s/]+\S*$", url) and url not in relays:
            relays.append(url)
    return relays


async def ask_relay_list(url, pub):
    """Demande la liste d'un compte à un relais ; None si le relais ne répond pas."""
    import websockets
    found = []
    try:
        async with websockets.connect(url, open_timeout=10, close_timeout=5) as ws:
            await ws.send(json.dumps(["REQ", "relais", {"kinds": [10002], "authors": [pub], "limit": 1}]))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if msg[0] == "EVENT" and len(msg) > 2 and msg[2].get("kind") == 10002 and valid_event(msg[2], pub):
                    found.append(msg[2])
                elif msg[0] == "EOSE":
                    return found
                elif msg[0] in ("CLOSED", "AUTH"):
                    break
    except Exception as exc:  # relais injoignable : les autres peuvent répondre
        print(color(f"  {url} : erreur {exc!r}", YELLOW))
    return found or None


async def account_relays(pub, search, state, now):
    """Relais où publier pour ce compte : sa liste la plus récente, relue à chaque fois.
    Si elle est introuvable à cet instant, la dernière liste connue sert encore. Sinon : aucun relais."""
    known = state.get("_relais", {})
    if known.get("cle") != pub:  # le compte a changé : l'ancienne liste n'est pas la sienne
        known = {}
    urls = list(dict.fromkeys(search + INDEX_RELAYS + known.get("relais", [])))
    answers = await asyncio.gather(*(ask_relay_list(u, pub) for u in urls))
    events = [ev for a in answers if a for ev in a]
    newest = max(events, key=lambda ev: (ev["created_at"], ev["id"]), default=None)
    if newest and newest["created_at"] >= known.get("date", 0):
        known = {"cle": pub, "relais": write_relays(newest), "date": newest["created_at"], "vu": now}
        status = "ok" if known["relais"] else "vide"
    elif known.get("date"):
        status = "ok" if known["relais"] else "vide"
        print(color("  liste non relue cette fois : dernière liste connue utilisée", YELLOW))
    else:
        known = {"cle": pub, "relais": []}
        status = "absente" if any(a is not None for a in answers) else "injoignable"
    state["_relais"] = {**known, "etat": status}
    return known["relais"]


# ------------------------------------------------------------ configuration
GROUP_RE = re.compile(r"^[\w-]{1,40}$")
ACCOUNT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def parse_feed_line(line):
    """« URL nom [emoji] [#hashtag ...] [max=N] [categories=non] » -> dict, ou message d'erreur (str)."""
    tokens = line.split()
    if len(tokens) < 2 or not re.match(r"^https?://\S+$", tokens[0]):
        return "format attendu « adresse-du-flux nom emoji #hashtags »"
    url, account, rest = tokens[0], tokens[1].lower(), tokens[2:]
    if not ACCOUNT_RE.match(account):
        return f"nom de flux « {tokens[1]} » invalide (lettres, chiffres, - ou _)"
    if account in RESERVED:
        return f"nom de flux « {account} » réservé aux filtres : choisis un autre nom"
    emoji, hashtags, limit, categories, theme = "", [], None, True, ""
    for tok in rest:
        if tok.lower().startswith("categories="):
            value = tok.split("=", 1)[1].lower()
            if value not in ("oui", "non"):
                return f"« {tok} » invalide : categories=oui ou categories=non"
            categories = value == "oui"
        elif tok.lower().startswith("dossier="):
            theme = tok[8:].lower()
            if not GROUP_RE.match(theme):
                return f"« {tok} » invalide : lettres, chiffres, - ou _"
        elif tok.lower().startswith("max="):
            value = tok[4:]
            if not value.isdigit() or int(value) < 1:
                return f"« {tok} » invalide : max= doit être suivi d'un nombre à partir de 1"
            limit = int(value)
        elif tok.startswith("#"):
            if len(tok) > 1:
                hashtags.append(tok[1:])
        elif not re.search(r"[A-Za-z0-9]", tok):
            if emoji:
                return "un seul emoji par ligne"
            emoji = tok
        else:
            return f"« {tok} » n'est ni un emoji ni un hashtag (un hashtag commence par #)"
    return {"url": url, "account": account, "emoji": emoji, "hashtags": hashtags,
            "max": limit, "categories": categories, "dossier": theme}


def load_groups():
    """dossiers.txt (facultatif), une ligne par dossier : « nom [#hashtag ...] [pause] » -> {nom: {hashtags, pause}}"""
    groups = {}
    if not GROUPS_FILE.exists():
        return groups
    for num, line in enumerate(GROUPS_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, *rest = line.split()
        if not GROUP_RE.match(name) or not all(t.lower() == "pause" or (t.startswith("#") and len(t) > 1) for t in rest):
            sys.exit(f"dossiers.txt ligne {num} : format attendu « nom #hashtags pause » :\n  {line}")
        groups[name.lower()] = {"hashtags": [t[1:] for t in rest if t.startswith("#")],
                                "pause": any(t.lower() == "pause" for t in rest)}
    return groups


def load_feeds():
    """Lit feeds.txt : une ligne par flux.

        adresse-du-flux  nom  emoji  #hashtag #hashtag  max=N  categories=non  dossier=theme

    Tout est facultatif sauf l'adresse et le nom. max=N : articles maximum par lecture.
    categories=non : pas de hashtags tirés des catégories de l'article.
    Renvoie {nom: [flux, ...]}.
    """
    accounts = {}
    groups = load_groups()
    for num, line in enumerate(FEEDS_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        feed = parse_feed_line(line)
        if isinstance(feed, str):
            sys.exit(f"feeds.txt ligne {num} : {feed} :\n  {line}")
        group_cfg = groups.get(feed["dossier"], {"hashtags": [], "pause": False})
        feed["hashtags"] = group_cfg["hashtags"] + feed["hashtags"]  # ceux du dossier d'abord, puis ceux du flux
        feed["pause"] = group_cfg["pause"]
        accounts.setdefault(feed["account"], []).append(feed)
    return accounts


def prune_removed_feeds(state, feeds):
    """Oublie les articles vus des flux retirés : un flux remis plus tard repart comme un nouveau flux."""
    urls = {f["url"] for group in feeds.values() for f in group}
    if urls:  # garde-fou : feeds.txt vide, on ne touche à rien
        for url in [u for u in state.get("_vus", {}) if u not in urls]:
            del state["_vus"][url]


# ---------------------------------------------------------- mise en forme
def entry_id(e):
    return e.get("id") or e.get("link") or e.get("title", "")


def clean_text(raw):
    """HTML -> texte simple sur une ligne."""
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def to_hashtag(word):
    """« Proche-Orient » -> « ProcheOrient », « France 24 » -> « France24 »."""
    tag = "".join(p[:1].upper() + p[1:] for p in re.split(r"[^\w]+", word or "") if p)
    return tag if 2 <= len(tag) <= 40 else None


# Paramètres de suivi publicitaire retirés des liens (utm_source, at_medium, xtor…)
TRACKING_PREFIXES = ("utm_", "at_", "mc_", "_ga", "_gl")
TRACKING_PARAMS = {"xtor", "xts", "xtref", "fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid", "mkt_tok"}


def clean_link(url):
    """Retire les paramètres de suivi d'un lien, en gardant les autres paramètres."""
    parts = urlparse(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith(TRACKING_PREFIXES) and k.lower() not in TRACKING_PARAMS]
    fragment = "" if parts.fragment.lower().startswith(("xtor", "utm_", "at_")) else parts.fragment
    path = quote(parts.path, safe="/%:@!$&'()*+,;=~")  # accents et espaces encodés : le lien reste cliquable partout
    return urlunparse(parts._replace(path=path, query=urlencode(query, safe=":/,"), fragment=fragment))


def category_tags(e):
    """Hashtags tirés des catégories de l'article (fournies par le média)."""
    tags = [to_hashtag(t.get("term") or t.get("label")) for t in (e.get("tags") or [])[:MAX_CATEGORIES]]
    return [t for t in tags if t]


def hashtag_line(feed, categories):
    """« #Dossier #Flux #Catégorie », sans doublon ; vide si aucun."""
    unique = {}
    for h in feed["hashtags"] + (categories if feed["categories"] else []):
        unique.setdefault(h.lower(), h)
    return " ".join("#" + h for h in unique.values())


def format_note(e, feed):
    """Texte proposé pour la note (modifiable sur la page avant validation).

    🇪🇺 Titre de l'article

    https://lien-vers-l-article
    #Euronews #actualites #Catégorie
    """
    title = clean_text(e.get("title"))
    link = clean_link((e.get("link") or "").strip())
    text = f"{feed['emoji']} {title}" if feed["emoji"] else title
    if link:
        text += "\n\n" + link
    line = hashtag_line(feed, category_tags(e))
    return text + ("\n" if link else "\n\n") + line if line else text  # hashtags juste sous le lien


def refresh_hashtags(articles, groups):
    """Hashtags d'un dossier ou d'un flux changés sur la page : mis à jour dans les articles à valider.
    Une note modifiée à la main, validée, écartée ou publiée n'est jamais touchée."""
    feeds, changed = {f["url"]: f for fs in groups.values() for f in fs}, 0
    for a in articles:
        feed, link = feeds.get(a.get("flux")), a.get("lien")
        if a["statut"] != "attente" or a.get("texte") or not feed or not link:
            continue
        if feed["categories"] and "categories" not in a:
            continue  # article reçu avant cette fonction : ses catégories ne sont pas connues
        head, found, tail = a["note"].rpartition(link)
        if not found or (tail and not re.fullmatch(r"\n+#\w+(?: #\w+)*", tail)):
            continue
        line = hashtag_line(feed, a.get("categories", []))
        note = head + link + ("\n" + line if line else "")
        if note != a["note"]:
            a["note"] = note
            changed += 1
    if changed:
        print(f"Hashtags mis à jour dans {changed} article(s) à valider")


URL_RE = re.compile(r"https?://[^\s<>«»\"]+", re.IGNORECASE)
MENTION_RE = re.compile(r"nostr:((?:npub|nprofile)1[02-9ac-hj-np-z]+)", re.IGNORECASE)
HASHTAG_RE = re.compile(r"(?<![\w&#/])#(\w+)")


def note_tags(text):
    """Tags Nostr calculés à partir du texte final : liens (« r »), hashtags (« t ») et comptes
    mentionnés (« p », ce qui les prévient)."""
    links, words, people = [], [], []
    for url in URL_RE.findall(text):
        url = url.rstrip(".,;:!?'’…")
        if url.endswith(")") and "(" not in url:
            url = url.rstrip(").,;")
        if url not in links:
            links.append(url)
    for word in HASHTAG_RE.findall(URL_RE.sub(" ", text)):
        if not word.isdigit() and word.lower() not in words:
            words.append(word.lower())
    for code in MENTION_RE.findall(text):
        key = bech32_decode(code)
        if key and key not in people:
            people.append(key)
    return [["r", u] for u in links] + [["t", w] for w in words] + [["p", k] for k in people]


# ---------------------------------------------------------- aperçu du lien (image et résumé affichés par la page)
def short_text(raw, size=200):
    text = clean_text(raw)
    return text if len(text) <= size else text[:size].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def preview_from_feed(e):
    """Image et résumé fournis par le flux lui-même."""
    images = [m.get("url") for m in (e.get("media_content") or []) + (e.get("enclosures") or [])
              if m.get("medium") == "image" or (m.get("type") or "").startswith("image/")]
    images += [m.get("href") for m in e.get("enclosures") or [] if (m.get("type") or "").startswith("image/")]
    images += [m.get("url") for m in e.get("media_thumbnail") or []]
    images += re.findall(r"<img[^>]+src=[\"']([^\"']+)", e.get("summary") or "", re.IGNORECASE)
    image = next((html.unescape(u) for u in images if u and u.startswith("https://")), "")
    return {"image": image, "resume": short_text(e.get("summary"))}


def is_public_url(url):
    """Refuse les adresses internes : un flux ne doit pas faire ouvrir n'importe quoi au bot."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
        return bool(found) and all(ipaddress.ip_address(f[4][0]).is_global for f in found)
    except (OSError, ValueError):
        return False


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_public_url(newurl):
            raise OSError("redirection refusée")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            a = {k: v or "" for k, v in attrs}
            name = (a.get("property") or a.get("name") or "").lower()
            if name and a.get("content"):
                self.found.setdefault(name, a["content"])


def preview_from_page(url):
    """Image et résumé que le site prévoit pour les partages (balises og:). {} si la page ne s'ouvre pas."""
    try:
        if not is_public_url(url):
            return {}
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENTS[0], "Accept": "text/html"})
        with urllib.request.build_opener(_SafeRedirect).open(request, timeout=8) as page:
            if "html" not in page.headers.get("Content-Type", ""):
                return {}
            text = page.read(500_000).decode(page.headers.get_content_charset() or "utf-8", "replace")
        meta = _Meta()
        meta.feed(text)
        found = meta.found
        image = urljoin(url, found.get("og:image") or found.get("twitter:image") or "")
        return {"image": image if image.startswith("https://") and (found.get("og:image") or found.get("twitter:image")) else "",
                "resume": short_text(found.get("og:description") or found.get("description"))}
    except Exception:  # noqa: BLE001 - l'aperçu est secondaire : l'article est proposé sans
        return {}


def link_preview(e, link, budget):
    """Aperçu d'un article : le flux d'abord, puis la page de l'article s'il manque quelque chose."""
    found = preview_from_feed(e)
    if link and not (found["image"] and found["resume"]) and budget[0] > 0:
        budget[0] -= 1
        page = preview_from_page(link)
        found = {k: found[k] or page.get(k, "") for k in found}
    return {k: v[:1000] for k, v in found.items() if v}


# ---------------------------------------------------------- liste d'attente (attente.json)
# Un article : id, nom (du flux), dossier, flux (adresse), titre, lien, date (parution), note (texte proposé), texte (version
# personnalisée, si elle existe), statut, depuis (date du statut), motif, echecs, publie_sur.
#   statut : attente -> valide -> publie, ou ecarte (motif : manuel, expire)
def load_queue():
    if not QUEUE_FILE.exists():
        return []
    try:
        articles = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))["articles"]
        assert isinstance(articles, list)
        for a in articles:  # notes préparées avec l'ancien format et pas encore publiées : hashtags juste sous le lien
            if a.get("statut") != "publie" and a.get("lien") and a.get("note"):
                a["note"] = a["note"].replace(a["lien"] + "\n\n#", a["lien"] + "\n#")
        return articles
    except Exception as err:  # noqa: BLE001 - ne jamais écraser une liste qu'on n'a pas su lire
        sys.exit(f"attente.json illisible, rien n'a été modifié : {err!r}")


def set_status(article, statut, when, motif=None):
    article["statut"], article["depuis"] = statut, when
    for key in ("motif", "echecs"):
        article.pop(key, None)
    if motif:
        article["motif"] = motif


def apply_choice(article, choice, when):
    """Applique un choix de la page. Renvoie False s'il est sans objet ou invalide."""
    action, statut = choice.get("action"), article["statut"]
    if statut == "publie":  # trop tard : la note est partie
        return False
    if action == "valider":
        if "note" in choice:
            text = choice["note"]
            if not isinstance(text, str) or not text.strip() or len(text) > NOTE_MAX:
                return False  # jamais de publication d'un autre texte que celui validé
            text = text.replace("\r\n", "\n").strip()
            if text == article["note"]:
                article.pop("texte", None)
            else:
                article["texte"] = text
        set_status(article, "valide", when)
    elif action == "ecarter":
        set_status(article, "ecarte", when, "manuel")
    elif action == "remettre" and statut in ("valide", "ecarte"):
        set_status(article, "attente", when)
    else:
        return False
    return True


def apply_choices(articles):
    """Applique puis supprime les fichiers de choix/, du plus ancien au plus récent."""
    by_id = {a["id"]: a for a in articles}
    done = Counter()
    for path in sorted(CHOICES_DIR.glob("*.json")) if CHOICES_DIR.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            when = min(int(data["t"]), int(time.time()))
            choices = [c for c in data["choix"] if isinstance(c, dict)]
        except Exception as err:  # noqa: BLE001
            print(color(f"choix illisible, ignoré : {path.name} ({err!r})", YELLOW))
            path.unlink()
            continue
        for c in choices:
            article = by_id.get(c.get("id"))
            ok = article is not None and apply_choice(article, c, when)
            done[str(c.get("action")) if ok else "sans objet"] += 1
        path.unlink()
    if done:
        print("Choix appliqués : " + ", ".join(f"{k} ×{n}" for k, n in done.items()))


def tidy_queue(articles, settings, now):
    """Expiration des articles sans réponse, oubli des articles terminés."""
    keep = []
    for a in articles:
        if a["statut"] == "attente" and settings["expiration"] and now - a["depuis"] >= settings["expiration"] * 86400:
            set_status(a, "ecarte", now, "expire")
        if a["statut"] in ("ecarte", "publie") and now - a["depuis"] >= CONSERVATION_JOURS * 86400:
            continue
        keep.append(a)
    return keep


def ready_notes(articles, settings, state, now):
    """Notes validées à publier maintenant. Avec un intervalle : une seule, si le délai est passé.
    Une note refusée passe après les autres, pour ne pas bloquer la file."""
    notes = [a for a in articles if a["statut"] == "valide"]
    notes.sort(key=lambda a: (a.get("echecs", 0), a["depuis"], a["date"]))
    minutes = settings["intervalle"]
    if not minutes:
        return notes
    # 2 minutes de tolérance : GitHub ne lance pas le workflow à la seconde près
    return notes[:1] if now - state.get("_derniere_note", 0) >= minutes * 60 - 120 else []


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


# ------------------------------------------------------- couleurs du journal
# Le journal de GitHub Actions affiche les couleurs ANSI et les blocs repliables (::group::).
IN_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"
USE_COLOR = (IN_ACTIONS or sys.stdout.isatty()) and not os.environ.get("NO_COLOR")
BOLD, RED, GREEN, YELLOW, BLUE, MAGENTA, CYAN, GRAY = "1", "31", "32", "33", "34", "35", "36", "90"


def color(text, *codes):
    return f"\033[{';'.join(codes)}m{text}\033[0m" if USE_COLOR else text


def group(title):
    """Début d'un bloc repliable dans le journal de GitHub Actions."""
    print(f"::group::{title}" if IN_ACTIONS else f"\n===== {title} =====", flush=True)


def endgroup():
    if IN_ACTIONS:
        print("::endgroup::", flush=True)


# ----------------------------------------------------------------- filtres
# filtres.txt, une règle par ligne (champ : url, titre ou categorie) :
#   [flux] champ: texte          exclusion (sans nom : pour tous les flux)
#   flux seulement champ: texte  inclusion : seuls les articles qui correspondent sont retenus
#   flux ignorer champ: texte    règle commune désactivée pour ce flux
#   flux inclusion: oui          active les règles « seulement » du flux
FIELDS = {"url": "url", "titre": "titre", "categorie": "categorie", "categories": "categorie"}
RULE_RE = re.compile(r"^(?P<pre>[^:]*?)\s*\b(?P<champ>url|titre|cat[eé]gories?)\s*:\s*(?P<texte>.+)$", re.IGNORECASE)
SWITCH_RE = re.compile(r"^(?P<compte>[a-z0-9][a-z0-9_-]*)\s+inclusion\s*:\s*(?P<valeur>oui|non)$", re.IGNORECASE)
RESERVED = {"seulement", "ignorer", "inclusion"}  # mots interdits comme nom de flux


def normalize(text):
    """Minuscules, sans accents : « Vidéo » -> « video »."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def load_filters():
    """Lit filtres.txt (fichier facultatif). Renvoie :
    communs : exclusions pour tous les flux ; exclusions / inclusions : par flux ;
    ignorer : par flux, les règles communes désactivées ; inclusion : flux qui l'ont activée."""
    filters = {"communs": [], "exclusions": {}, "inclusions": {}, "ignorer": {}, "inclusion": set()}
    if not FILTERS_FILE.exists():
        return filters
    for num, line in enumerate(FILTERS_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        sw = SWITCH_RE.match(line)
        if sw:
            if sw["valeur"].lower() == "oui":
                filters["inclusion"].add(sw["compte"].lower())
            continue
        m = RULE_RE.match(line)
        pre = (m["pre"].lower().split() if m else [])
        ok = m and len(pre) <= 2 and (len(pre) < 2 or pre[1] in ("seulement", "ignorer")) \
            and not (pre and pre[0] in RESERVED)
        if not ok:
            sys.exit(f"filtres.txt ligne {num} : format attendu « [flux] url|titre|categorie: texte », "
                     f"« flux seulement … », « flux ignorer … » ou « flux inclusion: oui » :\n  {line}")
        champ = FIELDS[normalize(m["champ"])]
        rule = {"champ": champ, "texte": m["texte"].strip(), "cle": normalize(m["texte"].strip()), "regle": line}
        if not pre:
            filters["communs"].append(rule)
        elif len(pre) == 1:
            filters["exclusions"].setdefault(pre[0], []).append(rule)
        elif pre[1] == "seulement":
            filters["inclusions"].setdefault(pre[0], []).append(rule)
        else:
            filters["ignorer"].setdefault(pre[0], set()).add((champ, rule["cle"]))
    return filters


def article_fields(e):
    """Textes comparés aux règles : adresse (décodée, sans pisteurs), titre, catégories."""
    return {"url": normalize(unquote(clean_link((e.get("link") or "").strip()))),
            "titre": normalize(clean_text(e.get("title"))),
            "categorie": normalize("\n".join(t.get("term") or t.get("label") or "" for t in (e.get("tags") or [])))}


def judge(e, account, filters):
    """Décide pour un article : (raison de l'exclusion ou None, règle d'inclusion retenue ou None)."""
    text = article_fields(e)
    match = lambda r: r["cle"] in text[r["champ"]]
    included = None
    inclusions = filters["inclusions"].get(account) if account in filters["inclusion"] else None
    if inclusions:  # inclusion activée et au moins une règle : il faut en vérifier une
        included = next((r["regle"] for r in inclusions if match(r)), None)
        if not included:
            return "hors sélection", None
    ignored = filters["ignorer"].get(account, set())
    for r in filters["communs"]:
        if (r["champ"], r["cle"]) not in ignored and match(r):
            return r["regle"], included
    for r in filters["exclusions"].get(account, []):
        if match(r):
            return r["regle"], included
    return None, included


# ----------------------------------------------------------------- analyse
def content_types(e):
    """Types de contenu déclarés par le flux pour un article (image, vidéo, audio…)."""
    types = []
    for m in (e.get("media_content") or []) + (e.get("enclosures") or []):
        t = m.get("medium") or (m.get("type") or "").split("/")[0]
        if t and t not in types:
            types.append(t)
    return types


def guess_kind(e, path):
    """Indices simples (vidéo, audio/podcast, direct) pour repérer les contenus à filtrer."""
    title = clean_text(e.get("title")).lower()
    types = content_types(e)
    kinds = []
    if "video" in types or re.search(r"vid[eé]os?(/|-|$)", path):
        kinds.append("VIDÉO")
    if "audio" in types or "podcast" in path:
        kinds.append("AUDIO/PODCAST")
    if "🔴" in title or "en direct" in title or re.search(r"(^|/|-)(live|direct)(/|-|$)", path):
        kinds.append("DIRECT")
    return kinds


def analyse_feed(url, parsed, account, filters):
    """Affiche tous les articles d'un flux (dans un bloc repliable) et son résumé.

    Renvoie la liste [(article, raison de l'exclusion ou None)] pour la synthèse du flux.
    """
    entries = parsed.entries
    verdicts = [judge(e, account, filters) for e in entries]
    results = [(e, rule) for e, (rule, _) in zip(entries, verdicts)]
    nb_excl = sum(1 for _, r in results if r)
    group(f"{url} : {len(entries)} article(s), {nb_excl} exclu(s) — appuyer pour voir le détail")
    sections, kinds_count, excluded_count = Counter(), Counter(), Counter()
    for i, ((e, rule), (_, included)) in enumerate(zip(results, verdicts), 1):
        link = clean_link((e.get("link") or "").strip())
        path = unquote(urlparse(link).path)
        section = "/".join(path.strip("/").split("/")[:2]) or "(racine)"
        sections[section] += 1
        kinds = guess_kind(e, path.lower())
        kinds_count.update(kinds)
        cats = [t.get("term") or t.get("label") for t in (e.get("tags") or [])]
        mark = color("✗", RED) if rule else color("✓", GREEN)
        title = clean_text(e.get("title"))
        print(f"{mark} {i:>3}. " + (color(title, GRAY) if rule else color(title, BOLD)))
        print(f"        adresse : {color(path, BLUE)}")
        if cats:
            print(f"        catégories : {color(', '.join(c for c in cats if c), MAGENTA)}")
        types = content_types(e)
        if types:
            print(f"        contenu déclaré : {', '.join(types)}")
        if kinds:
            print("        " + color(f">>> {' + '.join(kinds)}", YELLOW))
        if included:
            print("        " + color(f"SÉLECTIONNÉ ({included})", GREEN))
        if rule:
            excluded_count[rule] += 1
            print("        " + color(f"EXCLU ({rule})", RED))
    endgroup()
    print(color(f"--- résumé {url}", BOLD, CYAN))
    print("    rubriques (début de l'adresse) : "
          + ", ".join(f"/{s} ×{n}" for s, n in sections.most_common()))
    print("    contenus repérés : "
          + (color(", ".join(f"{k} ×{n}" for k, n in kinds_count.items()), YELLOW) if kinds_count else "aucun"))
    total = sum(excluded_count.values())
    print("    exclus par les filtres : "
          + color(f"{total} sur {len(entries)}", RED if total else GREEN)
          + (" (" + ", ".join(f"{r} ×{n}" for r, n in excluded_count.most_common()) + ")" if total else ""))
    return results


def describe_filters(account, filters):
    """Rappel des règles qui s'appliquent au flux (en tête de son analyse)."""
    inclusions = filters["inclusions"].get(account, [])
    if account in filters["inclusion"]:
        print(color(f"    inclusion activée : {len(inclusions)} règle(s) « seulement »", GREEN)
              + ("" if inclusions else color(" — aucune : tout ce qui n'est pas exclu est retenu", YELLOW)))
    elif inclusions:
        print(color(f"    {len(inclusions)} règle(s) « seulement » en pause (inclusion non activée)", GRAY))
    ignored = filters["ignorer"].get(account)
    if ignored:
        print(color(f"    filtres communs désactivés pour ce flux : {len(ignored)}", YELLOW))


def analyse_account(account, feeds, filters):
    """Analyse un flux, puis une synthèse : filtres et doublons entre flux."""
    print("\n" + color(f"########## flux {account}", BOLD, CYAN))
    describe_filters(account, filters)
    first_seen = {}     # lien -> flux où il apparaît en premier
    duplicates = []     # (chemin, flux d'origine, flux en double)
    total = excluded = 0
    for feed in feeds:
        url = feed["url"]
        for e, rule in analyse_feed(url, fetch_feed(url), account, filters):
            total += 1
            if rule:
                excluded += 1
                continue
            link = clean_link((e.get("link") or "").strip())
            if link in first_seen:
                duplicates.append((unquote(urlparse(link).path), first_seen[link], url))
            else:
                first_seen[link] = url
    print("\n" + color(f"=== synthèse du flux {account}", BOLD, MAGENTA))
    print(f"    articles dans les flux : {total}")
    print(f"    exclus par les filtres : {color(str(excluded), RED if excluded else GREEN)}")
    print(f"    en double (même lien)  : {color(str(len(duplicates)), YELLOW if duplicates else GREEN)}")
    print("    " + color(f"retenus pour validation : {total - excluded - len(duplicates)}", BOLD, GREEN)
          + "  (seuls les articles pas encore vus rejoignent la liste à valider)")
    for path, src, dup in duplicates[:10]:
        print(f"      {color('doublon', YELLOW)} {path}")
        print(f"        dans {src} et {dup}")
    if len(duplicates) > 10:
        print(f"      … et {len(duplicates) - 10} autre(s)")


# --------------------------------------------------------------- programme
def published_at(e, now):
    """Date de parution (secondes), jamais dans le futur ; à défaut, maintenant."""
    parsed = e.get("published_parsed") or e.get("updated_parsed")
    try:
        return min(calendar.timegm(parsed), now) if parsed else now
    except Exception:  # noqa: BLE001 - date fantaisiste dans le flux
        return now


def read_feeds(groups, filters, state, articles, journal):
    """Lit les flux et ajoute à la liste les nouveaux articles retenus par les filtres."""
    now, day = int(time.time()), today_paris()
    links = state.setdefault("_liens", [])  # derniers liens proposés, tous flux confondus
    budget = [PAGES_MAX]
    vus = state.setdefault("_vus", {})      # adresse du flux -> articles déjà vus
    for name, feeds in groups.items():
        print(color(f"[{name}]", BOLD, CYAN))
        for feed in feeds:
            url = feed["url"]
            if feed["pause"]:
                # Mémoire effacée : à la reprise, les articles parus pendant la pause sont mémorisés sans être proposés
                vus.pop(url, None)
                print(color("  dossier en pause : flux non lu", GRAY))
                continue
            act = activity_for(state, url, day)
            today = act["jours"][day]
            before = act.get("lancement", {})
            failures = before.get("echecs", 1) if before.get("flux_erreur") else 0  # échecs de lecture à la suite
            run = act["lancement"] = {"t": now, "flux_erreur": [], "nouveaux_flux": []}
            parsed = fetch_feed(url)
            entries = parsed.entries
            if not entries:
                why = []
                if parsed.get("status"):
                    why.append(f"réponse HTTP {parsed.status}")
                if parsed.get("bozo_exception"):
                    why.append(f"erreur : {str(parsed.bozo_exception)[:150]}")
                why = ", ".join(why) or "flux vide"
                print(color(f"  {url} : aucun article ({why})", RED))
                run["flux_erreur"].append({"url": url, "raison": why})
                run["echecs"] = failures + 1  # la page affiche « en erreur » à partir de 5
                continue
            if url not in vus:
                # Premier lancement : on mémorise sans mettre en liste, pour ne pas inonder.
                vus[url] = [entry_id(e) for e in entries][:KEEP_SEEN]
                print(f"  {url} : nouveau flux, {len(entries)} articles mémorisés sans être proposés")
                run["nouveaux_flux"].append({"url": url, "articles": len(entries)})
                continue
            seen = set(vus[url])
            new = [e for e in entries if entry_id(e) not in seen]
            vus[url] = ([entry_id(e) for e in new] + vus[url])[:KEEP_SEEN]
            kept, excluded = [], Counter()
            for e in new:
                rule = judge(e, name, filters)[0]
                if rule:
                    excluded[rule] += 1
                    journal.setdefault(url, []).append(journal_entry(
                        e, url, "selection" if rule == "hors sélection" else "filtre", rule))
                else:
                    kept.append(e)
            limit = feed["max"]
            skipped = kept[limit:] if limit else []
            kept = kept[:limit] if limit else kept
            added = duplicates = 0
            for e in reversed(kept):  # du plus ancien au plus récent
                link = clean_link((e.get("link") or "").strip())
                if link and link in links:
                    duplicates += 1
                    journal.setdefault(url, []).append(journal_entry(e, url, "doublon"))
                    continue
                if link:
                    links.insert(0, link)
                articles.append({
                    "id": hashlib.sha256(f"{url}|{entry_id(e)}".encode()).hexdigest()[:20],
                    "nom": name, "dossier": feed["dossier"], "flux": url, "titre": clean_text(e.get("title"))[:300], "lien": link,
                    "date": published_at(e, now), "apercu": link_preview(e, link, budget),
                    "note": format_note(e, feed), "categories": category_tags(e), "statut": "attente", "depuis": now})
                added += 1
            today["retenus"] = today.get("retenus", 0) + added
            today["exclus"] += sum(excluded.values())
            today["doublons"] += duplicates
            today["max"] += len(skipped)
            print(f"  {url} : " + color(f"{added} article(s) à valider", GREEN)
                  + (color(f", {len(skipped)} ignoré(s) (limite de {limit})", YELLOW) if skipped else "")
                  + (color(f", {duplicates} en double", YELLOW) if duplicates else "")
                  + "".join(color(f", {n} exclu(s) ({r})", RED) for r, n in excluded.items()))
    del links[KEEP_LINKS:]


RETRY_AFTER_REFUSAL = 3600  # après un refus, on ne resollicite pas le téléphone avant une heure


def must_publish(articles, settings, state, reading, now):
    """Faut-il lancer l'étape de publication (et donc solliciter l'application de signature) ?"""
    if os.environ.get("BUNKER_PRESENT") != "true":
        state["_bunker"] = {"etat": "manquant", "t": now}
        return False
    if "--connexion" in sys.argv:
        return True
    link = state.get("_bunker", {})
    if "--planifie" in sys.argv and link.get("etat") == "refus" and now - link.get("t", 0) < RETRY_AFTER_REFUSAL:
        return False
    # Liaison pas encore établie ou liste de relais introuvable : vérifiée à chaque lecture des flux
    unsettled = link.get("etat") != "ok" or state.get("_relais", {}).get("etat") != "ok"
    return bool(ready_notes(articles, settings, state, now)) or (reading and unsettled)


def collect(settings, state):
    """Étape 1 du workflow, sans aucun secret : choix de la page, puis lecture des flux."""
    now = int(time.time())
    groups = load_feeds()
    filters = load_filters()
    articles = load_queue()
    journal = {}
    prune_removed_feeds(state, groups)
    apply_choices(articles)
    refresh_hashtags(articles, groups)
    reading = "--sans-lecture" not in sys.argv and ("--planifie" not in sys.argv or is_due(state, settings))
    if reading:
        state["_dernier_creneau"] = [settings["frequence"], current_slot(settings["frequence"])]
        read_feeds(groups, filters, state, articles, journal)
    else:
        print("Flux non lus à ce lancement.")
    articles = tidy_queue(articles, settings, now)
    publish_now = must_publish(articles, settings, state, reading, now)
    write_json(STATE_FILE, state)
    write_json(QUEUE_FILE, {"articles": articles})
    save_journal(journal)
    count = Counter(a["statut"] for a in articles)
    print(f"Liste : {count['attente']} à valider, {count['valide']} validée(s) en file")
    print("Publication : " + ("oui" if publish_now else "rien à faire"))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write(f"a_faire={'oui' if publish_now else 'non'}\n")


async def publish_notes(settings, state, articles, search):
    """Étape 2 : fait signer les notes prêtes par l'application, puis les envoie aux relais du compte."""
    now, day = int(time.time()), today_paris()
    known = state.get("_bunker", {})
    link = {"etat": "ok", "t": now, **{k: known[k] for k in ("client", "compte") if k in known}}
    state["_bunker"] = link
    bunker = None
    note = None
    try:
        url = (os.environ.get("BUNKER_URL") or "").strip()
        if not url:
            raise BunkerError("manquant")
        bunker = Bunker(url)
        notes = ready_notes(articles, settings, state, now)
        print("Liaison avec l'application de signature :")
        await bunker.open()
        if known.get("client") == bunker.pub and not notes:
            await bunker.request("ping", [])  # simple vérification
        user = await bunker.pair(known)
        link.update(client=bunker.pub, compte=user)
        state["_npub"] = bech32_encode("npub", bytes.fromhex(user))
        print(color(f"  {state['_npub']}", BOLD, CYAN))
        print("Lecture de la liste de relais du compte :")
        relays = await account_relays(user, search, state, now)
        if not relays:
            print(color("  aucune liste de relais trouvée : rien n'est publié, les notes validées restent en file", RED))
            return
        print("  publication sur : " + ", ".join(relays))
        if not notes:
            print("Aucune note à publier maintenant.")
        for note in notes:
            text = note.get("texte") or note["note"]
            tags = note_tags(text) + ([["client", settings["client"]]] if settings["client"] else [])
            print("Signature demandée : " + note["titre"][:80])
            event = await bunker.sign_note(user, text, tags)
            by_relay = {}
            accepted = await publish([event], relays, by_relay)
            when = int(time.time())
            state["_envoi"] = {"t": when, "total": len(relays), "echec": [r for r in relays if not by_relay.get(r)]}
            if not accepted:
                note["echecs"] = note.get("echecs", 0) + 1
                continue
            set_status(note, "publie", when)
            note["evenement"] = event["id"]
            if settings["client"]:
                note["client"] = settings["client"]
            state["_derniere_note"] = when
            act = activity_for(state, note["flux"], day)
            act["jours"][day]["notes"] += 1
            act["derniere"] = when
            print(color("  publiée", GREEN))
    except BunkerError as err:
        link.update(etat=err.etat, message=err.message)
        if note is not None and note["statut"] == "valide" and err.etat == "refus":
            note["echecs"] = note.get("echecs", 0) + 1
        print(color(f"  {err.etat} : {err.message or 'secret BUNKER_URL absent'}. Les notes validées restent en file.", RED))
    except Exception as exc:  # noqa: BLE001 - ne jamais perdre la trace de ce qui vient d'être publié
        link.update(etat="injoignable", message=type(exc).__name__)
        print(color(f"  erreur inattendue : {exc!r}. Les notes validées restent en file.", RED))
    finally:
        if bunker is not None:
            await bunker.close()


def main():
    if "--analyse" in sys.argv:
        filters = load_filters()
        for name, feeds in load_feeds().items():
            analyse_account(name, feeds, filters)
        return
    settings, search = load_settings(), load_relays()
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    if "--publier" in sys.argv:
        articles = load_queue()
        apply_choices(articles)  # un article retiré entre les deux étapes n'est pas publié
        asyncio.run(publish_notes(settings, state, articles, search))
        write_json(STATE_FILE, state)
        write_json(QUEUE_FILE, {"articles": articles})
    elif "--collecter" in sys.argv:
        collect(settings, state)
    else:
        sys.exit("Indique une action : --collecter, --publier ou --analyse.")


if __name__ == "__main__":
    main()
