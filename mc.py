import csv
import html
import io
import sqlite3
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = str(BASE_DIR / "circonscription.db")
MOT_CHEF_IMAGE_PATH = BASE_DIR / "mot_chef_circo.jpg"
PHOTOS_DIR = BASE_DIR / "photos"
TYPES_PHOTOS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
DELAI_DIAPORAMA_MS = 4000

HOST = "0.0.0.0"
PORT = 8000

STATUTS_ECOLE = ("Public", "Conventionné", "Privé laïc")
STATUTS_AGENT = ("Titulaire", "Vacataire", "Volontaire")
ETAPES_DOSSIER = ("Brouillon", "Déposé", "Vérifié", "Signé", "Archivé")

# Anciens services créés automatiquement par les versions précédentes : supprimés une seule fois.
ANCIENS_SERVICES = ("SRV-PED", "SRV-RH", "SRV-SCO", "SRV-LOG", "SRV-STA")

CATEGORIES_TACHE = ("Veille", "Contrôle", "Suivi", "Courrier & classement", "Accueil", "Compte rendu")
FREQUENCES = ("Quotidienne", "Hebdomadaire", "Mensuelle")

# Travail permanent de l'agent administratif : il s'applique à tous les agents,
# même sans dossier à traiter ni instruction du Chef de Circonscription.
TACHES_DEFAUT = (
    ("Consulter le courrier arrivé et les messageries officielles (ministère, DGEC, Direction d'Académie) et enregistrer chaque pièce au registre", "Veille", "Quotidienne"),
    ("Lire les notes de service, circulaires et communiqués du jour et signaler au chef de service ce qui concerne la circonscription", "Veille", "Quotidienne"),
    ("Contrôler la complétude et la conformité des dossiers reçus (pièces, signatures, dates, cachets)", "Contrôle", "Quotidienne"),
    ("Mettre à jour l'étape de chaque dossier en cours sur la plateforme", "Suivi", "Quotidienne"),
    ("Relancer les écoles ou les agents pour les pièces manquantes et les réponses attendues", "Suivi", "Quotidienne"),
    ("Vérifier les échéances des 7 prochains jours (examens, remontées, réunions) et alerter si un retard se profile", "Suivi", "Quotidienne"),
    ("Classer et archiver les documents traités, en version papier et numérique", "Courrier & classement", "Quotidienne"),
    ("Accueillir, orienter et enregistrer les usagers et les appels reçus", "Accueil", "Quotidienne"),
    ("Rédiger le point de fin de journée : fait, en attente, difficultés", "Compte rendu", "Quotidienne"),
    ("Contrôler la cohérence des données écoles, effectifs et personnels saisies sur la plateforme", "Contrôle", "Hebdomadaire"),
    ("Vérifier la tenue des registres (courrier arrivé et départ, présence, matériel)", "Contrôle", "Hebdomadaire"),
    ("Dresser la liste des dossiers bloqués depuis plus de 5 jours et proposer une solution", "Suivi", "Hebdomadaire"),
    ("Transmettre au chef de service la synthèse de la semaine", "Compte rendu", "Hebdomadaire"),
    ("Mettre à jour le calendrier administratif (examens CEP et 6e, congés, réunions, délais de remontée)", "Veille", "Mensuelle"),
    ("Faire l'inventaire des fournitures et du matériel du service", "Contrôle", "Mensuelle"),
    ("Préparer le rapport mensuel d'activité du service", "Compte rendu", "Mensuelle"),
)



def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(
            """
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS services (
                code_service TEXT PRIMARY KEY,
                nom TEXT NOT NULL,
                missions TEXT DEFAULT '',
                responsable TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS ecoles (
                code_ecole TEXT PRIMARY KEY,
                nom TEXT NOT NULL,
                statut TEXT NOT NULL,
                base_pedagogique TEXT DEFAULT '',
                directeur TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS agents (
                code_agent TEXT PRIMARY KEY,
                nom_prenom TEXT NOT NULL,
                statut_agent TEXT NOT NULL,
                service_code TEXT REFERENCES services(code_service),
                ecole_code TEXT REFERENCES ecoles(code_ecole),
                fonction TEXT DEFAULT '',
                etape_dossier TEXT NOT NULL DEFAULT 'Déposé'
            );

            CREATE TABLE IF NOT EXISTS journal_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                utilisateur TEXT NOT NULL,
                action TEXT NOT NULL,
                cible TEXT NOT NULL,
                date_heure TEXT NOT NULL
            );
            """
        )

        cols_agents = {row[1] for row in conn.execute("PRAGMA table_info(agents)").fetchall()}
        if "service_code" not in cols_agents:
            conn.execute("ALTER TABLE agents ADD COLUMN service_code TEXT REFERENCES services(code_service)")

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS parametres (cle TEXT PRIMARY KEY, valeur TEXT);

            CREATE TABLE IF NOT EXISTS taches_modeles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                intitule TEXT NOT NULL,
                categorie TEXT NOT NULL,
                frequence TEXT NOT NULL,
                service_code TEXT REFERENCES services(code_service) ON DELETE CASCADE,
                actif INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS taches_suivi (
                modele_id INTEGER NOT NULL REFERENCES taches_modeles(id),
                code_agent TEXT NOT NULL REFERENCES agents(code_agent),
                periode TEXT NOT NULL,
                fait INTEGER NOT NULL DEFAULT 0,
                observation TEXT DEFAULT '',
                horodatage TEXT NOT NULL,
                PRIMARY KEY (modele_id, code_agent, periode)
            );

            CREATE TABLE IF NOT EXISTS journal_agent (
                code_agent TEXT NOT NULL REFERENCES agents(code_agent),
                date_jour TEXT NOT NULL,
                texte TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (code_agent, date_jour)
            );
            """
        )

        deja_purge = conn.execute("SELECT valeur FROM parametres WHERE cle = 'purge_anciens_services'").fetchone()
        if not deja_purge:
            marques = ",".join("?" * len(ANCIENS_SERVICES))
            conn.execute(f"UPDATE agents SET service_code = NULL WHERE service_code IN ({marques})", ANCIENS_SERVICES)
            conn.execute(f"DELETE FROM services WHERE code_service IN ({marques})", ANCIENS_SERVICES)
            conn.execute("INSERT INTO parametres (cle, valeur) VALUES ('purge_anciens_services', '1')")

        if conn.execute("SELECT COUNT(*) FROM taches_modeles").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO taches_modeles (intitule, categorie, frequence, service_code) VALUES (?, ?, ?, NULL)",
                TACHES_DEFAUT,
            )


def periode_de(frequence: str, jour: datetime | None = None) -> str:
    jour = jour or datetime.now()
    if frequence == "Hebdomadaire":
        annee, semaine, _ = jour.isocalendar()
        return f"{annee}-S{semaine:02d}"
    if frequence == "Mensuelle":
        return jour.strftime("%Y-%m")
    return jour.strftime("%Y-%m-%d")


def liste_missions(texte: str) -> str:
    lignes = [l.strip(" -•\t") for l in (texte or "").splitlines() if l.strip(" -•\t")]
    if not lignes:
        return '<p class="muted">Aucune mission définie. Ajoutez-les avec le formulaire « Modifier le service ».</p>'
    return '<ul class="missions">' + "".join(f"<li>{html.escape(l)}</li>" for l in lignes) + "</ul>"


def taches_de_agent(conn: sqlite3.Connection, code_agent: str, service_code: str | None) -> list:
    return conn.execute(
        """
        SELECT m.*, COALESCE(s.nom, 'Tous les agents') AS portee
        FROM taches_modeles m
        LEFT JOIN services s ON s.code_service = m.service_code
        WHERE m.actif = 1 AND (m.service_code IS NULL OR m.service_code = ?)
        ORDER BY CASE m.frequence WHEN 'Quotidienne' THEN 1 WHEN 'Hebdomadaire' THEN 2 ELSE 3 END, m.categorie, m.id
        """,
        (service_code or "",),
    ).fetchall()


def avancement_agent(conn: sqlite3.Connection, code_agent: str, service_code: str | None) -> dict:
    res = {f: [0, 0] for f in FREQUENCES}
    for t in taches_de_agent(conn, code_agent, service_code):
        res[t["frequence"]][1] += 1
        row = conn.execute(
            "SELECT fait FROM taches_suivi WHERE modele_id = ? AND code_agent = ? AND periode = ?",
            (t["id"], code_agent, periode_de(t["frequence"])),
        ).fetchone()
        if row and row[0]:
            res[t["frequence"]][0] += 1
    return res


def barre(fait: int, total: int) -> str:
    pct = round(100 * fait / total) if total else 0
    return (f'<div class="progress" title="{fait}/{total}"><span style="width:{pct}%"></span></div>'
            f'<span class="mono">{fait}/{total}</span>')


def form_tache_modele(retour: str, service_code: str = "", services: list | None = None) -> str:
    if service_code:
        portee = f'<input type="hidden" name="service_code" value="{html.escape(service_code)}">'
    else:
        portee = ('<label>S\'applique à <select name="service_code"><option value="">Tous les agents</option>'
                  + "".join(f'<option value="{html.escape(x["code_service"])}">{html.escape(x["nom"])}</option>' for x in services or [])
                  + "</select></label>")
    return f"""
      <form method="post" action="/taches/modeles" class="card">
        <input type="hidden" name="retour" value="{html.escape(retour)}">
        <h2>Ajouter une tâche permanente</h2>
        <label>Opérateur <input name="utilisateur" required placeholder="Ex. Chef de service"></label>
        <label>Intitulé de la tâche <textarea name="intitule" rows="2" required placeholder="Ex. Vérifier les listes d'inscrits transmises par les écoles"></textarea></label>
        <label>Catégorie <select name="categorie">{options_html(CATEGORIES_TACHE)}</select></label>
        <label>Fréquence <select name="frequence">{options_html(FREQUENCES)}</select></label>
        {portee}
        <button type="submit" class="btn btn-primary">Ajouter la tâche</button>
      </form>"""


def log_action(conn: sqlite3.Connection, utilisateur: str, action: str, cible: str) -> None:
    conn.execute(
        "INSERT INTO journal_audit (utilisateur, action, cible, date_heure) VALUES (?, ?, ?, ?)",
        (utilisateur.strip() or "inconnu", action, cible, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def options_html(valeurs: tuple[str, ...], selection: str = "") -> str:
    items = []
    for val in valeurs:
        sel = " selected" if val == selection else ""
        items.append(f'<option value="{html.escape(val)}"{sel}>{html.escape(val)}</option>')
    return "".join(items)


def badge_etape(etape: str) -> str:
    couleurs = {
        "Brouillon": "badge-neutral",
        "Déposé": "badge-info",
        "Vérifié": "badge-warn",
        "Signé": "badge-ok",
        "Archivé": "badge-muted",
    }
    cls = couleurs.get(etape, "badge-neutral")
    return f'<span class="badge {cls}">{html.escape(etape)}</span>'


def render_layout(
    titre_page: str,
    page_active: str,
    contenu_html: str,
    message: str = "",
    erreur: bool = False,
) -> str:
    alerte_class = "msg err" if erreur else "msg ok"
    alerte = f'<div class="{alerte_class}" role="status">{html.escape(message)}</div>' if message else ""

    icones = {
        "accueil": '<path d="M3 10.5 12 3l9 7.5V21h-6v-6H9v6H3z"/>',
        "services": '<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>',
        "ecoles": '<path d="M12 3 2 8l10 5 10-5zM6 10.5V16c0 1.7 2.7 3 6 3s6-1.3 6-3v-5.5"/>',
        "agents": '<path d="M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21c0-3.9 3.1-7 7-7s7 3.1 7 7M17 11a3 3 0 1 0 0-6M22 21c0-3-1.8-5.5-4.5-6.5"/>',
    }
    icones["taches"] = '<path d="M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2"/>'
    nav_items = [
        ("/", "Accueil", "accueil"),
        ("/services", "Services", "services"),
        ("/ecoles", "Écoles", "ecoles"),
        ("/agents", "Agents", "agents"),
        ("/taches", "Tâches du jour", "taches"),
    ]
    ARIA = ' aria-current="page"'
    nav_links_html = "".join(
        f'<a href="{href}" class="nav-link{" active" if key == page_active else ""}"'
        f'{ARIA if key == page_active else ""}>'
        f'<svg viewBox="0 0 24 24" aria-hidden="true">{icones[key]}</svg>'
        f'<span>{html.escape(label)}</span></a>'
        for href, label, key in nav_items
    )
    date_du_jour = datetime.now().strftime("%d/%m/%Y")

    return f"""<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(titre_page)} | Circonscription scolaire</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    :root {{
      --vert: #0E4D35;
      --vert-fonce: #0A3626;
      --jaune: #F2C230;
      --bleu: #1D5FA8;
      --bg: #F3F6F4;
      --surface: #FFFFFF;
      --surface-2: #EEF3F0;
      --border: #DCE4DF;
      --border-strong: #0E4D35;
      --text: #15241D;
      --muted: #5B6B63;
      --accent: #0E4D35;
      --accent-2: #1D5FA8;
      --radius: 14px;
      --radius-sm: 8px;
      --ombre: 0 1px 2px rgba(14, 77, 53, .06), 0 8px 24px rgba(14, 77, 53, .07);
      --transition: 160ms ease;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0F1A15; --surface: #16231D; --surface-2: #1C2C25;
        --border: #2A3B33; --border-strong: #F2C230; --text: #E8EFEB;
        --muted: #9DB0A6; --accent: #7FD3A8; --accent-2: #8DB8EC;
        --ombre: 0 8px 24px rgba(0, 0, 0, .35);
      }}
    }}
    * {{ box-sizing: border-box; }}
    html {{ color-scheme: light dark; }}
    body {{
      margin: 0;
      font-family: "Public Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
      font-size: 15px;
      display: grid;
      grid-template-columns: 248px 1fr;
      min-height: 100vh;
    }}

    /* Barre latérale aux couleurs nationales */
    .navbar {{
      position: sticky; top: 0; height: 100vh;
      background: var(--vert-fonce);
      color: #fff;
      display: flex; flex-direction: column;
      padding: 0 14px 18px;
    }}
    .drapeau {{
      display: flex; height: 6px; margin: 0 -14px 22px;
    }}
    .drapeau span {{ flex: 1; }}
    .drapeau span:nth-child(1) {{ background: #3A9D23; }}
    .drapeau span:nth-child(2) {{ background: var(--jaune); }}
    .drapeau span:nth-child(3) {{ background: var(--bleu); }}
    .brand {{
      display: block; color: #fff; text-decoration: none;
      padding: 0 10px 22px; border-bottom: 1px solid rgba(255,255,255,.12);
    }}
    .brand strong {{ display: block; font-size: 17px; font-weight: 800; letter-spacing: -.01em; }}
    .brand small {{ color: rgba(255,255,255,.65); font-size: 12.5px; }}
    .nav-menu {{ display: flex; flex-direction: column; gap: 4px; margin-top: 18px; }}
    .nav-link {{
      display: flex; align-items: center; gap: 12px;
      color: rgba(255,255,255,.78); text-decoration: none;
      font-weight: 500; font-size: 14.5px;
      padding: 10px 12px; border-radius: var(--radius-sm);
      transition: background var(--transition), color var(--transition);
    }}
    .nav-link svg {{ width: 19px; height: 19px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linejoin: round; stroke-linecap: round; }}
    .nav-link:hover {{ background: rgba(255,255,255,.08); color: #fff; }}
    .nav-link.active {{ background: var(--jaune); color: var(--vert-fonce); font-weight: 700; }}
    .nav-foot {{ margin-top: auto; padding: 12px 10px 0; font-size: 12.5px; color: rgba(255,255,255,.6); border-top: 1px solid rgba(255,255,255,.12); }}

    .container {{ width: 100%; max-width: 1240px; padding: 34px 40px 56px; }}
    a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible {{
      outline: 3px solid var(--jaune); outline-offset: 2px;
    }}

    /* En-têtes */
    .page-head {{ display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-bottom: 26px; }}
    .page-head h1 {{ margin: 0; font-size: clamp(24px, 3vw, 32px); font-weight: 800; letter-spacing: -.025em; line-height: 1.15; }}
    .page-head p {{ margin: 6px 0 0; color: var(--muted); max-width: 62ch; }}
    .section-title {{ margin: 36px 0 14px; font-size: 19px; font-weight: 700; letter-spacing: -.015em; }}

    /* Grilles et cartes */
    .grid-2 {{ display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(300px, 1fr); gap: 22px; align-items: start; }}
    .grid-3 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 16px; }}
    .card {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 22px; box-shadow: var(--ombre);
    }}
    .card-link {{ display: block; text-decoration: none; color: inherit; transition: border-color var(--transition), transform var(--transition); }}
    .card-link:hover {{ border-color: var(--border-strong); transform: translateY(-2px); }}
    .card h2, .card h3 {{ margin: 0 0 12px; font-size: 16.5px; font-weight: 700; }}
    .muted {{ color: var(--muted); font-size: 14px; margin: 0; }}
    .kpi {{ font-size: 40px; font-weight: 800; letter-spacing: -.03em; margin: 6px 0 2px; color: var(--accent); line-height: 1.1; }}

    /* Mot du chef */
    .chef-banner {{
      display: grid; grid-template-columns: minmax(220px, 320px) 1fr; gap: 30px; align-items: center;
      background: var(--surface); border: 1px solid var(--border);
      border-left: 6px solid var(--jaune);
      border-radius: var(--radius); padding: 26px; margin-bottom: 28px; box-shadow: var(--ombre);
    }}
    .chef-banner h2 {{ font-weight: 800; letter-spacing: -.02em; }}
    .chef-banner p {{ max-width: 68ch; }}
    .chef-poster {{ width: 100%; max-height: 340px; object-fit: cover; border-radius: 10px; display: block; }}
    .chef-placeholder {{
      padding: 26px; border-radius: 10px; border: 2px dashed var(--border);
      background: var(--surface-2); color: var(--muted); font-size: 13.5px;
    }}
    .chef-placeholder code {{ color: var(--accent); font-weight: 600; }}

    /* Accueil + diaporama à droite */
    .container:has(.accueil-grid) {{ max-width: 1520px; }}
    .accueil-grid {{ display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 26px; align-items: start; }}
    .accueil-main {{ min-width: 0; }}
    .accueil-main .chef-banner {{ grid-template-columns: minmax(180px, 260px) 1fr; }}
    .diaporama {{
      position: sticky; top: 24px;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); box-shadow: var(--ombre); overflow: hidden;
    }}
    .diapo-cadre {{ position: relative; aspect-ratio: 3 / 4; background: var(--surface-2); }}
    .diapo {{
      position: absolute; inset: 0; margin: 0;
      opacity: 0; transform: scale(1.03);
      transition: opacity 700ms ease, transform 4000ms ease;
    }}
    .diapo.active {{ opacity: 1; transform: scale(1); }}
    .diapo img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
    .diapo figcaption {{
      position: absolute; left: 0; right: 0; bottom: 0;
      padding: 40px 16px 14px; color: #fff; font-weight: 600; font-size: 14px;
      background: linear-gradient(to top, rgba(10, 54, 38, .85), transparent);
    }}
    .diapo-controles {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 12px; }}
    .diapo-fleche {{
      width: 34px; height: 34px; border-radius: 50%; border: 1px solid var(--border);
      background: var(--surface); color: var(--text); font-size: 20px; line-height: 1; cursor: pointer;
    }}
    .diapo-fleche:hover {{ border-color: var(--accent); }}
    .diapo-points {{ display: flex; gap: 6px; flex-wrap: wrap; justify-content: center; }}
    .diapo-point {{ width: 8px; height: 8px; padding: 0; border-radius: 999px; border: 0; background: var(--border); cursor: pointer; transition: width var(--transition), background var(--transition); }}
    .diapo-point.active {{ width: 22px; background: var(--jaune); }}
    .diapo-vide {{ padding: 26px 20px; border: 2px dashed var(--border); margin: 14px; border-radius: 10px; }}
    .diapo-vide p {{ margin-top: 6px; }}
    .diapo-vide code {{ color: var(--accent); font-weight: 600; }}
    @media (max-width: 1200px) {{
      .accueil-grid {{ grid-template-columns: 1fr; }}
      .diaporama {{ position: static; max-width: 520px; }}
      .diapo-cadre {{ aspect-ratio: 4 / 3; }}
    }}

    /* Missions, tâches, progression */
    textarea {{
      width: 100%; margin-top: 6px; padding: 10px 12px; resize: vertical;
      border-radius: var(--radius-sm); border: 1px solid var(--border);
      background: var(--surface); color: var(--text); font: inherit; font-size: 14.5px;
    }}
    textarea:focus {{ outline: none; border-color: var(--accent); }}
    .missions {{ margin: 0; padding-left: 20px; }}
    .missions li {{ margin: 6px 0; max-width: 70ch; }}
    .progress {{ display: inline-block; width: 90px; height: 8px; border-radius: 99px; background: var(--surface-2); overflow: hidden; vertical-align: middle; margin-right: 8px; }}
    .progress span {{ display: block; height: 100%; background: var(--accent); }}
    .tache-groupe {{ margin-bottom: 26px; }}
    .tache {{ display: grid; grid-template-columns: 1fr minmax(200px, 300px) auto; gap: 12px; align-items: center;
      padding: 14px 16px; border-bottom: 1px solid var(--border); }}
    .tache:last-child {{ border-bottom: none; }}
    .tache.faite .tache-texte {{ color: var(--muted); text-decoration: line-through; text-decoration-color: var(--accent); }}
    .tache-texte small {{ display: block; color: var(--muted); font-size: 12.5px; margin-top: 3px; text-decoration: none; }}
    .tache form {{ display: contents; }}
    .tache input {{ margin-top: 0; padding: 7px 10px; font-size: 13.5px; }}
    .btn-danger {{ color: #B4231A; border-color: #E8B4AF; background: transparent; }}
    .btn-danger:hover {{ background: #FBE3E1; border-color: #B4231A; }}
    @media (max-width: 760px) {{ .tache {{ grid-template-columns: 1fr; }} }}

    /* Formulaires */
    label {{ display: block; margin-top: 12px; font-size: 13px; font-weight: 600; color: var(--text); }}
    input, select {{
      width: 100%; margin-top: 6px; padding: 10px 12px;
      border-radius: var(--radius-sm); border: 1px solid var(--border);
      background: var(--surface); color: var(--text); font: inherit; font-size: 14.5px;
      transition: border-color var(--transition), box-shadow var(--transition);
    }}
    input::placeholder {{ color: var(--muted); opacity: .7; }}
    input:hover, select:hover {{ border-color: var(--muted); }}
    input:focus, select:focus {{ outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 22%, transparent); }}

    /* Boutons */
    .btn {{
      display: inline-flex; align-items: center; justify-content: center; gap: 6px;
      padding: 10px 18px; border-radius: 999px; border: 1px solid var(--border);
      background: var(--surface); color: var(--text); font: inherit; font-size: 14px; font-weight: 600;
      text-decoration: none; cursor: pointer;
      transition: background var(--transition), border-color var(--transition), transform var(--transition);
    }}
    .btn:hover {{ border-color: var(--accent); background: var(--surface-2); }}
    .btn:active {{ transform: scale(.97); }}
    .btn-primary {{ margin-top: 18px; background: var(--vert); border-color: var(--vert); color: #fff; }}
    .btn-primary:hover {{ background: var(--vert-fonce); border-color: var(--vert-fonce); }}
    form.card > .btn-primary {{ width: 100%; }}
    .btn-ghost {{ background: transparent; }}
    .btn-sm {{ padding: 7px 14px; font-size: 13px; margin-top: 0; }}
    .inline {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
    .inline input, .inline select {{ width: auto; margin-top: 0; padding: 7px 10px; font-size: 13.5px; }}
    .mini {{ width: 110px !important; }}
    .bar {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 16px; }}

    /* Tableaux */
    .table-wrap {{ background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); overflow-x: auto; box-shadow: var(--ombre); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th, td {{ padding: 13px 16px; text-align: left; border-bottom: 1px solid var(--border); vertical-align: middle; }}
    th {{ background: var(--surface-2); color: var(--muted); font-size: 13px; font-weight: 600; white-space: nowrap; }}
    tbody tr {{ transition: background var(--transition); }}
    tbody tr:hover {{ background: var(--surface-2); }}
    tbody tr:last-child td {{ border-bottom: none; }}
    .row-link {{ color: var(--accent-2); text-decoration: none; font-weight: 600; }}
    .row-link:hover {{ text-decoration: underline; text-underline-offset: 3px; }}
    .empty {{ text-align: center; color: var(--muted); padding: 32px !important; }}
    .mono {{ font-variant-numeric: tabular-nums; color: var(--muted); font-size: 13.5px; white-space: nowrap; }}

    /* Badges */
    .badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12.5px; font-weight: 600; }}
    .badge-neutral {{ background: #E7ECE9; color: #3E4C45; }}
    .badge-info {{ background: #E3EDF9; color: #18508F; }}
    .badge-warn {{ background: #FDF3D1; color: #7A5A00; }}
    .badge-ok {{ background: #DDF2E5; color: #0E5A37; }}
    .badge-muted {{ background: #EEF0EF; color: #6B7670; }}
    @media (prefers-color-scheme: dark) {{
      .badge-neutral {{ background: #26352E; color: #C9D6CF; }}
      .badge-info {{ background: #1B3049; color: #A9CBF2; }}
      .badge-warn {{ background: #3D3313; color: #F5D670; }}
      .badge-ok {{ background: #173A2A; color: #94E0B5; }}
      .badge-muted {{ background: #222D28; color: #93A39B; }}
    }}

    /* Messages */
    .msg {{ padding: 13px 16px; border-radius: var(--radius-sm); margin-bottom: 22px; font-size: 14px; font-weight: 500; border-left: 4px solid; }}
    .msg.ok {{ background: #DDF2E5; border-color: #1E8A52; color: #0E4D35; }}
    .msg.err {{ background: #FBE3E1; border-color: #C0362C; color: #7D1E17; }}

    /* Mobile */
    @media (max-width: 900px) {{
      body {{ grid-template-columns: 1fr; }}
      .navbar {{ height: auto; position: sticky; z-index: 50; padding-bottom: 10px; }}
      .drapeau {{ margin-bottom: 12px; }}
      .brand {{ padding-bottom: 10px; }}
      .nav-menu {{ flex-direction: row; overflow-x: auto; margin-top: 10px; }}
      .nav-link {{ flex: none; }}
      .nav-foot {{ display: none; }}
      .container {{ padding: 24px 18px 44px; }}
      .grid-2, .chef-banner {{ grid-template-columns: 1fr; }}
    }}
    @media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; }} }}
    @media print {{
      body {{ display: block; background: #fff; color: #000; }}
      .navbar, .bar, form, .btn {{ display: none !important; }}
      .table-wrap, .card, .chef-banner {{ box-shadow: none; border: 1px solid #ccc; }}
    }}
  </style>
</head>
<body>
  <header class="navbar">
    <div class="drapeau" aria-hidden="true"><span></span><span></span><span></span></div>
    <a href="/" class="brand">
      <strong>Circonscription scolaire</strong>
      <small>Ministère de l'Éducation nationale</small>
    </a>
    <nav class="nav-menu" aria-label="Navigation principale">
      {nav_links_html}
    </nav>
    <div class="nav-foot">République gabonaise<br>{date_du_jour}</div>
  </header>

  <main class="container">
    {alerte}
    {contenu_html}
  </main>
</body>
</html>
"""


def lister_photos() -> list[str]:
    if not PHOTOS_DIR.is_dir():
        return []
    return sorted(
        f.name for f in PHOTOS_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in TYPES_PHOTOS
    )


def render_diaporama() -> str:
    photos = lister_photos()
    if not photos:
        return (
            '<aside class="diaporama" aria-label="Photos de la circonscription">'
            '<div class="diapo-vide">'
            '<strong>Aucune photo pour le moment</strong>'
            '<p class="muted">Créez un dossier <code>photos</code> à côté du script, '
            'déposez-y vos images (JPG, PNG, WEBP), puis actualisez la page.</p>'
            '</div></aside>'
        )

    slides = "".join(
        f'<figure class="diapo{" active" if i == 0 else ""}" data-index="{i}">'
        f'<img src="/photos/{quote(nom)}" alt="{html.escape(Path(nom).stem.replace("_", " ").replace("-", " "))}" '
        f'loading="{"eager" if i == 0 else "lazy"}">'
        f'<figcaption>{html.escape(Path(nom).stem.replace("_", " ").replace("-", " "))}</figcaption>'
        f'</figure>'
        for i, nom in enumerate(photos)
    )
    points = "".join(
        f'<button type="button" class="diapo-point{" active" if i == 0 else ""}" '
        f'data-index="{i}" aria-label="Photo {i + 1}"></button>'
        for i in range(len(photos))
    )
    controles = (
        f'<div class="diapo-controles">'
        f'<button type="button" class="diapo-fleche" data-dir="-1" aria-label="Photo précédente">‹</button>'
        f'<div class="diapo-points">{points}</div>'
        f'<button type="button" class="diapo-fleche" data-dir="1" aria-label="Photo suivante">›</button>'
        f'</div>'
        if len(photos) > 1 else ""
    )

    return f"""
    <aside class="diaporama" id="diaporama" aria-label="Photos de la circonscription" aria-roledescription="carrousel">
      <div class="diapo-cadre">{slides}</div>
      {controles}
    </aside>
    <script>
      (() => {{
        const root = document.getElementById("diaporama");
        if (!root) return;
        const slides = root.querySelectorAll(".diapo");
        const points = root.querySelectorAll(".diapo-point");
        if (slides.length < 2) return;
        let actuel = 0, minuteur = null;
        const reduit = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

        const afficher = (i) => {{
          actuel = (i + slides.length) % slides.length;
          slides.forEach((s, k) => s.classList.toggle("active", k === actuel));
          points.forEach((p, k) => p.classList.toggle("active", k === actuel));
        }};
        const demarrer = () => {{
          if (reduit) return;
          arreter();
          minuteur = setInterval(() => afficher(actuel + 1), {DELAI_DIAPORAMA_MS});
        }};
        const arreter = () => {{ if (minuteur) clearInterval(minuteur); minuteur = null; }};

        root.querySelectorAll(".diapo-fleche").forEach((b) =>
          b.addEventListener("click", () => {{ afficher(actuel + Number(b.dataset.dir)); demarrer(); }}));
        points.forEach((p) =>
          p.addEventListener("click", () => {{ afficher(Number(p.dataset.index)); demarrer(); }}));
        root.addEventListener("mouseenter", arreter);
        root.addEventListener("mouseleave", demarrer);
        root.addEventListener("focusin", arreter);
        root.addEventListener("focusout", demarrer);
        document.addEventListener("visibilitychange", () => document.hidden ? arreter() : demarrer());
        demarrer();
      }})();
    </script>
    """


def render_accueil(message: str = "", erreur: bool = False) -> str:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        nb_services = conn.execute("SELECT COUNT(*) FROM services").fetchone()[0]
        nb_ecoles = conn.execute("SELECT COUNT(*) FROM ecoles").fetchone()[0]
        nb_agents = conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
        services = conn.execute("SELECT * FROM services ORDER BY code_service").fetchall()
        audits = conn.execute("SELECT * FROM journal_audit ORDER BY id DESC LIMIT 10").fetchall()

    if MOT_CHEF_IMAGE_PATH.is_file():
        visuel_chef = (
            '<img src="/assets/mot-chef-circo.jpg" '
            'alt="Drapeau et emblème gabonais avec le mot du Chef de Circonscription" '
            'class="chef-poster">'
        )
    else:
        visuel_chef = (
            '<div class="chef-placeholder">'
            'Enregistrez l\'image générée sous <code>mot_chef_circo.jpg</code> '
            'dans le même dossier que ce script pour l\'afficher ici.'
            '</div>'
        )

    cartes_services = "".join(
        f'<a href="/service?code={quote(s["code_service"])}" class="card card-link">'
        f'<span class="badge badge-info">{html.escape(s["code_service"])}</span>'
        f'<h3 style="margin-top:10px">{html.escape(s["nom"])}</h3>'
        f'<p class="muted">{html.escape(s["missions"] or "Ouvrir la page du service")}</p>'
        f'</a>'
        for s in services
    )

    lignes_audit = "".join(
        f"<tr>"
        f"<td class='mono'>{html.escape(u['date_heure'])}</td>"
        f"<td>{html.escape(u['utilisateur'])}</td>"
        f"<td><span class='badge badge-info'>{html.escape(u['action'])}</span></td>"
        f"<td>{html.escape(u['cible'])}</td>"
        f"</tr>"
        for u in audits
    ) or '<tr><td colspan="4" class="empty">Aucune action enregistrée pour le moment.</td></tr>'

    contenu = f"""
    <div class="page-head">
      <div>
        <h1>Tableau de bord</h1>
        <p>Vue d'ensemble des services, des écoles et des dossiers d'agents de la circonscription.</p>
      </div>
      <div class="bar">
        <a href="/services" class="btn btn-sm">Services</a>
        <a href="/ecoles" class="btn btn-sm">Écoles</a>
        <a href="/agents" class="btn btn-sm">Agents</a>
      </div>
    </div>

    <div class="accueil-grid">
    <div class="accueil-main">
    <section class="chef-banner" aria-label="Mot du Chef de Circonscription">
      {visuel_chef}
      <div>
        <span class="badge badge-ok">Message officiel</span>
        <h2 style="margin:12px 0 10px;font-size:22px">Mot du Chef de Circonscription</h2>
        <p style="margin:0 0 10px">
          Chers directeurs, enseignants, personnels administratifs, élèves et partenaires de la communauté éducative,
        </p>
        <p class="muted" style="margin-bottom:10px">
          C'est avec une profonde considération que je vous souhaite la bienvenue au sein de notre circonscription scolaire.
          Notre mission commune est d'assurer à chaque enfant un égal accès à une éducation de qualité, inclusive et exigeante.
        </p>
        <p class="muted">
          Dans un esprit de responsabilité et de dévouement, œuvrons ensemble pour faire de nos écoles des lieux
          d'apprentissage, de réussite et d'épanouissement au service de la jeunesse et de l'avenir de notre nation.
        </p>
      </div>
    </section>

    <div class="grid-3">
      <a href="/services" class="card card-link">
        <div class="muted">Services de circonscription</div>
        <div class="kpi">{nb_services}</div>
        <div class="muted">Voir les services</div>
      </a>
      <a href="/ecoles" class="card card-link">
        <div class="muted">Établissements enregistrés</div>
        <div class="kpi">{nb_ecoles}</div>
        <div class="muted">Voir les écoles</div>
      </a>
      <a href="/agents" class="card card-link">
        <div class="muted">Dossiers d'agents suivis</div>
        <div class="kpi">{nb_agents}</div>
        <div class="muted">Voir les agents</div>
      </a>
    </div>

    <h2 class="section-title">Accès rapide par service</h2>
    <div class="grid-3">{cartes_services}</div>

    <h2 class="section-title">Dernières actions</h2>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Date</th><th>Utilisateur</th><th>Action</th><th>Cible</th></tr>
        </thead>
        <tbody>{lignes_audit}</tbody>
      </table>
    </div>
    </div>
    {render_diaporama()}
    </div>
    """
    return render_layout("Accueil", "accueil", contenu, message=message, erreur=erreur)


def render_services_page(message: str = "", erreur: bool = False) -> str:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        services = conn.execute(
            """
            SELECT s.*, COUNT(a.code_agent) AS nb_agents
            FROM services s
            LEFT JOIN agents a ON a.service_code = s.code_service
            GROUP BY s.code_service
            ORDER BY s.nom
            """
        ).fetchall()

    lignes = "".join(
        f"<tr>"
        f"<td><strong>{html.escape(s['code_service'])}</strong></td>"
        f"<td><a href='/service?code={quote(s['code_service'])}' class='row-link'>{html.escape(s['nom'])}</a></td>"
        f"<td>{len([l for l in (s['missions'] or '').splitlines() if l.strip()])} mission(s)</td>"
        f"<td>{html.escape(s['responsable'] or 'Non désigné')}</td>"
        f"<td><span class='badge badge-neutral'>{s['nb_agents']}</span></td>"
        f"<td><form method='post' action='/services/supprimer' class='inline' "
        f"onsubmit=\"return confirm('Supprimer ce service ? Ses agents resteront enregistrés, sans service.')\">"
        f"<input type='hidden' name='code_service' value='{html.escape(s['code_service'])}'>"
        f"<input type='hidden' name='retour' value='/services'>"
        f"<input type='text' name='utilisateur' placeholder='Opérateur' required class='mini'>"
        f"<button class='btn btn-sm btn-danger'>Supprimer</button></form></td>"
        f"</tr>"
        for s in services
    ) or '<tr><td colspan="6" class="empty">Aucun service. Créez vos services avec leur nouvelle dénomination à l\'aide du formulaire.</td></tr>'

    contenu = f"""
    <div class="page-head">
      <div>
        <h1>Services de la circonscription ({len(services)})</h1>
        <p>Créez chaque service avec sa dénomination officielle et ses missions. Cliquez sur un service pour le modifier ou lui attribuer des tâches.</p>
      </div>
    </div>

    <div class="grid-2">
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Code</th><th>Service</th><th>Missions</th><th>Responsable</th><th>Agents</th><th></th></tr>
          </thead>
          <tbody>{lignes}</tbody>
        </table>
      </div>

      <form method="post" action="/services" class="card">
        <input type="hidden" name="retour" value="/services">
        <h2>Créer un service</h2>
        <label>Opérateur <input name="utilisateur" required placeholder="Ex. Chef de circo"></label>
        <label>Code service <input name="code_service" required placeholder="Ex. SRV-EXA"></label>
        <label>Dénomination officielle <input name="nom" required placeholder="Nom exact du service"></label>
        <label>Missions (une par ligne)
          <textarea name="missions" rows="6" placeholder="Une mission par ligne"></textarea></label>
        <label>Chef / Responsable <input name="responsable" placeholder="Nom du responsable"></label>
        <button type="submit" class="btn btn-primary">Créer le service</button>
      </form>
    </div>
    """
    return render_layout("Services", "services", contenu, message=message, erreur=erreur)


def render_service_detail(code_service: str, message: str = "", erreur: bool = False) -> str:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        service = conn.execute("SELECT * FROM services WHERE code_service = ?", (code_service,)).fetchone()
        if not service:
            return render_layout(
                "Service introuvable", "services",
                '<div class="card"><h2>Service introuvable</h2><p class="muted">Ce service n\'existe pas ou a été supprimé.</p>'
                '<a href="/services" class="btn btn-sm">Retour aux services</a></div>',
                message="Service introuvable.", erreur=True,
            )
        ecoles = conn.execute("SELECT * FROM ecoles ORDER BY code_ecole").fetchall()
        agents = conn.execute(
            """
            SELECT a.*, COALESCE(e.nom, 'Non affecté') AS ecole_nom
            FROM agents a LEFT JOIN ecoles e ON e.code_ecole = a.ecole_code
            WHERE a.service_code = ? ORDER BY a.code_agent
            """,
            (code_service,),
        ).fetchall()
        taches = conn.execute(
            "SELECT * FROM taches_modeles WHERE service_code = ? AND actif = 1 ORDER BY frequence, id",
            (code_service,),
        ).fetchall()

    ecole_options = '<option value="">-- Aucune école --</option>' + "".join(
        f'<option value="{html.escape(e["code_ecole"])}">{html.escape(e["code_ecole"])} - {html.escape(e["nom"])}</option>'
        for e in ecoles
    )
    lignes_agents = "".join(
        f"<tr><td><strong>{html.escape(a['code_agent'])}</strong></td>"
        f"<td>{html.escape(a['nom_prenom'])}</td><td>{html.escape(a['fonction'])}</td>"
        f"<td>{badge_etape(a['etape_dossier'])}</td>"
        f"<td><a class='row-link' href='/taches?agent={quote(a['code_agent'])}'>Tâches du jour</a></td></tr>"
        for a in agents
    ) or '<tr><td colspan="5" class="empty">Aucun agent affecté à ce service.</td></tr>'
    lignes_taches = "".join(
        f"<tr><td>{html.escape(t['intitule'])}</td><td>{html.escape(t['categorie'])}</td>"
        f"<td><span class='badge badge-info'>{html.escape(t['frequence'])}</span></td></tr>"
        for t in taches
    ) or '<tr><td colspan="3" class="empty">Aucune tâche propre à ce service. Les tâches communes à tous les agents s\'appliquent.</td></tr>'
    retour = f"/service?code={quote(code_service)}"

    contenu = f"""
    <div class="page-head">
      <div>
        <span class="badge badge-info">{html.escape(service['code_service'])}</span>
        <h1 style="margin-top:8px">{html.escape(service['nom'])}</h1>
        <p>Responsable : <strong>{html.escape(service['responsable'] or 'Non désigné')}</strong></p>
      </div>
      <div class="bar">
        <a href="/services" class="btn btn-sm">Tous les services</a>
        <a href="/taches" class="btn btn-sm btn-ghost">Suivi des tâches</a>
      </div>
    </div>

    <div class="grid-2">
      <div>
        <div class="card"><h2>Missions du service</h2>{liste_missions(service['missions'])}</div>

        <h2 class="section-title">Agents du service ({len(agents)})</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Code</th><th>Nom</th><th>Fonction</th><th>Étape dossier</th><th></th></tr></thead>
          <tbody>{lignes_agents}</tbody></table></div>

        <h2 class="section-title">Tâches permanentes propres au service</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Tâche</th><th>Catégorie</th><th>Fréquence</th></tr></thead>
          <tbody>{lignes_taches}</tbody></table></div>
      </div>

      <div>
        <form method="post" action="/services/modifier" class="card">
          <input type="hidden" name="retour" value="{retour}">
          <input type="hidden" name="code_service" value="{html.escape(code_service)}">
          <h2>Modifier le service</h2>
          <label>Opérateur <input name="utilisateur" required></label>
          <label>Dénomination officielle <input name="nom" required value="{html.escape(service['nom'])}"></label>
          <label>Missions (une par ligne)
            <textarea name="missions" rows="7">{html.escape(service['missions'] or '')}</textarea></label>
          <label>Chef / Responsable <input name="responsable" value="{html.escape(service['responsable'] or '')}"></label>
          <button type="submit" class="btn btn-primary">Enregistrer les modifications</button>
        </form>
        <div style="height:18px"></div>
        {form_tache_modele(retour, code_service)}
        <div style="height:18px"></div>
        <form method="post" action="/agents" class="card">
          <input type="hidden" name="retour" value="{retour}">
          <input type="hidden" name="service_code" value="{html.escape(code_service)}">
          <h2>Affecter un nouvel agent</h2>
          <label>Opérateur <input name="utilisateur" required></label>
          <label>Code agent / matricule <input name="code_agent" required placeholder="AGT-0001"></label>
          <label>Nom et prénoms <input name="nom_prenom" required></label>
          <label>Statut <select name="statut_agent">{options_html(STATUTS_AGENT)}</select></label>
          <label>École <select name="ecole_code">{ecole_options}</select></label>
          <label>Fonction <input name="fonction" placeholder="Agent administratif, Secrétaire..."></label>
          <label>Étape dossier <select name="etape_dossier">{options_html(ETAPES_DOSSIER, "Déposé")}</select></label>
          <button type="submit" class="btn btn-primary">Ajouter l'agent</button>
        </form>
      </div>
    </div>
    """
    return render_layout(service["nom"], "services", contenu, message=message, erreur=erreur)


def render_ecoles_page(message: str = "", erreur: bool = False) -> str:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        ecoles = conn.execute("SELECT * FROM ecoles ORDER BY code_ecole").fetchall()

    lignes = "".join(
        f"<tr>"
        f"<td><strong>{html.escape(e['code_ecole'])}</strong></td>"
        f"<td>{html.escape(e['nom'])}</td>"
        f"<td><span class='badge badge-neutral'>{html.escape(e['statut'])}</span></td>"
        f"<td>{html.escape(e['base_pedagogique'])}</td>"
        f"<td>{html.escape(e['directeur'])}</td>"
        f"</tr>"
        for e in ecoles
    ) or '<tr><td colspan="5" class="empty">Aucune école enregistrée. Ajoutez la première avec le formulaire.</td></tr>'

    contenu = f"""
    <div class="page-head">
      <div>
        <h1>Écoles de la circonscription ({len(ecoles)})</h1>
        <p>Répertoire des établissements scolaires et de leurs directions.</p>
      </div>
    </div>

    <div class="grid-2">
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Code</th><th>Nom</th><th>Statut</th><th>Base pédagogique</th><th>Directeur</th></tr>
          </thead>
          <tbody>{lignes}</tbody>
        </table>
      </div>

      <form method="post" action="/ecoles" class="card">
        <input type="hidden" name="retour" value="/ecoles">
        <h2>Ajouter une école</h2>
        <label>Opérateur <input name="utilisateur" required placeholder="Ex. M. Ndong"></label>
        <label>Code école <input name="code_ecole" required placeholder="ECO-001"></label>
        <label>Nom de l'école <input name="nom" required></label>
        <label>Statut <select name="statut">{options_html(STATUTS_ECOLE)}</select></label>
        <label>Base pédagogique <input name="base_pedagogique"></label>
        <label>Directeur <input name="directeur"></label>
        <button type="submit" class="btn btn-primary">Enregistrer l'école</button>
      </form>
    </div>
    """
    return render_layout("Écoles", "ecoles", contenu, message=message, erreur=erreur)


def _requete_agents(conn: sqlite3.Connection, filtre_etape: str = "") -> list:
    base = """
        SELECT a.*,
               COALESCE(s.nom, 'Aucun service') AS service_nom,
               COALESCE(e.nom, 'Non affecté') AS ecole_nom
        FROM agents a
        LEFT JOIN services s ON s.code_service = a.service_code
        LEFT JOIN ecoles e ON e.code_ecole = a.ecole_code
    """
    if filtre_etape in ETAPES_DOSSIER:
        return conn.execute(base + " WHERE a.etape_dossier = ? ORDER BY a.code_agent", (filtre_etape,)).fetchall()
    return conn.execute(base + " ORDER BY a.code_agent").fetchall()


def render_agents_page(filtre_etape: str = "", message: str = "", erreur: bool = False) -> str:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        services = conn.execute("SELECT * FROM services ORDER BY code_service").fetchall()
        ecoles = conn.execute("SELECT * FROM ecoles ORDER BY code_ecole").fetchall()
        agents = _requete_agents(conn, filtre_etape)

    service_options = '<option value="">-- Aucun service --</option>' + "".join(
        f'<option value="{html.escape(s["code_service"])}">'
        f'{html.escape(s["code_service"])} - {html.escape(s["nom"])}</option>'
        for s in services
    )
    ecole_options = '<option value="">-- Aucune école --</option>' + "".join(
        f'<option value="{html.escape(e["code_ecole"])}">'
        f'{html.escape(e["code_ecole"])} - {html.escape(e["nom"])}</option>'
        for e in ecoles
    )

    lignes = []
    for a in agents:
        service_cell = (
            f'<a href="/service?code={quote(a["service_code"])}" class="row-link">'
            f'{html.escape(a["service_nom"])}</a>'
            if a["service_code"]
            else html.escape(a["service_nom"])
        )
        lignes.append(
            f"""
            <tr>
              <td><strong>{html.escape(a['code_agent'])}</strong></td>
              <td>{html.escape(a['nom_prenom'])}</td>
              <td>{html.escape(a['statut_agent'])}</td>
              <td>{service_cell}</td>
              <td>{html.escape(a['ecole_nom'])}</td>
              <td>{html.escape(a['fonction'])}</td>
              <td>{badge_etape(a['etape_dossier'])}<br><a class="row-link" style="font-size:12.5px" href="/taches?agent={quote(a['code_agent'])}">Tâches du jour</a></td>
              <td>
                <form method="post" action="/agents/etape" class="inline">
                  <input type="hidden" name="retour" value="/agents">
                  <input type="hidden" name="code_agent" value="{html.escape(a['code_agent'])}">
                  <input type="text" name="utilisateur" placeholder="Opérateur" required class="mini">
                  <select name="etape_dossier">{options_html(ETAPES_DOSSIER, a['etape_dossier'])}</select>
                  <button type="submit" class="btn btn-primary btn-sm">Valider</button>
                </form>
              </td>
            </tr>
            """
        )
    corps = "".join(lignes) or '<tr><td colspan="8" class="empty">Aucun agent trouvé.</td></tr>'
    csv_href = f"/export/agents.csv?etape={quote(filtre_etape)}" if filtre_etape in ETAPES_DOSSIER else "/export/agents.csv"

    contenu = f"""
    <div class="page-head">
      <div>
        <h1>Agents et suivi des dossiers ({len(agents)})</h1>
        <p>Validation des étapes, affectations par service ou école, export et impression.</p>
      </div>
    </div>

    <div class="bar">
      <form method="get" action="/agents" class="inline">
        <select name="etape">
          <option value="">Toutes les étapes</option>
          {options_html(ETAPES_DOSSIER, filtre_etape)}
        </select>
        <button type="submit" class="btn btn-sm">Filtrer</button>
      </form>
      <a href="{html.escape(csv_href)}" class="btn btn-sm btn-ghost">Exporter CSV</a>
      <button type="button" onclick="window.print()" class="btn btn-sm btn-ghost">Imprimer A4</button>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Code</th><th>Nom</th><th>Statut</th><th>Service</th><th>École</th><th>Fonction</th><th>Étape</th><th>Validation</th></tr>
        </thead>
        <tbody>{corps}</tbody>
      </table>
    </div>

    <h2 class="section-title">Ajouter un agent</h2>
    <form method="post" action="/agents" class="card" style="max-width:640px">
      <input type="hidden" name="retour" value="/agents">
      <label>Opérateur <input name="utilisateur" required placeholder="Ex. Mme Mba"></label>
      <label>Code agent / matricule <input name="code_agent" required placeholder="AGT-0001"></label>
      <label>Nom et prénoms <input name="nom_prenom" required></label>
      <label>Statut <select name="statut_agent">{options_html(STATUTS_AGENT)}</select></label>
      <label>Service de circo <select name="service_code">{service_options}</select></label>
      <label>École <select name="ecole_code">{ecole_options}</select></label>
      <label>Fonction <input name="fonction" placeholder="Titulaire CM2, Conseiller..."></label>
      <label>Étape dossier <select name="etape_dossier">{options_html(ETAPES_DOSSIER, "Déposé")}</select></label>
      <button type="submit" class="btn btn-primary">Enregistrer l'agent</button>
    </form>
    """
    return render_layout("Agents", "agents", contenu, message=message, erreur=erreur)


def render_taches_page(code_agent: str = "", message: str = "", erreur: bool = False) -> str:
    aujourd_hui = datetime.now()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        agents = conn.execute(
            """SELECT a.*, COALESCE(s.nom, 'Aucun service') AS service_nom
               FROM agents a LEFT JOIN services s ON s.code_service = a.service_code
               ORDER BY a.nom_prenom"""
        ).fetchall()
        agent = next((a for a in agents if a["code_agent"] == code_agent), None)

        if agent:
            taches = taches_de_agent(conn, agent["code_agent"], agent["service_code"])
            suivi = {
                r["modele_id"]: r for r in conn.execute(
                    "SELECT * FROM taches_suivi WHERE code_agent = ? AND periode IN (?, ?, ?)",
                    (agent["code_agent"], *(periode_de(f, aujourd_hui) for f in FREQUENCES)),
                ).fetchall()
            }
            journal = conn.execute(
                "SELECT texte FROM journal_agent WHERE code_agent = ? AND date_jour = ?",
                (agent["code_agent"], aujourd_hui.strftime("%Y-%m-%d")),
            ).fetchone()
        else:
            tableau = [(a, avancement_agent(conn, a["code_agent"], a["service_code"])) for a in agents]
            services = conn.execute("SELECT * FROM services ORDER BY nom").fetchall()
            modeles = conn.execute(
                """SELECT m.*, COALESCE(s.nom, 'Tous les agents') AS portee
                   FROM taches_modeles m LEFT JOIN services s ON s.code_service = m.service_code
                   WHERE m.actif = 1
                   ORDER BY CASE m.frequence WHEN 'Quotidienne' THEN 1 WHEN 'Hebdomadaire' THEN 2 ELSE 3 END, m.id"""
            ).fetchall()

    choix_agents = '<option value="">Choisir un agent</option>' + "".join(
        f'<option value="{html.escape(a["code_agent"])}"{" selected" if a["code_agent"] == code_agent else ""}>'
        f'{html.escape(a["nom_prenom"])} ({html.escape(a["code_agent"])})</option>'
        for a in agents
    )
    selecteur = f"""
      <form method="get" action="/taches" class="inline">
        <select name="agent" onchange="this.form.submit()">{choix_agents}</select>
        <noscript><button class="btn btn-sm">Ouvrir</button></noscript>
      </form>"""
    date_txt = aujourd_hui.strftime("%d/%m/%Y")

    if agent:
        retour = f"/taches?agent={quote(agent['code_agent'])}"
        titres = {"Quotidienne": "Chaque jour", "Hebdomadaire": "Cette semaine", "Mensuelle": "Ce mois-ci"}
        groupes = []
        for freq in FREQUENCES:
            items = [t for t in taches if t["frequence"] == freq]
            if not items:
                continue
            faites = sum(1 for t in items if t["id"] in suivi and suivi[t["id"]]["fait"])
            rangs = "".join(
                f"""<div class="tache{' faite' if t['id'] in suivi and suivi[t['id']]['fait'] else ''}">
                  <div class="tache-texte">{html.escape(t['intitule'])}
                    <small>{html.escape(t['categorie'])} · {html.escape(t['portee'])}</small></div>
                  <form method="post" action="/taches/cocher">
                    <input type="hidden" name="retour" value="{retour}">
                    <input type="hidden" name="code_agent" value="{html.escape(agent['code_agent'])}">
                    <input type="hidden" name="modele_id" value="{t['id']}">
                    <input name="observation" placeholder="Observation (facultatif)" value="{html.escape(suivi[t['id']]['observation'] if t['id'] in suivi else '')}">
                    {'<button name="fait" value="0" class="btn btn-sm">Annuler</button>' if t['id'] in suivi and suivi[t['id']]['fait']
                     else '<button name="fait" value="1" class="btn btn-sm btn-primary">Fait</button>'}
                  </form>
                </div>"""
                for t in items
            )
            groupes.append(
                f'<section class="tache-groupe"><h2 class="section-title">{titres[freq]} '
                f'<span style="font-weight:500;font-size:14px;margin-left:8px">{barre(faites, len(items))}</span></h2>'
                f'<div class="table-wrap">{rangs}</div></section>'
            )
        contenu = f"""
        <div class="page-head">
          <div>
            <h1>Tâches de {html.escape(agent['nom_prenom'])}</h1>
            <p>{html.escape(agent['service_nom'])}. Journée du {date_txt}. Ce travail permanent se fait même sans dossier à traiter ni instruction particulière.</p>
          </div>
          <div class="bar">{selecteur}<a href="/taches" class="btn btn-sm btn-ghost">Suivi général</a></div>
        </div>
        {''.join(groupes) or '<div class="card"><p class="muted">Aucune tâche active.</p></div>'}
        <form method="post" action="/taches/journal" class="card">
          <input type="hidden" name="retour" value="{retour}">
          <input type="hidden" name="code_agent" value="{html.escape(agent['code_agent'])}">
          <h2>Point de fin de journée</h2>
          <p class="muted">Travaux réalisés à votre initiative, dossiers en attente, difficultés rencontrées.</p>
          <textarea name="texte" rows="5">{html.escape(journal['texte'] if journal else '')}</textarea>
          <button type="submit" class="btn btn-primary">Enregistrer le point du jour</button>
        </form>
        """
        return render_layout("Tâches du jour", "taches", contenu, message=message, erreur=erreur)

    lignes = "".join(
        f"<tr><td><a class='row-link' href='/taches?agent={quote(a['code_agent'])}'>{html.escape(a['nom_prenom'])}</a></td>"
        f"<td>{html.escape(a['service_nom'])}</td>"
        f"<td>{barre(*av['Quotidienne'])}</td><td>{barre(*av['Hebdomadaire'])}</td><td>{barre(*av['Mensuelle'])}</td></tr>"
        for a, av in tableau
    ) or '<tr><td colspan="5" class="empty">Aucun agent enregistré. Ajoutez des agents pour suivre leurs tâches.</td></tr>'
    lignes_modeles = "".join(
        f"<tr><td>{html.escape(m['intitule'])}</td><td>{html.escape(m['categorie'])}</td>"
        f"<td><span class='badge badge-info'>{html.escape(m['frequence'])}</span></td><td>{html.escape(m['portee'])}</td>"
        f"<td><form method='post' action='/taches/modeles/supprimer' class='inline'>"
        f"<input type='hidden' name='retour' value='/taches'><input type='hidden' name='id' value='{m['id']}'>"
        f"<input name='utilisateur' placeholder='Opérateur' required class='mini'>"
        f"<button class='btn btn-sm btn-danger'>Retirer</button></form></td></tr>"
        for m in modeles
    ) or '<tr><td colspan="5" class="empty">Aucune tâche permanente définie.</td></tr>'

    contenu = f"""
    <div class="page-head">
      <div>
        <h1>Suivi des tâches du {date_txt}</h1>
        <p>Avancement du travail permanent de chaque agent : veille, contrôle et suivi au quotidien.</p>
      </div>
      <div class="bar">{selecteur}</div>
    </div>
    <div class="table-wrap"><table>
      <thead><tr><th>Agent</th><th>Service</th><th>Aujourd'hui</th><th>Cette semaine</th><th>Ce mois</th></tr></thead>
      <tbody>{lignes}</tbody></table></div>

    <h2 class="section-title">Tâches permanentes</h2>
    <div class="grid-2">
      <div class="table-wrap"><table>
        <thead><tr><th>Tâche</th><th>Catégorie</th><th>Fréquence</th><th>Pour</th><th></th></tr></thead>
        <tbody>{lignes_modeles}</tbody></table></div>
      {form_tache_modele('/taches', '', services)}
    </div>
    """
    return render_layout("Tâches du jour", "taches", contenu, message=message, erreur=erreur)


def build_agents_csv(filtre_etape: str = "") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    writer.writerow([
        "Code agent", "Nom et prénoms", "Statut", "Code service", "Service",
        "Code école", "École", "Fonction", "Étape dossier",
    ])

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = _requete_agents(conn, filtre_etape)

    for r in rows:
        writer.writerow([
            r["code_agent"],
            r["nom_prenom"],
            r["statut_agent"],
            r["service_code"] or "",
            r["service_nom"],
            r["ecole_code"] or "",
            r["ecole_nom"],
            r["fonction"],
            r["etape_dossier"],
        ])

    return buf.getvalue().encode("utf-8-sig")


def safe_retour(chemin: str, fallback: str = "/") -> str:
    if not chemin.startswith("/") or chemin.startswith("//"):
        return fallback
    return chemin


class CircoHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def _send_html(self, body: str, status: int = 200) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, file_path: Path, content_type: str) -> None:
        if not file_path.is_file():
            self._send_html("<h1>404 — Visuel introuvable</h1>", status=404)
            return
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()

    def _redirect_with_msg(self, base_path: str, message: str, erreur: bool = False) -> None:
        target = safe_retour(base_path, "/")
        sep = "&" if "?" in target else "?"
        self._redirect(f"{target}{sep}msg={quote(message)}&err={'1' if erreur else '0'}")

    def _read_form(self) -> dict[str, str]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        parsed = parse_qs(raw, keep_blank_values=True)
        return {k: v[0].strip() for k, v in parsed.items()}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        msg = params.get("msg", [""])[0]
        err = params.get("err", ["0"])[0] == "1"

        if parsed.path == "/assets/mot-chef-circo.jpg":
            self._send_file(MOT_CHEF_IMAGE_PATH, "image/jpeg")
            return

        if parsed.path.startswith("/photos/"):
            nom = Path(unquote(parsed.path[len("/photos/"):])).name
            chemin = PHOTOS_DIR / nom
            type_mime = TYPES_PHOTOS.get(chemin.suffix.lower())
            if not nom or type_mime is None:
                self._send_html("<h1>404 — Photo introuvable</h1>", status=404)
                return
            self._send_file(chemin, type_mime)
            return

        if parsed.path == "/":
            self._send_html(render_accueil(message=msg, erreur=err))
            return

        if parsed.path == "/services":
            self._send_html(render_services_page(message=msg, erreur=err))
            return

        if parsed.path == "/service":
            code = params.get("code", [""])[0].strip()
            self._send_html(render_service_detail(code_service=code, message=msg, erreur=err))
            return

        if parsed.path == "/taches":
            agent = params.get("agent", [""])[0].strip()
            self._send_html(render_taches_page(code_agent=agent, message=msg, erreur=err))
            return

        if parsed.path == "/ecoles":
            self._send_html(render_ecoles_page(message=msg, erreur=err))
            return

        if parsed.path == "/agents":
            filtre_etape = params.get("etape", [""])[0].strip()
            self._send_html(render_agents_page(filtre_etape=filtre_etape, message=msg, erreur=err))
            return

        if parsed.path == "/export/agents.csv":
            filtre_etape = params.get("etape", [""])[0].strip()
            payload = build_agents_csv(filtre_etape=filtre_etape)
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="agents_circonscription.csv"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self._send_html(render_layout("404", "accueil", '<div class="card"><h2>404 — Page introuvable</h2></div>', erreur=True), status=404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        form = self._read_form()
        utilisateur = form.get("utilisateur", "")
        retour = form.get("retour", "/")

        if parsed.path == "/services":
            code_service = form.get("code_service", "")
            nom = form.get("nom", "")
            missions = form.get("missions", "")
            responsable = form.get("responsable", "")

            if not code_service or not nom:
                self._redirect_with_msg(retour, "Code service et nom du service requis.", erreur=True)
                return

            try:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("PRAGMA foreign_keys = ON;")
                    conn.execute(
                        "INSERT INTO services (code_service, nom, missions, responsable) VALUES (?, ?, ?, ?)",
                        (code_service, nom, missions, responsable),
                    )
                    log_action(conn, utilisateur, "Création service", f"{code_service} ({nom})")
                self._redirect_with_msg(retour, f"Service {code_service} enregistré.")
            except sqlite3.IntegrityError:
                self._redirect_with_msg(retour, f"Le code service '{code_service}' existe déjà.", erreur=True)
            return

        if parsed.path == "/ecoles":
            code_ecole = form.get("code_ecole", "")
            nom = form.get("nom", "")
            statut = form.get("statut", "")
            base_pedagogique = form.get("base_pedagogique", "")
            directeur = form.get("directeur", "")

            if not code_ecole or not nom or statut not in STATUTS_ECOLE:
                self._redirect_with_msg(retour, "Code école, nom et statut valide requis.", erreur=True)
                return

            try:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("PRAGMA foreign_keys = ON;")
                    conn.execute(
                        "INSERT INTO ecoles (code_ecole, nom, statut, base_pedagogique, directeur) VALUES (?, ?, ?, ?, ?)",
                        (code_ecole, nom, statut, base_pedagogique, directeur),
                    )
                    log_action(conn, utilisateur, "Création école", f"{code_ecole} ({nom})")
                self._redirect_with_msg(retour, f"École {code_ecole} enregistrée.")
            except sqlite3.IntegrityError:
                self._redirect_with_msg(retour, f"Le code école '{code_ecole}' existe déjà.", erreur=True)
            return

        if parsed.path == "/agents":
            code_agent = form.get("code_agent", "")
            nom_prenom = form.get("nom_prenom", "")
            statut_agent = form.get("statut_agent", "")
            service_code = form.get("service_code", "") or None
            ecole_code = form.get("ecole_code", "") or None
            fonction = form.get("fonction", "")
            etape_dossier = form.get("etape_dossier", "Déposé")

            if (
                not code_agent
                or not nom_prenom
                or statut_agent not in STATUTS_AGENT
                or etape_dossier not in ETAPES_DOSSIER
            ):
                self._redirect_with_msg(retour, "Code agent, nom/prénoms, statut et étape valides requis.", erreur=True)
                return

            try:
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("PRAGMA foreign_keys = ON;")
                    conn.execute(
                        """
                        INSERT INTO agents (
                            code_agent, nom_prenom, statut_agent, service_code, ecole_code, fonction, etape_dossier
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (code_agent, nom_prenom, statut_agent, service_code, ecole_code, fonction, etape_dossier),
                    )
                    log_action(conn, utilisateur, "Création agent", f"{code_agent} ({nom_prenom})")
                self._redirect_with_msg(retour, f"Agent {code_agent} enregistré.")
            except sqlite3.IntegrityError as exc:
                msg = (
                    f"Le code agent '{code_agent}' existe déjà."
                    if "UNIQUE" in str(exc).upper() or "PRIMARY KEY" in str(exc).upper()
                    else "Service ou école introuvable."
                )
                self._redirect_with_msg(retour, msg, erreur=True)
            return

        if parsed.path == "/services/supprimer":
            code_service = form.get("code_service", "")
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute("UPDATE agents SET service_code = NULL WHERE service_code = ?", (code_service,))
                conn.execute("DELETE FROM taches_modeles WHERE service_code = ?", (code_service,))
                cur = conn.execute("DELETE FROM services WHERE code_service = ?", (code_service,))
                if cur.rowcount:
                    log_action(conn, utilisateur, "Suppression service", code_service)
            self._redirect_with_msg("/services", f"Service {code_service} supprimé." if cur.rowcount else "Service introuvable.", erreur=not cur.rowcount)
            return

        if parsed.path == "/services/modifier":
            code_service = form.get("code_service", "")
            nom = form.get("nom", "")
            if not nom:
                self._redirect_with_msg(retour, "La dénomination du service est requise.", erreur=True)
                return
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "UPDATE services SET nom = ?, missions = ?, responsable = ? WHERE code_service = ?",
                    (nom, form.get("missions", ""), form.get("responsable", ""), code_service),
                )
                log_action(conn, utilisateur, "Modification service", f"{code_service} ({nom})")
            self._redirect_with_msg(retour, "Service mis à jour.")
            return

        if parsed.path == "/taches/modeles":
            intitule = form.get("intitule", "")
            categorie = form.get("categorie", "")
            frequence = form.get("frequence", "")
            if not intitule or categorie not in CATEGORIES_TACHE or frequence not in FREQUENCES:
                self._redirect_with_msg(retour, "Intitulé, catégorie et fréquence valides requis.", erreur=True)
                return
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    "INSERT INTO taches_modeles (intitule, categorie, frequence, service_code) VALUES (?, ?, ?, ?)",
                    (intitule, categorie, frequence, form.get("service_code") or None),
                )
                log_action(conn, utilisateur, "Ajout tâche permanente", intitule[:80])
            self._redirect_with_msg(retour, "Tâche ajoutée.")
            return

        if parsed.path == "/taches/modeles/supprimer":
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute("UPDATE taches_modeles SET actif = 0 WHERE id = ?", (form.get("id", "0"),))
                log_action(conn, utilisateur, "Retrait tâche permanente", f"#{form.get('id', '')}")
            self._redirect_with_msg(retour, "Tâche retirée.")
            return

        if parsed.path == "/taches/cocher":
            code_agent = form.get("code_agent", "")
            fait = 1 if form.get("fait") == "1" else 0
            with sqlite3.connect(DB_PATH) as conn:
                modele = conn.execute("SELECT frequence, intitule FROM taches_modeles WHERE id = ?", (form.get("modele_id", "0"),)).fetchone()
                if not modele:
                    self._redirect_with_msg(retour, "Tâche introuvable.", erreur=True)
                    return
                conn.execute(
                    """INSERT INTO taches_suivi (modele_id, code_agent, periode, fait, observation, horodatage)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(modele_id, code_agent, periode)
                       DO UPDATE SET fait = excluded.fait, observation = excluded.observation, horodatage = excluded.horodatage""",
                    (form["modele_id"], code_agent, periode_de(modele[0]), fait, form.get("observation", ""),
                     datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                )
                log_action(conn, code_agent, "Tâche faite" if fait else "Tâche rouverte", modele[1][:80])
            self._redirect_with_msg(retour, "Tâche marquée comme faite." if fait else "Tâche rouverte.")
            return

        if parsed.path == "/taches/journal":
            code_agent = form.get("code_agent", "")
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    """INSERT INTO journal_agent (code_agent, date_jour, texte) VALUES (?, ?, ?)
                       ON CONFLICT(code_agent, date_jour) DO UPDATE SET texte = excluded.texte""",
                    (code_agent, datetime.now().strftime("%Y-%m-%d"), form.get("texte", "")),
                )
                log_action(conn, code_agent, "Point de fin de journée", code_agent)
            self._redirect_with_msg(retour, "Point du jour enregistré.")
            return

        if parsed.path == "/agents/etape":
            code_agent = form.get("code_agent", "")
            etape_dossier = form.get("etape_dossier", "")

            if not code_agent or etape_dossier not in ETAPES_DOSSIER:
                self._redirect_with_msg(retour, "Mise à jour impossible : étape ou agent invalide.", erreur=True)
                return

            with sqlite3.connect(DB_PATH) as conn:
                conn.execute("PRAGMA foreign_keys = ON;")
                cur = conn.execute(
                    "UPDATE agents SET etape_dossier = ? WHERE code_agent = ?",
                    (etape_dossier, code_agent),
                )
                if cur.rowcount == 0:
                    self._redirect_with_msg(retour, f"Agent '{code_agent}' introuvable.", erreur=True)
                    return
                log_action(conn, utilisateur, "Changement étape dossier", f"{code_agent} -> {etape_dossier}")

            self._redirect_with_msg(retour, f"Dossier de {code_agent} passé à « {etape_dossier} ».")
            return

        self._send_html(render_layout("404", "accueil", '<div class="card"><h2>404 — Route introuvable</h2></div>', erreur=True), status=404)


def main() -> None:
    init_db()
    PHOTOS_DIR.mkdir(exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), CircoHandler)
    url = f"http://localhost:{PORT}"
    print(f"Serveur démarré sur {url} (écoute {HOST}:{PORT})")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du serveur.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()