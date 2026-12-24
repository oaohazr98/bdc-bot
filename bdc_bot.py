"""Bot qui collecte les nouveaux bons de commande (avis d'achat) du Portail
Marocain des Marchés Publics, lit leurs PDF (OCR si scannés), extrait les
conditions, range chaque avis dans un dossier par domaine (offres/) et envoie
sur Telegram un résumé + un rapport HTML par exécution.

Usage :
    python bdc_bot.py            # exécution normale
    python bdc_bot.py --dry-run  # n'envoie rien, écrit les messages dans out/

Variables d'environnement :
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  (sans elles : mode dry-run)
"""
from __future__ import annotations

import argparse
import html
import io
import json
import os
import re
import sys
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

import organiser

BASE = "https://www.marchespublics.gov.ma"
LIST_URL = BASE + "/bdc/entreprise/consultation/"
ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "data" / "seen.json"
CONFIG_FILE = ROOT / "config.json"
OUT_DIR = ROOT / "out"
MAROC_TZ = ZoneInfo("Africa/Casablanca")  # suit les changements d'heure officiels

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "fr-FR,fr;q=0.9",
}

# Mots qui signalent une condition dans le PDF (comparés sans accents, en minuscules)
CONDITION_KEYWORDS = [
    "delai", "lieu d", "lieu de livraison", "date limite", "date et heure", "heure limite",
    "caution", "garantie", "piece", "attestation", "dossier", "echantillon", "visite",
    "paiement", "reglement", "livraison", "depot", "depose", "plis", "devis",
    "condition", "exige", "obligatoire", "certificat", "fiche technique", "catalogue",
    "prospectus", "penalit", "validite", "ttc", "hors taxe", "estimation", "montant",
    "registre de commerce", "cnss", "patente", "reception", "agrement",
    "qualification", "classification", "marque", "origine", "norme", "installation",
    "formation", "maintenance", "service apres", "remise", "offre", "ecartement", "rejet",
]


# --------------------------------------------------------------------------- utils
def log(*a):
    print(*a, flush=True)


def norm(s: str) -> str:
    """minuscules sans accents, pour comparer des mots-clés."""
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


class Http:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)

    def get(self, url, **kw):
        last = None
        for attempt in range(4):
            try:
                r = self.s.get(url, timeout=kw.pop("timeout", 60), **kw)
                if r.status_code == 200:
                    return r
                last = f"HTTP {r.status_code}"
            except requests.RequestException as e:
                last = str(e)
            time.sleep(3 * (attempt + 1))
        raise RuntimeError(f"Echec GET {url}: {last}")


# --------------------------------------------------------------------------- model
@dataclass
class Card:
    id: int
    ref: str
    titre: str
    acheteur: str
    lieu: str
    cloture: str
    annule: bool


@dataclass
class Detail:
    id: int
    ref: str = ""
    objet: str = ""
    acheteur: str = ""
    mise_en_ligne: str = ""
    date_limite: str = ""
    lieu: str = ""
    categorie: str = ""
    nature: str = ""
    annule: bool = False
    articles: list[dict] = field(default_factory=list)
    pieces: list[tuple[str, str]] = field(default_factory=list)  # (nom, url)

    @property
    def url(self):
        return f"{LIST_URL}show/{self.id}"


# --------------------------------------------------------------------------- scraping
def parse_list_page(html_text: str) -> list[Card]:
    soup = BeautifulSoup(html_text, "html.parser")
    cards = []
    for art in soup.select("article.bdc-card"):
        a = art.select_one("a.bdc-card__title")
        if not a:
            continue
        m = re.search(r"/show/(\d+)", a.get("href", ""))
        if not m:
            continue
        meta = art.select(".bdc-card__meta span")
        side = " ".join(clean(x.get_text()) for x in art.select(".bdc-card__side span")[1:])
        badges = " ".join(clean(b.get_text()) for b in art.select(".badge"))
        cards.append(Card(
            id=int(m.group(1)),
            ref=clean(art.select_one(".bdc-card__ref").get_text()) if art.select_one(".bdc-card__ref") else "",
            titre=clean(a.get_text()),
            acheteur=clean(meta[0].get_text()) if meta else "",
            lieu=clean(meta[1].get_text()) if len(meta) > 1 else "",
            cloture=side,
            annule="annul" in norm(badges),
        ))
    return cards


def list_slice(http: Http, page: int = 1, size: int = 50, **filters) -> tuple[list[Card], int]:
    """Une page de la liste filtrée. Renvoie (avis, numéro de la dernière page)."""
    params = {"page": page, "search_consultation_entreprise[pageSize]": size}
    params.update({f"search_consultation_entreprise[{k}]": v for k, v in filters.items()})
    r = http.get(LIST_URL, params=params)
    time.sleep(0.15)
    return parse_list_page(r.text), max([page, *map(int, re.findall(r"[?&;]page=(\d+)", r.text))])


def crawl_pages(http: Http, by_id: dict[int, Card], size: int = 50, **filters) -> int:
    """Toutes les pages d'une tranche. Renvoie le nombre de lignes affichées (doublons compris)."""
    rows, page, last = 0, 1, 1
    while page <= min(last, 200):
        cards, last_seen = list_slice(http, page, size, **filters)
        last = max(last, last_seen) if cards else page
        rows += len(cards)
        by_id.update((c.id, c) for c in cards)
        page += 1
    return rows


def list_all_cards(http: Http) -> list[Card]:
    """Tous les avis encore ouverts.

    Le portail change l'ordre d'une page à l'autre : en suivant simplement les pages, des avis
    reviennent deux fois et d'autres n'apparaissent jamais (environ 1 sur 6). On découpe donc
    la liste en tranches qui tiennent sur une seule page : date limite, puis catégorie, puis
    date de mise en ligne.
    """
    by_id: dict[int, Card] = {}
    rows = crawl_pages(http, by_id)  # passage simple : filet de sécurité si les filtres changent
    log(f"  passage simple : {len(by_id)} avis différents sur {rows} lignes")

    today = datetime.now(MAROC_TZ).date()
    day = lambda n: (today + timedelta(days=n)).isoformat()
    # à partir de demain : la liste filtrée d'aujourd'hui contient surtout des avis déjà clôturés
    by_limit = [{"dateLimiteStart": day(n), "dateLimiteEnd": day(n)} for n in range(1, 30)] + [{"dateLimiteStart": day(30)}]
    by_cat = [{"categorie": c} for c in ("1", "2", "3")]
    by_pub = [{"dateMiseEnLigneEnd": day(-7)}, {"dateMiseEnLigneStart": day(-6), "dateMiseEnLigneEnd": day(-4)}]
    by_pub += [{"dateMiseEnLigneStart": day(-n), "dateMiseEnLigneEnd": day(-n)} for n in range(3, -1, -1)]

    def walk(filters: dict, levels: list[list[dict]]):
        cards, last = list_slice(http, **filters)
        by_id.update((c.id, c) for c in cards)
        if last <= 1:
            return  # une seule page : tranche complète
        if levels:
            for f in levels[0]:
                walk({**filters, **f}, levels[1:])
            return
        found: dict[int, Card] = {}
        for size in (50, 30, 20, 10):  # changer la taille des pages déplace les doublons
            n = crawl_pages(http, found, size, **filters)
            if len(found) >= n:
                break
        else:
            log(f"  tranche peut-être incomplète : {len(found)}/{n} {filters}")
        by_id.update(found)

    try:
        for f in by_limit:
            if len(by_id) >= rows:
                break  # autant d'avis que de lignes : rien ne manque
            walk(f, [by_cat, by_pub])
    except RuntimeError as e:  # le portail a coupé : on garde ce qu'on a, la suite au prochain passage
        log(f"  découpage interrompu : {e}")
    log(f"  avec le découpage par dates : {len(by_id)} avis différents")
    return sorted(by_id.values(), key=lambda c: c.id)


def _field(soup: BeautifulSoup, label: str) -> str:
    for span in soup.find_all("span"):
        if norm(clean(span.get_text())) == norm(label):
            nxt = span.find_next_sibling("span")
            if nxt:
                return clean(nxt.get("data-bs-title") or nxt.get_text())
    return ""


def fetch_detail(http: Http, bdc_id: int) -> Detail:
    r = http.get(f"{LIST_URL}show/{bdc_id}")
    soup = BeautifulSoup(r.text, "html.parser")
    d = Detail(id=bdc_id)
    h4 = soup.find("h4", string=re.compile(r"^\s*#"))
    d.ref = clean(h4.get_text()).lstrip("#") if h4 else ""
    obj = soup.select_one(".bdc-objet")
    d.objet = clean(obj.get_text()) if obj else ""
    d.acheteur = _field(soup, "Acheteur public")
    d.mise_en_ligne = _field(soup, "Date mise en ligne")
    d.date_limite = _field(soup, "Date limite de réception des devis")
    d.lieu = _field(soup, "Lieu d'exécution")
    d.categorie = _field(soup, "Catégorie principale")
    d.nature = _field(soup, "Nature de prestation")
    d.annule = bool(soup.find(class_="badge", string=re.compile("annul", re.I))) or "annulation" in norm(d.objet)

    for a in soup.select('a[href*="/consultation/download/"]'):
        d.pieces.append((clean(a.get_text()) or "piece.pdf", BASE + a["href"] if a["href"].startswith("/") else a["href"]))

    for item in soup.select(".accordion-item"):
        btn = item.select_one(".accordion-button")
        if not btn:
            continue
        num = btn.select_one("span")
        numtxt = clean(num.get_text()) if num else ""
        name = clean(btn.get_text()).removeprefix(numtxt).strip()
        art = {"num": numtxt, "designation": name}
        spec = item.select_one(".text-gray .text-black")
        art["specs"] = clean(spec.get_text()) if spec else ""
        for row in item.select(".content__article__miniCard > div"):
            k = row.find("span")
            v = row.select_one(".content__article--subMiniCard")
            if k and v:
                art[clean(k.get_text())] = clean(v.get_text())
        d.articles.append(art)
    return d


# --------------------------------------------------------------------------- PDF / OCR
_ocr_engine = None


def _ocr():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _ocr_page_lines(page) -> list[str]:
    import numpy as np
    import pymupdf

    # ~200 dpi, mais jamais plus de 2400 px de côté (sinon l'OCR plante sur les gros scans)
    side = max(page.rect.width, page.rect.height) or 842
    zoom = min(200 / 72, 2400 / side)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3]
    result, _ = _ocr()(img)
    if not result:
        return []
    boxes = []
    for box, text, _conf in result:
        ys = [p[1] for p in box]
        boxes.append((min(ys), max(ys), box[0][0], text))
    boxes.sort()
    # regroupe les morceaux qui sont sur la même ligne visuelle
    lines, cur, centers = [], [], []
    for top, bottom, x, text in boxes:
        if cur and top > sum(centers) / len(centers):
            lines.append(" ".join(t for _, t in sorted(cur)))
            cur, centers = [], []
        cur.append((x, text))
        centers.append((top + bottom) / 2)
    if cur:
        lines.append(" ".join(t for _, t in sorted(cur)))
    return lines


def pdf_text_lines(data: bytes, max_ocr_pages: int = 8) -> tuple[list[str], bool]:
    """Renvoie les lignes du PDF, et True si l'OCR a été utilisé."""
    import pymupdf

    doc = pymupdf.open(stream=data, filetype="pdf")
    lines, used_ocr = [], False
    for i, page in enumerate(doc):
        txt = page.get_text()
        if len(txt.strip()) > 80:
            lines += [clean(l) for l in txt.splitlines() if clean(l)]
        elif i < max_ocr_pages:
            used_ocr = True
            try:
                lines += [clean(l) for l in _ocr_page_lines(page) if clean(l)]
            except Exception as e:
                log(f"    OCR page {i + 1} échouée : {e}")
    return lines, used_ocr


def expand_files(name: str, data: bytes, depth: int = 0) -> list[tuple[str, bytes]]:
    """Ouvre les ZIP (parfois imbriqués) et renvoie les fichiers qu'ils contiennent."""
    if data[:2] != b"PK" or depth > 2 or name.lower().endswith((".docx", ".xlsx")):
        return [(name, data)]
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = z.namelist()
        if "word/document.xml" in names or "xl/workbook.xml" in names:
            return [(name, data)]  # c'est un docx / xlsx sans la bonne extension
        out = []
        for info in z.infolist():
            if info.is_dir() or info.file_size > 60 * 1024 * 1024:
                continue
            member = info.filename.rsplit("/", 1)[-1]
            out += expand_files(member, z.read(info), depth + 1)
        return out or [(name, data)]
    except zipfile.BadZipFile:
        return [(name, data)]


def docx_lines(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    paras = re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S)
    lines = []
    for p in paras:
        p = re.sub(r"<w:(?:tab|br|cr)\b[^>]*/>", "<w:t> </w:t>", p)  # tabulations / retours = espace
        # <w:t> ou <w:t xml:space=…> seulement (pas <w:tab>, <w:tabs>, <w:tbl>…)
        parts = re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", p)
        lines.append(clean(html.unescape("".join(parts))))
    return [l for l in lines if l]


def file_lines(name: str, data: bytes) -> tuple[list[str], bool]:
    """Texte d'une pièce jointe (PDF, Word). Renvoie (lignes, ocr_utilisé)."""
    if data.startswith(b"%PDF"):
        return pdf_text_lines(data)
    if data[:2] == b"PK":
        try:
            return docx_lines(data), False
        except (KeyError, zipfile.BadZipFile):
            return [], False
    return [], False


def extract_conditions(lines: list[str]) -> list[str]:
    """Garde les phrases du PDF qui parlent de conditions (délai, caution, pièces...)."""
    out, i = [], 0
    keys = [norm(k) for k in CONDITION_KEYWORDS]
    while i < len(lines):
        ln = lines[i]
        n = norm(ln)
        if any(re.search(r"\b" + re.escape(k), n) for k in keys) and len(ln) > 12:
            sentence = ln
            j = i + 1
            # recolle la suite si la phrase est coupée sur plusieurs lignes
            while j < len(lines) and j - i <= 3 and not re.search(r"[.:;!?]\s*$", sentence):
                nxt = lines[j]
                if re.match(r"^(\d+[).-]|[-•*·])\s", nxt):
                    break
                sentence += " " + nxt
                j += 1
            sentence = re.sub(r"^[\s•·*-]+", "", sentence)
            if sentence and sentence not in out:
                out.append(sentence)
            i = j
        else:
            i += 1
    # retire le bla-bla juridique standard
    skip = ("decret n", "relatif aux marches", "en application des dispositions")
    return [s for s in out if not any(k in norm(s) for k in skip)][:25]


# --------------------------------------------------------------------------- filtres
def load_config() -> dict:
    cfg = {
        "mots_cles": [], "mots_exclus": [], "lieux": [], "categories": [],
        "ignorer_annulations": False, "messages_detailles": False, "envoyer_pdf": False,
        "max_par_execution": 0, "minutes_max": 120, "jours_avant_suppression": 60, "message_si_rien": True,
        "heures_premier_lancement": 24,
    }
    if CONFIG_FILE.exists():
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    return cfg


def passes_filters(d: Detail, pdf_text: str, cfg: dict) -> tuple[bool, str]:
    hay = norm(" ".join([d.objet, d.nature, d.categorie, d.acheteur, d.lieu, pdf_text,
                         " ".join(a["designation"] for a in d.articles)]))
    if cfg["ignorer_annulations"] and d.annule:
        return False, "annulé"
    if cfg["categories"] and not any(norm(c) in norm(d.categorie) for c in cfg["categories"]):
        return False, "catégorie"
    if cfg["lieux"] and not any(norm(l) in norm(d.lieu + " " + d.acheteur) for l in cfg["lieux"]):
        return False, "lieu"
    if any(norm(k) in hay for k in cfg["mots_exclus"]):
        return False, "mot exclu"
    if cfg["mots_cles"] and not any(norm(k) in hay for k in cfg["mots_cles"]):
        return False, "aucun mot-clé"
    return True, ""


# --------------------------------------------------------------------------- message
def build_message(d: Detail, conditions: list[str], used_ocr: bool, pdf_errors: list[str]) -> str:
    head = "❌ <b>ANNULATION</b>" if d.annule else "🆕 <b>Nouveau bon de commande</b>"
    parts = [
        f"{head}  <code>#{esc(d.ref)}</code>",
        f"<b>{esc(d.objet)}</b>",
        "",
        f"🏛 <b>Acheteur :</b> {esc(d.acheteur)}",
        f"📍 <b>Lieu :</b> {esc(d.lieu)}",
        f"🗂 <b>Catégorie :</b> {esc(d.categorie)}" + (f" — {esc(d.nature)}" if d.nature else ""),
        f"📅 <b>Mise en ligne :</b> {esc(d.mise_en_ligne)}",
        f"⏳ <b>Date limite devis :</b> {esc(d.date_limite)}",
    ]
    if d.articles:
        parts += ["", f"📦 <b>Articles ({len(d.articles)}) :</b>"]
        for a in d.articles[:30]:
            qty = a.get("Quantité", "?")
            unit = a.get("Unité de mesure", "")
            line = f"• {esc(a['num'])} {esc(a['designation'])} — <b>{esc(qty)} {esc(unit)}</b>"
            if a.get("specs") and norm(a["specs"]) not in ("-", "bonne qualite", ""):
                specs = a["specs"] if len(a["specs"]) <= 700 else a["specs"][:700] + "…"
                line += f"\n   <i>{esc(specs)}</i>"
            g = a.get("Garanties exigées", "-")
            if g and g != "-":
                line += f"\n   Garantie : {esc(g)}"
            parts.append(line)
        if len(d.articles) > 30:
            parts.append(f"… +{len(d.articles) - 30} articles (voir le site)")
    if conditions:
        src = " (lu par OCR, vérifiez sur le PDF)" if used_ocr else ""
        parts += ["", f"📋 <b>Conditions trouvées dans le PDF{src} :</b>"]
        parts += [f"• {esc(c)}" for c in conditions]
    elif d.pieces:
        parts += ["", "📋 Aucune condition détectée automatiquement, lisez le PDF joint."]
    else:
        parts += ["", "📋 Pas de pièce jointe sur le portail."]
    if pdf_errors:
        parts += ["⚠️ " + esc(e) for e in pdf_errors]
    parts += ["", f'🔗 <a href="{d.url}">Voir sur le portail</a>']
    return "\n".join(parts)


def split_message(text: str, limit: int = 4000) -> list[str]:
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit and cur:
            chunks.append(cur)
            cur = ""
        cur += (("\n" if cur else "") + line)[:limit]
    if cur:
        chunks.append(cur)
    return chunks


# --------------------------------------------------------------------------- envoi
class Sender:
    def __init__(self, dry_run: bool):
        self.token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        self.dry = dry_run or not (self.token and self.chat)
        if self.dry and os.environ.get("GITHUB_ACTIONS") == "true" and not dry_run:
            missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", self.token), ("TELEGRAM_CHAT_ID", self.chat)) if not v]
            raise SystemExit(f"Secret(s) manquant(s) : {', '.join(missing)}. "
                             "Ajoutez-les dans Settings > Secrets and variables > Actions.")
        if not self.dry:
            # vérifie le token tout de suite, avant de marquer des avis comme envoyés
            r = requests.get(f"https://api.telegram.org/bot{self.token}/getMe", timeout=30)
            if not r.ok:
                raise SystemExit(f"Token Telegram refusé ({r.status_code}). Vérifiez TELEGRAM_BOT_TOKEN.")
            log(f"Telegram OK : bot @{r.json()['result'].get('username')}")
        if self.dry:
            OUT_DIR.mkdir(exist_ok=True)
            log("Mode dry-run : les messages sont écrits dans out/")

    def _api(self, method, **kw):
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        for attempt in range(5):
            r = requests.post(url, timeout=120, **kw)
            if r.status_code == 429:  # trop de messages, Telegram demande d'attendre
                wait = r.json().get("parameters", {}).get("retry_after", 5)
                time.sleep(wait + 1)
                continue
            if r.ok:
                time.sleep(1.1)
                return r.json()
            if "chat not found" in r.text or r.status_code in (401, 403):
                # mauvais chat id / bot bloqué : on arrête tout, sinon les avis
                # seraient marqués comme envoyés alors qu'ils ne sont jamais arrivés
                raise SystemExit(f"Telegram refuse l'envoi ({r.status_code} {r.text[:200]}). "
                                 "Vérifiez TELEGRAM_CHAT_ID et que vous avez fait /start au bot.")
            raise RuntimeError(f"Telegram {method}: {r.status_code} {r.text[:300]}")
        raise RuntimeError(f"Telegram {method}: trop de tentatives")

    def text(self, msg: str, key: str):
        if self.dry:
            with open(OUT_DIR / f"{key}.txt", "a", encoding="utf-8") as f:
                f.write(msg + "\n\n")
            return
        for chunk in split_message(msg):
            self._api("sendMessage", data={"chat_id": self.chat, "text": chunk,
                                           "parse_mode": "HTML", "disable_web_page_preview": "true"})

    def document(self, name: str, data: bytes, caption: str, key: str):
        if self.dry:
            safe = re.sub(r"[^\w.-]+", "_", name)
            (OUT_DIR / f"{key}_{safe}").write_bytes(data)
            return
        self._api("sendDocument", data={"chat_id": self.chat, "caption": caption[:1000]},
                  files={"document": (name, data)})


# --------------------------------------------------------------------------- état
def load_state() -> dict | None:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return None


def save_state(state: dict):
    STATE_FILE.parent.mkdir(exist_ok=True)
    state["seen"] = sorted(set(state["seen"]))[-20000:]
    state["derniere_execution"] = datetime.now(MAROC_TZ).strftime("%Y-%m-%d %H:%M")
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def parse_dt(s: str) -> datetime | None:
    try:
        return datetime.strptime(s.strip(), "%d/%m/%Y %H:%M").replace(tzinfo=MAROC_TZ)
    except ValueError:
        return None


# --------------------------------------------------------------------------- main
def process(http: Http, sender: Sender, d: Detail, cfg: dict) -> dict | str:
    """Lit les pièces jointes et renvoie la fiche de l'avis, ou la raison du filtrage."""
    files, lines, used_ocr, errors = [], [], False, []
    for name, url in d.pieces:
        try:
            raw = http.get(url, timeout=180).content
        except Exception as e:
            errors.append(f"Pièce « {name} » non téléchargée : {e}")
            continue
        for fname, data in expand_files(name, raw):
            files.append((fname, data))
            try:
                l, o = file_lines(fname, data)
                lines += l
                used_ocr |= o
            except Exception as e:  # un fichier illisible ne doit pas bloquer les autres
                errors.append(f"Fichier « {fname} » non lu : {e}")
    ok, why = passes_filters(d, " ".join(lines), cfg)
    if not ok:
        return f"filtré ({why})"
    conditions = extract_conditions(lines)
    if cfg["messages_detailles"]:  # ancien mode : un message (+ PDF) par avis
        key = f"{d.id}"
        sender.text(build_message(d, conditions, used_ocr, errors), key)
        if cfg["envoyer_pdf"]:
            for name, data in files:
                if len(data) < 49 * 1024 * 1024:
                    sender.document(name, data, f"#{d.ref} — {d.objet}", key)
    return organiser.make_record(d, conditions, used_ocr, errors)


def send_report(sender: Sender, records: list[dict], db: dict):
    """Un résumé + un rapport HTML pour toute l'exécution."""
    now = datetime.now(MAROC_TZ)
    sender.text(organiser.build_summary(records), "resume")
    report = organiser.build_report_html(records, db).encode("utf-8")
    name = f"bons_de_commande_{now.strftime('%Y-%m-%d_%Hh%M')}.html"
    sender.document(name, report, f"📊 Rapport interactif : {len(records)} nouveau(x) + tous les avis en cours. Ouvrez-le dans le navigateur.", "rapport")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, help="nombre max d'avis à traiter (0 = tous)")
    args = ap.parse_args()

    cfg = load_config()
    http = Http()
    sender = Sender(args.dry_run)
    limit = args.limit or cfg["max_par_execution"] or 10**9  # 0 = pas de limite
    deadline = time.monotonic() + cfg["minutes_max"] * 60  # GitHub coupe les exécutions trop longues
    started = datetime.now(MAROC_TZ)
    db = organiser.load_db()

    log("Lecture de la liste des avis d'achat…")
    try:
        cards = list_all_cards(http)
    except Exception as e:
        cards, list_error = [], str(e)
    else:
        list_error = ""
    log(f"{len(cards)} avis en cours sur le portail")
    if not cards:
        if cfg["message_si_rien"]:
            sender.text("⚠️ <b>Portail des marchés publics inaccessible</b>\n"
                        f"<i>{started.strftime('%d/%m/%Y %H:%M')}</i>\n"
                        "Le bot réessaiera à la prochaine exécution.", "erreur")
        raise SystemExit("Aucun avis trouvé : le portail est peut-être fermé ou a changé. " + list_error)

    state = load_state()
    first_run = state is None
    if first_run:
        # Premier lancement : on n'examine que les 60 avis les plus récents
        # (les ID sont attribués dans l'ordre), le reste est marqué comme vu.
        top = {c.id for c in sorted(cards, key=lambda c: -c.id)[:60]}
        state = {"seen": [c.id for c in cards if c.id not in top]}
        cutoff = started - timedelta(hours=cfg["heures_premier_lancement"])
        log("Premier lancement : seuls les avis publiés depuis "
            f"{cfg['heures_premier_lancement']} h seront envoyés")
    else:
        cutoff = None  # un avis jamais vu et encore ouvert est toujours traité, même publié il y a longtemps
        if not state.get("rattrapage_liste"):
            # Une seule fois : reprendre les avis ouverts marqués « vus » sans avoir jamais été rangés
            lost = {c.id for c in cards if str(c.id) not in db}
            before = len(state["seen"])
            state["seen"] = [i for i in state["seen"] if i not in lost]
            log(f"Rattrapage : {before - len(state['seen'])} avis à reprendre")
            state["rattrapage_liste"] = True
    state.setdefault("a_envoyer", [])  # avis rangés mais pas encore dans un rapport Telegram
    seen = set(state["seen"])
    new_cards = sorted((c for c in cards if c.id not in seen), key=lambda c: -c.id)
    log(f"{len(new_cards)} avis pas encore vus")

    stats = {"nouveau": 0, "filtré": 0, "ancien": 0, "erreur": 0}
    checked = 0
    for c in new_cards:
        if stats["nouveau"] >= limit:
            break
        if time.monotonic() > deadline:
            log(f"Temps max ({cfg['minutes_max']} min) atteint : la suite à la prochaine exécution")
            break
        checked += 1
        bid = c.id
        try:
            d = fetch_detail(http, bid)
            dt, dl = parse_dt(d.mise_en_ligne), parse_dt(d.date_limite)
            if (dl and dl < started) or (cutoff and dt and dt < cutoff):
                # déjà clôturé, ou publié avant le premier lancement
                stats["ancien"] += 1
            else:
                res = process(http, sender, d, cfg)
                if isinstance(res, dict):
                    organiser.write_fiche(res)
                    db[str(bid)] = res
                    organiser.save_db(db)
                    state["a_envoyer"].append(bid)
                    stats["nouveau"] += 1
                    log(f"  #{bid} {d.ref} : rangé dans {res['categorie']} › {res['nature']}")
                else:
                    stats["filtré"] += 1
                    log(f"  #{bid} {d.ref} : {res}")
            state["seen"].append(bid)
            save_state(state)  # sauvegarde après chaque avis : rien n'est traité deux fois
        except Exception as e:
            stats["erreur"] += 1
            fails = state.setdefault("echecs", {})
            fails[str(bid)] = fails.get(str(bid), 0) + 1
            log(f"  #{bid} ERREUR ({fails[str(bid)]}/3) : {e}")
            if fails[str(bid)] >= 3:  # on abandonne après 3 essais
                state["seen"].append(bid)
                fails.pop(str(bid))
            save_state(state)
        time.sleep(0.4)

    removed = organiser.cleanup(db, cfg["jours_avant_suppression"])
    if removed:
        log(f"{removed} vieilles fiches supprimées")
    organiser.rebuild_indexes(db)
    organiser.save_db(db)

    pending = [db[str(i)] for i in dict.fromkeys(state["a_envoyer"]) if str(i) in db]
    if pending and not cfg["messages_detailles"]:
        send_report(sender, pending, db)
        log(f"Rapport envoyé : {len(pending)} avis")
    elif not pending and stats["nouveau"] == 0 and cfg["message_si_rien"]:
        en_cours = sum(1 for r in db.values() if (organiser.parse_dt(r["date_limite"]) or started) >= started)
        msg = (f"✅ <b>Aucun nouveau bon de commande</b>\n<i>{started.strftime('%d/%m/%Y %H:%M')}</i>\n\n"
               f"{len(cards)} avis vérifiés sur le portail"
               + (f", dont {stats['filtré']} écartés par vos filtres" if stats["filtré"] else "") + ".\n"
               f"📂 {en_cours} avis encore en cours dans vos dossiers.")
        tree = organiser.github_tree_url()
        if tree:
            msg += f'\n<a href="{tree}">Voir les dossiers par domaine</a>'
        sender.text(msg, "rien")
        log("Aucun nouvel avis : message envoyé")
    state["a_envoyer"] = []

    rest = len(new_cards) - checked
    log(f"Terminé : {stats}" + (f", {rest} restent pour la prochaine exécution" if rest else ""))
    state["debut_derniere_execution"] = started.isoformat()
    save_state(state)


if __name__ == "__main__":
    main()
