"""Rangement des bons de commande par domaine.

- offres/<Catégorie>/<Nature de prestation>/<date-limite>_<réf>_<id>.md : une fiche par avis
- offres/<Catégorie>/<Nature>/README.md : liste des avis de ce domaine (en cours / clôturés)
- offres/README.md : sommaire de tous les domaines
- un rapport HTML (un seul fichier par exécution) groupé par domaine, envoyé sur Telegram
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
OFFRES_DIR = ROOT / "offres"
DB_FILE = ROOT / "data" / "offres.json"
MAROC_TZ = timezone(timedelta(hours=1))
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


def esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


def github_url(rel_path: str) -> str | None:
    """Lien vers un fichier du dépôt (seulement quand ça tourne dans GitHub Actions)."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return None
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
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
        "articles": d.articles, "conditions": conditions, "ocr": used_ocr, "erreurs": errors,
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
        L += [f"- {c}" for c in rec["conditions"]]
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


def build_report_html(records: list[dict]) -> str:
    now = datetime.now(MAROC_TZ)
    g = group(records)
    sections = []
    for cat in sorted(g):
        for nature, recs in sorted(g[cat].items(), key=lambda kv: -len(kv[1])):
            cards = []
            for r in sorted(recs, key=_sort_key):
                dl = parse_dt(r["date_limite"])
                urgent = dl is not None and dl - now < timedelta(days=2)
                arts = "".join(
                    f"<li><b>{esc(a.get('designation'))}</b> — {esc(a.get('Quantité'))} {esc(a.get('Unité de mesure'))}"
                    + (f"<br><small>{esc(a.get('specs'))}</small>" if a.get("specs") and a.get("specs") != "-" else "")
                    + (f"<br><small>Garantie : {esc(a.get('Garanties exigées'))}</small>"
                       if a.get("Garanties exigées") not in (None, "", "-") else "")
                    + "</li>" for a in r["articles"])
                conds = "".join(f"<li>{esc(c)}</li>" for c in r["conditions"])
                links = [f'<a href="{esc(r["url"])}">Portail</a>']
                links += [f'<a href="{esc(p["url"])}">📄 {esc(p["nom"])}</a>' for p in r["pieces"]]
                gh = github_url(r["fiche"])
                if gh:
                    links.append(f'<a href="{esc(gh)}">Fiche GitHub</a>')
                cards.append(f"""
<article class="card{' annule' if r['annule'] else ''}">
  <div class="top"><span class="ref">#{esc(r['ref'])}</span>{'<span class="badge">ANNULÉ</span>' if r['annule'] else ''}
  <span class="dl{' urgent' if urgent else ''}">⏳ {esc(r['date_limite'])}</span></div>
  <h3>{esc(r['objet'])}</h3>
  <p class="meta">🏛 {esc(r['acheteur'])} · 📍 {esc(r['lieu'])} · publié le {esc(r['mise_en_ligne'])}</p>
  {f'<details><summary>📦 Articles ({len(r["articles"])})</summary><ul>{arts}</ul></details>' if arts else ''}
  {f'<details open><summary>📋 Conditions{" (OCR, à vérifier)" if r["ocr"] else ""}</summary><ul>{conds}</ul></details>'
   if conds else '<p class="muted">📋 Aucune condition détectée : lisez le PDF.</p>'}
  <p class="links">{' · '.join(links)}</p>
</article>""")
            sections.append(f"""
<details class="domain" open>
  <summary><span>{CAT_ICONS.get(cat, '📁')} {esc(cat)} › {esc(nature)}</span><span class="count">{len(recs)}</span></summary>
  {''.join(cards)}
</details>""")
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bons de commande — {now.strftime('%d/%m/%Y %H:%M')}</title>
<style>
:root {{ --bg:#f6f7f9; --card:#fff; --ink:#1d2433; --muted:#667085; --line:#e4e7ec; --accent:#0b6bcb; --red:#c4320a; }}
* {{ box-sizing:border-box }}
body {{ margin:0; font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--ink) }}
header {{ position:sticky; top:0; background:var(--ink); color:#fff; padding:12px 16px; z-index:2 }}
header h1 {{ margin:0; font-size:17px }} header p {{ margin:2px 0 8px; opacity:.75; font-size:13px }}
input {{ width:100%; padding:9px 12px; border-radius:8px; border:0; font-size:15px }}
main {{ max-width:860px; margin:0 auto; padding:12px }}
.domain {{ margin:0 0 14px }}
.domain > summary {{ display:flex; justify-content:space-between; gap:8px; cursor:pointer; list-style:none;
  font-weight:600; padding:10px 12px; background:#e9eef6; border-radius:8px }}
.count {{ background:var(--accent); color:#fff; border-radius:99px; padding:0 9px; font-size:13px; align-self:center }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 14px; margin:10px 0 }}
.card.annule {{ opacity:.7; border-style:dashed }}
.top {{ display:flex; gap:8px; align-items:center; flex-wrap:wrap; font-size:13px }}
.ref {{ font-family:ui-monospace,Consolas,monospace; color:var(--muted) }}
.badge {{ background:var(--red); color:#fff; border-radius:4px; padding:0 6px; font-weight:600 }}
.dl {{ margin-left:auto; font-weight:600 }} .dl.urgent {{ color:var(--red) }}
h3 {{ margin:6px 0 2px; font-size:16px }}
.meta, .muted {{ color:var(--muted); font-size:13px; margin:0 0 6px }}
details summary {{ cursor:pointer; font-weight:600; margin-top:6px }}
ul {{ margin:6px 0; padding-left:20px }} li {{ margin:3px 0 }}
.links {{ margin:8px 0 0; font-size:14px }} a {{ color:var(--accent) }}
</style></head><body>
<header><h1>📊 {len(records)} nouveau(x) bon(s) de commande</h1>
<p>{now.strftime('%d/%m/%Y à %H:%M')} · {sum(len(v) for v in g.values())} domaine(s)</p>
<input id="q" type="search" placeholder="Filtrer : ville, mot-clé, acheteur…"></header>
<main>{''.join(sections)}</main>
<script>
document.getElementById('q').addEventListener('input', e => {{
  const plain = t => t.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, '');
  const q = plain(e.target.value);
  document.querySelectorAll('.domain').forEach(d => {{
    let n = 0;
    const dom = plain(d.querySelector('summary').textContent);
    d.querySelectorAll('.card').forEach(c => {{
      const ok = (dom + ' ' + plain(c.textContent)).includes(q);
      c.style.display = ok ? '' : 'none'; n += ok;
    }});
    d.style.display = n ? '' : 'none';
  }});
}});
</script></body></html>"""
