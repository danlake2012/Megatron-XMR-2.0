"""Wallet-confirmed block alarms. Never infer a mined block from network height."""
import hashlib
import json
import os
import subprocess
from pathlib import Path


def check_rewards(wallet_config):
    """Read inbound block rewards from an authenticated local wallet RPC."""
    address=wallet_config.get("address","")
    username=wallet_config.get("username","")
    password=wallet_config.get("password","")
    if not all((address,username,password)):
        return None, "CONFIGURE WALLET RPC FOR BLOCK ALARM"
    def rpc(method,params):
        body=json.dumps({"jsonrpc":"2.0","id":"0","method":method,"params":params})
        # Credentials supplied through stdin rather than process arguments.
        auth='user = "'+username.replace('\\','\\\\').replace('"','\\"')+':'+password.replace('\\','\\\\').replace('"','\\"')+'"\n'
        cmd=["curl","--config","-","--digest","--noproxy","*","--silent","--show-error",
             "--max-time","8","--header","Content-Type: application/json",
             "--data",body,"http://127.0.0.1:18083/json_rpc"]
        result=subprocess.run(cmd,input=auth,capture_output=True,text=True,timeout=11)
        if result.returncode:
            raise RuntimeError("Wallet RPC unavailable")
        data=json.loads(result.stdout)
        if data.get("error"):
            raise RuntimeError("Wallet RPC returned an error")
        return data["result"]
    try:
        if rpc("get_address",{"account_index":0}).get("address")!=address:
            return None,"WALLET ADDRESS MISMATCH"
        transfers=rpc("get_transfers",{"in":True,"account_index":0})
        rewards=[{"txid":t["txid"],"amount":t.get("amount",0),"height":t.get("height",0)}
                 for t in transfers.get("in",[]) if t.get("type")=="block" and t.get("txid") and t.get("height",0)>0]
        return rewards,"WALLET MONITOR ACTIVE"
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.TimeoutExpired):
        return None,"WALLET RPC UNAVAILABLE"


def new_block_rewards(rewards,address):
    """Persist observed rewards. First successful scan sets baseline, not an alarm."""
    folder=Path.home()/".local/share/megatron-xmr2"
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/("seen-blocks-"+hashlib.sha256(address.encode()).hexdigest()[:24]+".json")
    current={str(t["txid"]) for t in rewards}
    if path.exists():
        previous=set(json.loads(path.read_text()))
        new=current-previous
    else:
        previous=set()
        new=set()
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(current|previous)))
    tmp.chmod(0o600)
    os.replace(tmp,path)
    return [t for t in rewards if str(t["txid"]) in new]
