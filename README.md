# Daily Aviation News Digest

Sends yourself (or anyone) a daily email digest of Indian + global aviation
news, pulled from free RSS feeds. Runs automatically every day for **$0**
using GitHub Actions.

## How it works

1. `aviation_news_digest.py` fetches a handful of RSS feeds (Economic Times,
   Livemint, Simple Flying, AeroTime, plus two Google News RSS searches that
   catch everything else) — no API key needed for any of this.
2. **Optionally**, if you set a `CURRENTS_API_KEY`, it also queries the
   [Currents API](https://currentsapi.services) (free tier: 1,000
   requests/day, no credit card). This one matters specifically because it's
   a genuinely separate news index — not just another Google News wrapper
   like most "free news API" options turn out to be — so it adds real
   coverage on top of the RSS layer instead of duplicating it.
3. It filters everything to the last 24 hours, removes duplicate headlines
   across *both* RSS and Currents results, and builds a clean HTML email.
4. It sends that email via Gmail SMTP.
5. A GitHub Actions workflow (`.github/workflows/daily_digest.yml`) runs the
   script automatically every morning — no server, no cron job on your own
   machine, no cost.

The Currents API step is fully optional — if `CURRENTS_API_KEY` isn't set,
the script just runs on RSS alone and logs nothing broken.

## Adding your boss and teammates

The App Password is only for the *sending* account — it's yours, set once,
nobody else touches it or needs one. To add someone to the digest, just add
their email to the `RECIPIENT_EMAIL` secret in GitHub as a comma-separated
list:

```
you@gmail.com, boss@company.com, teammate@company.com
```

They don't create an account, don't get a password, don't sign up for
anything — they just start receiving the email. All recipients are BCC'd on
the actual send, so nobody in the list can see anyone else's address.

When someone new wants in: **Settings → Secrets and variables → Actions →
RECIPIENT_EMAIL → Update**, add their email to the list, save. Next day's
digest includes them.

## One-time setup (15 minutes)

### 1. Create a Gmail App Password (free)
You cannot use your normal Gmail password for this — Google requires an
"app password" for scripts.
1. Turn on **2-Step Verification** on the Gmail account you want to send from:
   https://myaccount.google.com/security
2. Go to https://myaccount.google.com/apppasswords
3. Create a new app password (name it e.g. "aviation-digest"). Copy the
   16-character code — you'll paste it into GitHub in step 3.

### 2. (Optional) Get a free Currents API key for deeper coverage
1. Sign up at https://currentsapi.services (no credit card required).
2. Copy your API key from the dashboard.
3. Skip this if you're happy with RSS-only coverage — the script works
   fine either way.

### 3. Push this project to a new GitHub repo
```bash
cd aviation-digest
git init
git add .
git commit -m "Aviation news digest bot"
git branch -M main
git remote add origin https://github.com/<your-username>/aviation-digest.git
git push -u origin main
```
A **public** repo gives you unlimited free Actions minutes. A private repo
gets 2,000 free minutes/month — this job only uses ~1 minute/day, so either
works fine.

### 4. Add your secrets in GitHub
In your repo: **Settings → Secrets and variables → Actions → New repository
secret**. Add these:

| Secret name            | Value                                        | Required? |
|-------------------------|-----------------------------------------------|-----------|
| `SENDER_EMAIL`          | your Gmail address                            | Yes |
| `SENDER_APP_PASSWORD`   | the 16-character app password from step 1     | Yes |
| `RECIPIENT_EMAIL`       | comma-separated list of recipients            | Yes |
| `CURRENTS_API_KEY`      | your Currents API key from step 2             | No — omit for RSS-only |

### 5. Test it
Go to the **Actions** tab → **Daily Aviation News Digest** → **Run workflow**
(this uses the `workflow_dispatch` trigger, so you don't have to wait for
the schedule). Check your inbox — and check the workflow logs if anything
goes wrong, they print how many articles were found per feed.

That's it. From now on it runs automatically every day at 8:00 AM IST.

## Customizing

- **Change send time**: edit the cron line in `daily_digest.yml`
  (`cron: "30 2 * * *"` is in UTC — subtract 5:30 from your desired IST time).
- **Add/remove RSS sources**: edit the `SOURCES` dictionary at the top of
  `aviation_news_digest.py` — the `"rss"` list under each category accepts
  any valid RSS/Atom URL.
- **Change keywords**: the Google News RSS entries use a `q=` search query;
  the Currents API uses the `"query"` field in `SOURCES` (supports
  `AND`/`OR`/`NOT` and quoted phrases). Edit both if you want to keep them
  in sync.
- **Lookback window / article cap**: `LOOKBACK_HOURS` and
  `MAX_ARTICLES_PER_CATEGORY` at the top of the script.

## Notes for your internship writeup

This project demonstrates: RSS/XML parsing, deduplication logic, date/time
handling across feeds, HTML email generation, SMTP integration, environment-
variable-based secrets management, and CI/CD scheduling via GitHub Actions —
all without needing a hosted server or paid API, which is worth mentioning
as a deliberate cost/architecture decision if you're presenting this.
