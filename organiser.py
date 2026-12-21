"""Rangement des bons de commande par domaine.

- offres/<Catégorie>/<Nature de prestation>/<date-limite>_<réf>_<id>.md : une fiche par avis
- offres/<Catégorie>/<Nature>/README.md : liste des avis de ce domaine (en cours / clôturés)
- offres/README.md : sommaire de tous les domaines
- un rapport HTML interactif (rapport.html + données) envoyé sur Telegram
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OFFRES_DIR = ROOT / "offres"
DB_FILE = ROOT / "data" / "offres.json"
MAROC_TZ = ZoneInfo("Africa/Casablanca")  # suit les changements d'heure officiels
CAT_ICONS = {"Fournitures": "🛒", "Travaux": "🏗️", "Services": "🧰"}


# --------------------------------------------------------------------------- outils
def parse_dt(s: str) -> datetime | None:
    try:
        return datetime.strptime((s or "").strip(), "%d/%m/%Y %H:%M").replace(tzinfo=MAROC_TZ)
    except ValueError:
        return None


def safe_name(s: str, max_len: int = 90) -> str:
    """Nom de dossier/fichier lisible et valide partout (Windows compris)."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", s or "")
    s = re.sub(r"\s+", " ", s).strip(" .")
    return (s[:max_len].rstrip(" .") or "Autres")


def md(s) -> str:
    """Texte sûr dans une cellule de tableau Markdown."""
    return re.sub(r"\s+", " ", str(s or "")).replace("|", "\\|").strip()


XML_TAG = re.compile(r"</?[A-Za-z]+:[A-Za-z][^<>]*>")


def no_xml(lines: list[str]) -> list[str]:
    """Enlève les restes de balises Word (<w:tab …/>) des anciennes extractions."""
    out = [re.sub(r"\s+", " ", XML_TAG.sub(" ", s)).strip() for s in lines or []]
    return [s for s in out if s]


def esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


def github_url(rel_path: str) -> str | None:
    """Lien vers un fichier du dépôt (seulement quand ça tourne dans GitHub Actions)."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return None
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    branch = os.environ.get("BDC_BRANCH") or os.environ.get("GITHUB_REF_NAME", "main")
    return f"{server}/{repo}/blob/{branch}/" + "/".join(quote(p) for p in rel_path.split("/"))


def github_tree_url(rel_path: str = "offres") -> str | None:
    u = github_url(rel_path)
    return u.replace("/blob/", "/tree/", 1) if u else None


# --------------------------------------------------------------------------- base
def load_db() -> dict:
    if DB_FILE.exists():
        return json.loads(DB_FILE.read_text(encoding="utf-8"))
    return {}


def save_db(db: dict):
    DB_FILE.parent.mkdir(exist_ok=True)
    DB_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")


def make_record(d, conditions: list[str], used_ocr: bool, errors: list[str]) -> dict:
    cat = safe_name(d.categorie or "Autres", 40)
    nature = safe_name(d.nature or "Autres")
    dl = parse_dt(d.date_limite)
    date_part = dl.strftime("%Y-%m-%d") if dl else "sans-date"
    ref_part = re.sub(r"[^\w-]+", "-", d.ref or "sans-ref").strip("-")[:40]
    rel = f"offres/{cat}/{nature}/{date_part}_{ref_part}_{d.id}.md"
    return {
        "id": d.id, "ref": d.ref, "objet": d.objet, "acheteur": d.acheteur, "lieu": d.lieu,
        "categorie": cat, "nature": nature, "mise_en_ligne": d.mise_en_ligne,
        "date_limite": d.date_limite, "annule": d.annule, "url": d.url,
        "articles": d.articles, "conditions": no_xml(conditions), "ocr": used_ocr, "erreurs": errors,
        "pieces": [{"nom": n, "url": u} for n, u in d.pieces],
        "fiche": rel, "ajoute_le": datetime.now(MAROC_TZ).strftime("%d/%m/%Y %H:%M"),
    }


# --------------------------------------------------------------------------- fiches
def write_fiche(rec: dict):
    path = ROOT / rec["fiche"]
    path.parent.mkdir(parents=True, exist_ok=True)
    L = [f"# {rec['objet']}", ""]
    if rec["annule"]:
        L += ["> ❌ **Avis annulé / décision d'annulation**", ""]
    L += [
        "| | |", "|---|---|",
        f"| **Référence** | {md(rec['ref'])} |",
        f"| **Acheteur public** | {md(rec['acheteur'])} |",
        f"| **Lieu d'exécution** | {md(rec['lieu'])} |",
        f"| **Catégorie** | {md(rec['categorie'])} |",
        f"| **Domaine** | {md(rec['nature'])} |",
        f"| **Mise en ligne** | {md(rec['mise_en_ligne'])} |",
        f"| **Date limite des devis** | **{md(rec['date_limite'])}** |",
        "", f"🔗 [Voir sur le portail]({rec['url']})", "",
    ]
    if rec["articles"]:
        L += [f"## Articles ({len(rec['articles'])})", "",
              "| N° | Désignation | Qté | Unité | Spécifications | Garantie |",
              "|---|---|---|---|---|---|"]
        for a in rec["articles"]:
            L.append(f"| {md(a.get('num'))} | {md(a.get('designation'))} | {md(a.get('Quantité'))} | "
                     f"{md(a.get('Unité de mesure'))} | {md(a.get('specs'))} | {md(a.get('Garanties exigées'))} |")
        L.append("")
    L += ["## Conditions trouvées dans les pièces jointes", ""]
    if rec["conditions"]:
        if rec["ocr"]:
            L += ["_Lu par OCR : vérifiez toujours sur le PDF._", ""]
        L += [f"- {c}" for c in no_xml(rec["conditions"])]
    else:
        L.append("_Aucune condition détectée automatiquement : lisez le PDF._")
    L.append("")
    if rec["pieces"]:
        L += ["## Pièces jointes", ""] + [f"- [{p['nom']}]({p['url']})" for p in rec["pieces"]] + [""]
    if rec["erreurs"]:
        L += ["## Problèmes de lecture", ""] + [f"- {e}" for e in rec["erreurs"]] + [""]
    path.write_text("\n".join(L), encoding="utf-8")


def _sort_key(rec):
    return parse_dt(rec["date_limite"]) or datetime.max.replace(tzinfo=MAROC_TZ)


def rebuild_indexes(db: dict):
    """Régénère les README de chaque domaine et le sommaire général."""
    now = datetime.now(MAROC_TZ)
    domains: dict[tuple[str, str], list[dict]] = {}
    for rec in db.values():
        domains.setdefault((rec["categorie"], rec["nature"]), []).append(rec)

    # supprime les anciens README de domaines vides
    if OFFRES_DIR.exists():
        for readme in OFFRES_DIR.glob("*/*/README.md"):
            rel = readme.relative_to(OFFRES_DIR).parts
            if (rel[0], rel[1]) not in domains:
                readme.unlink()

    summary_rows = []
    for (cat, nature), recs in domains.items():
        folder = OFFRES_DIR / cat / nature
        folder.mkdir(parents=True, exist_ok=True)
        open_ = sorted((r for r in recs if (_sort_key(r) >= now)), key=_sort_key)
        closed = sorted((r for r in recs if _sort_key(r) < now), key=_sort_key, reverse=True)

        def row(r):
            name = Path(r["fiche"]).name
            flag = "❌ " if r["annule"] else ""
            return (f"| {md(r['date_limite'])} | {md(r['ref'])} | {flag}[{md(r['objet'])[:120]}]({quote(name)}) "
                    f"| {md(r['acheteur'])} | {md(r['lieu'])} |")

        head = ["| Date limite | Réf | Objet | Acheteur | Lieu |", "|---|---|---|---|---|"]
        L = [f"# {nature}", "", f"Catégorie : **{cat}** · [← Tous les domaines](../../README.md)", "",
             f"## ⏳ En cours ({len(open_)})", ""]
        L += (head + [row(r) for r in open_]) if open_ else ["_Aucun avis en cours._"]
        if closed:
            L += ["", f"## Clôturés ({len(closed)})", ""] + head + [row(r) for r in closed[:100]]
        (folder / "README.md").write_text("\n".join(L) + "\n", encoding="utf-8")
        summary_rows.append((cat, nature, len(open_), len(recs)))

    OFFRES_DIR.mkdir(exist_ok=True)
    L = ["# Bons de commande par domaine", "",
         f"Mis à jour le {now.strftime('%d/%m/%Y à %H:%M')}. "
         f"**{sum(r[2] for r in summary_rows)}** avis en cours.", ""]
    for cat in sorted({r[0] for r in summary_rows}):
        rows = sorted((r for r in summary_rows if r[0] == cat), key=lambda r: (-r[2], r[1]))
        L += [f"## {CAT_ICONS.get(cat, '📁')} {cat} ({sum(r[2] for r in rows)} en cours)", "",
              "| Domaine | En cours | Total |", "|---|---|---|"]
        L += [f"| [{md(n)}]({quote(c)}/{quote(n)}/README.md) | **{o}** | {t} |" for c, n, o, t in rows]
        L.append("")
    (OFFRES_DIR / "README.md").write_text("\n".join(L), encoding="utf-8")


def cleanup(db: dict, days: int = 60) -> int:
    """Supprime les fiches dont la date limite est passée depuis plus de `days` jours."""
    limit = datetime.now(MAROC_TZ) - timedelta(days=days)
    old = [k for k, r in db.items() if (parse_dt(r["date_limite"]) or limit) < limit]
    for k in old:
        p = ROOT / db[k]["fiche"]
        if p.exists():
            p.unlink()
        db.pop(k)
    # supprime les dossiers devenus vides
    if OFFRES_DIR.exists():
        for d in sorted(OFFRES_DIR.glob("*/*"), reverse=True) + sorted(OFFRES_DIR.glob("*")):
            if d.is_dir() and not any(f.name != "README.md" for f in d.rglob("*") if f.is_file()):
                shutil.rmtree(d)
    return len(old)


# --------------------------------------------------------------------------- Telegram
def group(records: list[dict]) -> dict[str, dict[str, list[dict]]]:
    g: dict[str, dict[str, list[dict]]] = {}
    for r in records:
        g.setdefault(r["categorie"], {}).setdefault(r["nature"], []).append(r)
    return g


def build_summary(records: list[dict]) -> str:
    now = datetime.now(MAROC_TZ)
    g = group(records)
    L = [f"📊 <b>{len(records)} nouveau(x) bon(s) de commande</b>",
         f"<i>{now.strftime('%d/%m/%Y %H:%M')}</i>", ""]
    for cat in sorted(g):
        natures = g[cat]
        L.append(f"{CAT_ICONS.get(cat, '📁')} <b>{esc(cat)}</b> ({sum(len(v) for v in natures.values())})")
        for nature, recs in sorted(natures.items(), key=lambda kv: -len(kv[1])):
            L.append(f"   • {esc(nature)} : <b>{len(recs)}</b>")
        L.append("")
    urgent = [r for r in records if (dt := parse_dt(r["date_limite"])) and dt - now < timedelta(days=2)]
    if urgent:
        L.append(f"⚠️ <b>{len(urgent)}</b> avis se clôturent dans moins de 48 h.")
    L.append("📎 Détails, articles et conditions dans le rapport ci-dessous.")
    tree = github_tree_url()
    if tree:
        L.append(f'📂 <a href="{tree}">Tous les dossiers par domaine (GitHub)</a>')
    return "\n".join(L)


TEMPLATE_FILE = ROOT / "rapport.html"


def _ts(s: str) -> int | None:
    dt = parse_dt(s)
    return int(dt.timestamp() * 1000) if dt else None


def build_static_html(rows: list[dict], now: datetime) -> str:
    """Version sans JavaScript (aperçu Telegram / iPhone) : chiffres, filtres CSS et liste par domaine."""
    now_ms = now.timestamp() * 1000
    day = 86_400_000
    soon = lambda o, d: bool(o["dl_ts"]) and o["dl_ts"] - now_ms <= d * day
    rows = sorted(rows, key=lambda o: o["dl_ts"] or 9e15)
    cats = ["Fournitures", "Services", "Travaux"]
    fr = lambda n: f"{n:,}".replace(",", "\u202f")
    kpi = lambda label, n: f'<div class="kpi"><div class="label">{label}</div><div class="value">{fr(n)}</div></div>'

    out = ['<div class="kpis">', kpi("Avis en cours", len(rows)), kpi("Nouveaux", sum(o["nouveau"] for o in rows)),
           kpi("Clôture sous 48 h", sum(soon(o, 2) for o in rows)), kpi("Acheteurs publics", len({o["acheteur"] for o in rows})), "</div>"]

    # Filtres en CSS pur : boutons radio placés avant la liste
    due = [("d0", "Toutes les dates"), ("d2", "&lt; 48 h"), ("d7", "7 jours"), ("dn", "Nouveaux")]
    cat = [("c0", "Tout")] + [(f"c{i}", c) for i, c in enumerate(cats, 1)]
    for name, opts in (("sd", due), ("sc", cat)):
        out += [f'<input type="radio" class="s-in" name="{name}" id="s-{k}"{" checked" if i == 0 else ""}>' for i, (k, _) in enumerate(opts)]
    for opts in (due, cat):
        out.append('<div class="s-filters">' + "".join(f'<label for="s-{k}">{v}</label>' for k, v in opts) + "</div>")

    groups: dict[tuple, list] = {}
    for o in rows:
        groups.setdefault((o["cat"], o["nature"]), []).append(o)
    top = max(map(len, groups.values()), default=1)
    out.append('<p class="s-hint">Touchez un domaine pour voir ses avis.</p><div class="s-list">')
    for (c, nature), items in sorted(groups.items(), key=lambda g: -len(g[1])):
        ci = cats.index(c) + 1 if c in cats else 0
        flags = lambda o: " ".join(["o", *(["w2"] if soon(o, 2) else []), *(["w7"] if soon(o, 7) else []), *(["wn"] if o["nouveau"] else [])])
        gflags = " ".join(sorted({f for o in items for f in flags(o).split()} - {"o"}))
        out.append(f'<details class="s-dom k{ci} {gflags}"><summary><span class="s-n">{esc(nature)}</span><b>{len(items)}</b>'
                   f'<span class="s-bar" style="width:{max(2, 100 * len(items) / top):.0f}%;background:var(--s{ci})"></span></summary>')
        for o in items:
            badge = ('<span class="badge new">Nouveau</span> ' if o["nouveau"] else "") + ('<span class="badge cancel">Annulé</span> ' if o["annule"] else "")
            arts = "".join(f"<li>{esc(a['d'][:120])}{' : ' + esc(a['q']) if a['q'] else ''} {esc(a['u'])}</li>" for a in o["articles"][:6])
            conds = "".join(f"<li>{esc(x[:220])}</li>" for x in o["conditions"][:6])
            link = f'<a href="{esc(o["url"])}">Voir sur le portail</a>' if str(o["url"]).startswith("https://") else ""
            out.append(f'<div class="{flags(o)}">{badge}<h3>{esc(o["objet"])}</h3><p>{esc(o["acheteur"])} · {esc(o["lieu"])}</p>'
                       f'<p class="s-due">Date limite : {esc(o["dl"])}</p>'
                       + (f"<p>Articles ({len(o['articles'])})</p><ul>{arts}</ul>" if arts else "")
                       + (f"<p>Conditions</p><ul>{conds}</ul>" if conds else "") + link + "</div>")
        out.append("</details>")
    out.append("</div>")
    return "".join(out)


def build_report_html(new_records: list[dict], db: dict) -> str:
    """Rapport interactif : tous les avis encore ouverts, les nouveaux marqués."""
    now = datetime.now(MAROC_TZ)
    new_ids = {r["id"] for r in new_records}
    rows = []
    for r in db.values():
        dl = parse_dt(r["date_limite"])
        if dl and dl < now and r["id"] not in new_ids:
            continue  # déjà clôturé
        rows.append({
            "id": r["id"], "ref": r["ref"], "objet": r["objet"], "acheteur": r["acheteur"], "lieu": r["lieu"],
            "cat": r["categorie"], "nature": r["nature"], "pub": r["mise_en_ligne"], "dl": r["date_limite"],
            "pub_ts": _ts(r["mise_en_ligne"]), "dl_ts": _ts(r["date_limite"]),
            "annule": r["annule"], "nouveau": r["id"] in new_ids, "url": r["url"], "ocr": r["ocr"],
            "conditions": no_xml(r["conditions"])[:25],
            "articles": [{"n": a.get("num", ""), "d": a.get("designation", ""), "q": a.get("Quantité", ""),
                          "u": a.get("Unité de mesure", ""), "s": (a.get("specs") or "")[:500],
                          "g": "" if a.get("Garanties exigées") in (None, "-") else a.get("Garanties exigées")}
                         for a in r["articles"][:80]],
            "pieces": r["pieces"], "fiche": github_url(r["fiche"]),
        })
    data = {"genere": now.strftime("%d/%m/%Y à %H:%M"), "nouveaux": len(new_ids),
            "repo": github_tree_url(), "offres": rows}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("<", chr(92) + "u003c")  # aucune donnée ne peut fermer la balise <script>
    page = TEMPLATE_FILE.read_text(encoding="utf-8").replace("/*__DATA__*/", payload, 1)
    page = page.replace("<!--__DATE__-->", esc(data["genere"]), 1)
    return page.replace("<!--__STATIC__-->", build_static_html(rows, now), 1)
