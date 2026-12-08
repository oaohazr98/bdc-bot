# Bot dyal les bons de commande (marchespublics.gov.ma → Telegram)

Had l-app katkhdem **wa7dha f GitHub, 4 marrat f nhar** (8h, 12h, 16h, 20h b wa9t l-Maghrib), **7ta ila l-PC tafi**:

1. Katjib ga3 les avis d'achat (bons de commande) li f l-portail.
2. Katkhtar ghir **les jdad** li ma tsaftouch 9bel.
3. Katdkhel l kol wa7ed: acheteur, lieu, date limite, catégorie, **les articles w les quantités**.
4. Kattelechargi **les PDF** w kat9rahom (b **OCR** ila kano scannés).
5. Katjbed **les conditions** mn l-PDF: délai, lieu, caution, pièces exigées, échantillons, paiement…
6. Katrtteb kol BC f **dossier dyal domaine dyalo** f repo (`offres/`).
7. Katsifet lik f **Telegram 2 messages ghir** f kol execution: résumé + rapport HTML.

## Chno kaywslek f Telegram

- **Résumé:** ch7al mn BC jdid f kol catégorie › domaine, w ch7al menhom kaysaliw f a9al mn 48 sa3a.
- **Rapport HTML:** 7ellou f téléphone. Fih les BC mrttbin b domaine, w kol BC fih détails, articles, conditions, w liens dyal PDF, portail w fiche GitHub. Lfo9 kayn champ de recherche (ville, mot-clé, acheteur…).
- Ila ma kan 7ta BC jdid, kaywslek message sghir: *✅ Aucun nouveau bon de commande*.
- Ila kan l-portail msdoud, kaywslek: *⚠️ Portail inaccessible*.

## Les dossiers f GitHub (`offres/`)

```
offres/
├── README.md                          ← sommaire: kol domaine w ch7al fih BC en cours
├── Fournitures/
│   ├── Matériel informatique/
│   │   ├── README.md                  ← les BC dyal had domaine, mrttbin b date limite
│   │   └── 2026-12-17_18-2026_424207.md   ← fiche dyal BC (date limite_réf_id)
│   └── ...
├── Services/...
└── Travaux/...
```

- 7ell `offres/README.md` f GitHub (7ta mn téléphone, b l-app GitHub) w dkhel l domaine li kayhmmek.
- F kol domaine: **En cours** (mazal ma tsdo) lfo9, w **Clôturés** ta7t.
- Les fiches li fat 3la date limite dyalhom 60 jour katms7 wa7dha.

---

## 1. Créer bot Telegram (5 d9aye9)

1. F Telegram, 9elleb 3la **@BotFather** w sifet lih `/newbot`.
2. 3tih smiya (b7al `Mes Bons de Commande`) w username kaysali b `bot` (b7al `mes_bdc_123_bot`).
3. Ghadi y3tik **token** b7al `123456789:AAH...`. **Khbih mzyan, ma t3tih l7ta wa7ed.** Hada howa `TELEGRAM_BOT_TOKEN`.
4. 7ell l-bot dyalk w sifet lih ay message (b7al `salam`).
5. F navigateur, 7ell had l-lien (bddel `TOKEN` b token dyalk):
   `https://api.telegram.org/botTOKEN/getUpdates`
6. Qelleb 3la `"chat":{"id":123456789`. Dak r-ra9m howa `TELEGRAM_CHAT_ID`.

> Ila bghiti twsalk f groupe: zid l-bot l l-groupe, sifet message f l-groupe, w 3awed l-khatwa 5. L-ID dyal groupe kaybda b `-`.

## 2. Hott l-app f GitHub

1. Créer compte f **github.com** (ila ma 3ndekch).
2. Clicki **New repository**: smiya `bdc-bot`, w khtar **Private**, w clicki **Create repository**.
3. Clicki **uploading an existing file**, w jerr ga3 les fichiers dyal had l-dossier (`bdc_bot.py`, `organiser.py`, `config.json`, `requirements.txt`, `README.md`, `.gitignore` w dossier `.github`).
   > ⚠️ Dossier `.github` kaykon mkhbi f Windows. Ila ma bancch lik, mchi l **Add file → Create new file**, w kteb smiya `.github/workflows/bons-de-commande.yml`, w colli fih contenu dyal l-fichier.
4. Clicki **Commit changes**.

## 3. Zid les secrets (token w chat id)

F repo: **Settings → Secrets and variables → Actions → New repository secret**, w zid jouj:

| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | token li 3tak BotFather |
| `TELEGRAM_CHAT_ID` | r-ra9m dyal chat |

## 4. Lancer awwel merra

**Actions → Bons de commande → Run workflow**.

- Awwel merra katsifet ghir les BC li tnchrou f **24 sa3a l-lekhra** (ma ghadich tsifet lik 1300 message).
- Mn b3d, katkhdem wa7dha 4 marrat f nhar w katsifet ghir l-jdid.
- Kol execution katsauvegardi `data/seen.json` (les BC li tchafou), `data/offres.json` w dossier `offres/`, bach ma ytsaft walo jouj marrat.

---

## Filtres (config.json)

Bddel `config.json` mn GitHub (clicki 3lih → ✏️ → Commit):

```json
{
  "mots_cles": ["informatique", "fournitures de bureau", "nettoyage"],
  "mots_exclus": ["carburant"],
  "lieux": ["CASABLANCA", "RABAT"],
  "categories": ["Fournitures", "Services"],
  "ignorer_annulations": true,
  "messages_detailles": false,
  "envoyer_pdf": false,
  "message_si_rien": true,
  "max_par_execution": 0,
  "minutes_max": 120,
  "jours_avant_suppression": 60,
  "heures_premier_lancement": 24
}
```

| Champ | Chno kaydir |
|---|---|
| `mots_cles` | Ila khawi: kolchi. Sinon katsifet ghir li fih wa7ed mn had l-klmat (f l-objet, les articles wla l-PDF). |
| `mots_exclus` | Kat7ayed ay BC fih had l-klmat. |
| `lieux` | Ghir had les villes/provinces (lieu d'exécution wla acheteur). |
| `categories` | `Travaux`, `Fournitures`, `Services`. |
| `ignorer_annulations` | `true` = ma tsiftch les décisions d'annulation. |
| `messages_detailles` | `true` = message l kol BC (l-mode l-9dim), f blast résumé + rapport. |
| `envoyer_pdf` | Ghir m3a `messages_detailles: true`: `true` = ysifet l-PDF m3a kol message. |
| `message_si_rien` | `true` = ysifet message ila ma l9a walo (wla ila l-portail msdoud). `false` = ma ysifet walo. |
| `max_par_execution` | Max dyal les BC f kol execution. `0` = kolchi (default). |
| `minutes_max` | Max dyal d9aye9 f kol execution (default 120). L-ba9i kayt3alej f l-execution jaya. |
| `jours_avant_suppression` | Ch7al mn jour mn ba3d date limite 3ad tms7 l-fiche (default 60). |

Les majuscules w les accents ma kaythsbouch (`Fès` = `fes`).

---

## Mlahdat mohimmin

- **Les conditions katjbedhom l-app b OCR.** L-OCR mzyan walakin machi parfait, w ymken ykhtalet chi ra9m. **Dima chouf l-PDF** 9bel ma tsifet devis.
- L-PDF w l-page ymken ma ytaba9ouch (chi mrat l-acheteur kaynsa ybddel n° f l-PDF). Message fih jouj, 9arenhom.
- Le portail kaykhdem ghir mn **7h30 l nos lil**. Hadchi 3lach les horaires dyal l-bot f had l-wa9t.
- GitHub Actions **fabor** l repo privé 7ta 2000 d9i9a f chhar, w had l-bot kaysta3mel ~2-5 d9aye9 f kol execution (~400 d9i9a f chhar).
- Ila bddel l-portail design dyalo, l-app ymken tw9ef. Ghadi tban lik erreur f **Actions** (w GitHub kaysifet lik email).
- Bach tbddel les horaires, bddel ligne `cron` f `.github/workflows/bons-de-commande.yml` (l-wa9t b UTC = l-Maghrib na9s sa3a).

## Tester f l-PC (ikhtiyari)

```powershell
pip install -r requirements.txt
python bdc_bot.py --dry-run --limit 5
```

`--dry-run` ma kaysifet walo, kaykteb les messages w les PDF f dossier `out/`.
