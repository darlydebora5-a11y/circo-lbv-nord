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

cp.CSS = """
body{display:block!important}
.navbar{position:fixed!important;top:0;bottom:0;left:0;width:248px!important;height:100%!important;box-sizing:border-box;overflow:auto}
.navbar .nav-link{flex:none;background:none;color:#d5e6df;text-decoration:none}.navbar .nav-link.active{background:var(--jaune);color:var(--vert-fonce)}
.container{margin:0 0 0 248px!important;width:auto!important}
.cmd{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:24px}.cmd input{flex:1;width:auto;min-width:180px;margin:0}
.f{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:22px;margin-bottom:22px}
.f h2,.f .large{grid-column:1/-1;margin:0}.f input[type=checkbox]{width:auto}
.f .btn,.cmd .btn{background:var(--vert);color:#fff}
.liste{background:var(--surface);margin-bottom:22px}.liste td{overflow-wrap:anywhere}
.filtre{max-width:320px;margin:0 0 8px}
.note{background:var(--surface);max-width:760px;padding:28px 34px;margin-bottom:18px;border-left:6px double var(--accent);font:12pt/1.5 "Times New Roman",serif}
.note .tete{text-align:center;font-weight:700}.note p{white-space:pre-wrap;text-align:justify}
.signature{margin-top:40px;font-size:.8rem;color:var(--muted)}
@media(max-width:900px){.navbar{position:static!important;width:100%!important;height:auto!important}.container{margin:0!important}}
"""

AJOUTS = """<script>document.querySelectorAll('input[name=utilisateur]').forEach(i=>{const l=i.closest('label');if(l)l.hidden=true});
document.querySelectorAll('table').forEach(t=>{const b=t.tBodies[0];if(!b||b.rows.length<8)return;const f=document.createElement('input');
f.className='filtre';f.placeholder='Filtrer cette liste';f.oninput=()=>[...b.rows].forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(f.value.toLowerCase()));
(t.closest('.table-wrap')||t).before(f)})</script></body>"""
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
