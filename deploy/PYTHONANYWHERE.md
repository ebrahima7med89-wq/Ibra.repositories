# Put Nursing Roster online on PythonAnywhere (free plan)

About 20 minutes. You end with `https://YOURNAME.pythonanywhere.com`.

> **Real staff data:** your workbook holds names and IDs of real employees. It is uploaded
> straight to PythonAnywhere (never to GitHub), the site runs over HTTPS only, and
> logins lock after 5 wrong passwords. Give every account a long, unique password, and
> only create accounts for people who need them.

## 1. Accounts (one time)
1. Sign up at **https://www.pythonanywhere.com** → *Pricing & signup* → **Create a Beginner account** (free).
   Your username becomes your web address.
2. On GitHub, create a token so PythonAnywhere can read your private repo:
   *GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token*
   - Repository access: **Only select repositories** → your roster repo
   - Permissions → Repository → **Contents: Read-only**
   - Copy the token (starts with `github_pat_`). You paste it once in step 2.

## 2. Get the code and install (Bash console)
PythonAnywhere → **Consoles → Bash**, then:

```bash
git clone https://github.com/OWNER/REPO.git nurse-roster
# Username: your GitHub username · Password: paste the token
cd nurse-roster
bash deploy/pythonanywhere_setup.sh
```
This installs everything (about 5 minutes, about 270 MB of the 512 MB free disk), creates a private
`.env` with a random secret key, prepares the database and prints the exact values for step 4.

## 3. Load your workbook and create your login
1. **Files** tab → open `nurse-roster` → **Upload a file** → choose the Excel workbook.
2. Back in the Bash console:

```bash
cd ~/nurse-roster
~/.virtualenvs/roster/bin/python manage.py import_workbook "YOUR FILE NAME.xlsx" --org "Your Hospital Name"
rm "YOUR FILE NAME.xlsx"        # the data is now in the database; don't leave the file lying around
~/.virtualenvs/roster/bin/python manage.py add_user director --role admin --superuser --name "Your Name"
```
`add_user` asks for the password privately (it is not shown or saved in history).

More logins, same command:
```bash
P=~/.virtualenvs/roster/bin/python
$P manage.py add_user don        --role don
$P manage.py add_user head1      --role head_nurse   --unit ER --employee 100001
$P manage.py add_user supervisor --role supervisor   --unit "Nursing Supervisor"
$P manage.py add_user charge1    --role charge_nurse --unit ER --employee 100002
$P manage.py add_user nurse1     --role staff        --unit ER --employee 100003
```
(Use real employee IDs from your HR list. Roles: `admin`, `don`, `supervisor`, `head_nurse`, `charge_nurse`, `staff`. `--employee` links the
login to the person's roster row so *My schedule* and requests work.) You can also do this later in the
app under *Setup → Users* and *Setup → Memberships*.

## 4. Web tab
1. **Web → Add a new web app → Next → Manual configuration → the Python version the script printed.**
2. *Virtualenv:* `/home/YOURNAME/.virtualenvs/roster`
3. *Source code:* `/home/YOURNAME/nurse-roster`
4. Click the **WSGI configuration file** link, delete everything in it, and paste the contents of
   `deploy/pythonanywhere_wsgi.py` (with `USERNAME` changed to your username). Save.
5. *Static files:* URL `/static/` → directory `/home/YOURNAME/nurse-roster/staticfiles`
6. *Security:* **Force HTTPS → Enabled**
7. Press the green **Reload** button and open `https://YOURNAME.pythonanywhere.com`.

## Updating later
When new code is pushed to GitHub:
```bash
cd ~/nurse-roster && bash deploy/update.sh
```

## Good to know (free plan)
- Every **3 months** PythonAnywhere asks you to click *"Run until 3 months from today"* on the Web tab, or the site pauses.
- Auto-schedule uses 2 solver threads here; big units (60+ staff) take up to 25 s and find a good, not always perfect, plan.
- The database is a single file (`db.sqlite3`). Back it up from the *Files* tab now and then.
- If something fails, the **error log** link on the Web tab shows why.
