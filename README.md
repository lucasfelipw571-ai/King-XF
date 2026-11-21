# King XF Discord Bot

An English-language Discord bot with moderation tools, private support tickets, giveaways, join-only invite tracking, welcome messages, an embed editor, economy and games, server utilities, optional NVIDIA AI tools, polls, and custom replies. Staff dashboards are in Portuguese; member-facing bot messages remain in English.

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

### Economy and games

`/economydashboard` lets managers set the currency name and symbol, daily reward, work reward range, and add shop items. Shop items are cosmetic inventory entries; they do not grant Discord roles or permissions. To remove a shop item, use `/shopremove` with its ID from `/shop`.

Member commands: `/balance`, `/daily`, `/work`, `/pay`, `/shop`, `/buy`, `/inventory`, `/walletleaderboard`, `/coinflip`, `/ship`, and `/profile`. Economy balances and settings are saved in `economy_data.json`. `/ship` is a just-for-fun score, and `/coinflip` is a random wager; no real money is involved.

### Member and server tools

`/memberinfo` shows a member's account and server details, `/roleinfo` shows role details, `/serverinfo` summarizes the server, and `/avatar` displays a member's avatar.

### NVIDIA AI tools (optional)

`/askai` answers a question privately, `/summarize` privately summarizes recent text messages in the current channel, `/serverplan` creates a preview of roles and channels and waits for the manager to approve it, and `/transcribe` transcribes an attached audio file. AI commands need a valid `NVIDIA_API_KEY` in `.env`; never paste that key into Discord or chat. `NVIDIA_CHAT_MODEL` selects the chat model. Restart the bot after changing `.env`.

The transcription command uses NVIDIA Riva. Install its client only if you want transcription:

```powershell
python -m pip install nvidia-riva-client
```

`NVIDIA_ASR_LANGUAGE` defaults to `en-US`; set it to `pt-BR` to request Brazilian Portuguese. The transcription command accepts WAV, OGG, OPUS, or FLAC attachments up to 20 MB. NVIDIA's Parakeet model supports Portuguese and other languages; the selected NVIDIA service and language setting determine how a file is processed. `/serverplan` creates roles without permissions and ordinary channels. The bot needs **Manage Roles** and **Manage Channels** to apply an approved plan; it does not grant created roles extra permissions.

The AI tools send the text you submit (or the selected channel messages/audio attachment) to NVIDIA for processing. Do not submit passwords, API keys, or other private information.
