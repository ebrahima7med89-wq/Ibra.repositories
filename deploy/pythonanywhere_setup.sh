#!/usr/bin/env bash
# One-time (and repeatable) setup on PythonAnywhere. Run from the project folder:
#   bash deploy/pythonanywhere_setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="$(pwd)"
VENV="$HOME/.virtualenvs/roster"

PY=""
for v in python3.13 python3.12 python3.11 python3.10; do
  if command -v "$v" >/dev/null 2>&1; then PY="$v"; break; fi
done
[ -n "$PY" ] || { echo "Python 3.10+ not found"; exit 1; }
echo "Using $PY"

if [ ! -d "$VENV" ]; then
  "$PY" -m venv "$VENV"
fi
"$VENV/bin/pip" install --no-cache-dir --upgrade pip >/dev/null
echo "Installing packages (takes a few minutes)…"
"$VENV/bin/pip" install --no-cache-dir -r requirements.txt

if [ ! -f .env ]; then
  SECRET=$("$VENV/bin/python" -c "import secrets; print(secrets.token_urlsafe(50))")
  cat > .env <<ENV
DEBUG=false
SECRET_KEY=$SECRET
ALLOWED_HOSTS=$USER.pythonanywhere.com
CSRF_TRUSTED_ORIGINS=https://$USER.pythonanywhere.com
SCHEDULER_WORKERS=2
SCHEDULER_TIME_LIMIT=25
TIME_ZONE=Africa/Cairo
ENV
  chmod 600 .env
  echo "Created .env (keep it private)"
fi

"$VENV/bin/python" manage.py migrate --noinput
"$VENV/bin/python" manage.py collectstatic --noinput -v0
"$VENV/bin/python" manage.py check --deploy --fail-level ERROR

PYV=$("$VENV/bin/python" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
cat <<MSG

==================================================================
Setup done. Now, in the PythonAnywhere "Web" tab:
  1. Add a new web app → Manual configuration → Python $PYV
  2. Virtualenv:     $VENV
  3. Source code:    $PROJECT
  4. WSGI file: replace its contents with deploy/pythonanywhere_wsgi.py
     (change USERNAME to $USER)
  5. Static files:   URL /static/   →   $PROJECT/staticfiles
  6. Security: turn ON "Force HTTPS"
  7. Click Reload, then open https://$USER.pythonanywhere.com
==================================================================
MSG
