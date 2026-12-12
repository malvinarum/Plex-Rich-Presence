"""Upload a file to VirusTotal, wait for the result and write a one-line summary to $GITHUB_OUTPUT.
Reads the key from VT_API_KEY. Never fails the build: VirusTotal is informational only."""
import hashlib, os, sys, time
import requests

path = sys.argv[1]
api = "https://www.virustotal.com/api/v3"
s = requests.Session()
s.headers["x-apikey"] = os.environ["VT_API_KEY"]
sha = hashlib.sha256(open(path, "rb").read()).hexdigest()

def get(url):
    for _ in range(8):
        r = s.get(url, timeout=60)
        if r.status_code != 429:
            return r
        time.sleep(20)
    return r

with open(path, "rb") as f:
    r = s.post(f"{api}/files", files={"file": (os.path.basename(path), f)}, timeout=300)
r.raise_for_status()
analysis = r.json()["data"]["id"]

for _ in range(40):                       # up to ~10 minutes
    time.sleep(15)
    if get(f"{api}/analyses/{analysis}").json()["data"]["attributes"]["status"] == "completed":
        break

attrs = get(f"{api}/files/{sha}").json()["data"]["attributes"]
stats, results = attrs["last_analysis_stats"], attrs["last_analysis_results"]
flagged = sorted(e for e, v in results.items() if v.get("category") in ("malicious", "suspicious"))
summary = (f"{len(flagged)}/{len(results)} engines flagged this build"
           + (f" ({', '.join(flagged)})" if flagged else "")
           + f" · [report](https://www.virustotal.com/gui/file/{sha})")
print(summary)
with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
    out.write(f"summary={summary}\n")
