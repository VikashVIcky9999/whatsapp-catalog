# Sahyadri Stays → WhatsApp catalog feed

Turns selected stay pages from sahyadristays.com into a Meta catalog feed
(`output/whatsapp_catalog.csv`) for the WhatsApp Business catalog.

| File | What it is |
|---|---|
| `urls.txt` | The stays to include, one page URL per line. `#` lines and blank lines are ignored. |
| `overrides.csv` | Hand fixes: `url,title,price,description,image_link`. A filled cell replaces the scraped value. |
| `build_catalog.py` | Run this. |
| `stay_parser.py` | Reads a stay page (name, prices, location, sections, images). |
| `aliases.py` | Makes the replacement name shown to customers (synonym list lives here). |
| `ids.csv` | Permanent item code per stay (`SS-0001`, …). Filled in automatically; don't renumber. |
| `output/whatsapp_catalog.csv` | The feed for Meta Commerce Manager. |
| `output/preview.md` | Every stay's title, price, image and full description, for checking before upload. |

## Setup (Windows, once)

Open PowerShell in this folder:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If `Activate.ps1` is blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then try again.

## Run

```powershell
.venv\Scripts\Activate.ps1      # once per PowerShell window
python build_catalog.py
```

It fetches each page with a 1.5 second pause between requests, then writes both files in `output/`.
Open `output/preview.md` in VS Code (Ctrl+Shift+V) to review.

### Warnings

The log prints a `WARNING` (also shown in `preview.md`) when a page has:

- no price, or a "Starting from" price that differs from the lowest package price (the feed always uses the **lowest package price**)
- no location
- no JPG/PNG image (Meta does not accept WebP; a `.webp` og:image is swapped for a `.jpeg/.jpg/.png` version if one exists)
- a fetch/parse failure. The stay keeps its row from the previous build, or is left out if there is none.

Fix warnings on the website, or with a line in `overrides.csv`.

## Add or remove stays

Edit `urls.txt` and run again. Only the URLs in that file go in the CSV. Removing a URL stops updates for that stay
but does not delete it from the WhatsApp catalog (see step 4 below).

```text
# Chikmagalur
https://sahyadristays.com/stays/resort/the-last-resort-chikmagalur
# https://sahyadristays.com/stays/homestay/some-stay   <- commented out = removed
```

`utm_...` parameters are removed from links automatically.

## Overrides

Add a row in `overrides.csv` for any stay, and fill only the cells you want to change:

```csv
url,title,price,description,image_link
https://sahyadristays.com/stays/resort/the-last-resort-chikmagalur,,1800,,
```

- `price`: a number (`1800`, `Rs. 1,800` and `1800 INR` all work).
- `description`: use `\n` for a line break, or Alt+Enter inside an Excel cell.
- If you edit in Excel, save as **CSV UTF-8**. Plain "CSV" loses emoji and ₹.
- URLs match even with or without `www.`, a trailing `/` or `utm_` parameters.

## Hiding the real stay name

Customers never see a stay's real name or page:

- **Item code:** each stay gets a permanent code (`SS-0001`, …) stored in `ids.csv`. New stays get the next number.
  Never edit or renumber codes: a new code creates a new catalog item, and the old one stays until deleted by hand.
- **Title:** the name's words are swapped for synonyms; the destination is kept.
  "The Last Resort - Chikmagalur" → "The Final Resort - Chikmagalur". Words with no synonym (proper names)
  get a generic word, e.g. "Doddamane Homestay" → "Wildwood Homestay". Add words to `SYNONYMS` in `aliases.py`.
- **Description:** every form of the real name (including misspellings of proper names) is replaced with the alias.
  If any trace may remain, the log shows a `real name may still show` warning.
- **Link:** every item links to https://sahyadristays.com.
- **Don't like an alias?** Put your own name in the `title` column of `overrides.csv`. The description then uses it too.

The repo is public, and `urls.txt` and `ids.csv` map each code to its stay page. Customers don't see the repo URL,
but anyone who finds it could look up a code.

## Description format

```text
📌 <Location>

<About, first 4 sentences>

*The prices mentioned are per person per night*

*Pricing:*

- Rs. 1,950 (Breakfast and Dinner)

*Inclusions:*
...
*Activities:*
...
*Places to visit:*
...
```

Sections that a page doesn't have are left out. Descriptions are capped at 9,000 characters.

---

## Publishing the feed: GitHub Pages + daily rebuild (free)

Meta's scheduled feed needs a public URL to download the CSV from. GitHub Pages hosts this repo's files for free,
and the included GitHub Action (`.github/workflows/build-catalog.yml`) rebuilds the CSV every day.

### 1. Put this folder on GitHub

1. Create a **public** repository on github.com, e.g. `whatsapp-catalog`. Pages is free for public repos; the CSV only contains
   information that is already on your website.
2. In PowerShell, in this folder:

   ```powershell
   git init
   git add .
   git commit -m "WhatsApp catalog feed"
   git branch -M main
   git remote add origin https://github.com/<your-username>/whatsapp-catalog.git
   git push -u origin main
   ```

   `.venv` is excluded by `.gitignore`. Commit `output/` too, so the feed is online right away.

### 2. Turn on GitHub Pages

Repo → **Settings → Pages** → Source: *Deploy from a branch* → Branch: `main`, folder `/ (root)` → Save.

After a minute, your feed is at:

```
https://<your-username>.github.io/whatsapp-catalog/output/whatsapp_catalog.csv
```

Open it in a browser to check.

### 3. Daily rebuild (GitHub Action)

The workflow runs:

- every day at 06:00 IST,
- whenever you push a change to `urls.txt`, `overrides.csv` or the code,
- on demand: repo → **Actions → Build WhatsApp catalog → Run workflow**.

It runs `build_catalog.py` and commits the new CSV and preview only if something changed. Pages then republishes it.
If it can't push, set repo → **Settings → Actions → General → Workflow permissions** to *Read and write*.

To add or remove stays, you can edit `urls.txt` directly on github.com (pencil icon) and commit. The Action rebuilds the feed.

> GitHub pauses scheduled workflows in a repo with no activity for 60 days and emails you first.
> Click *Enable workflow* on the Actions tab (or make any commit) to restart it.

### 4. Connect the feed in Meta Commerce Manager

1. Go to business.facebook.com/commerce → your catalog (or **Add catalog → Ecommerce/Online products**).
2. **Catalog → Data sources → Add items → Data feed**.
3. Choose **Scheduled feed** / *Use a URL*, and paste the GitHub Pages URL above.
4. Schedule: **Daily**, at a time after the rebuild, e.g. **07:00** (Asia/Kolkata).
5. Currency **INR**. Name the feed, e.g. "Sahyadri Stays website".
6. Upload, then check **Catalog → Items** and **Data sources → (your feed) → Issues**.

This feed uses an **Update schedule only** (no Replace schedule; check the feed's **Settings** tab), so Meta never
deletes items. A stay removed from `urls.txt` stays in the catalog with its last details but is no longer refreshed.
To really delete a stay, remove it from `urls.txt` **and** delete it in Commerce Manager → **Catalog → Items**.
(Adding a Replace schedule would instead delete every item that is not in the CSV.)

### 5. Show the catalog in WhatsApp

- **WhatsApp Business app:** your WhatsApp account must be linked to the same Meta Business account/Facebook Page.
  Then in Commerce Manager → **Settings → (catalog) → connect WhatsApp**, or in the app: **Business tools → Catalog**.
- **WhatsApp Business Platform (API):** WhatsApp Manager → **Account tools → Catalog** → choose this catalog.

Meta reviews new items, and they appear in WhatsApp once approved (usually minutes to a day).
