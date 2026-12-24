# morning-paper

A personal morning newspaper in the style of an old broadsheet. Every day at 6:00 AM Central it gathers national politics, national news, tech, long reads, local news for wherever your iPhone says you are, and weather for Dallas plus your current city. It prints the result as a web page for the iPad (and any browser on the LAN) and as an EPUB for an e-reader later.

- Paper: `http://192.168.1.118:8790`
- Past issues: `http://192.168.1.118:8790/archive`
- Today's EPUB: `http://192.168.1.118:8790/today.epub`
- Health for Uptime Kuma: `http://192.168.1.118:8790/health` (200 when today's paper exists, 503 when it's late)

## How it works

One Python container (`python:3.12-slim`, about 100 MB of RAM, capped at 256 MB). It serves the pages itself and runs its own daily schedule, so there's nothing in Task Scheduler.

- **Schedule:** builds at `build_time` (06:00). If the container was down then (the Monday 3 to 5 AM update and reboot), it builds as soon as it's back and retries every 15 minutes until today's issue exists. The very first start builds right away.
- **Alerts:** a failed build posts to the Discord webhook in `config.json`, once at the first failure and once more an hour later. A build where 4 or more sources failed posts a warning, one short line per source.
- **Flaky sources:** Google News searches go one at a time, 4 seconds apart, because Google answers 429 to an address that asks too fast. A 429, a server error or a timeout gets two more tries (15 s, then 60 s later, longer if Google asks). A feed that still fails uses its last good copy from the past 36 hours (`/data/feed_cache.json`) and isn't counted as an error. Hacker News falls back to the Algolia HN API when hnrss.org is down.
- **Sources** (`paper/sources.py`): NPR, PBS News, AP, ProPublica, Politico, The 19th, The Guardian, Axios, Reuters, The Marshall Project, Ars Technica, The Verge, Wired, 404 Media, Hacker News. Literature: NPR Books, The Guardian Books, Literary Hub, Electric Literature and AP. Local: KERA, The Texas Tribune, Dallas Observer and CultureMap Dallas at home; Google News for your city when you're away. AP, Reuters and the local outlets have no usable RSS, so they come through Google News and are resolved back to the original article.
- **Storage:** the `morning-paper_paper-data` named volume holds 30 days of issues (a few MB a day) and your last location. Photos are not downloaded; the iPad loads them from the news sites.
- **Puzzles & Pastimes** (`paper/puzzles.py`, `paper/crossword.py`): a full-size 15x15 crossword built each morning (a fresh symmetric grid, filled in 15 to 60 seconds; a 13x13 and then the old 5x5 mini are the fallbacks; same puzzle on a rebuild). Words and clues are in `paper/puzzle_data/crossword_full.txt`: entries from the [MsFit crossword dataset](https://github.com/nzfeng/crossword-dataset) (GPL-3.0) and [WordNet](https://wordnet.princeton.edu/), clued with WordNet definitions and fill-in-the-blank example sentences plus the Ledger's own clues. Rebuild the file with `tools/make_crossword_words.py` (needs `nltk`, `inflect` and `wordfreq`; see the script's docstring) and two trivia questions from the [Open Trivia Database](https://opentdb.com/) (CC BY-SA 4.0), each in its own random category, medium or hard, with a built-in question bank if it's down. Answers stay hidden: Check and Reveal buttons on the crossword, and the trivia answer shows after you pick. Yesterday's answers print at the bottom of the section. Progress is saved on each device, or shared: see [Solving together](#solving-together). The EPUB gets the clues with answers at the end of the chapter.
- **Odds & Ends** (`paper/extras.py`): the Picture of the Day and "From Our Archives" (On This Day) from Wikipedia's featured feed, the Word of the Day from Wiktionary and the Quote of the Day from Wikiquote. When those can't be reached, the word and quote come from `paper/puzzle_data/miscellany.json`. Set `miscellany` to `false` to leave the page out.
- **Amusements (the Plex Theatre):** what's newly arrived and coming soon, from the Sonarr and Radarr calendars, set as vintage theatre ads. Needs `sonarr.api_key` and/or `radarr.api_key` (Settings > General in each app); without them the page is left out. Test with `docker exec morning-paper python -m paper extras`.
- **This Weekend in Dallas** (`paper/weekend.py`): Thursday to Sunday, while you're home, the week's things-to-do guides from CultureMap Dallas and the Dallas Observer are read and their events listed by day, with links. Set `weekend_guide` to `false` to leave it out.
- **English only** (`paper/language.py`): AP's Google News feed mixes in its Spanish stories, so stories in another language are left out before the paper is laid out. A big one still gets in, in English: when three or more English outlets are running it and the paper doesn't have it yet, it's printed from AP, NPR, PBS, Reuters, Politico, The Guardian or Axios if they have it, and otherwise machine-translated (headline and opening paragraphs, marked "Translated from Spanish") with [MyMemory](https://mymemory.translated.net/), free and without an account. At most 6 headlines are looked up and 2 stories added per build. Set `english_only` or `translate_big_stories` to `false` to turn either off.
- **Also reported by:** when several outlets run the same story, it's printed once and the others are listed under it (with links on the story page). Matching is cautious: headlines that differ in a place or name ("shooting in Deep Ellum" / "in Oak Cliff") stay separate.
- **The lead story** is the national story with a photo that the most outlets carried. Podcast episodes and radio segments never lead.
- **Masthead dress:** seasonal ornaments beside the motto ribbon (snowflakes, holly, flowers, sun, leaves, pumpkins), and on holidays a greeting on the ribbon. An "EXTRA!" banner tops the lead when four or more outlets carry the story.
- **Weather Almanac:** sunrise, sunset and the moon's phase (worked out locally). In Day Edition the paper itself looks damp under rain, cool under snow and crisp in sunshine.
- **Page turns:** opening a story peels the page from the corner. On the front page, swipe left or right (or use the arrow keys) to turn from section to section; on a story page, swipe right to go back. The first look at each day's paper unrolls it onto the desk.
- **Night mode:** the round button in the top right switches between day and night. Each device remembers its choice.
- **Styles:** add `?style=eink` to the URL for a black-and-white, no-photo, larger-type version (remembered on that device). `?style=color` switches back.

## Install (over SSH from Chungus, PowerShell 5.1)

1. Download the repo and copy this folder to `C:\Docker\morning-paper`:
   ```powershell
   Invoke-WebRequest https://github.com/IanLlanos/homelab/archive/refs/heads/main.zip -OutFile $env:TEMP\homelab.zip -UseBasicParsing
   Expand-Archive $env:TEMP\homelab.zip -DestinationPath $env:TEMP\homelab -Force
   New-Item -ItemType Directory C:\Docker\morning-paper -Force | Out-Null
   Copy-Item $env:TEMP\homelab\homelab-main\morning-paper\* C:\Docker\morning-paper -Recurse -Force
   ```
2. Create `config.json` with a new random token and your existing admin Discord webhook (nothing is printed):
   ```powershell
   $c = Get-Content C:\Docker\morning-paper\config.example.json -Raw | ConvertFrom-Json
   $c.token = -join ((1..40) | ForEach-Object { [char[]]'abcdefghijkmnpqrstuvwxyz23456789' | Get-Random })
   $c.discord_webhook_url = (Get-Content C:\Scripts\WeeklyUpdate\config.json -Raw | ConvertFrom-Json).WebhookUrl
   $c | ConvertTo-Json -Depth 5 | Set-Content C:\Docker\morning-paper\config.json -Encoding UTF8
   ```
3. Build and start. The empty `DOCKER_CONFIG` avoids the "A specified logon session does not exist" error over SSH:
   ```powershell
   $env:DOCKER_CONFIG = "$env:TEMP\dockercfg"
   New-Item -ItemType Directory $env:DOCKER_CONFIG -Force | Out-Null
   Set-Content "$env:DOCKER_CONFIG\config.json" '{"auths":{}}'
   Set-Location C:\Docker\morning-paper
   docker compose up -d --build
   ```
4. Check it (the first build takes a minute or two):
   ```powershell
   docker logs --tail 30 morning-paper
   Invoke-RestMethod http://192.168.1.118:8790/health
   ```
5. Optional: add `morning-paper_paper-data` to `ContainerVolumes` in `C:\Scripts\backuper\Backup-ServerConfig.ps1`. It only holds past issues, so skipping it is fine.
6. Optional: in Uptime Kuma add an HTTP monitor for `http://192.168.1.118:8790/health`.

Rebuild today's paper by hand: `docker exec morning-paper python -m paper build --force`

## Location from the iPhone

The paper only needs one location a day. The phone posts it to `/api/location` with the token.

**Public route (works at home and away).** In `C:\Docker\guest-portal\Caddyfile`, inside the `twistflix.ddns.net` site block and above the final catch-all `handle` (Wizarr), add:
```caddy
@paperloc {
	path /paper/location
	method POST
}
handle @paperloc {
	rewrite * /api/location
	reverse_proxy host.docker.internal:8790
}
```
Then reload: `docker exec guest-caddy caddy reload --config /etc/caddy/Caddyfile`. Only that one POST route is public. It needs the token, and the paper itself stays LAN-only.

**iPhone Shortcut** (Shortcuts app → Automation → New → Time of Day, 5:30 AM, Daily, **Run Immediately**):
1. **Get Current Location**
2. **Get Contents of URL**: `https://twistflix.ddns.net/paper/location`, Method **POST**, Header `X-Paper-Token` = `<your token>` (not `Authorization`: Shortcuts drops requests that carry that header and reports "The network connection was lost"), Request Body **JSON** with `lat` = *Current Location → Latitude* and `lon` = *Current Location → Longitude*.

Run it once by hand to allow location access. To see your token on the server: `(Get-Content C:\Docker\morning-paper\config.json -Raw | ConvertFrom-Json).token`

If no location has ever been posted, or you're within 60 km of Dallas, the paper uses Dallas.

## iPad

1. Open `http://192.168.1.118:8790` in Safari → Share → **Add to Home Screen**. It opens full screen like an app.
2. Shortcuts → Automation → New → **Time of Day** 6:30 AM daily (or **Charger → Is Disconnected**), **Run Immediately** → action **Open URLs** `http://192.168.1.118:8790`.

Layout: three columns in landscape, two in portrait.

Optional nicer address: add a Pi-hole local DNS record `paper.lan → 192.168.1.118` and this block to the guest-caddy Caddyfile, then use `http://paper.lan`:
```caddy
http://paper.lan {
	reverse_proxy host.docker.internal:8790
}
```

## Email edition

After the morning build the server can email the paper: every section's headlines (the top three with summaries), the weather, the crossword grid and clues, the trivia questions and yesterday's answers. Headlines link to the story pages at `public_url`. It's sent once a day; a failure retries every 15 minutes and posts once to Discord.

Gmail setup: turn on 2-Step Verification, then make an app password at Google Account → Security → App passwords. Add this to `config.json` (the password is read at run time and never logged):

```json
"email": {
  "enabled": true,
  "username": "<YOUR_GMAIL_ADDRESS>",
  "password": "<16_CHARACTER_APP_PASSWORD>",
  "to": ["<WHERE_TO_SEND_IT>"]
}
```

`to` can list several addresses. Each one is sent the paper privately (like Bcc): the To line shows only the sending address.

Test it without waiting for 6 AM: `docker exec morning-paper python -m paper email`. `--save /tmp/email.html` writes the email to a file instead of sending it.

## Solving together

Two people can fill in one crossword from different places. Under the grid, one taps **Get a code** and the other types that code and taps **Link**. Letters then appear on both screens as they're typed; the other person's letters, square and word show in blue. Each device remembers its code, so the next day's puzzle is shared too, until **Unlink**. Both people read the paper as usual, so from outside the house they sign in with the paper's password first.

- Letters typed while disconnected are kept on the device and sent later. They never overwrite a square your partner changed in the meantime.
- Linking keeps what you've already filled in: your letters go into the squares that nobody has touched in the shared grid.
- Reveal and Clear change both grids, so they ask for a second tap.
- Server side: `paper/shared.py`, with one small file per code and day in `crossword/` in the data volume, deleted along with that day's issue. Live updates are server-sent events, which Caddy passes through with no extra settings.

## Sign-in from outside (port 8443)

guest-caddy serves the paper at `https://twistflix.ddns.net:8443` and adds the header `X-Paper-Remote: 1` to every request (overwriting anything the visitor sends). Requests with that header must be signed in; the LAN port 8790 stays open.

- Set or change the password: `docker exec -it morning-paper python -m paper password` (or pipe it in on stdin). It's stored as a salted PBKDF2 hash in the data volume (`auth.json`). Changing it signs every device out.
- Signing in sets a cookie for 400 days that renews itself on visits, so each browser signs in once. On an iPhone or iPad, the Home Screen app and Safari keep separate cookies, so sign in once in each.
- 10 wrong passwords from one address in 15 minutes and it stops answering for a while. `/logout` signs that device out.
- `/api/location` and `/api/build` keep using the token.

Caddy block:
```caddy
twistflix.ddns.net:8443 {
    reverse_proxy host.docker.internal:8790 {
        header_up X-Paper-Remote 1
    }
}
```

## Settings (config.json)

| Key | Default | What it does |
|---|---|---|
| `token` | none | Shared secret for `POST /api/location` and `POST /api/build`. Required for location updates. |
| `guardian_api_key` | none | Free key from [open-platform.theguardian.com](https://open-platform.theguardian.com/access/). Guardian stories come from their API with full text; without a key they come via Google News (summary and link). The Guardian's RSS answers 403 to the server. |
| `discord_webhook_url` | none | Where build failures go |
| `build_time` | `06:00` | Daily build time, Central |
| `paper_name`, `motto` | The Morning Ledger | Masthead text |
| `home` | Dallas | Always-on weather box and fallback location |
| `grayscale_photos` | `true` | Black-and-white photos for the old-paper look |
| `retention_days` | `30` | How many days of issues to keep |
| `stories` | politics 14, national 14, local 12, tech 14, long reads 7 | Stories per section |
| `disabled_feeds` | `[]` | Outlet names to leave out, e.g. `["Hacker News"]` |
| `email` | off | The email edition, see above. `smtp_host`/`smtp_port` default to Gmail (`smtp.gmail.com`, 587); `from` defaults to `username`. |
| `miscellany` | `true` | The Odds & Ends page |
| `weekend_guide` | `true` | This Weekend in Dallas, Thursday to Sunday at home |
| `skip_sports` | `true` | Leave out sports stories (games, teams, sports outlets) |
| `english_only` | `true` | Leave out stories in other languages |
| `translate_big_stories` | `true` | Print a big foreign-language story in English instead of leaving it out |
| `sonarr`, `radarr` | `{"url": "http://host.docker.internal:8989" / ":7878", "api_key": ""}` | The Plex Theatre listings |
| `public_url` | `https://twistflix.ddns.net:8443` | Where links in the email point |
| `extra_feeds` | `[]` | More feeds: `{"section": "tech", "name": "Example", "kind": "rss", "url": "https://..."}` |

## Development

```bash
pip install -r requirements.txt
python -m unittest discover tests     # offline; the network is faked
```

Fonts in `paper/static/fonts` (UnifrakturMaguntia, Playfair Display, Libre Caslon Text) are under the SIL Open Font License 1.1 and are bundled so the page loads nothing from font CDNs.
