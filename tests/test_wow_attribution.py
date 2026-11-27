import json
import os
import socket
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler
from socketserver import StreamRequestHandler
from unittest.mock import patch
from urllib.request import Request, urlopen

from megatron_xmr2 import wow_attribution as a, wownero_wallet as wallet


class FakePool(StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            msg = json.loads(line)
            reply = {"id":msg["id"],"result":{"status":"OK"}}
            if msg["params"].get("result")=="ee"*32:
                reply={"id":msg["id"],"error":{"message":"rejected"}}
            self.wfile.write(json.dumps(reply).encode()+b"\n")


class FakeDaemon(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length",0)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"result":{"status":"OK"}}')


class AttributionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=tmp.name))
        self.block = {"blob":"1234","block_header":{"hash":"ab"*32,"pow_hash":"bc"*32}}

    def listener(self, server):
        self.addCleanup(server.close)
        return server.server_address

    def test_worker_submission_survives_reconnect_and_matches_only_exact_proof(self):
        upstream = self.listener(a.Listener(FakePool))
        relay = self.listener(a.worker_listener("OPTIMUS","token",upstream[1]))
        with socket.create_connection(relay) as sock, sock.makefile("rb") as stream:
            def send(method, **params):
                line = json.dumps(dict(id=1,method=method,params=params)).encode()+b"\n"
                sock.sendall(line[:7])
                sock.sendall(line[7:])
                self.assertEqual(json.loads(stream.readline())["id"],1)
            send("login",login="OTHER",**{"pass":"token"})
            send("submit",result="bc"*32)
            self.assertEqual(a.found_by(self.block),"Unknown")
            send("login",login="OPTIMUS",**{"pass":"token"})
            send("submit",result="bd"*32)
            send("submit",result="ee"*32)
            send("keepalived")
            self.assertEqual(a.found_by(dict(self.block,block_header={"hash":"cf"*32,"pow_hash":"ee"*32})),"Unknown")
            self.assertEqual(a.found_by(self.block),"Unknown")
            send("submit",result="bc"*32)
            send("keepalived")
        self.assertEqual(a.found_by(self.block),"OPTIMUS")
        a.record("pow","bc"*32,"DELL 5400")
        self.assertEqual(a.found_by(self.block),"Unknown")

    def test_local_submitted_blob_requires_exact_confirmed_content(self):
        upstream = self.listener(a.Listener(FakeDaemon))
        self.enterContext(patch.object(a,"WOW_DAEMON_PORT",upstream[1]))
        relay = self.listener(a.Listener(a.DaemonForwarder))
        url = f"http://127.0.0.1:{relay[1]}/json_rpc"
        with urlopen(Request(url,data=b'{"method":"submitblock","params":["1234"]}')) as response:
            self.assertEqual(response.status,200)
        self.assertEqual(a.found_by(dict(self.block,blob="1235")),"Unknown")
        self.assertEqual(a.found_by(self.block),"MEGATRON")
        orphan=dict(self.block["block_header"],orphan_status=True)
        self.assertEqual(a.found_by(dict(self.block,block_header=orphan)),"Unknown")

    def test_wallet_history_and_alert_require_confirmed_miner_transaction(self):
        session = SimpleNamespace(url="http://unused",opener=None)
        self.enterContext(patch.object(wallet,"wallet_connection",
                                      return_value=nullcontext((session,"test-wallet"))))
        rows = []
        def wallet_rpc(url, method, params, opener, **kwargs):
            return {"get_balance":{"balance":0},"refresh":{},"get_transfers":{"in":rows}}[method]
        self.enterContext(patch.object(wallet,"rpc",side_effect=wallet_rpc))
        def daemon(url, message):
            if message["method"]=="get_block_header_by_hash":
                return {"result":{"block_header":self.block["block_header"]}}
            return {"result":dict(self.block, miner_tx_hash="reward")}
        self.enterContext(patch("megatron_xmr2.zephyr.request",side_effect=daemon))
        self.enterContext(patch("pathlib.Path.home",return_value=Path(os.environ["XDG_DATA_HOME"])))
        unlock=("wallet", "unused", None)
        self.assertFalse(wallet.mining_wallet_summary(unlock,0)["alerts"])
        a.record("pow","bc"*32,"DELL 5420")
        rows.extend([{"txid":tx,"height":100,"timestamp":1,"amount":10} for tx in ("ordinary","reward")])
        summary=wallet.mining_wallet_summary(unlock,0)
        self.assertEqual(summary["history"],[{"height":100,"timestamp":1,"found_by":"DELL 5420"}])
        self.assertEqual([r["found_by"] for r in summary["alerts"]],["DELL 5420"])
        self.assertFalse(wallet.mining_wallet_summary(unlock,0)["alerts"])
