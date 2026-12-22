# shared helpers: state dir, hashing, atomic json io, jsonl
import hashlib, json, os, tempfile

def expand(p):
    return os.path.expanduser(p)

def state_dir():
    d = expand(os.environ.get("AC_STATE_DIR") or "~/.routing/ac")
    os.makedirs(d, exist_ok=True)
    return d

def sha12(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:12]

def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default

def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)

def jsonl_append(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")

def jsonl_read(path):
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    except FileNotFoundError:
        pass
    return out
