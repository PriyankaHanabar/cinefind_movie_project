import os, pickle, random, sqlite3
import numpy as np
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "db.sqlite")
PKL = os.path.join(BASE, "model.pkl")
LABELS = ["Lower visit frequency", "Medium visit frequency", "Higher visit frequency"]

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def sample():
    random.seed(42)
    groups = [(30, 2, 500), (45, 6, 1200), (60, 12, 2500)]
    return [(f"Sample Patient {i+1}", a + random.randint(-10, 10), v + random.randint(-2, 2),
             c + random.randint(-200, 200)) for i in range(90) for a, v, c in [groups[i % 3]]]

def init():
    con = db()
    new = not con.execute("SELECT 1 FROM sqlite_master WHERE name='patients'").fetchone()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT);
    CREATE TABLE IF NOT EXISTS patients(id INTEGER PRIMARY KEY, name TEXT, age INTEGER,
      visits INTEGER, cost REAL, cluster INTEGER);
    """)
    if new:
        con.executemany("INSERT INTO patients(name,age,visits,cost) VALUES(?,?,?,?)", sample())
    train(con)
    con.commit()
    con.close()

def train(con):
    rows = con.execute("SELECT id,age,visits,cost FROM patients").fetchall()
    X = np.array([[r["age"], r["visits"], r["cost"]] for r in rows])
    fit = X if len(rows) and len(np.unique(X, axis=0)) >= 3 else np.array([s[1:] for s in sample()])
    scaler = StandardScaler().fit(fit)
    km = KMeans(n_clusters=3, n_init=10, random_state=42).fit(scaler.transform(fit))
    order = scaler.inverse_transform(km.cluster_centers_)[:, 1].argsort()
    rank = {int(old): new for new, old in enumerate(order)}
    with open(PKL, "wb") as f:
        pickle.dump({"scaler": scaler, "kmeans": km, "rank": rank}, f)
    if rows:
        for r, c in zip(rows, km.predict(scaler.transform(X))):
            con.execute("UPDATE patients SET cluster=? WHERE id=?", (rank[int(c)], r["id"]))

def elbow():
    with open(PKL, "rb") as f:
        scaler = pickle.load(f)["scaler"]
    con = db()
    X = np.array([tuple(r) for r in con.execute("SELECT age,visits,cost FROM patients")])
    con.close()
    if not len(X):
        return []
    Z = scaler.transform(X)
    top = min(8, len(np.unique(X, axis=0)))
    return [float(KMeans(n_clusters=k, n_init=10, random_state=42).fit(Z).inertia_)
            for k in range(1, top + 1)]

if __name__ == "__main__":
    init()
    print("Model trained.")