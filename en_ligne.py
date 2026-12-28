"""Lancement en ligne : python en_ligne.py (à côté de mc.py et circo_plus.py)."""
import csv, hmac, io, os, re, secrets, sqlite3, tempfile, webbrowser, zipfile
from datetime import datetime
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import mc
import circo_plus as cp

DATA = Path(os.environ.get("DATA_DIR") or mc.BASE_DIR)
mc.DB_PATH = DATA / Path(mc.DB_PATH).name
mc.PHOTOS_DIR = DATA / Path(mc.PHOTOS_DIR).name
cp.DOCS = DATA / "documents"

SOMBRE = "--bg:#0e1621;--surface:#162231;--surface-2:#1d2b3d;--border:#2b3c52;--text:#e8eef6;--muted:#a3b3c7;--accent:#6fd0a8;--accent-2:#93bfff;color-scheme:dark"
cp.CSS = """
:root{--bg:#f4f6f9;--surface:#fff;--surface-2:#edf1f6;--border:#d6dde7;--text:#14202e;--muted:#526175;--accent:#0b6b4f;--accent-2:#1d55a5;--radius:8px;--ombre:none;color-scheme:light}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]){""" + SOMBRE + """}}
:root[data-theme=dark]{""" + SOMBRE + """}
body{display:block!important;font-size:15px}
.navbar{position:fixed!important;top:0;bottom:0;left:0;width:256px!important;height:100%!important;box-sizing:border-box;overflow:auto;background:#0a2a22}
.navbar .nav-link{flex:none;display:flex;gap:12px;align-items:center;min-height:42px;box-sizing:border-box;background:none;color:#cfe0da;text-decoration:none;border-radius:6px}
.navbar .nav-link svg{width:19px;height:19px;flex:none;fill:none;stroke:currentColor;stroke-width:1.7}
.navbar .nav-link:hover{background:#ffffff14;color:#fff}.navbar .nav-link.active{background:#fff;color:#0a2a22}
.container{margin:0 0 0 256px!important;width:auto!important;max-width:1360px;padding:32px 40px}
.page-head{border-bottom:1px solid var(--border);padding-bottom:18px}.page-head h1{font-size:28px;font-weight:700}
.section-title{font-size:18px}
.card,.table-wrap,.f,.chef-banner,.diaporama,.liste,.stats{border:1px solid var(--border);border-radius:8px;box-shadow:none}
.chef-banner{border-left:4px solid var(--jaune)}.card-link:hover{transform:none;border-color:var(--accent)}
.kpi{color:var(--text);font-variant-numeric:tabular-nums}
.btn{border-radius:6px;min-height:40px;box-sizing:border-box}.btn-sm{min-height:34px}
.btn-primary,.f .btn,.cmd .btn{background:#0b6b4f;border-color:#0b6b4f;color:#fff}
.btn-primary:hover,.f .btn:hover,.cmd .btn:hover{background:#08533d;color:#fff}
input,select,textarea{border-radius:6px;min-height:40px;box-sizing:border-box}
:focus-visible{outline:3px solid var(--accent-2)!important;outline-offset:2px}
th{position:sticky;top:0}td,th{padding:12px 14px}
.cmd{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:24px}.cmd input{flex:1;width:auto;min-width:180px;margin:0}
.f{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));background:var(--surface);padding:24px;margin-bottom:22px}
.f h2,.f .large{grid-column:1/-1;margin:0;font-size:18px}.f input[type=checkbox]{width:auto;min-height:0}
.liste{width:100%;border-collapse:collapse;background:var(--surface);margin-bottom:22px}.liste td{overflow-wrap:anywhere}
.filtre{max-width:320px;margin:0 0 8px}
.msg{position:sticky;top:12px;z-index:5}
.note{background:var(--surface);max-width:760px;padding:32px 40px;margin-bottom:18px;border:1px solid var(--border);font:12pt/1.5 "Times New Roman",serif}
.note .tete{text-align:center;font-weight:700}.note p{white-space:pre-wrap;text-align:justify}
.signature{margin-top:48px;padding-top:14px;border-top:1px solid var(--border);font-size:.8rem;color:var(--muted)}
.evitement{position:absolute;left:-9999px}.evitement:focus{left:270px;top:8px;z-index:60;background:var(--surface);padding:10px}
.theme{margin-top:10px;background:none;border:1px solid #ffffff40;color:#fff;border-radius:6px;padding:8px 12px;cursor:pointer;font:inherit}
.connexion .navbar,.connexion .cmd{display:none}
.connexion .container{margin:8vh auto!important;max-width:440px;padding:0 18px}
.connexion .f{grid-template-columns:1fr;border-top:5px solid #0b6b4f;padding:32px}
@media(max-width:900px){.navbar{position:static!important;width:100%!important;height:auto!important}.navbar .nav-foot{display:block}.container{margin:0!important;padding:20px 14px}.evitement:focus{left:8px}}
@media print{.navbar,.cmd,.filtre{display:none!important}.container{margin:0!important}}
"""

AJOUTS = """<script>document.querySelectorAll('input[name=utilisateur]').forEach(i=>{const l=i.closest('label');if(l)l.hidden=true});
document.querySelectorAll('table').forEach(t=>{const b=t.tBodies[0];if(!b||b.rows.length<8)return;const f=document.createElement('input');
f.className='filtre';f.placeholder='Filtrer cette liste';f.setAttribute('aria-label','Filtrer cette liste');f.oninput=()=>[...b.rows].forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(f.value.toLowerCase()));
(t.closest('.table-wrap')||t).before(f)});
const h=document.documentElement;const lire=()=>{try{return localStorage.getItem('theme')}catch(e){return null}};if(lire())h.dataset.theme=lire();
const pied=document.querySelector('.nav-foot');if(pied){const b=document.createElement('button');b.type='button';b.className='theme';b.textContent='Mode clair ou sombre';
b.onclick=()=>{const sombre=h.dataset.theme?h.dataset.theme==='dark':matchMedia('(prefers-color-scheme: dark)').matches;h.dataset.theme=sombre?'light':'dark';try{localStorage.setItem('theme',h.dataset.theme)}catch(e){}};pied.append(b)}
</script></body>"""

ICONES = {
    "/import": "M12 16V4M7 9l5-5 5 5M4 20h16", "/documents": "M6 3h9l4 4v14H6zM15 3v4h4", "/notes": "M3 6h18v12H3zM3 7l9 7 9-7",
    "/rediger": "M4 20h4L20 8l-4-4L4 16z", "/nouveau-service": "M12 5v14M5 12h14", "/comptes": "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 4-6 8-6s8 2 8 6",
    "/supprimer": "M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13", "/sauvegarde": "M12 4v12M7 11l5 5 5-5M4 20h16", "/mot-de-passe": "M6 11h12v9H6zM8 11V8a4 4 0 0 1 8 0v3",
    "/sortir": "M10 4H5v16h5M14 8l4 4-4 4M18 12H9", "/portail": "M4 5h16v14H4zM8 9h8M8 13h8",
}


ancien_layout = cp.layout


def layout(titre, active, contenu, message="", erreur=False):
    u = getattr(cp.LOCAL, "u", None)
    if active in ("agents", "ecoles"):  # le code ouvre la fiche complète
        route = active[:-1]
        contenu = re.sub(r"<td><strong>(.*?)</strong></td>",
                         lambda m: f'<td><a class="row-link" href="/{route}?code={quote(unescape(m[1]))}">{m[1]}</a></td>', contenu)
    page = ancien_layout(titre, active, contenu, message, erreur)
    page = re.sub(r'<div class="defile">.*?</div>', "", page, count=1, flags=re.S)
    if u:
        liens = [("/mot-de-passe", "Mot de passe")]
        if u["role"] == "admin":
            liens.insert(0, ("/sauvegarde", "Sauvegarde"))
        page = page.replace("</nav>", "".join(f'<a href="{h}" class="nav-link"><span>{t}</span></a>' for h, t in liens) + "</nav>", 1)
    for href, trace in ICONES.items():
        page = page.replace(f'<a href="{href}" class="nav-link">', f'<a href="{href}" class="nav-link"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="{trace}"/></svg>')
    page = page.replace("<body>", ('<body>' if u else '<body class="connexion">') + '<a class="evitement" href="#contenu">Aller au contenu</a>', 1)
    page = page.replace('<main class="container">', '<main class="container" id="contenu">', 1)
    page = page.replace("</main>", f'<footer class="signature">{cp.SIGNATURE}</footer></main>', 1)
    return page.replace("</body>", AJOUTS)


cp.layout = mc.render_layout = layout
ancien_csv = mc.build_agents_csv


def csv_sur(etape=None, filtre_etape=""):
    """Neutralise les formules Excel cachées dans les saisies."""
    lignes = csv.reader(io.StringIO(ancien_csv(filtre_etape=filtre_etape).decode("utf-8-sig"), newline=""), delimiter=";")
    sortie = io.StringIO()
    w = csv.writer(sortie, delimiter=";")
    for l in lignes:
        w.writerow(["'" + v if v[:1] in ("=", "+", "-", "@") else v for v in l])
    return sortie.getvalue().encode("utf-8-sig")


mc.build_agents_csv = csv_sur


class Handler(cp.Handler):
    def end_headers(self):
        for k, v in (("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"),
                     ("Cache-Control", "no-store"), ("Strict-Transport-Security", "max-age=31536000")):
            self.send_header(k, v)
        super().end_headers()

    def do_HEAD(self):
        self.send_error(405)  # évite la lecture de fichiers du serveur

    def envoyer(self, data, type_, nom=None):
        self.send_response(200)
        self.send_header("Content-Type", type_)
        if nom:
            self.send_header("Content-Disposition", f'attachment; filename="{nom}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        chemin, u = url.path, self.session()
        p = {k: v[0] for k, v in parse_qs(url.query).items()}
        if chemin == "/sante":
            return self.envoyer(b"ok", "text/plain")
        if u and chemin == "/mot-de-passe":
            corps = cp.champ("ancien", "Mot de passe actuel", type_="password", extra="required") + cp.champ("mdp", "Nouveau mot de passe (12 caractères min.)", type_="password", extra="required minlength=12")
            return self.page("Mot de passe", cp.formulaire("/mot-de-passe", "Changer mon mot de passe", corps, "Changer le mot de passe"), p.get("msg", ""), p.get("err") == "1")
        if u and u["role"] == "admin" and chemin == "/sauvegarde":
            return self.sauvegarde(u)
        if u and chemin in ("/doc", "/agent", "/ecole", "/export/agents.csv"):  # traçabilité des accès
            with cp.db() as c:
                mc.log_action(c, u["login"], "Accès " + chemin[1:], p.get("id") or p.get("code", ""))
        super().do_GET()

    def do_POST(self):
        origine = self.headers.get("Origin")
        if origine and urlparse(origine).netloc != self.headers.get("Host"):
            return self.send_error(403)
        if urlparse(self.path).path != "/mot-de-passe":
            return super().do_POST()
        u = self.session()
        taille = int(self.headers.get("Content-Length") or 0)
        if not u or taille > 10_000:
            return self.send_error(403)
        f = {k: v[0] for k, v in parse_qs(self.rfile.read(taille).decode()).items()}
        with cp.db() as c:
            r = c.execute("SELECT * FROM comptes WHERE login=?", (u["login"],)).fetchone()
            if len(f.get("mdp", "")) < 12 or not hmac.compare_digest(r["hache"], cp.hacher(f.get("ancien", ""), r["sel"])):
                return self._redirect_with_msg("/mot-de-passe", "Mot de passe actuel incorrect ou nouveau trop court.", True)
            sel = secrets.token_bytes(16)
            c.execute("UPDATE comptes SET sel=?, hache=? WHERE login=?", (sel, cp.hacher(f["mdp"], sel), u["login"]))
        for k in [k for k, v in list(cp.SESSIONS.items()) if v["login"] == u["login"] and k != self.sid]:
            cp.SESSIONS.pop(k, None)
        self._redirect_with_msg("/mot-de-passe", "Mot de passe changé.")

    def sauvegarde(self, u):
        tampon = io.BytesIO()
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
            copie = Path(tmp) / "base.db"
            src, dst = sqlite3.connect(mc.DB_PATH), sqlite3.connect(copie)
            src.backup(dst)
            src.close()
            dst.close()
            z.write(copie, mc.DB_PATH.name)
            for dossier in (cp.DOCS, mc.PHOTOS_DIR):
                for p in dossier.rglob("*"):
                    if p.is_file():
                        z.write(p, f"{dossier.name}/{p.relative_to(dossier)}")
        with cp.db() as c:
            mc.log_action(c, u["login"], "Sauvegarde", "complète")
        self.envoyer(tampon.getvalue(), "application/zip", f"sauvegarde_{datetime.now():%Y%m%d}.zip")


if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    cp.init()
    mc.PHOTOS_DIR.mkdir(exist_ok=True)
    with cp.db() as c:
        login, mdp = os.environ.get("ADMIN_LOGIN"), os.environ.get("ADMIN_PASSWORD", "")
        if not c.execute("SELECT 1 FROM comptes").fetchone() and login:
            if len(mdp) < 12:
                raise SystemExit("ADMIN_PASSWORD : 12 caractères minimum.")
            sel = secrets.token_bytes(16)
            c.execute("INSERT INTO comptes VALUES(?,?,?,'admin','')", (login, sel, cp.hacher(mdp, sel)))
    port = int(os.environ.get("PORT") or mc.PORT)
    en_ligne = "PORT" in os.environ
    hote = os.environ.get("HOST") or "127.0.0.1"
    print(f"Plateforme : http://localhost:{port} (laissez cette fenêtre ouverte)")
    serveur = mc.ThreadingHTTPServer((hote, port), Handler)
    if not en_ligne:
        webbrowser.open(f"http://localhost:{port}")
    serveur.serve_forever()
