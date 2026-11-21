import json
import random
import re
import time
from copy import deepcopy
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


DATA_FILE = Path(__file__).resolve().parent / "economy_data.json"
MAX_AMOUNT = 1_000_000_000
DEFAULT_CONFIG = {"currency_name": "King Coins", "currency_symbol": "🪙", "daily_reward": 250, "work_min": 40, "work_max": 120, "shop": {}}


def load_store() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"guilds": {}}
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}}


def save_store(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def can_manage(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        )
    )


class EconomySettingsModal(discord.ui.Modal, title="Configurar economia"):
    currency_name = discord.ui.TextInput(label="Nome da moeda", default="King Coins", max_length=24)
    currency_symbol = discord.ui.TextInput(label="Emoji/símbolo", default="🪙", max_length=8)
    daily_reward = discord.ui.TextInput(label="Recompensa diária", default="250", max_length=9)
    work_min = discord.ui.TextInput(label="Trabalho: recompensa mínima", default="40", max_length=9)
    work_max = discord.ui.TextInput(label="Trabalho: recompensa máxima", default="120", max_length=9)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.currency_name.default = str(config.get("currency_name", "King Coins"))[:24]
        self.currency_symbol.default = str(config.get("currency_symbol", "🪙"))[:8]
        self.daily_reward.default = str(config.get("daily_reward", 250))
        self.work_min.default = str(config.get("work_min", 40))
        self.work_max.default = str(config.get("work_max", 120))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            daily, minimum, maximum = int(self.daily_reward.value), int(self.work_min.value), int(self.work_max.value)
            if not (1 <= daily <= MAX_AMOUNT and 1 <= minimum <= maximum <= MAX_AMOUNT):
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Use whole numbers from 1 to 1,000,000,000; the work maximum must be at least the minimum.", ephemeral=True)
            return
        config = self.cog.config(self.guild_id)
        config.update({
            "currency_name": self.currency_name.value.strip() or "King Coins",
            "currency_symbol": self.currency_symbol.value.strip() or "🪙",
            "daily_reward": daily,
            "work_min": minimum,
            "work_max": maximum,
        })
        self.cog.save()
        await interaction.response.send_message("Economy settings saved.", ephemeral=True)


class ShopItemModal(discord.ui.Modal, title="Adicionar item à loja"):
    name = discord.ui.TextInput(label="Nome do item", max_length=50)
    price = discord.ui.TextInput(label="Preço", max_length=9)
    description = discord.ui.TextInput(label="Descrição", style=discord.TextStyle.paragraph, required=False, max_length=180)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.price.value)
            if not 1 <= price <= MAX_AMOUNT:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Enter a whole-number price from 1 to 1,000,000,000.", ephemeral=True)
            return
        config = self.cog.config(self.guild_id)
        shop = config.setdefault("shop", {})
        item_id = re.sub(r"[^a-z0-9]+", "-", self.name.value.lower()).strip("-")[:32] or "item"
        base, suffix = item_id, 2
        while item_id in shop:
            item_id = f"{base[:28]}-{suffix}"
            suffix += 1
        if len(shop) >= 25:
            await interaction.response.send_message("The shop already has 25 items. Remove one with `/shopremove` before adding another.", ephemeral=True)
            return
        shop[item_id] = {"name": self.name.value.strip(), "price": price, "description": self.description.value.strip()}
        self.cog.save()
        await interaction.response.send_message(f"Item added with ID `{item_id}`. Members can buy it with `/buy {item_id}`.", ephemeral=True)


class EconomyDashboard(discord.ui.View):
    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id

    @discord.ui.button(label="Configurar economia", style=discord.ButtonStyle.primary)
    async def settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(EconomySettingsModal(self.cog, self.guild_id))

    @discord.ui.button(label="Adicionar item à loja", style=discord.ButtonStyle.success)
    async def add_item(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ShopItemModal(self.cog, self.guild_id))

    @discord.ui.button(label="Atualizar painel", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=self.cog.dashboard_embed(self.guild_id), view=self)


class EconomyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = load_store()
        self.data.setdefault("guilds", {})

    def save(self):
        save_store(self.data)

    def config(self, guild_id: int) -> dict:
        config = self.data.setdefault("guilds", {}).setdefault(str(guild_id), deepcopy(DEFAULT_CONFIG))
        for key, value in DEFAULT_CONFIG.items():
            config.setdefault(key, value.copy() if isinstance(value, dict) else value)
        return config

    def account(self, guild_id: int, user_id: int) -> dict:
        accounts = self.data.setdefault("accounts", {}).setdefault(str(guild_id), {})
        return accounts.setdefault(str(user_id), {"balance": 0, "daily_at": 0, "work_at": 0, "inventory": []})

    def currency(self, guild_id: int, amount: int) -> str:
        config = self.config(guild_id)
        return f"{config.get('currency_symbol', '🪙')} **{amount:,}** {config.get('currency_name', 'King Coins')}"

    def dashboard_embed(self, guild_id: int) -> discord.Embed:
        config = self.config(guild_id)
        shop = config.get("shop", {})
        description = (
            f"Moeda: {config['currency_symbol']} {config['currency_name']}\n"
            f"Recompensa diária: {config['daily_reward']:,}\n"
            f"Trabalho: {config['work_min']:,}–{config['work_max']:,}\n"
            f"Itens na loja: {len(shop)}\n\n"
            "Gerencie os parâmetros e adicione itens cosméticos. Para remover um item, use `/shopremove` com o ID mostrado na lista `/shop`."
        )
        return discord.Embed(title="Painel da economia", description=description, color=discord.Color.gold())

    @app_commands.command(name="economydashboard", description="Configure the server economy and shop.")
    async def economydashboard(self, interaction: discord.Interaction):
        if not can_manage(interaction):
            await interaction.response.send_message("You need Manage Server permission to open this dashboard.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self.dashboard_embed(interaction.guild_id), view=EconomyDashboard(self, interaction.guild_id), ephemeral=True)

    @app_commands.command(name="balance", description="Check your balance or another member's balance.")
    @app_commands.describe(member="Member to check; leave empty to check your own balance.")
    async def balance(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        target = member or interaction.user
        amount = self.account(interaction.guild.id, target.id)["balance"]
        await interaction.response.send_message(f"{target.mention} has {self.currency(interaction.guild.id, amount)}.", allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="daily", description="Claim your daily currency reward.")
    async def daily(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        account = self.account(interaction.guild.id, interaction.user.id)
        now = int(time.time())
        remaining = 86400 - (now - int(account.get("daily_at", 0)))
        if remaining > 0:
            hours, minutes = divmod(remaining // 60, 60)
            await interaction.response.send_message(f"Your next daily reward is available in **{hours}h {minutes}m**.", ephemeral=True)
            return
        reward = int(self.config(interaction.guild.id)["daily_reward"])
        account["balance"] += reward
        account["daily_at"] = now
        self.save()
        await interaction.response.send_message(f"You claimed {self.currency(interaction.guild.id, reward)}. Come back tomorrow!")

    @app_commands.command(name="work", description="Work for a random currency reward.")
    async def work(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        account = self.account(interaction.guild.id, interaction.user.id)
        now = int(time.time())
        remaining = 3600 - (now - int(account.get("work_at", 0)))
        if remaining > 0:
            await interaction.response.send_message(f"You can work again in **{remaining // 60}m {remaining % 60}s**.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        reward = random.randint(int(config["work_min"]), int(config["work_max"]))
        account["balance"] += reward
        account["work_at"] = now
        self.save()
        await interaction.response.send_message(f"Good work! You earned {self.currency(interaction.guild.id, reward)}.")

    @app_commands.command(name="pay", description="Send currency to another member.")
    async def pay(self, interaction: discord.Interaction, member: discord.Member, amount: app_commands.Range[int, 1, MAX_AMOUNT]):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Choose another human member as the recipient.", ephemeral=True)
            return
        sender = self.account(interaction.guild.id, interaction.user.id)
        if sender["balance"] < amount:
            await interaction.response.send_message("You do not have enough currency for this transfer.", ephemeral=True)
            return
        sender["balance"] -= amount
        self.account(interaction.guild.id, member.id)["balance"] += amount
        self.save()
        await interaction.response.send_message(f"{interaction.user.mention} sent {self.currency(interaction.guild.id, amount)} to {member.mention}.", allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="shop", description="Browse the server's economy shop.")
    async def shop(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        embed = discord.Embed(title="King XF Shop", color=discord.Color.gold())
        shop = config.get("shop", {})
        if not shop:
            embed.description = "The shop is empty. A server manager can add items from `/economydashboard`."
        else:
            for item_id, item in list(shop.items())[:25]:
                embed.add_field(name=f"{item['name']} — {self.currency(interaction.guild.id, int(item['price']))}", value=f"{item.get('description') or 'No description.'}\nID: `{item_id}`", inline=False)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="buy", description="Buy a cosmetic item from the server shop.")
    @app_commands.describe(item_id="Item ID shown by /shop")
    async def buy(self, interaction: discord.Interaction, item_id: str):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        item = config.get("shop", {}).get(item_id.lower())
        if not item:
            await interaction.response.send_message("That shop item does not exist. Use `/shop` to see available items.", ephemeral=True)
            return
        account = self.account(interaction.guild.id, interaction.user.id)
        if item_id.lower() in account.setdefault("inventory", []):
            await interaction.response.send_message("You already own this item.", ephemeral=True)
            return
        if account["balance"] < int(item["price"]):
            await interaction.response.send_message("You do not have enough currency for this item.", ephemeral=True)
            return
        account["balance"] -= int(item["price"])
        account["inventory"].append(item_id.lower())
        self.save()
        await interaction.response.send_message(f"You bought **{item['name']}**. Use `/inventory` to view your items.")

    @app_commands.command(name="shopremove", description="Remove an item from the server shop.")
    async def shopremove(self, interaction: discord.Interaction, item_id: str):
        if not can_manage(interaction):
            await interaction.response.send_message("You need Manage Server permission to edit the shop.", ephemeral=True)
            return
        config = self.config(interaction.guild_id)
        item = config.get("shop", {}).pop(item_id.lower(), None)
        if item is None:
            await interaction.response.send_message("Item not found. Check `/shop` for its ID.", ephemeral=True)
            return
        self.save()
        await interaction.response.send_message(f"Removed **{item['name']}** from the shop.", ephemeral=True)

    @app_commands.command(name="inventory", description="View your purchased shop items.")
    async def inventory(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        target = member or interaction.user
        config = self.config(interaction.guild.id)
        owned = self.account(interaction.guild.id, target.id).get("inventory", [])
        names = [config.get("shop", {}).get(item_id, {}).get("name", item_id) for item_id in owned]
        await interaction.response.send_message(f"**{target.display_name}'s inventory:** " + (", ".join(names) if names else "No items yet."), allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="walletleaderboard", description="Show the richest members in the server.")
    async def walletleaderboard(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        accounts = self.data.get("accounts", {}).get(str(interaction.guild.id), {})
        ranking = sorted(accounts.items(), key=lambda pair: int(pair[1].get("balance", 0)), reverse=True)[:10]
        lines = [f"**{index}.** <@{user_id}> — {self.currency(interaction.guild.id, int(data.get('balance', 0)))}" for index, (user_id, data) in enumerate(ranking, 1)]
        await interaction.response.send_message("\n".join(lines) if lines else "No balances have been recorded yet.", allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="coinflip", description="Bet some of your currency on a coin flip.")
    @app_commands.choices(side=[app_commands.Choice(name="Heads", value="heads"), app_commands.Choice(name="Tails", value="tails")])
    async def coinflip(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 1_000_000], side: app_commands.Choice[str]):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        account = self.account(interaction.guild.id, interaction.user.id)
        if account["balance"] < amount:
            await interaction.response.send_message("You do not have enough currency for that bet.", ephemeral=True)
            return
        result = random.choice(("heads", "tails"))
        if result == side.value:
            account["balance"] += amount
            outcome = f"You won {self.currency(interaction.guild.id, amount)}!"
        else:
            account["balance"] -= amount
            outcome = f"You lost {self.currency(interaction.guild.id, amount)}."
        self.save()
        await interaction.response.send_message(f"The coin landed on **{result.title()}**. {outcome}")

    @app_commands.command(name="ship", description="Calculate a fun compatibility score for two members.")
    async def ship(self, interaction: discord.Interaction, first: discord.Member, second: discord.Member | None = None):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        second = second or interaction.user
        pair = tuple(sorted((first.id, second.id)))
        score = (pair[0] * 31 + pair[1] * 17 + interaction.guild.id) % 101
        await interaction.response.send_message(f"💞 **{first.display_name}** + **{second.display_name}** = **{score}%** compatibility!")

    @app_commands.command(name="profile", description="View a member's King XF economy profile.")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        target = member or interaction.user
        account = self.account(interaction.guild.id, target.id)
        embed = discord.Embed(title=f"{target.display_name}'s Profile", color=target.color if target.color.value else discord.Color.blurple())
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Balance", value=self.currency(interaction.guild.id, int(account.get("balance", 0))), inline=True)
        embed.add_field(name="Shop items", value=str(len(account.get("inventory", []))), inline=True)
        embed.set_footer(text="Use /daily, /work, /shop, and /coinflip to play")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(EconomyCog(bot))
