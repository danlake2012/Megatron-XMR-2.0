#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export MEGATRON_XMR2_ROOT="$PWD"
if [[ ! -x ".venv/bin/python" ]]; then
  echo 'Create the virtual environment with python3 -m venv .venv and install requirements first.' >&2
  exit 1
fi
.venv/bin/python - <<'PY'
import os
import pathlib
import shutil
import subprocess

root=pathlib.Path(os.environ['MEGATRON_XMR2_ROOT'])
home=pathlib.Path.home()

def q(s):
    return '"' + str(s).replace('\\','\\\\').replace('"','\\"').replace('$','\\$').replace('`','\\`').replace('%','%%') + '"'

entry=(
    '[Desktop Entry]\n'
    'Version=1.0\nType=Application\n'
    'Name=Megatron XMR 2.0\n'
    'Comment=Futuristic Monero farm command center\n'
    'Exec='+q(root/'.venv/bin/python')+' '+q(root/'app.py')+'\n'
    'Path='+str(root)+'\n'
    'Icon='+str(root/'assets/monero.svg')+'\n'
    'Terminal=false\nCategories=Utility;System;\n'
)
apps=home/'.local/share/applications'
apps.mkdir(parents=True,exist_ok=True)
shortcut=apps/'megatron-xmr-2.desktop'
shortcut.write_text(entry)
shortcut.chmod(0o755)
desktop=home/'Desktop'
if shutil.which('xdg-user-dir'):
    found=subprocess.run(['xdg-user-dir','DESKTOP'],capture_output=True,text=True)
    if found.returncode==0 and found.stdout.strip():
        desktop=pathlib.Path(found.stdout.strip())
if desktop.exists() and desktop.is_dir():
    target=desktop/shortcut.name
    target.write_text(entry)
    target.chmod(0o755)
    print('Desktop icon installed:',target)
else:
    print('Desktop folder does not exist; application-menu shortcut installed.')
print('Application-menu icon installed:',shortcut)
PY
