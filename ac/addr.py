"""
Address grammar: key@node identifies one session on one node.

The layers stay separate on purpose: agents and humans only ever exchange
key@node (identity - who should receive, who sent this), while the messaging
engine alone resolves node -> endpoint (location - tailnet peer, shared repo,
whatever the config says). A node vouches for every key@node inside it; the
node itself is vouched by the transport that carries it (e.g. tailscale
whois). Email addresses contain a dotted domain and are therefore never
session addresses: friend@y.com is mail, ares@box-l is a DM target.
"""
import re

_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}@[A-Za-z0-9][A-Za-z0-9_-]{0,31}")

def is_session_addr(s):
    return _SESSION.fullmatch(s or "") is not None

def parse(a):
    """(key, node); node None means local."""
    a = (a or "").strip()
    if is_session_addr(a):
        k, n = a.split("@", 1)
        return k, n
    return a, None

def local_part(a):
    return parse(a)[0]

def node_of(a):
    return parse(a)[1]

