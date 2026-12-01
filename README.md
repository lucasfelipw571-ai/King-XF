# King XF Discord Bot

An English-language Discord bot with moderation tools, preventive moderation, private support tickets, giveaways, join-only invite tracking, welcome messages, an embed editor, gamification, server utilities, optional NVIDIA AI tools, polls, and custom replies. Staff dashboards are in Portuguese; member-facing bot messages remain in English.

## Invite tracking

1. In the Discord Developer Portal, open the bot's Bot page and enable Server Members Intent under Privileged Gateway Intents. Invite tracking needs member join events.
2. Give King XF Manage Channels so it can read active invite usage, plus View Channels, Send Messages, and Embed Links in the selected log channel.
3. Restart the bot and run /invitedashboard. Select a text channel for new-member logs.
4. Use Personalizar entrada to edit the embed title, description, footer, and color. Use Pré-visualizar entrada to check the result.
5. Templates support variables in braces: {member}, {username}, {display_name}, {user_id}, {server}, {member_count}, {inviter}, {inviter_id}, {inviter_invites}, {invite_code}, {account_age}, {created_at}, and {fake_status}.
6. Use Atualizar convites in the dashboard to load current invite codes. You can also run /invitesync. Members can use /invites and /inviterank to view their counts and the leaderboard.

Tracking begins when the feature is enabled; the bot cannot reconstruct who invited members who joined earlier. Accounts created less than seven days before joining are flagged in the join log and included in the new-account count. The invite tracker only logs members who join.

## What you need

- Windows and Python 3.10 or newer
- A Discord application created in the [Discord Developer Portal](https://discord.com/developers/applications)
- A private staff channel in your Discord server

## 1. Open the project

In Visual Studio Code, choose **File → Open Folder** and select the `KingXF` folder.

## 2. Install the bot packages

In VS Code, choose **Terminal → New Terminal** and run these commands:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use the virtual environment's Python directly:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 3. Create the bot in Discord

1. In the Developer Portal, open your application and select **Bot**.
2. Create or reset the bot token. Keep it private; never post it in chat or upload it to GitHub.
3. In Discord, open **User Settings → Advanced** and turn on **Developer Mode**.
4. Right-click your server icon and choose **Copy Server ID**.
5. Create a private staff channel, grant access to your moderators and the bot, then right-click the channel and choose **Copy Channel ID**.
6. In the Developer Portal, open **OAuth2 → URL Generator** (or **Installation**, if that is what your portal shows). Select the `bot` and `applications.commands` scopes. Select only the permissions needed for the features you want:
   - Core bot: **View Channels**, **Send Messages**, **Embed Links**, and **Add Reactions**.
   - Tickets: **Manage Channels**, **View Channels**, **Send Messages**, **Read Message History**, **Embed Links**, and **Attach Files**.
   - Moderation panel: **Read Message History**, **Manage Messages**, **Moderate Members**, **Kick Members**, **Ban Members**, and **Manage Channels**.
   - Do not grant **Administrator**. Open the generated install link and add the bot to your server.

## 4. Add your private settings

In VS Code, copy `.env.example` and name the copy `.env`. Fill in:

```text
DISCORD_TOKEN=your_bot_token
GUILD_ID=your_server_id
STAFF_CHANNEL_ID=your_staff_channel_id
MOD_LOG_CHANNEL_ID=
```

Use the numeric IDs you copied in Discord. Do not add quotation marks. The `.env` file is excluded by `.gitignore` so the token is not accidentally committed to a Git repository.

`MOD_LOG_CHANNEL_ID` is optional. If you set it to the ID of a private moderation-log channel, King XF will post action records there. Leave it blank to disable moderation logs.

## 5. Start King XF

In the VS Code terminal, run:

```powershell
python bot.py
```

Keep that terminal open while the bot is online. When it starts successfully, it prints `King XF is online` and synchronizes its slash commands to the server in `GUILD_ID`.

## Commands

- `/poll` — create a poll with 2–10 options separated by `|`.
- `/request` — send a member request to the configured staff channel.
- `/setcommand` — let a server manager create or update a custom reply.
- `/custom` — display a saved custom reply.
- `/commands` — list saved custom replies.
- `/dashboard` — open the interactive server dashboard and command guide.
- `/modpanel` — open the moderator-only control panel.
- `/ticketdashboard` — configure and manage the ticket system.
- `/giveawaydashboard` — create and manage giveaways.
- `/paymentdashboard` — configure the Mercado Pago cart store.
- `/store` — open the private-cart store.
- `/pythonacademy` — create the complete, read-only Python Academy category.

## Python Academy

Run `/pythonacademy` as a server manager and select **Criar ou reparar academia**. King XF creates a read-only `🐍 Python Academy` category and publishes a complete English-language Python course in 15 ordered channels: setup, syntax, control flow, collections, functions, modules, files and errors, OOP, type hints, testing, async programming, APIs and databases, security and performance, and practical projects. Each chapter includes examples and a challenge.

The button only adds missing channels or lessons; it does not delete existing channels or messages. King XF needs **Manage Channels**, **Send Messages**, and **Read Message History**. Members can read the lessons but cannot chat inside course channels by default.

## Ticket dashboard

1. Run `/ticketdashboard` in the channel where you want the public support panel.
2. In its private Portuguese dashboard, select a ticket category, a transcript/log channel, and one or more support roles.
3. Use **Personalizar painel** to set its title, message, footer, and embed color. Use **Personalizar botão** to set the opening button's label, emoji, and color (`azul`, `cinza`, `verde`, or `vermelho`). Panels posted from this version of the dashboard update when these settings change.
4. Use **Mensagem do ticket** to customize the greeting posted in new ticket channels. The `{member}`, `{subject}`, and `{details}` placeholders are available; the default text and all member-facing bot messages are English.
5. Use **Pré-visualizar painel** to check the result, then press **Publicar painel aqui**. Members can use its button to open a private ticket and describe their request.

The ticket channel is visible to its owner, configured support roles, and King XF. Support staff can claim tickets. The owner or support staff can close them; King XF sends a text transcript to the configured log channel, hides the archived channel from the ticket owner, and leaves it available to staff. The dashboard can refresh its open/closed counts and list open tickets. Give King XF **Manage Channels** and **Attach Files**, and make sure its role can view the chosen category and log channel.

Ticket settings and ticket records are stored in `ticket_data.json` in the project folder.

## Giveaway dashboard

Run `/giveawaydashboard` and use its private controls to start a giveaway, review active giveaways, end one early, or reroll its winners. When starting one, enter a prize, a duration from `1m` to `30d` (`m` = minutes, `h` = hours, `d` = days), and 1–20 winners. Members enter with the giveaway button. King XF selects winners randomly when the timer expires or a manager ends the giveaway. A manager can reroll without selecting the previous winner(s).

Giveaway state is stored in `giveaways.json`, so timers and entries survive a bot restart.

## Moderation panel

The `/modpanel` message is private to the moderator who opened it. Its buttons support timeouts (up to 28 days), kicks, bans, unbans, warnings, viewing and clearing warning records, deleting up to 10,000 recent messages or the entire channel history, setting slowmode, and locking or unlocking the current text channel. The `ALL` purge requires Manage Server and the exact confirmation text `DELETE ALL`; it deletes messages that existed before the command was run, including pinned messages. While locked, the roles with IDs `1549489822853505084`, `1549490435603300512`, and `1569415718854729911` are explicitly allowed to send messages. Members with any of the protected role IDs `1549489822853505084`, `1549490435603300512`, `1569415718854729911`, and `1549489522969026682` cannot be timed out, kicked, or banned using King XF. Clearing warning records asks the moderator to type `CLEAR` as confirmation. The bot stores warning records and its own channel-lock state in local JSON files. Unlock restores the `@everyone` and exempt-role send-message permissions that were saved when locking; if the channel was synced with a category, it re-syncs it on unlock.

Each action checks the Discord permission required for that action. The bot also needs the corresponding bot permissions selected above. Discord's role hierarchy still applies: put the King XF bot role above the members it needs to moderate, but do not give it Administrator. Moderators can only act on members allowed by Discord's role hierarchy.

The panel's buttons operate on the server and, for purge/slowmode/lock actions, on the text channel where `/modpanel` was run. Use care with Purge: it permanently deletes recent messages.

Custom replies are stored in `custom_commands.json` in this project folder. Server management uses Discord slash commands.

## More community features

Dashboards use Portuguese labels to match the server owner. Messages sent by King XF to members are in English. The new-member invite log continues to record only joins.

### Welcome messages

Run `/welcomedashboard` as a server manager. Choose the channel, edit the welcome embed and optional banner image URL, preview it, and optionally enable a direct message. Available variables are `{member}`, `{username}`, `{display_name}`, `{user_id}`, `{server}`, and `{member_count}`. Discord can block direct messages when a member does not accept them. Welcome settings are saved in `welcome_data.json`.

### Embed editor

Run `/embededitor` as a server manager in the channel where you want the final embed. Use **Personalizar embed**, fill in the content and optional image URL, review the private preview, and click **Publicar embed**. The bot needs permission to send messages and embeds in that channel.

### Gamification

`/gamdashboard` lets managers set XP per message, daily check-in XP, and level-to-role rewards. Currency, mining, fishing, daily coins, and the shop live in the economy module.

Member commands: `/missions`, `/ranking`, `/ship`, and `/profile`. XP, levels, streaks, missions, and settings are saved in `gamification_data.json`. Messages earn XP on a 45-second cooldown, daily and weekly missions reset on UTC boundaries, and `/ranking` shows the top 10 by total XP. The economy `/daily` also grants the configured gamification check-in XP.

### Economy and shop

`/ecodashboard` opens the economy dashboard for managers. It configures the minimum and maximum payout of `/work`, `/mine`, and `/fish`, the base `/daily` payout plus streak bonus and cap, cooldowns in seconds, the exact 100% drop tables for six ores and six fish, the shop products, the coin name and emoji, and the casino.

Members earn coins with `/work`, `/mine`, `/fish`, and `/daily`. `/mine` rolls coal, iron, bronze, silver, gold, or diamond; `/fish` rolls tuvira, carpa, salmão, atum, tubarão, or peixe-lua. Rarer drops multiply the base payout. `/daily` increases the streak when the previous check-in was the day before and adds the configured bonus per streak step. `/wallet` shows a balance, `/ecoranking` shows the top 10, `/inventory` lists ores, fish, and purchased items, `/shop` opens the buyable catalog, and `/buy` purchases by product ID. Role products are delivered immediately; if the role cannot be delivered, no coins are charged. Data lives in `economy_data.json`.

### Casino

The **Moeda** dashboard button sets the coin name and emoji used across every economy message. The **Cassino** button sets the minimum and maximum bet, cooldown, `/coinflip` payout, and `/dice` payout. The **Slots** button sets the payouts for three equal and two equal reels.

`/coinflip bet choice` pays the configured multiplier on a correct heads-or-tails call. `/dice bet guess` pays the configured multiplier on an exact 1-6 roll. `/slots bet` rolls three weighted reels and pays the configured multiplier for three equal or two equal symbols. `/casino` shows bet count, wins, losses, and net profit. The bet is deducted before the roll and returned only through the configured payout, so the casino always keeps a house edge. Bets outside the configured range, insufficient balance, and active cooldown are rejected before any coins move.

### Preventive moderation

`/preventpanel` opens the full prevention dashboard. Managers can set spam thresholds, timeout length, raid detection, mention limits, blocked words, allowed link domains, exempt roles and channels, the log channel, and the quarantine role. The dashboard also toggles the system, applies or reverts a server-wide lockdown, and shows statistics and the last 200 cases.

Detection runs on messages and edits. Spam counts messages inside a window, raid counts new accounts inside a window, and both can delete a message, apply a timeout, or trigger a lockdown. `/modstats`, `/modcases`, `/modlock`, and `/modunlock` expose the same actions as slash commands. Every action is written to the configured log channel and to `preventive_moderation_data.json`. Lockdown stores the previous channel overwrites so reverting restores them exactly.

### Member and server tools

`/memberinfo` shows a member's account and server details, `/roleinfo` shows role details, `/serverinfo` summarizes the server, and `/avatar` displays a member's avatar.

### NVIDIA AI tools (optional)

`/askai` answers a question privately using the member's language, the last 20 turns of personal memory, optional recent channel context, and permanent server facts. `/summarize` privately summarizes recent text messages in the current channel in the caller's language. `/serverplan` creates a preview of roles and channels and waits for a manager to approve it. `/transcribe` transcribes an attached audio file.

`/aimemory` opens the AI dashboard: memory and context toggle, context size, token limit, temperature, permanent persona, server facts, memory wipe, and usage stats. `/airemember` saves a fact, `/aiforget` removes one by ID, `/aifacts` lists them, and `/aistats` shows usage. Facts and settings live in `kingxf_memory.sqlite3`. AI commands need a valid `NVIDIA_API_KEY` in `.env`; never paste that key into Discord or chat. `NVIDIA_CHAT_MODEL` selects the chat model. Restart the bot after changing `.env`.

The transcription command uses NVIDIA Riva. Install its client only if you want transcription:

```powershell
python -m pip install nvidia-riva-client
```

`NVIDIA_ASR_LANGUAGE` defaults to `en-US`; set it to `pt-BR` to request Brazilian Portuguese. The transcription command accepts WAV, OGG, OPUS, or FLAC attachments up to 20 MB. NVIDIA's Parakeet model supports Portuguese and other languages; the selected NVIDIA service and language setting determine how a file is processed. `/serverplan` creates roles without permissions and ordinary channels. The bot needs **Manage Roles** and **Manage Channels** to apply an approved plan; it does not grant created roles extra permissions.

The AI tools send the text you submit (or the selected channel messages/audio attachment) to NVIDIA for processing. Do not submit passwords, API keys, or other private information.

## Mercado Pago cart and private orders

King XF can sell one-time products using a private Discord cart and the secure Mercado Pago checkout page. The buyer can add more than one product to the same cart and select quantities from 1 to 99. Mercado Pago displays the available **Pix** and **card** options, including the Pix QR code and copy-and-paste code. The bot never asks for, receives, or stores card information or a Pix key.

After the buyer presses **Start an Order**, the bot creates a private Discord thread. The buyer manages the cart there and receives the payment confirmation there. A valid Mercado Pago webhook is required before King XF marks an order as paid. The sales team then delivers the purchase manually in that private thread. Order and product data are saved in `mercadopago_store_data.json`.

### Before configuring the store

1. Create and verify a Mercado Pago seller account in the name of the person or business that will receive the payments.
2. Host the bot where it has a public HTTPS address. Mercado Pago cannot send payment confirmations to `localhost`. The public address must forward HTTPS traffic to the bot's `MERCADOPAGO_WEBHOOK_PORT`.
3. Give King XF **Create Private Threads**, **Send Messages in Threads**, **Manage Threads**, **Read Message History**, **Send Messages**, and **Embed Links** in the relevant channels. Sales staff need **Manage Threads** on the order channel to see and deliver in the private order threads.
4. In the Mercado Pago developer panel, create a payment webhook pointing to `https://YOUR-DOMAIN/mercadopago/webhook`. Copy the webhook secret from that configuration.

### Add the private Mercado Pago settings

In `.env`, add your own values:

```text
MERCADOPAGO_ACCESS_TOKEN=YOUR_PRIVATE_ACCESS_TOKEN
MERCADOPAGO_WEBHOOK_SECRET=YOUR_WEBHOOK_SECRET
MERCADOPAGO_WEBHOOK_PORT=4242
MERCADOPAGO_PUBLIC_BASE_URL=https://YOUR-DOMAIN
# Use true only with Mercado Pago test credentials.
MERCADOPAGO_USE_SANDBOX=false
```

Keep the access token and webhook secret private. Do not put them in Discord messages, screenshots, a Git repository, or `.env.example`. Restart King XF after changing `.env`. Test with Mercado Pago test credentials before accepting real payments.

### Configure products in Discord

1. Run `/paymentdashboard` as a server manager.
2. Choose **Canal dos pedidos**: a normal text channel that will contain the private order threads.
3. Optionally choose **Canal de vendas**: a private staff channel that receives approved-payment logs.
4. Use **Adicionar produto** for each product. Prices are entered in BRL, for example `19,90`.
5. Run `/paymentdashboard` in the channel where customers should see the store and press **Publicar loja aqui**.

Customers press **Start an Order** or run `/store`. They add products to the private cart, change quantities, and press **Pay securely**. Mercado Pago securely handles Pix or card payment and King XF confirms a payment only after checking the signed webhook and the approved payment details. A customer returning to Discord by itself does not confirm a sale.
