"""Match authenticated worker submissions to daemon-confirmed WOW reward blocks."""
import hashlib
import http.client
import json
import os
import re
import selectors
from threading import Lock
import socket
import sqlite3
import time
from contextlib import closing
from functools import partial
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Thread

WOW_DAEMON_PORT = 34568

HASH = re.compile(r"[0-9a-fA-F]{64}\Z")
LOCAL_PORT = 34572
_prune_lock = Lock()
_last_prune = {}


def database():
    folder = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")/"megatron-xmr2"
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder/"wow-found-by.sqlite3", timeout=2)
    db.execute("CREATE TABLE IF NOT EXISTS evidence (kind TEXT, digest TEXT, worker TEXT, day INTEGER, PRIMARY KEY(kind,digest,worker)) WITHOUT ROWID")
    db.execute("CREATE INDEX IF NOT EXISTS evidence_day ON evidence(day)")
    db.execute("CREATE TABLE IF NOT EXISTS confirmed (hash TEXT PRIMARY KEY, worker TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS proofs (hash TEXT PRIMARY KEY, pow TEXT NOT NULL)")
    return db


def record(kind, digest, worker):
    if not isinstance(digest, str) or not HASH.fullmatch(digest):
        return
    day = int(time.time()//86400)
    with closing(database()) as db, db:
        with _prune_lock:
            location = db.execute("PRAGMA database_list").fetchone()[2]
            if _last_prune.get(location) != day:
                db.execute("DELETE FROM evidence WHERE day < ?", (day-30,))
                _last_prune[location] = day
        db.execute("INSERT OR IGNORE INTO evidence VALUES (?,?,?,?)",
                   (kind, digest.lower(), worker, day))


def found_by(block, fetch_pow=None):
    header = block.get("block_header") or {}
    identity = header.get("hash", "")
    if not isinstance(identity, str) or not HASH.fullmatch(identity) or header.get("orphan_status"):
        return "Unknown"
    try:
        blob = bytes.fromhex(block.get("blob", ""))
        fingerprint = hashlib.sha256(blob).hexdigest() if blob else ""
        with closing(database()) as db, db:
            proof = header.get("pow_hash") or ""
            if not proof and fetch_pow:
                cached = db.execute("SELECT pow FROM proofs WHERE hash=?", (identity,)).fetchone()
                if cached:
                    proof = cached[0]
                elif db.execute("SELECT 1 FROM evidence WHERE kind='pow' LIMIT 1").fetchone():
                    # A height can change on reorg. Resolve proof by canonical hash.
                    verified = fetch_pow(identity)
                    if verified.get("hash") == identity:
                        proof = verified.get("pow_hash") or ""
                    if HASH.fullmatch(proof):
                        db.execute("INSERT OR IGNORE INTO proofs VALUES (?,?)", (identity, proof.lower()))
            workers = {row[0] for row in db.execute(
                "SELECT worker FROM confirmed WHERE hash=? UNION SELECT worker FROM evidence "
                "WHERE (kind='pow' AND digest=?) OR (kind='blob' AND digest=?)",
                (identity, proof.lower(), fingerprint))}
            result = next(iter(workers)) if len(workers)==1 else "Unknown"
            if workers:
                db.execute("INSERT OR REPLACE INTO confirmed VALUES (?,?)",(identity,result))
            return result
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return "Unknown"


class Listener(ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, handler, port=0):
        super().__init__(("127.0.0.1", port), handler)
        self.thread = Thread(target=self.serve_forever, kwargs={"poll_interval":0.1}, daemon=True)
        self.thread.start()

    def close(self):
        self.shutdown()
        self.server_close()


class Stratum(BaseRequestHandler):
    """Forward unchanged frames. Keep only the PoW digest for authenticated submissions."""
    def __init__(self, *args, worker, token, upstream):
        self.worker, self.token, self.upstream = worker, token, upstream
        super().__init__(*args)

    def handle(self):
        authenticated = False
        pending = {}
        with socket.create_connection(("127.0.0.1",self.upstream),timeout=4) as peer, selectors.DefaultSelector() as events:
            peer.settimeout(None)
            events.register(self.request, selectors.EVENT_READ, peer)
            events.register(peer, selectors.EVENT_READ, self.request)
            buffers = {self.request: bytearray(), peer: bytearray()}
            while True:
                for key,_ in events.select():
                    chunk = key.fileobj.recv(65536)
                    if not chunk:
                        return
                    key.data.sendall(chunk)
                    buf = buffers[key.fileobj]
                    buf.extend(chunk)
                    if len(buf)>1048576:
                        return
                    while b"\n" in buf:
                        line, _, rest = buf.partition(b"\n")
                        buf[:] = rest
                        try:
                            msg = json.loads(line)
                            seq = msg.get("id")
                            if type(seq) is not int:
                                continue
                            if key.fileobj is peer:
                                request = pending.pop(seq,None)
                                if msg.get("error") or not request:
                                    continue
                                result = msg.get("result") or {}
                                if result.get("status") != "OK":
                                    continue
                                if request[0] == "login":
                                    authenticated = True
                                elif authenticated:
                                    record("pow",request[1],self.worker)
                            else:
                                params = msg.get("params") or {}
                                if msg.get("method")=="login":
                                    authenticated = False
                                    pending.clear()
                                    if params.get("login")==self.worker and params.get("pass")==self.token:
                                        pending[seq] = ("login",None)
                                elif authenticated and msg.get("method")=="submit":
                                    digest = params.get("result")
                                    if isinstance(digest,str) and HASH.fullmatch(digest):
                                        pending[seq] = ("submit",digest)
                                if len(pending)>4096:
                                    pending.clear()
                        except (ValueError, AttributeError, OSError, sqlite3.Error):
                            pass


def worker_listener(worker, token, upstream):
    return Listener(partial(Stratum,worker=worker,token=token,upstream=upstream))


class DaemonForwarder(BaseHTTPRequestHandler):
    """Local miner's daemon connection. Fingerprint submitted serialized block bytes."""
    def log_message(self, *args):
        pass

    def forward(self):
        routes = {"/getheight","/get_height","/getinfo","/get_info","/json_rpc"}
        if self.path not in routes:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length",0))
            if not 0 <= length <= 32*1024*1024:
                raise ValueError()
            body = self.rfile.read(length)
            blob = None
            if self.path=="/json_rpc":
                msg = json.loads(body)
                method = msg.get("method","").lower().replace("_","")
                if method not in {"getblocktemplate","submitblock","getinfo","getheight","getlastblockheader","getblockheaderbyheight"}:
                    self.send_error(403)
                    return
                if method=="submitblock":
                    blob = bytes.fromhex(msg["params"][0])
            with closing(http.client.HTTPConnection("127.0.0.1",WOW_DAEMON_PORT,timeout=15)) as conn:
                conn.request(self.command,self.path,body or None,{"Content-Type":"application/json"})
                response = conn.getresponse()
                data = response.read()
                self.send_response(response.status)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                if blob and response.status == 200:
                    try:
                        reply = json.loads(data)
                        if not reply.get("error") and (reply.get("result") or {}).get("status") == "OK":
                            record("blob",hashlib.sha256(blob).hexdigest(),"MEGATRON")
                    except (OSError, ValueError, AttributeError, sqlite3.Error):
                        pass
        except (OSError,ValueError,KeyError,IndexError,TypeError,http.client.HTTPException):
            self.send_error(502)

    do_GET = do_POST = forward
