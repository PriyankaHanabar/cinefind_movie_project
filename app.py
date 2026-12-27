import os, re, secrets
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
import model

DEFAULT_USER = "admin"
DEFAULT_PASSWORD = os.environ.get("DEFAULT_PASSWORD", "admin123")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
model.init()

con = model.db()
if not con.execute("SELECT 1 FROM users").fetchone():
    con.execute("INSERT INTO users(username,password) VALUES(?,?)",
                (DEFAULT_USER, generate_password_hash(DEFAULT_PASSWORD)))
    con.commit()
con.close()

def q(sql, args=()):
    return g.db.execute(sql, args).fetchall()

def valid(u, p):
    return re.fullmatch(r"\w{3,30}", u) and len(p) >= 8 and p != DEFAULT_PASSWORD

RULE = "Username: 3-30 letters or numbers. Password: 8+ characters, not the default."

@app.before_request
def guard():
    g.db = model.db()
    g.user = next(iter(q("SELECT * FROM users WHERE id=?", (session.get("uid"),))), None)
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400)
    if not g.user and request.endpoint not in ("home", "about", "login", "register", "static"):
        return redirect(url_for("login"))
    if g.user and session.get("change") and request.endpoint not in ("profile", "logout", "static"):
        return redirect(url_for("profile"))

@app.teardown_request
def close(_):
    g.db.close()

@app.context_processor
def common():
    return {"labels": model.LABELS}

def stats():
    return q("""SELECT cluster, COUNT(*) n, AVG(age) age, AVG(visits) visits, AVG(cost) cost
                FROM patients GROUP BY cluster ORDER BY cluster""")

@app.route("/")
def home():
    return render_template("index.html")

@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    code = os.environ.get("SIGNUP_CODE")
    if request.method == "POST":
        u, p = request.form["username"].strip(), request.form["password"]
        if code and request.form.get("code") != code:
            flash("Wrong signup code.")
        elif not valid(u, p):
            flash(RULE)
        elif q("SELECT 1 FROM users WHERE username=?", (u,)):
            flash("Username already taken.")
        else:
            q("INSERT INTO users(username,password) VALUES(?,?)", (u, generate_password_hash(p)))
            g.db.commit()
            flash("Account created. Log in.")
            return redirect(url_for("login"))
    return render_template("register.html", code=code)

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        p = request.form["password"]
        r = q("SELECT * FROM users WHERE username=?", (request.form["username"].strip(),))
        if r and check_password_hash(r[0]["password"], p):
            session.clear()
            session["uid"] = r[0]["id"]
            if p == DEFAULT_PASSWORD:
                session["change"] = True
                flash("Change the default password to continue.")
                return redirect(url_for("profile"))
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.")
    return render_template("login.html")

@app.route("/profile", methods=["GET", "POST"])
def profile():
    if request.method == "POST":
        f = request.form
        u, p = f["username"].strip(), f["password"]
        if not check_password_hash(g.user["password"], f["current"]):
            flash("Current password is wrong.")
        elif not valid(u, p):
            flash(RULE)
        elif q("SELECT 1 FROM users WHERE username=? AND id<>?", (u, g.user["id"])):
            flash("Username already taken.")
        else:
            q("UPDATE users SET username=?, password=? WHERE id=?",
              (u, generate_password_hash(p), g.user["id"]))
            g.db.commit()
            session.pop("change", None)
            flash("Profile updated.")
            return redirect(url_for("dashboard"))
    return render_template("profile.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))

@app.route("/dashboard")
def dashboard():
    s = stats()
    return render_template("dashboard.html", stats=s, total=sum(r["n"] for r in s))

@app.route("/patients")
def patients():
    s = request.args.get("q", "").strip()
    c = request.args.get("cluster", "")
    where, args = "name LIKE ?", [f"%{s}%"]
    if c in ("0", "1", "2"):
        where += " AND cluster=?"
        args.append(int(c))
    total = q(f"SELECT COUNT(*) FROM patients WHERE {where}", args)[0][0]
    pages = max(1, (total + 9) // 10)
    n = min(pages, max(1, request.args.get("page", 1, type=int)))
    rows = q(f"SELECT * FROM patients WHERE {where} ORDER BY id DESC LIMIT 10 OFFSET ?", args + [(n-1)*10])
    return render_template("view_patients.html", rows=rows, s=s, c=c, n=n, pages=pages)

@app.route("/add", methods=["GET", "POST"], endpoint="add")
@app.route("/edit/<int:pid>", methods=["GET", "POST"], endpoint="edit")
def save(pid=None):
    row = q("SELECT * FROM patients WHERE id=?", (pid,))
    if pid and not row:
        abort(404)
    if request.method == "POST":
        f = request.form
        try:
            d = (f["name"].strip(), int(f["age"]), int(f["visits"]), float(f["cost"]))
            if not (0 < len(d[0]) <= 80 and 0 <= d[1] <= 120 and 0 <= d[2] <= 365 and 0 <= d[3] <= 1e6):
                raise ValueError
        except ValueError:
            flash("Enter a name, age 0-120, visits 0-365 and a cost from 0 to 1,000,000.")
        else:
            if pid:
                q("UPDATE patients SET name=?,age=?,visits=?,cost=? WHERE id=?", d + (pid,))
            else:
                q("INSERT INTO patients(name,age,visits,cost) VALUES(?,?,?,?)", d)
            model.train(g.db)
            g.db.commit()
            flash("Saved and clusters updated.")
            return redirect(url_for("patients"))
    return render_template("edit_patient.html" if pid else "add_patient.html",
                           r=row[0] if row else {})

@app.route("/delete/<int:pid>", methods=["POST"])
def delete(pid):
    q("DELETE FROM patients WHERE id=?", (pid,))
    model.train(g.db)
    g.db.commit()
    flash("Patient deleted.")
    return redirect(url_for("patients"))

@app.route("/clustering")
def clustering():
    points = [dict(r) for r in q("SELECT name,visits x,cost y,cluster c FROM patients")]
    return render_template("clustering.html", points=points, elbow=model.elbow(), stats=stats())

@app.route("/chatbot", methods=["GET", "POST"])
def chatbot():
    ans = ""
    if request.method == "POST":
        t = request.form.get("question", "").lower()
        p = q("SELECT * FROM patients WHERE id=?", (request.form.get("pid"),))
        if "segmentation" in t:
            ans = "Grouping patients with similar age, visit frequency and consultation cost."
        elif "k-means" in t:
            ans = "An algorithm that assigns each record to the nearest of k centre points."
        elif "belong" in t:
            ans = (f"{p[0]['name']} is in Cluster {p[0]['cluster']}: {model.LABELS[p[0]['cluster']]}."
                   if p else "Select a patient first.")
        elif "represent" in t:
            ans = " | ".join(f"Cluster {r['cluster']}: {model.LABELS[r['cluster']]}, average "
                             f"{r['visits']:.1f} visits, cost {r['cost']:.0f}" for r in stats())
        elif "how many" in t:
            ans = f"{q('SELECT COUNT(*) FROM patients')[0][0]} patients are registered."
    return render_template("chatbot.html", ans=ans, people=q("SELECT id,name FROM patients ORDER BY name"))

if __name__ == "__main__":
    app.run()