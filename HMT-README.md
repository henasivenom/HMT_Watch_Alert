# HMT Stock Alert (free, GitHub Actions)
1. Create a new **public** GitHub repository and add bot.py, requirements.txt and
   .github/workflows/check.yml.
2. Settings > Secrets and variables > Actions: add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.
3. Actions > Check HMT stock > Run workflow.
4. Check the log line "N links, N watches: {...}" against the website.

Optional: add watch.txt with one word per line (e.g. janata, pilot) to get alerts only for those.
Test on your PC without Telegram (PowerShell): $env:DRY_RUN="1"; python bot.py

Notes: GitHub pauses schedules in public repos after 60 days without repository activity.
Never commit your bot token.

## Faster: run on your PC (PowerShell, in this folder)
    pip install -r requirements.txt
    $env:TELEGRAM_BOT_TOKEN="your token"
    $env:TELEGRAM_CHAT_ID="your chat id"
    $env:LOOP_SECONDS="120"
    python bot.py
The PC must stay on, awake and online. Disable the GitHub workflow while using this,
or you will get duplicate alerts.
