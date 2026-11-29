#!/usr/bin/env bash
# Pull the latest code and apply it (run on PythonAnywhere, then click Reload in the Web tab).
set -euo pipefail
cd "$(dirname "$0")/.."
git pull
"$HOME/.virtualenvs/roster/bin/pip" install --no-cache-dir -r requirements.txt -q
"$HOME/.virtualenvs/roster/bin/python" manage.py migrate --noinput
"$HOME/.virtualenvs/roster/bin/python" manage.py collectstatic --noinput -v0
echo "Updated. Now click Reload on the Web tab (or: touch /var/www/${USER}_pythonanywhere_com_wsgi.py)."
touch "/var/www/${USER}_pythonanywhere_com_wsgi.py" 2>/dev/null && echo "Reloaded." || true
