from pathlib import Path
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
import zipfile

root = Path(r'E:\ai_data_rag\ai_data_v2\askdb')
out = root / 'docs/Scio_Azure_VM_Setup_Guide.docx'
doc = Document()
sec = doc.sections[0]
sec.top_margin = sec.bottom_margin = Inches(.65)
sec.left_margin = sec.right_margin = Inches(.7)
normal = doc.styles['Normal']
normal.font.name = 'Arial'; normal.font.size = Pt(10)
normal.paragraph_format.space_after = Pt(5)
normal.paragraph_format.line_spacing = 1.05
for name in ('Title','Heading 1','Heading 2'):
    doc.styles[name].font.name = 'Arial'
    doc.styles[name].font.color.rgb = RGBColor.from_string('111827')
doc.styles['Title'].font.size = Pt(26)
doc.styles['Heading 1'].font.size = Pt(18)
doc.styles['Heading 2'].font.size = Pt(12)
foot = sec.footer.paragraphs[0]
foot.text = 'Scio  |  Azure VM setup  |  29 November 2026                         '
field = OxmlElement('w:fldSimple'); field.set(qn('w:instr'), 'PAGE'); foot._p.append(field)
foot.style.font.size = Pt(8)

def p(text): doc.add_paragraph(text)
def h(text): doc.add_heading(text, level=2)
def code(text):
    x = doc.add_paragraph()
    x.paragraph_format.space_before = Pt(3); x.paragraph_format.space_after = Pt(6)
    r = x.add_run(text.strip()); r.font.name = 'Consolas'; r.font.size = Pt(8.5)
    sh = OxmlElement('w:shd'); sh.set(qn('w:fill'), 'F1F5F9'); x._p.get_or_add_pPr().append(sh)
def page(title): doc.add_page_break(); doc.add_heading(title, level=1)

doc.add_heading('Scio Azure VM setup guide', 0)
p(r'Complete database migration and application setup for an Azure virtual machine. Prepared for Rahul on 29 November 2026, using the current AskDB repository. This guide does not modify the stable office installation.')
h('Recommended route')
p(r'Copy the complete AskDB repository, restore full PostgreSQL backups from the working office databases into NEW VM databases, install Python and frontend dependencies, validate locally on the VM, then ask IT to provide a controlled HTTPS application address.')
h('What is assumed')
p(r'Windows Server or Windows with PowerShell is the main command path, consistent with the current setup. Windows was confirmed by Rahul. A Linux translation is retained only as an optional appendix; do not run Windows commands unchanged on Linux. PostgreSQL is already installed. Docker is not required.')
h('Decide how people will connect')
p(r'Azure portal plus Bastion is an operator access route to the VM desktop or shell. It does not automatically publish Scio to application users. For a demo, an authorized reviewer can open localhost in the VM desktop. For multiple users, provide an IT-approved private HTTPS URL through VPN or corporate networking. Each person signs in to Scio with their own account.')
h('Checklist before starting')
for t in ['Confirm the VM OS, PostgreSQL major version, available disk space, admin rights and approved software/package sources.', 'Use the complete askdb folder including apps, packages, semantic/config assets, scripts and package-lock.json. Do not copy a virtual environment, node_modules or .next from the laptop.', r'Choose C:\Scio\askdb for code and C:\ScioTransfer for secured database transfers. Replace these paths consistently if IT selects others.', 'For an initial small demo, plan around 4 vCPU and 16 GB RAM plus sufficient data/build/backup disk space; this is a starting estimate, not a load-tested capacity guarantee.', 'Do not copy database backup files, .env secrets or private data into Git. Keep the old laptop application available until VM acceptance passes.']:
    p(r'• '+t)
h('Order of work')
p(r'1 Software and libraries → 2 Source backups → 3 VM roles and restore → 4 Data validation → 5 Configuration → 6 Start locally → 7 Controlled access → 8 Operations and acceptance.')

page('1 Install software and libraries')
p(r'Install an approved Python 3.12 x64 release, a currently supported patched Node.js LTS release such as 22 or 24, Git if cloning, and PostgreSQL command-line tools. The web project requires Node >=20.11, but use a supported LTS rather than an obsolete release. Do not reinstall PostgreSQL if the existing installation works.')
code(r'''python --version
node --version
npm.cmd --version
psql --version
pg_dump --version
pg_restore --version''')
p(r'If PostgreSQL commands are missing from PATH, add the installed version’s bin directory for this PowerShell session. Use YOUR actual version, not blindly 16:')
code(r'''$env:Path = "C:\Program Files\PostgreSQL\16\bin;" + $env:Path
cd C:\Scio\askdb
python -m venv apps\api\.venv
.\apps\api\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-vm.txt
python -m pip check''')
p(r'If activation is blocked by policy, do not weaken machine policy. Use the explicit interpreter instead; activation is optional when the executable path is supplied:')
code(r'''.\apps\api\.venv\Scripts\python.exe -m pip install -r requirements-vm.txt
.\apps\api\.venv\Scripts\python.exe -m pip check
npm.cmd ci
npm.cmd run typecheck''')
p(r'Run npm commands at the askdb root so npm workspaces install the web and shared types together. npm ci uses package-lock.json. Do not run npm audit fix --force blindly. Review any findings against the existing lockfile with IT. An approved npm registry may be needed; do not disable certificate checks.')
h('What the dependency package contains')
p(r'requirements-vm.txt installs the API runtime plus analytics extra from apps/api/pyproject.toml. It includes FastAPI, Uvicorn, Pydantic, SQLAlchemy, Psycopg, Alembic, authentication/security libraries, HTTP/YAML/SQL tooling, pandas and DuckDB. Transitive libraries are resolved by pip. Editable installation keeps repository-relative semantic assets available.')
p(r'requirements-vm-dev.txt adds existing test/development tools. requirements-vm-chroma.txt is OPTIONAL for later document work. Keep RAG off initially; the Chroma extra has a larger transitive footprint. The package does not bundle Python, Node, PostgreSQL, installers or all binary wheels. See section 8 for offline installation.')

page('2 Back up the complete working dataset')
p(r'Run this section on the WORKING OFFICE LAPTOP. Prefer a full PostgreSQL backup over repository CSVs: the live database may contain newer increments and schema changes. Select the correct source databases in pgAdmin first. Stop application writes and scheduled dataset loads while taking and validating both backups; separate database dumps are not one cross-database snapshot.')
code(r'''New-Item -ItemType Directory -Force C:\ScioTransfer
pg_dump -h localhost -p 5432 -U postgres -W -Fc `
  -d askdb_automotive -f C:\ScioTransfer\askdb_automotive.dump
if ($LASTEXITCODE -ne 0) { throw 'Automotive backup failed' }
pg_dump -h localhost -p 5432 -U postgres -W -Fc `
  -d askdb_app -f C:\ScioTransfer\askdb_app.dump
if ($LASTEXITCODE -ne 0) { throw 'Application backup failed' }
pg_restore --list C:\ScioTransfer\askdb_automotive.dump
Get-FileHash C:\ScioTransfer\askdb_automotive.dump -Algorithm SHA256
Get-FileHash C:\ScioTransfer\askdb_app.dump -Algorithm SHA256''')
p(r'Replace host, port and database names if your source differs. Passwords are prompted by -W, not embedded in the command. Use pg_dump whose major version is at least the source server version; restore with matching or newer compatible tools/server. Do not migrate a newer server dump into an older major version.')
h('Transfer and check')
p(r'Use an IT-approved secure transfer route to copy both .dump files and their recorded SHA256 hashes to C:\ScioTransfer on the VM. Bastion file transfer availability depends on its client/tier; otherwise use an approved storage or corporate transfer path. Re-run Get-FileHash on the VM and compare. A matching hash confirms transfer integrity, not data correctness.')
h('What the application database contains')
p(r'askdb_app includes accounts, password hashes, history, feedback, report records and settings. Treat its backup as sensitive. Restoring it preserves those records; it does not copy external RAG storage or image attachments. RAG is paused here. Review cloned LLM settings and any old load approvals; they may still point to laptop-specific providers or warehouse identity.')
h('If source database export is unavailable')
p(r'The repository has base CSVs under database/data_csv_files/india_auto and an incremental dataset folder. These are an alternative fresh demo load, not proof of the latest live state. Do not append or replay the increment onto a restored full database: it can overlap existing records. Section 4 gives the separate fresh-load route.')

page('3 Create VM roles and restore')
p(r'Run on the VM. These commands assume the target databases DO NOT exist. If they already exist or contain any data, stop and choose different names or obtain an approved backup/replace plan. Do not use --clean or drop a working database. The SQL below is for psql, not the pgAdmin Query Tool, because it includes psql password commands.')
code(r'''psql -h localhost -p 5432 -U postgres -W -d postgres''')
code(r'''SELECT rolname FROM pg_roles
WHERE rolname IN ('askdb_app','askdb_owner','askdb_reader');
-- Only create roles that are missing. Reuse roles only after reviewing privileges.
CREATE ROLE askdb_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE askdb_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE ROLE askdb_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
\password askdb_app
\password askdb_owner
\password askdb_reader
\q''')
p(r'Set different strong private passwords at each prompt. Do not run the legacy bootstrap script unchanged: it has local development password defaults. PostgreSQL roles are cluster objects and are not created by a normal per-database dump.')
code(r'''createdb -h localhost -U postgres -W -O askdb_app askdb_app
if ($LASTEXITCODE -ne 0) { throw 'App target creation failed; STOP' }
createdb -h localhost -U postgres -W -O askdb_owner askdb_automotive
if ($LASTEXITCODE -ne 0) { throw 'Analytics target creation failed; STOP' }
pg_restore -h localhost -U postgres -W -d askdb_automotive `
  --no-owner --no-acl --role=askdb_owner --single-transaction `
  C:\ScioTransfer\askdb_automotive.dump
if ($LASTEXITCODE -ne 0) { throw 'Restore failed; inspect before continuing' }
pg_restore -h localhost -U postgres -W -d askdb_app `
  --no-owner --no-acl --role=askdb_app --single-transaction `
  C:\ScioTransfer\askdb_app.dump
if ($LASTEXITCODE -ne 0) { throw 'Application restore failed' }''')
p(r'Run grants below as postgres in psql connected to askdb_automotive. --no-acl intentionally omits source grants, so reapply the read-only role explicitly:')
code(r'''GRANT CONNECT ON DATABASE askdb_automotive TO askdb_reader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA automotive FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA automotive FROM PUBLIC, askdb_reader;
GRANT USAGE ON SCHEMA automotive TO askdb_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA automotive TO askdb_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE askdb_owner IN SCHEMA automotive
  GRANT SELECT ON TABLES TO askdb_reader;
ALTER ROLE askdb_reader SET default_transaction_read_only=on;''')
p(r'The API must use askdb_reader for analytics, never postgres or askdb_owner. Review inherited role memberships and function EXECUTE privileges before client use. Keep owner credentials confined to maintenance; they are not the runtime analytics connection.')

page('4 Validate data and apply migrations')
p(r'Run the same checks on source and VM, with writes still paused. Save the values privately and compare. A successful restore log is not a numerical acceptance test.')
code(r'''psql -h localhost -U askdb_reader -W -d askdb_automotive''')
code(r'''SELECT COUNT(*) AS rows, MIN(sales_date) AS first_date,
       MAX(sales_date) AS last_date, SUM(order_qty) AS units,
       SUM(total_sales) AS revenue
FROM automotive.fact_sales;
SELECT date_trunc('month',sales_date)::date AS month,
       COUNT(*) AS rows, SUM(order_qty) AS units,
       SUM(total_sales) AS revenue
FROM automotive.fact_sales GROUP BY 1 ORDER BY 1;
SELECT COUNT(*) FROM automotive.dim_carline;
SELECT COUNT(*) FROM automotive.dim_dealer;
SELECT COUNT(*) FROM automotive.fact_forecast_monthly;
SHOW transaction_read_only;
SELECT has_table_privilege(current_user,
 'automotive.fact_sales','INSERT,UPDATE,DELETE') AS can_modify;
\q''')
p(r'Expect matching source/target totals and monthly results, transaction_read_only=on and can_modify=false. Check actual owner and reader role memberships if this fails. Validate the current materialized view and any custom dimensions as well. Do not modify metric formulas to make totals match.')
h('Migrations after a full restore')
p(r'First configure VM .env as section 5 describes. Then run from C:\Scio\askdb. The restored version tables tell Alembic which changes were already applied; do not stamp head to hide unknown schema drift.')
code(r'''.\apps\api\.venv\Scripts\python.exe scripts/migrate.py app current
.\apps\api\.venv\Scripts\python.exe scripts/migrate.py automotive current
.\apps\api\.venv\Scripts\python.exe scripts/migrate.py app upgrade head
.\apps\api\.venv\Scripts\python.exe scripts/migrate.py automotive upgrade head''')
p(r'Keep the full restore backups before an upgrade. Migrations use the app owner URL and Automotive migration owner URL respectively. Do not migrate analytics using the reader. Existing restored users can log in with their existing passwords; do not blindly recreate them. For a fresh app DB only, use scripts/create_admin.py --email YOUR_EMAIL --name Rahul and supply a new login password at its hidden prompt.')
h('Alternative fresh CSV load only')
p(r'Only on a NEW empty Automotive target, create roles/databases, configure .env, run the Automotive migration, then load the base dataset explicitly:')
code(r'''.\apps\api\.venv\Scripts\python.exe scripts/load_india_auto_dataset.py `
  --data-dir database/data_csv_files/india_auto --stage base''')
p(r'Do not add --replace on an existing restored database. Newer increment packages require their own reviewed manifest/apply workflow. Base CSVs alone may not reproduce office updates. Insurance is outside the initial demo migration; repeat full backup/restore and its separate migrations only if needed later.')

page('5 Configure the VM application')
p(r'Copy .env.example to a NEW VM .env, then fill private values. Do not overwrite an existing VM .env without first reviewing/backing it up securely. Repository code and secrets should be readable only by the service identity and authorized operators.')
code(r'''cd C:\Scio\askdb
Copy-Item .env.example .env
.\apps\api\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"''')
p(r'Save the generated secret as JWT_SECRET_KEY on the new VM and keep it stable thereafter. Changing it invalidates access tokens. Existing account password hashes are independent of this secret. Fill approved gateway credentials and model ID; never place provider secrets in NEXT_PUBLIC variables.')
code('''APP_DATABASE_URL=postgresql+psycopg://APP_USER:PASS@DBHOST/askdb_app
AUTOMOTIVE_DATABASE_URL=postgresql+psycopg://READER:PASS@DBHOST/askdb_automotive
AUTOMOTIVE_MIGRATE_DATABASE_URL=postgresql+psycopg://OWNER:PASS@DBHOST/askdb_automotive
DEFAULT_INDUSTRY=automotive
LLM_BASE_URL=https://YOUR_APPROVED_GATEWAY/v1
LLM_API_KEY=YOUR_PRIVATE_KEY
LLM_DEFAULT_MODEL=YOUR_APPROVED_MODEL_ID
AUTH_BYPASS=false
CHAT_TYPED_EXECUTION_ENABLED=true
CHAT_DEPENDENT_ANALYSIS_ENABLED=true
CHAT_REQUEST_PREVIEW_ENABLED=false
ASK_ME_RAG_ENABLED=false
RAG_WORKER_IN_PROCESS=false
WEB_RETRIEVAL_ENABLED=false
SSL_VERIFY=true''')
p(r'In the URL examples, APP_USER means askdb_app, READER means askdb_reader, OWNER means askdb_owner, PASS is that role’s private password, and DBHOST is localhost on this VM. PostgreSQL’s default port is 5432. URL-encode special characters in database passwords. Remove unused Insurance placeholder URLs from the active file until configured; do not leave YOUR_* values as working credentials. API_HOST alone does not select Uvicorn binding; the launch command below explicitly binds loopback.')
h('Choose the right hosting profile')
p(r'Private VM desktop smoke test: ENVIRONMENT=development, COOKIE_SECURE=false, CORS_ALLOWED_ORIGINS=http://localhost:3000, TRUSTED_HOSTS=localhost,127.0.0.1. This preserves automatic previous-month reporting. Keep this profile private to the VM; it is not the public multi-user configuration.')
p(r'Shared HTTPS service: ENVIRONMENT=production, COOKIE_SECURE=true, CORS_ALLOWED_ORIGINS=https://YOUR_SCIO_HOST, TRUSTED_HOSTS=localhost,127.0.0.1,YOUR_SCIO_HOST. Keep AUTH_BYPASS=false. Production currently requires verified load evidence; the automatic unverified demo cutoff is coupled to development mode. Do not put production in development merely to bypass that policy. Confirm the strict load workflow before an executive demo on the shared profile.')
h('Frontend configuration')
p(r'Create apps/web/.env.local with the values below. Leave browser API base empty so requests stay same-origin. Build again after changing public variables. Audit apps/api/.env if present: it overrides root .env, while process variables override both.')
code('''NEXT_PUBLIC_API_BASE_URL=
API_REWRITE_TARGET=http://127.0.0.1:8000
NEXT_PUBLIC_APP_NAME=Scio
NEXT_PUBLIC_AUTH_BYPASS=false
NEXT_PUBLIC_ASK_ME_NEW_CHAT_UI_ENABLED=true
NEXT_PUBLIC_ASK_ME_ASKBI_ENABLED=true
NEXT_PUBLIC_ASK_ME_ANALYTICS_WORKSPACE_ENABLED=true''')

page('6 Start and check locally on the VM')
p(r'Use two terminals for the first smoke test. Services are covered next; these foreground terminals are not an unattended deployment. Always use the repository root as working directory for the backend and frontend environment paths.')
h('Terminal one backend')
code(r'''cd C:\Scio\askdb
.\apps\api\.venv\Scripts\python.exe -m uvicorn app.main:app `
  --host 127.0.0.1 --port 8000 --workers 1''')
p(r'Do not use --reload on the hosted service. An editable API install makes app.main importable while retaining repository assets. Keep one worker initially; do not multiply per-process pools, caches or model budgets without measuring the effect.')
h('Terminal two frontend')
code(r'''cd C:\Scio\askdb
npm.cmd run build
npm.cmd run start --workspace apps/web -- --hostname 127.0.0.1 --port 3000''')
p(r'Wait for a successful build before start. A production frontend build can still be used with a private development API profile during the local smoke test. Next.js and pip are separate runtimes; installing Python libraries does not install the web UI.')
h('Terminal three validation')
code(r'''Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
Test-NetConnection 127.0.0.1 -Port 3000''')
p(r'Open http://localhost:3000 on the VM desktop and log in. Review each readiness dependency rather than assuming a 200 response means the warehouse and LLM both work. Cloned Admin Center LLM settings may override the default model configuration; review the active model there.')
h('Functional smoke tests')
for t in ['Hello: personalized message without a table; it does not prove LLM connectivity.', 'How is revenue defined: approved glossary definition.', 'Total revenue and units sold in October 2026: both measures, correct SQL and source-matching values.', 'Split that by region, then Now September 2026: retain confirmed measures and filters.', 'Lowest revenue month in the last 12 months, then region/model contributors: correct selected period, baseline, reconciliation and cutoff/caveat for the selected hosting policy.', 'Create a revenue report for October 2026: same report identity and visible partial-panel notes if needed.', 'Regional account: cannot broaden its scope; history and ratings remain owner-scoped. Check both Classic and New layouts.']:
    p(r'• '+t)
p(r'As admin, open /api/v1/chat/runtime-status through the app/API origin. Expect executionMode=typed and dependentExecutorActive=true. periodPolicy is automatic_previous_month in development and verified_loads in production. providerConfigured only confirms settings, not a successful provider request.')

page('7 Provide controlled access and keep it running')
p(r'For VM operators: IT grants appropriate Azure VM/Bastion and VM-login permissions to named people. Avoid sharing the VM administrator login. Browser Bastion sessions are RDP/SSH access, not a normal Scio web link. Concurrent desktop sessions can have OS/licensing limits; do not use shared desktop sessions as the multi-user application architecture.')
h('Recommended application route')
p(r'User browser → approved private DNS name over HTTPS 443 → reverse proxy → Next.js on loopback 3000 → FastAPI on loopback 8000 → PostgreSQL on loopback 5432. Ordinary Scio users need network reachability and a Scio account, not VM administrator rights.')
p(r'Ask IT to supply private DNS, a trusted certificate, an approved reverse proxy such as Caddy or an existing gateway, and a corporate/VPN route. Restrict Azure NSG and Windows Firewall ingress to approved user networks on 443. Keep 3000, 8000 and 5432 closed externally; restrict RDP/SSH to the approved management path. Do not create an Any-source internet rule for this demo.')
h('Example Caddy configuration for IT review')
p(r'Use an approved Caddy binary and an IT-issued PEM certificate/key matching the DNS name. These paths are examples. Protect the private key and arrange certificate renewal. Disable automatic redirect listener if IT intends HTTPS-only ingress:')
code(r'''{
  auto_https disable_redirects
}
YOUR_SCIO_HOST {
  tls C:/ScioSecrets/scio-cert.pem C:/ScioSecrets/scio-key.pem
  reverse_proxy 127.0.0.1:3000
}''')
p(r'Set the shared HTTPS backend profile from section 5, rebuild the frontend and restart both processes. Verify sign-in, CSRF, cookies, SSE and long report responses through the real HTTPS URL. If another gateway is used, IT must preserve streaming and sufficient request timeouts; do not buffer away progress messages.')
h('Services must survive logout and reboot')
p(r'Have IT register two approved Windows services using an approved service wrapper, with these exact executables/arguments and a non-admin service identity. A third service runs the proxy. A plain sc.exe entry does not automatically turn a Python/Node console process into a Windows service.')
p(r'API executable: C:\Scio\askdb\apps\api\.venv\Scripts\python.exe. Arguments: -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1. Working directory: C:\Scio\askdb.')
p(r'Web executable: installed node.exe. Arguments: C:\Scio\askdb\node_modules\next\dist\bin\next start C:\Scio\askdb\apps\web --hostname 127.0.0.1 --port 3000. Working directory: C:\Scio\askdb\apps\web. Confirm the resolved next CLI path on the VM; npm may place it differently.')
p(r'Configure automatic startup, restart on failure, log rotation, protected secrets and required read/write folders. Confirm PostgreSQL is an automatic service. Log out and reboot the VM, then test the HTTPS URL from a second approved user device. Do not rely on terminals that close with the RDP session.')

page('8 Offline packages and Linux translation')
h('If the VM cannot reach package repositories')
p(r'Build a wheelhouse on an approved connected machine with the SAME OS, CPU architecture and Python minor version as the VM. A Windows Python environment is not portable to Linux. Run at the askdb root in a fresh environment:')
code(r'''python -m pip wheel -r requirements-vm.txt --wheel-dir C:\ScioTransfer\wheelhouse
python -m pip download setuptools wheel --dest C:\ScioTransfer\wheelhouse''')
p(r'Transfer the wheelhouse and complete repository securely. On the VM, use its fresh venv:')
code(r'''.\apps\api\.venv\Scripts\python.exe -m pip install --no-index `
  --find-links C:\ScioTransfer\wheelhouse setuptools wheel
.\apps\api\.venv\Scripts\python.exe -m pip install --no-index `
  --find-links C:\ScioTransfer\wheelhouse --no-build-isolation -r requirements-vm.txt
.\apps\api\.venv\Scripts\python.exe -m pip check''')
p(r'Confirm wheelhouse build succeeded for every dependency and includes build tools meeting pyproject minimums. If a dependency needs unavailable native tools, obtain an approved compatible wheel rather than copying site-packages. After validation, capture resolved versions with pip freeze --exclude-editable into a private deployment record; this template is not an exact cross-platform binary lock.')
p(r'For the web, npm ci still needs the approved npm registry or a prepopulated compatible npm cache. pip wheels do not cover Node modules. Do not copy Windows node_modules to Linux. Ask IT for approved package mirrors/proxy/CA configuration; keep TLS verification enabled.')
h('Ubuntu Linux translation if that is your VM OS')
p(r'Use an approved supported Node LTS and Python 3.11+ with venv support. Packages below are OS prerequisites, not a mandate to replace an existing PostgreSQL server. Use matching PostgreSQL client tools and keep their version compatibility with the source.')
code('''cd /opt/scio/askdb
python3 -m venv apps/api/.venv
source apps/api/.venv/bin/activate
python -m pip install -r requirements-vm.txt
python -m pip check
npm ci
npm run build
apps/api/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
# Separate terminal
npm run start --workspace apps/web -- --hostname 127.0.0.1 --port 3000''')
p(r'The SQL, pg_dump and pg_restore options are the same; replace Windows paths and PowerShell backticks with Linux paths and shell syntax. Use /opt/scio/askdb and a secured transfer directory. IT should create systemd units for API, web and proxy, setting a non-root User, WorkingDirectory, ExecStart, Restart=on-failure and startup enablement. Windows service wrappers and .exe paths do not apply.')

page('9 Acceptance rollback and support')
h('Ready to show users only after these pass')
for t in ['Source/target hashes, restore exit codes, table counts, date coverage and monthly sums match; app history and users are present if migrated.', 'API and web run after logout/reboot. Health, readiness, real warehouse access and an actual approved-provider analytics request succeed.', 'HTTPS sign-in works from a second allowed device; backend/database ports remain private. Each reviewer has a separate Scio account and least-privilege region assignment.', 'Both Chat layouts, View SQL, compound results, reporting-policy label, reports and response ratings work; verify actual answers against reviewed SQL.', 'Existing core safeguards remain: no authentication bypass, SELECT-only reader, strong secrets, certificate verification, approved endpoint/data disclosure policy and scoped report/history access.', 'Backup retention, encrypted storage, OS patches, logs, cost quotas, VM shutdown policy, service restart and certificate renewal have named owners. VM, disk, Bastion, network egress and model usage are not assumed free.']:
    p(r'• '+t)
h('When something fails')
p(r'pip error: check interpreter version, approved index, CA chain and platform wheel compatibility. npm build error: confirm root workspace install and lockfile; do not bypass failures with force upgrades. Login error: check app DB, stable JWT, HTTPS cookie flag, CSRF, hostname and CORS. Readiness DB error: check local PostgreSQL service, database names, passwords and reader grants. LLM error: check VM egress, DNS/approved gateway allowlist, corporate CA and active model configuration. Azure access error: check NSG, guest firewall, DNS, proxy, service bindings and user network route separately.')
h('Rollback')
p(r'Keep the old laptop demo and pre-migration backups until acceptance. Record the deployed Git commit, Python resolved versions and npm lockfile. Restore into a different new test database first to prove recoverability. For a failed code deployment, stop only the Scio services, restore the previously validated code/build and corresponding configuration, then verify migrations before restarting. Do not downgrade/drop a database blindly or overwrite the only backup.')
h('What this guide did not execute')
p(r'No live office export, VM restore, package download, Azure firewall change, public deployment or live provider test was performed here. The dependency entry points reference the inspected project manifest; their install must be validated on the actual VM. RAG/embedding setup, Outlook Entra registration, public multi-tenant hardening and automated daily ETL load verification are separate activities.')
h('Source references checked on 29 November 2026')
for url in ['https://www.postgresql.org/docs/16/app-pgdump.html', 'https://www.postgresql.org/docs/18/app-pgrestore.html', 'https://learn.microsoft.com/azure/bastion/bastion-overview', 'https://learn.microsoft.com/azure/bastion/bastion-nsg', 'https://nextjs.org/docs/app/guides/self-hosting', 'https://nodejs.org/en/download/', 'https://caddyserver.com/docs/caddyfile/directives/tls']:
    q=doc.add_paragraph(url); q.paragraph_format.space_after=Pt(2)
    for r in q.runs: r.font.size=Pt(8)

# Clear inherited theme borders and fonts before the final Word export.
for container in (doc.styles.element, doc._element):
    for border in container.xpath('.//w:pBdr'):
        border.getparent().remove(border)
for paragraph in list(doc.paragraphs) + list(sec.footer.paragraphs):
    for run in paragraph.runs:
        name = run.font.name or 'Arial'
        run.font.name = name
        fonts = run._r.get_or_add_rPr().rFonts
        for attr in ('asciiTheme','hAnsiTheme','eastAsiaTheme','cstheme'):
            fonts.attrib.pop(qn('w:' + attr), None)
        fonts.set(qn('w:ascii'), name)
        fonts.set(qn('w:hAnsi'), name)
doc.save(out)
readme = '''Scio VM dependency entry points\nRun at the root of the COMPLETE askdb checkout.\npython -m pip install -r requirements-vm.txt\nOptional checks: requirements-vm-dev.txt\nOptional document pilot: requirements-vm-chroma.txt\nSee the included Word guide. This ZIP contains dependency descriptors and guidance,\nnot the application source, database backups, secrets, installers or binary wheels.\nThe manifest is apps/api/pyproject.toml; npm uses the repository package-lock.json.\n'''
bundle = root / 'docs/Scio_Azure_VM_Setup_Package.zip'
with zipfile.ZipFile(bundle, 'w', zipfile.ZIP_DEFLATED) as z:
    for name in ['requirements-vm.txt','requirements-vm-dev.txt','requirements-vm-chroma.txt']:
        z.write(root/name, name)
    z.write(out, out.name)
    z.writestr('README.txt', readme)
print(out)
print(bundle)
