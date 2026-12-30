import os, sqlite3, secrets
from datetime import date
from functools import wraps
from xml.sax.saxutils import escape
from flask import Flask, g, request, session, redirect, url_for, render_template, flash, abort, send_file
from markupsafe import Markup
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "db.sqlite")
PDF = os.path.join(BASE, "interview_details.pdf")
app = Flask(__name__)
app.secret_key = secrets.token_hex(32)

def q(sql, *a):
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    with con:
        rows = con.execute(sql, a).fetchall()
    con.close()
    return rows

def init_db():
    q("""CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE,
        password TEXT, role TEXT, headline TEXT DEFAULT '', skills TEXT DEFAULT '', about TEXT DEFAULT '')""")
    q("""CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, employer_id INTEGER, title TEXT,
        location TEXT, salary TEXT, skills TEXT, description TEXT, status TEXT DEFAULT 'Open')""")
    q("""CREATE TABLE IF NOT EXISTS apps(id INTEGER PRIMARY KEY, job_id INTEGER, user_id INTEGER,
        status TEXT DEFAULT 'Applied', idate TEXT, itime TEXT, venue TEXT, UNIQUE(job_id,user_id))""")
    if q("SELECT 1 FROM users"):
        return
    pw = generate_password_hash("demo123")
    for u in [("TechNova", "hr@technova.com", "employer", "Software company", ""),
              ("GreenLeaf Labs", "jobs@greenleaf.com", "employer", "Data analytics firm", ""),
              ("Asha Patil", "asha@mail.com", "seeker", "BCA graduate", "Python, Flask, SQL"),
              ("Rahul Desai", "rahul@mail.com", "seeker", "Frontend developer", "HTML, CSS, JavaScript")]:
        q("INSERT INTO users(name,email,password,role,headline,skills) VALUES(?,?,?,?,?,?)",
          u[0], u[1], pw, u[2], u[3], u[4])
    for j in [(1, "Python Developer", "Pune", "5 LPA", "Python, Flask"),
              (1, "UI Designer", "Bengaluru", "4.5 LPA", "Figma, CSS"),
              (2, "Data Analyst", "Belagavi", "4 LPA", "SQL, Excel"),
              (2, "Web Intern", "Remote", "15k per month", "HTML, JavaScript")]:
        q("INSERT INTO jobs(employer_id,title,location,salary,skills,description) VALUES(?,?,?,?,?,?)",
          *j, "Join our team and work on live projects.")
    q("INSERT INTO apps(job_id,user_id) VALUES(1,3)")
    q("INSERT INTO apps(job_id,user_id,status) VALUES(4,4,'Rejected')")

@app.before_request
def load_user():
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400)
    rows = q("SELECT * FROM users WHERE id=?", session.get("uid"))
    g.user = rows[0] if rows else None

@app.context_processor
def helpers():
    return {"csrf": lambda: Markup(f'<input type="hidden" name="csrf" value="{session["csrf"]}">'),
            "today": date.today().isoformat()}

def need(role=None):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **k):
            if not g.user:
                return redirect(url_for("login"))
            if role and g.user["role"] != role:
                abort(403)
            return f(*a, **k)
        return wrapper
    return deco

@app.route("/")
def home():
    stats = q("""SELECT (SELECT COUNT(*) FROM jobs WHERE status='Open') jobs,
        (SELECT COUNT(*) FROM users WHERE role='employer') employers,
        (SELECT COUNT(*) FROM users WHERE role='seeker') seekers""")[0]
    return render_template("home.html", s=stats)

@app.route("/register", methods=["GET", "POST"])
def register():
    f = request.form
    if request.method == "POST":
        if f["role"] not in ("employer", "seeker") or len(f["password"]) < 6:
            flash("Choose a user type and a password of at least 6 characters.")
        else:
            try:
                q("INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)", f["name"].strip(),
                  f["email"].strip().lower(), generate_password_hash(f["password"]), f["role"])
                flash("Account created. Please log in.")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("That email is already registered.")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = q("SELECT * FROM users WHERE email=?", request.form["email"].strip().lower())
        if u and check_password_hash(u[0]["password"], request.form["password"]):
            session.clear()
            session["uid"] = u[0]["id"]
            return redirect(url_for("dashboard"))
        flash("Wrong email or password.")
    return render_template("login.html")

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))

@app.route("/profile", methods=["GET", "POST"])
@need()
def profile():
    if request.method == "POST":
        f = request.form
        q("UPDATE users SET name=?,headline=?,skills=?,about=? WHERE id=?",
          f["name"], f["headline"], f.get("skills", ""), f["about"], g.user["id"])
        flash("Profile saved.")
        return redirect(url_for("profile"))
    return render_template("profile.html")

@app.route("/add", methods=["GET", "POST"])
@need("employer")
def add():
    jid = request.args.get("id", type=int)
    job = None
    if jid:
        rows = q("SELECT * FROM jobs WHERE id=? AND employer_id=?", jid, g.user["id"])
        if not rows:
            abort(404)
        job = rows[0]
    if request.method == "POST":
        vals = [request.form[k] for k in ("title", "location", "salary", "skills", "description", "status")]
        if job:
            q("UPDATE jobs SET title=?,location=?,salary=?,skills=?,description=?,status=? WHERE id=?", *vals, jid)
        else:
            q("INSERT INTO jobs(title,location,salary,skills,description,status,employer_id) VALUES(?,?,?,?,?,?,?)",
              *vals, g.user["id"])
        flash("Job saved.")
        return redirect(url_for("dashboard"))
    return render_template("add.html", job=job)

@app.route("/view")
def view():
    term = f"%{request.args.get('q', '')}%"
    jobs = q("""SELECT j.*, u.name company FROM jobs j JOIN users u ON u.id=j.employer_id
        WHERE j.title||j.location||j.skills||u.name LIKE ? ORDER BY j.status DESC, j.id DESC""", term)
    applied = {r["job_id"] for r in q("SELECT job_id FROM apps WHERE user_id=?", session.get("uid"))}
    return render_template("view.html", jobs=jobs, applied=applied)

@app.post("/apply/<int:jid>")
@need("seeker")
def apply(jid):
    if not q("SELECT 1 FROM jobs WHERE id=? AND status='Open'", jid):
        abort(404)
    q("INSERT OR IGNORE INTO apps(job_id,user_id) VALUES(?,?)", jid, g.user["id"])
    flash("Application sent.")
    return redirect(url_for("dashboard"))

@app.route("/dashboard")
@need()
def dashboard():
    col = "j.employer_id" if g.user["role"] == "employer" else "a.user_id"
    apps = q(f"""SELECT a.*, j.title, c.name company, s.name candidate, s.email, s.skills
        FROM apps a JOIN jobs j ON j.id=a.job_id JOIN users c ON c.id=j.employer_id
        JOIN users s ON s.id=a.user_id WHERE {col}=? ORDER BY a.id DESC""", g.user["id"])
    jobs = q("SELECT * FROM jobs WHERE employer_id=?", g.user["id"])
    status, per_job = {}, {}
    for a in apps:
        status[a["status"]] = status.get(a["status"], 0) + 1
        per_job[a["title"]] = per_job.get(a["title"], 0) + 1
    return render_template("dashboard.html", apps=apps, jobs=jobs, status=status, per_job=per_job)

def get_app(aid):
    rows = q("""SELECT a.*, j.title, j.employer_id, c.name company, s.name candidate
        FROM apps a JOIN jobs j ON j.id=a.job_id JOIN users c ON c.id=j.employer_id
        JOIN users s ON s.id=a.user_id WHERE a.id=?""", aid)
    if not rows or g.user["id"] not in (rows[0]["employer_id"], rows[0]["user_id"]):
        abort(404)
    return rows[0]

def make_pdf(a):
    st = getSampleStyleSheet()
    lines = [f"Date: {date.today():%d %B %Y}", f"Dear {a['candidate']},",
             f"Congratulations. You have been selected for an interview for the position of {a['title']} at {a['company']}.",
             f"Interview date: {a['idate']}", f"Time: {a['itime']}", f"Venue or meeting link: {a['venue']}",
             "Please bring your resume and a photo ID.", "Regards,", f"HR Team, {a['company']}"]
    story = [Paragraph("Interview Call Letter", st["Title"])]
    for line in lines:
        story += [Paragraph(escape(line), st["BodyText"]), Spacer(1, 10)]
    SimpleDocTemplate(PDF).build(story)

@app.post("/decide/<int:aid>")
@need("employer")
def decide(aid):
    get_app(aid)
    f = request.form
    if f["action"] == "reject":
        q("UPDATE apps SET status='Rejected' WHERE id=?", aid)
    elif f["idate"] >= date.today().isoformat() and f["itime"] and f["venue"].strip():
        q("UPDATE apps SET status='Selected',idate=?,itime=?,venue=? WHERE id=?",
          f["idate"], f["itime"], f["venue"], aid)
        make_pdf(get_app(aid))
        flash("Candidate selected and letter generated.")
    else:
        flash("Enter a future date, a time and a venue.")
    return redirect(url_for("dashboard"))

@app.route("/letter/<int:aid>")
@need()
def letter(aid):
    a = get_app(aid)
    if a["status"] != "Selected":
        abort(404)
    make_pdf(a)
    return send_file(PDF, as_attachment=True)

init_db()
if __name__ == "__main__":
    app.run(debug=True)