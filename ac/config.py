import os
from . import util

def load(path=None):
    cands = [path, os.environ.get("AC_CONFIG"),
             os.path.join(os.getcwd(), "config.json"),
             os.path.join(util.state_dir(), "config.json")]
    for c in cands:
        if not c:
            continue
        cfg = util.read_json(util.expand(c))
        if cfg:
            cfg["_path"] = util.expand(c)
            cfg.setdefault("api_base", "https://api.agentmail.to/v0")
            cfg.setdefault("inboxes", [])
            return cfg
    raise FileNotFoundError("no config.json (repo dir, AC_CONFIG, or $AC_STATE_DIR/config.json)")
