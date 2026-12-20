# Deployment

## What runs where and why

| Part | Service | Plan | Why |
|---|---|---|---|
| Django web app, Celery worker and beat | Render web service | Free | Deploys straight from GitHub using `render.yaml`. The free plan has no background workers, so `scripts/start-web.sh` starts a small Celery worker (with beat) next to gunicorn. |
| Redis (Celery broker) | Render Key Value | Free | Same Render account, connected automatically by `render.yaml`. |
| PostgreSQL | Neon | Free | Render's free PostgreSQL is deleted after 30 days, which could fall before the evaluation. Neon's free plan does not expire and supports the `btree_gist` and `pg_trgm` extensions the app needs. |
| Uploaded posters | Supabase Storage (S3-compatible API) | Free (1 GB) | Render's disk is wiped on every deploy and restart. `django-storages` talks to Supabase through its S3 API; visitors load posters from the bucket's public URL. |

Limits of the free setup: the web service sleeps after about 15 minutes without
traffic, so the first request after a pause takes up to a minute. Celery sleeps
with it; seat holds still expire correctly because expiry is also checked on
every request.

## Steps

### 1. Database (Neon)

1. Sign in at https://console.neon.tech (GitHub sign-in is fine).
2. Click **New project**. Name: `bookmyseat`. Region: **AWS Asia Pacific (Singapore)**. Create.
3. On the project dashboard click **Connect**. Turn **Connection pooling off** (Django keeps its
   own connections and uses row locks). Copy the connection string. It looks like
   `postgresql://neondb_owner:...@ep-....ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
   This is `DATABASE_URL`.

### 2. Media bucket (Supabase Storage)

1. Sign in at https://supabase.com/dashboard (GitHub sign-in is fine).
2. Click **New project**. Name: `bookmyseat`. Database password: click **Generate a password**
   (the app does not use Supabase's database, but the form needs one). Region:
   **Southeast Asia (Singapore)**. Click **Create new project** and wait until it is ready.
3. Note the **project ref**: the part before `.supabase.co` in the Project URL shown under
   **Project Settings > Data API** (for example `abcdefghijklmnop`).
4. Left menu **Storage > New bucket**. Name: `media`. Turn **Public bucket** on. Leave the other
   options as they are. Click **Create**.
5. **Storage > Settings** (the S3 section, called **S3 Connection**). Make sure the S3 protocol
   is enabled, then copy the **Endpoint** and **Region** shown there.
6. In the same page, under **S3 Access Keys**, click **New access key**, give it the description
   `render`, and create it. Copy the **Access key ID** and **Secret access key** (the secret is
   shown only once).
7. Values you will paste into Render (replace `<ref>` with your project ref):
   - `AWS_STORAGE_BUCKET_NAME` = `media`
   - `AWS_S3_ENDPOINT_URL` = the Endpoint exactly as shown, e.g. `https://<ref>.storage.supabase.co/storage/v1/s3`
   - `AWS_S3_REGION_NAME` = the Region as shown, e.g. `ap-southeast-1`
   - `AWS_ACCESS_KEY_ID` = Access key ID, `AWS_SECRET_ACCESS_KEY` = Secret access key
   - `AWS_S3_CUSTOM_DOMAIN` = `<ref>.supabase.co/storage/v1/object/public/media`
     (no `https://`, no slash at the end)
   - `MEDIA_URL` = `https://<ref>.supabase.co/storage/v1/object/public/media/` (with the slash)

Supabase pauses free projects after a week without activity. Posters being viewed counts
as activity, but check the project is active before the evaluation and click **Restore**
in the dashboard if it is paused.

### 3. Web app (Render)

1. Sign in at https://dashboard.render.com with GitHub and allow access to the
   `djnago-bookmyshow-clone` repository.
2. Click **New > Blueprint**, pick the repository, branch `main`. Render reads `render.yaml`
   and shows a web service `bookmyseat` and a Key Value instance `bookmyseat-redis`.
3. Fill in the values it asks for:
   - `DATABASE_URL` from step 1, the seven `AWS_*` and `MEDIA_URL` values from step 2
   - `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` (test keys)
   - `RAZORPAY_WEBHOOK_SECRET`: a long random string you make up now (you will reuse it in step 4)
   - `DEMO_ADMIN_PASSWORD`, `DEMO_USER_PASSWORD`: new throwaway passwords for the demo accounts
     (these go in the report, so never reuse a real password)
   - `SITE_URL`: enter `https://bookmyseat.onrender.com` for now; fix it in step 5 if Render
     gives a different name
4. Click **Apply**. The first deploy installs packages, migrates and seeds demo data (a few minutes).

### 4. Razorpay webhook

1. Razorpay Dashboard, **Test Mode** on. **Account & Settings > Webhooks > Add New Webhook**.
2. Webhook URL: `https://<your-render-name>.onrender.com/payments/webhook/razorpay/`
3. Secret: the same string as `RAZORPAY_WEBHOOK_SECRET` in Render. Also put it in your local `.env`.
4. Active events: `payment.captured`, `payment.failed`, `order.paid`, `refund.processed`. Save.

### 5. Check

1. Copy the service URL from the top of the Render page. If it is not
   `bookmyseat.onrender.com`, set `SITE_URL` to it under **Environment** and save (Render redeploys).
2. Open the URL in a private window: the home page must load without logging in.
3. Log in as `demo_user`, hold seats on an upcoming show and pay with Netbanking (any bank, then
   "Success" on Razorpay's test bank page).
   The booking page should show it as confirmed, and the Razorpay dashboard should show the
   webhook delivered with status 200.

### 6. Ticket emails (Gmail)

Until this is done the app uses the console email backend: ticket emails are only printed
in the Render logs, and everything else works.

1. On the Google account that will send the emails, turn on 2-Step Verification
   (https://myaccount.google.com/security).
2. Open https://myaccount.google.com/apppasswords, create an app password named
   `bookmyseat` and copy the 16-character code (spaces do not matter).
3. In Render, under **Environment**, add:
   - `EMAIL_BACKEND` = `django.core.mail.backends.smtp.EmailBackend`
   - `EMAIL_HOST` = `smtp.gmail.com`, `EMAIL_PORT` = `587`, `EMAIL_USE_TLS` = `True`
   - `EMAIL_HOST_USER` = the Gmail address
   - `EMAIL_HOST_PASSWORD` = the app password
   - `DEFAULT_FROM_EMAIL` = `BookMySeat <the same Gmail address>` (Gmail rewrites any
     other sender)
4. Save, wait for the redeploy, book a ticket and check the inbox of the account you booked
   with. In the Django admin, **Tickets** shows each email's status, attempts and last
   error, and the "Resend ticket email" action sends one again.

The QR code on each ticket opens `SITE_URL/tickets/verify/...`, so `SITE_URL` must be the
real public URL before tickets are issued. Tickets already generated keep the old link;
delete their Ticket rows in the admin to have them rebuilt on the next download.

## Environment variables

| Name | Required | Notes |
|---|---|---|
| `DJANGO_SECRET_KEY` | yes | generated by Render |
| `DJANGO_DEBUG` | yes | `False` in production |
| `DATABASE_URL` | yes | PostgreSQL only |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | yes | set from the Key Value instance |
| `SITE_URL` | yes | full public URL, used in emails and links |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | yes | test mode |
| `DEMO_ADMIN_PASSWORD`, `DEMO_USER_PASSWORD` | yes | throwaway demo passwords |
| `AWS_STORAGE_BUCKET_NAME`, `AWS_S3_ENDPOINT_URL`, `AWS_S3_REGION_NAME`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_CUSTOM_DOMAIN`, `MEDIA_URL` | yes on Render | Supabase Storage; without a bucket, uploads only live until the next restart |
| `SEED_ON_START` | no | `true` runs the idempotent `seed_demo` on every start |
| `SEED_BOOKINGS_COUNT` | no | e.g. `20000`: on the first start, generates that many past bookings in inactive "Loadtest Cinema" theaters so the admin dashboard has data; later starts skip it |
| `RUN_CELERY_IN_WEB` | no | `false` when Celery runs as its own service |
| `BOOKING_CANCEL_CUTOFF_HOURS` | no | default 2 |
| `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | for real emails | see step 6; without them emails go to the log |
