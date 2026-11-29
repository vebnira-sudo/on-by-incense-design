# ON BY INCENSE DESIGN

The website uses HTML, CSS, vanilla JavaScript, FastAPI, PostgreSQL, SQLAlchemy, Psycopg 3, and Alembic. The same FastAPI server serves the customer pages, private admin pages, uploaded images, and APIs. Existing private JSON files can be copied into PostgreSQL with the reviewed, non-destructive import script below.

## Start the website

To prepare the environment automatically on Windows, double-click `start-server.bat`. It creates the virtual environment if needed, installs the listed packages, and starts the website. Keep the terminal window open while the site is running, then open the printed `http://127.0.0.1:8000` address. Do not open `index.html` directly or use Live Server: the API requests must go to the Python server.

To start it manually from the project folder, run:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn server:app --reload
```

Then open <http://127.0.0.1:8000>. The admin page is <http://127.0.0.1:8000/admin.html>.

## PostgreSQL setup and existing data import

Create a local PostgreSQL database, copy `.env.example` to `.env` in the project root, and replace the example username and password with your PostgreSQL login. The sample URL already points at the `furniture_business` database on local port 5432:

```text
DATABASE_URL=postgresql+psycopg://YOUR_POSTGRES_USER:YOUR_POSTGRES_PASSWORD@localhost:5432/furniture_business
```

Use URL encoding for reserved characters in credentials (`@` becomes `%40`, for example). The server and Alembic load the project-root `.env` regardless of the terminal's current folder. Environment variables already set by the operating system take precedence. `.env` is ignored by Git; never commit it or paste its credentials into source control.

Apply the schema migration explicitly before starting the app:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

If this project already has local `json/` store data, back up `json/` and `images/` outside the project before importing. Stop the running app, review the count-only dry run, then copy the data with one transaction:

```powershell
.\.venv\Scripts\python.exe scripts\migrate_legacy_json.py
.\.venv\Scripts\python.exe scripts\migrate_legacy_json.py --apply
```

The importer never changes source files, refuses to merge into non-empty business tables, and records hashes so an unchanged import cannot run twice. If a source file changed after import, it stops for a reviewed merge instead of guessing. The app does not run migrations or imports automatically. Production startup checks PostgreSQL and the supported Alembic revision.

If Windows says it cannot find Python, install Python 3.12 or newer and enable **Add Python to PATH**. If you have already created this project's virtual environment, use:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn server:app --reload
```

## First-time admin setup

1. Start the server and leave its window open.
2. Open <http://127.0.0.1:8000/admin.html>. The first visit shows **Create Admin Password**.
3. Choose a strong Admin password and a different strong master recovery password. Each must have at least 12 characters, with upper and lower case letters, a number, and a symbol.
4. Copy the one-time backup code shown after setup and keep it somewhere private. It is not saved in plain text and cannot be shown again.
5. The dashboard opens after setup. Future visits use the password-only login. If the Admin password is forgotten, choose **Forgot your password?** and use the master recovery password to set a new one. While signed in, the **Change Password** page also has a recovery option.

Local first-time setup does not need a code. If you are setting up through a remote reverse proxy, use `/admin-setup.html` and the one-time code printed in the server window. The one-time backup code is a fallback and is replaced after use. Admin and master recovery passwords are stored as server-side hashes.

## Where the store keeps data

With `DATABASE_URL` configured, PostgreSQL stores products, categories, customers, quotations and price snapshots, leads, follow-ups, online orders, business settings, admin credentials, and hashed admin sessions. Alembic migrations create the schema; the server never drops or resets tables. Old JSON files are import sources only and the importer leaves them unchanged.

The showroom visit management feature has been retired. Existing `showroom_visits` and `showroom_visit_products` tables are kept unchanged as historical data. The active app has no visit screens or API routes; the one-time legacy importer only checks these tables to avoid importing over existing records.

Image bytes remain under `images/products/` for product photos and `images/homepage/hero/` for the single active homepage hero. PostgreSQL stores the active hero path and other image references. Hero uploads use unique filenames; the previous hero file is removed only after the replacement is saved. Existing legacy photos elsewhere in `images/` are left untouched. Production object storage has not been configured yet.

If `DATABASE_URL` is missing, the server refuses to start. The legacy JSON compatibility mode is available only when a developer explicitly sets `LEGACY_JSON_MODE=true` for isolated local fixtures. It is not used automatically and must not hold live business records. If a configured PostgreSQL server is unreachable, the app reports the database error; it never switches to JSON storage.

Use the **Choose file** controls in the admin page. Supported images are JPG, PNG, and WebP, up to 15 MB each. Uploaded image names are generated by the server. Deleting a product never deletes its photos.

Checkout saves a pending order request with server-calculated prices and discounts, then opens WhatsApp so the customer can send it to the showroom. Contact messages are saved as enquiries and also open WhatsApp. The WhatsApp number is editable in **Store Details**.

## Deploy on Railway

The customer pages, admin page, images, and `/api/` endpoints run together in one FastAPI service. `Dockerfile` starts the app in production without `--reload`. Configure managed PostgreSQL and set `DATABASE_URL`; mount a persistent volume at `/data` for uploaded image files. The paths can be changed with `STORAGE_DIR` and `IMAGE_DIR`. The public HTTPS domain must be confirmed and set as `PUBLIC_SITE_URL`; production startup stops if it is missing or invalid. FastAPI generates `robots.txt` and `sitemap.xml` from that origin.

### 1. Keep private data out of GitHub

`json/`, `.env`, local backups, temporary files, and tests are excluded from Git and the Docker build. Only `seed_data/products.json`, `seed_data/settings.json`, and `seed_data/discounts.json` are included as safe starting store data. `orders.json`, `enquiries.json`, and `admin.json` are never copied into the Docker image.

Before pushing, check that the private files are ignored:

```powershell
git check-ignore json/admin.json json/orders.json json/enquiries.json .env
```

If any private file was already committed to GitHub, `.gitignore` alone does not remove it from Git history. Remove it from the repository and its history, rotate affected passwords, and handle any exposed customer data before deploying.

### 2. Create the Railway service and volume

1. Push this project to a GitHub repository and create a Railway project from that repository. Keep the repository private if you do not want public product photos or shop settings exposed as source files.
2. Use the repository root as the service root. Railway detects the `Dockerfile` and builds the single service.
3. Add a managed PostgreSQL database and set the service's `DATABASE_URL` to its private connection URL. In the service's **Volumes** section, create and attach a volume with mount path **`/data`** for image uploads. Railway sets `RAILWAY_VOLUME_MOUNT_PATH` automatically.
4. In the service's **Variables** section, add:

   | Variable | Value |
   | --- | --- |
   | `APP_ENV` | `production` |
   | `PUBLIC_SITE_URL` | Confirmed public HTTPS origin, with no trailing path (for example, `https://your-domain.example`). Required so crawler links never point to localhost. |
   | `DATABASE_URL` | Private connection URL for the managed PostgreSQL database. |
   | `STORAGE_DIR` | `/data` |
   | `SESSION_SECRET` | A random secret with at least 32 characters; generate one as shown below. |
   | `INITIAL_ADMIN_PASSWORD` | A new strong owner password, 12+ characters with upper/lowercase, a number, and a symbol. |
   | `INITIAL_MASTER_PASSWORD` | A different strong recovery password with the same requirements. |

   Do not use `admin123`. Do not put real values in `.env.example`, `Dockerfile`, or GitHub. Generate the session secret on your computer with:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   Set the generated value directly in Railway's Variables screen. Keep `SESSION_SECRET` for every deployment. After the first successful deployment, remove `INITIAL_ADMIN_PASSWORD` and `INITIAL_MASTER_PASSWORD` from Railway Variables; the saved password hashes on the volume will keep working, and later deploys will not reset the account.

   You can leave `IMAGE_DIR` unset; it defaults to `/data/images`. Set it only if you intentionally want another image path within the mounted volume.

### Reset an already initialized Railway admin

If an existing production admin password is not working, update `INITIAL_ADMIN_PASSWORD` and `INITIAL_MASTER_PASSWORD` in Railway Variables, then temporarily set `RESET_ADMIN_FROM_ENV=true` and redeploy. The server validates both values, stores new password hashes in PostgreSQL, and clears active sessions. It does not change products, orders, enquiries, images, discounts, or store settings. Passwords and hashes are never written to logs.

The reset marker is stored in PostgreSQL so leaving the flag on cannot reapply those values after the owner changes passwords. After confirming the new Admin and master recovery passwords work, set `RESET_ADMIN_FROM_ENV=false`, remove both `INITIAL_*_PASSWORD` variables, and redeploy. This clears the one-time reset marker without changing the saved credentials. To trigger another reset later, first deploy once with the flag false, then set new values and turn it true.

### 3. Set startup and health check

The Dockerfile uses this production command, with Railway's `PORT` expanded at runtime:

```sh
uvicorn server:app --host 0.0.0.0 --port $PORT
```

The `:app` is required because `server.py` defines the FastAPI object as `app`. In Railway service settings, set the health check path to **`/api/health`**, then deploy. Apply `alembic upgrade head` before deployment. The app refuses production startup if the volume, PostgreSQL connection, supported migration, session secret, or first admin passwords are missing. Admin passwords are hashed before saving; production session cookies are `HttpOnly`, `SameSite=Strict`, and `Secure`.

Leave Railway's dashboard **Start Command** override blank so the Dockerfile command runs. If you choose to override it, use `/bin/sh -c "exec uvicorn server:app --host 0.0.0.0 --port $PORT"` so the container shell expands `PORT`. Set the restart policy to **On Failure** and keep one replica while uploaded images use the single mounted volume.

### 4. Preserve existing store data

Original files in `images/` are copied into `/data/images/` only when the matching destination image does not exist. Existing volume data and admin-uploaded images are never overwritten. Product image URLs remain `/images/...`, so uploaded photos keep stable public URLs across deploys.

Import existing business data using `scripts/migrate_legacy_json.py` after backing up the JSON and image folders and applying the Alembic migration. Run the script from a trusted machine with access to the PostgreSQL URL. Do not upload private JSON files to GitHub or replace an already-used database; the importer will refuse a non-empty destination.

### 5. Verify the live service

After Railway reports the deployment healthy, open the configured public domain and check `/api/health`, the home page, Shop, a product page, cart quote, contact form, and WhatsApp checkout. Checkout records an order request and opens WhatsApp; this application does not process card or online payments. Then log in to `/admin.html`, add a test product/photo, change a setting, and confirm both remain after a redeploy. Remove test records and photos before opening the shop to customers.

Railway's volume is persistent, but it is not a substitute for backups. Configure PostgreSQL backups and volume backups for `/data/images/`, and keep periodic copies in a separate secure location. A mounted volume prevents ordinary deployments from replacing saved images; it does not protect against deletion, a full disk, or account loss.

## Backups and local deployment

The pre-backend website JSON was copied to `tmp/pre-fastapi-backup-20261112/data/` before migration. Older Supabase and Cloudflare materials remain in `tmp/legacy-backend-archive/`; they have not been deleted or modified.

For local development, configure the project-root `.env` and use PostgreSQL. Tests opt into the legacy JSON compatibility mode with temporary data folders; the application itself requires `DATABASE_URL` unless `LEGACY_JSON_MODE=true` is explicitly selected. Back up JSON import sources and `images/` outside the website's public files. Do not host the site on a static-only service: product edits, file uploads, orders, enquiries, and secure admin access require the FastAPI process to remain running with writable image storage.

### Backup and restore

Back up PostgreSQL and the image directory together so product image references still point to saved files. Use a PostgreSQL password file or your provider's secure connection method; do not put passwords directly in shell commands. In PowerShell, fill in the host, username, and database name from your private connection settings:

```powershell
New-Item -ItemType Directory -Force .\backups | Out-Null
pg_dump --host <host> --username <user> --dbname <database> --format=custom --no-owner --file .\backups\store.dump
robocopy .\images .\backups\images /E /COPY:DAT /R:2 /W:2
```

To check a database backup, list its contents with `pg_restore --list .\backups\store.dump`. For a restore, stop the app and restore into a newly created, empty database and a separate image folder first:

```powershell
createdb --host <host> --username <user> restore_check
pg_restore --host <host> --username <user> --dbname restore_check --no-owner --exit-on-error .\backups\store.dump
robocopy .\backups\images .\restore-check-images /E /COPY:DAT /R:2 /W:2
```

Review the restored records and images before changing `DATABASE_URL` or `IMAGE_DIR` to point the app at the restored copies. Keep the original database and image folder until that check is complete. Do not restore over the active database as a test.

## Checks

```powershell
npm run check:js
npm run test:cart
python -m unittest discover -s tests
```

The legacy storefront tests use temporary JSON and image folders. Business API tests use an isolated temporary SQLite database; they do not connect to the shop's PostgreSQL database or modify client records.
