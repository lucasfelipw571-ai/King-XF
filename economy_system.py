"""King XF economy: coins, work, mining, fishing, daily and shop."""

import asyncio
import json
import random
import re
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button, is_server_manager


DATA_FILE = Path(__file__).resolve().parent / "economy_data.json"
SAVE_INTERVAL = 30
MAX_BALANCE = 1_000_000_000

ORE_NAMES = ("carvao", "ferro", "bronze", "prata", "ouro", "diamante")
FISH_NAMES = ("tuvira", "carpa", "salmao", "atum", "tubarao", "peixe_lua")

ORE_LABELS = {
    "carvao": "Coal",
    "ferro": "Ferro",
    "bronze": "Bronze",
    "prata": "Prata",
    "ouro": "Ouro",
    "diamante": "Diamante",
}
FISH_LABELS = {
    "tuvira": "Tuvira",
    "carpa": "Carpa",
    "salmao": "Salmon",
    "atum": "Atum",
    "tubarao": "Shark",
    "peixe_lua": "Peixe-lua",
}
ORE_MULTIPLIERS = {"carvao": 1, "ferro": 2, "bronze": 3, "prata": 5, "ouro": 8, "diamante": 15}
FISH_MULTIPLIERS = {"tuvira": 1, "carpa": 2, "salmao": 3, "atum": 5, "tubarao": 8, "peixe_lua": 15}

DEFAULT_CONFIG: dict[str, Any] = {
    "coin_name": "coins",
    "coin_emoji": "🪙",
    "casino_min_bet": 10,
    "casino_max_bet": 1000,
    "casino_cooldown": 5,
    "dice_min_bet": 10,
    "dice_max_bet": 1000,
    "dice_cooldown": 5,
    "dice_payout_below7": 2,
    "dice_payout_seven": 5,
    "dice_payout_above7": 2,
    "work_min": 25,
    "work_max": 80,
    "mine_min": 20,
    "mine_max": 60,
    "fish_min": 20,
    "fish_max": 60,
    "daily_min": 100,
    "daily_streak_bonus": 25,
    "daily_streak_cap": 10,
    "work_cooldown": 30,
    "mine_cooldown": 20,
    "fish_cooldown": 20,
    "loan_max": 50000,
    "loan_cooldown": 0,
    "debt_cap": 50000,
    "ore_rates": {"carvao": 45, "ferro": 25, "bronze": 15, "prata": 9, "ouro": 5, "diamante": 1},
    "fish_rates": {"tuvira": 40, "carpa": 25, "salmao": 15, "atum": 10, "tubarao": 7, "peixe_lua": 3},
    "shop": [],
}


def load_store() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("guilds", {})
    data.setdefault("accounts", {})
    return data


def save_store(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def new_account() -> dict:
    return {
        "coins": 0,
        "debt": 0,
        "lifetime_coins": 0,
        "daily_date": "",
        "streak": 0,
        "work_at": 0,
        "mine_at": 0,
        "fish_at": 0,
        "loan_at": 0,
        "casino_at": 0,
        "dice_at": 0,
        "casino_bets": 0,
        "casino_wins": 0,
        "casino_losses": 0,
        "casino_profit": 0,
        "ores": {name: 0 for name in ORE_NAMES},
        "fish": {name: 0 for name in FISH_NAMES},
        "inventory": {},
    }


def utc_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def utc_ordinal(value: str) -> int:
    try:
        return datetime.strptime(value, "%Y-%m-%d").toordinal()
    except ValueError:
        return 0


def parse_rate_map(value: str, names: tuple[str, ...]) -> dict[str, int]:
    rates: dict[str, int] = {}
    for chunk in value.replace(";", ",").split(","):
        chunk = chunk.strip().lower()
        if not chunk:
            continue
        if ":" not in chunk:
            raise ValueError
        name, raw = (part.strip() for part in chunk.split(":", 1))
        if name not in names or not raw.isdigit():
            raise ValueError
        rates[name] = int(raw)
    if set(rates) != set(names):
        raise ValueError
    if any(rate < 1 or rate > 99 for rate in rates.values()):
        raise ValueError
    if sum(rates.values()) != 100:
        raise ValueError
    return rates


def format_rate_map(rates: dict[str, int], labels: dict[str, str]) -> str:
    return ", ".join(f"{labels[name]} {int(rates.get(name, 0))}%" for name in labels)


def coin_label(config: dict[str, Any], amount: int, *, short: bool = False) -> str:
    name = str(config.get("coin_name") or "coins")
    emoji = str(config.get("coin_emoji") or "🪙")
    value = f"{int(amount):,}"
    return f"{emoji} {value}" if short else f"{emoji} {value} {name}"


def weighted_pick(rates: dict[str, int]) -> str:
    roll = random.randint(1, 100)
    total = 0
    for name, rate in rates.items():
        total += int(rate)
        if roll <= total:
            return name
    return next(reversed(rates))


class CoreModal(discord.ui.Modal, title="Minimum and maximum values"):
    work_min = discord.ui.TextInput(label="Minimum /work", max_length=7)
    work_max = discord.ui.TextInput(label="Maximum /work", max_length=7)
    mine_min = discord.ui.TextInput(label="Minimum /mine", max_length=7)
    mine_max = discord.ui.TextInput(label="Maximum /mine", max_length=7)
    fish_min = discord.ui.TextInput(label="Minimum /fish", max_length=7)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.work_min.default = str(config["work_min"])
        self.work_max.default = str(config["work_max"])
        self.mine_min.default = str(config["mine_min"])
        self.mine_max.default = str(config["mine_max"])
        self.fish_min.default = str(config["fish_min"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "work_min": int(self.work_min.value),
                "work_max": int(self.work_max.value),
                "mine_min": int(self.mine_min.value),
                "mine_max": int(self.mine_max.value),
                "fish_min": int(self.fish_min.value),
            }
            if any(value < 1 or value > MAX_BALANCE for value in values.values()):
                raise ValueError
            if values["work_min"] > values["work_max"] or values["mine_min"] > values["mine_max"]:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Use integers from 1 to 1,000,000,000. Minimum cannot exceed maximum.",
                ephemeral=True,
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Work, mining and fishing values saved.", ephemeral=True)


class RewardsModal(discord.ui.Modal, title="Ranges and daily"):
    fish_max = discord.ui.TextInput(label="Maximum /fish", max_length=7)
    daily_min = discord.ui.TextInput(label="Base coins for /daily", max_length=7)
    daily_streak_bonus = discord.ui.TextInput(label="Streak bonus", max_length=7)
    daily_streak_cap = discord.ui.TextInput(label="Bonus cap", max_length=4)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.fish_max.default = str(config["fish_max"])
        self.daily_min.default = str(config["daily_min"])
        self.daily_streak_bonus.default = str(config["daily_streak_bonus"])
        self.daily_streak_cap.default = str(config["daily_streak_cap"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "fish_max": int(self.fish_max.value),
                "daily_min": int(self.daily_min.value),
                "daily_streak_bonus": int(self.daily_streak_bonus.value),
                "daily_streak_cap": int(self.daily_streak_cap.value),
            }
            config = self.cog.config(self.guild_id)
            if any(value < 0 or value > MAX_BALANCE for value in values.values()):
                raise ValueError
            if values["fish_max"] < int(config["fish_min"]) or values["daily_min"] < 1:
                raise ValueError
            if values["daily_streak_cap"] > 365:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Invalid values. Fishing maximum must be greater than minimum.",
                ephemeral=True,
            )
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Ranges and daily saved.", ephemeral=True)


class CooldownModal(discord.ui.Modal, title="Cooldowns"):
    work_cooldown = discord.ui.TextInput(label="/work in seconds", max_length=5)
    mine_cooldown = discord.ui.TextInput(label="/mine in seconds", max_length=5)
    fish_cooldown = discord.ui.TextInput(label="/fish in seconds", max_length=5)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.work_cooldown.default = str(config["work_cooldown"])
        self.mine_cooldown.default = str(config["mine_cooldown"])
        self.fish_cooldown.default = str(config["fish_cooldown"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "work_cooldown": int(self.work_cooldown.value),
                "mine_cooldown": int(self.mine_cooldown.value),
                "fish_cooldown": int(self.fish_cooldown.value),
            }
            if any(value < 0 or value > 86400 for value in values.values()):
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Use 0 to 86400 seconds.", ephemeral=True)
            return
        self.cog.config(self.guild_id).update(values)
        self.cog.save()
        await interaction.response.send_message("Cooldowns saved.", ephemeral=True)


class OreRatesModal(discord.ui.Modal, title="Ore chances"):
    rates = discord.ui.TextInput(
        label="ore:percent",
        placeholder="carvao:45, ferro:25, bronze:15, prata:9, ouro:5, diamante:1",
        style=discord.TextStyle.paragraph,
        max_length=300,
    )

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        rates = cog.config(guild_id)["ore_rates"]
        self.rates.default = ", ".join(f"{name}:{int(rates[name])}" for name in ORE_NAMES)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed = parse_rate_map(self.rates.value, ORE_NAMES)
        except ValueError:
            await interaction.response.send_message(
                "Use all six ores in lowercase with total 100%.", ephemeral=True
            )
            return
        self.cog.config(self.guild_id)["ore_rates"] = parsed
        self.cog.save()
        await interaction.response.send_message("Ore chances saved.", ephemeral=True)


class FishRatesModal(discord.ui.Modal, title="Fish chances"):
    rates = discord.ui.TextInput(
        label="fish:percent",
        placeholder="tuvira:40, carpa:25, salmao:15, atum:10, tubarao:7, peixe_lua:3",
        style=discord.TextStyle.paragraph,
        max_length=300,
    )

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        rates = cog.config(guild_id)["fish_rates"]
        self.rates.default = ", ".join(f"{name}:{int(rates[name])}" for name in FISH_NAMES)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed = parse_rate_map(self.rates.value, FISH_NAMES)
        except ValueError:
            await interaction.response.send_message(
                "Use all six fish in lowercase with total 100%.", ephemeral=True
            )
            return
        self.cog.config(self.guild_id)["fish_rates"] = parsed
        self.cog.save()
        await interaction.response.send_message("Fish chances saved.", ephemeral=True)


class ProductModal(discord.ui.Modal, title="Add product"):
    name = discord.ui.TextInput(label="Product name", max_length=60)
    price = discord.ui.TextInput(label="Price in coins", max_length=9)
    kind = discord.ui.TextInput(label="Type (role or item)", max_length=10)
    role_id = discord.ui.TextInput(label="Role ID", required=False, max_length=20)
    description = discord.ui.TextInput(label="Description", required=False, max_length=100)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        self.kind.default = "cargo"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            price = int(self.price.value)
            if not 1 <= price <= MAX_BALANCE:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Invalid price.", ephemeral=True)
            return
        kind = self.kind.value.strip().lower()
        if kind not in ("cargo", "item"):
            await interaction.response.send_message("Invalid type. Use `cargo` or `item`.", ephemeral=True)
            return
        role_id = 0
        if kind == "cargo":
            raw = self.role_id.value.strip()
            if not raw.isdigit():
                await interaction.response.send_message("Informe o Role ID.", ephemeral=True)
                return
            role_id = int(raw)
            if interaction.guild is None or interaction.guild.get_role(role_id) is None:
                await interaction.response.send_message("Role not found in this server.", ephemeral=True)
                return
        products = self.cog.config(self.guild_id)["shop"]
        if len(products) >= 12:
            await interaction.response.send_message("12-product limit reached.", ephemeral=True)
            return
        products.append(
            {
                "id": self.cog.next_product_id(products),
                "name": self.name.value.strip()[:60],
                "price": price,
                "kind": kind,
                "role_id": role_id,
                "description": self.description.value.strip()[:100],
            }
        )
        self.cog.save()
        await interaction.response.send_message("Product added to shop.", ephemeral=True)


class RemoveProductModal(discord.ui.Modal, title="Remove product"):
    product_id = discord.ui.TextInput(label="Product ID", max_length=4)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not self.product_id.value.strip().isdigit():
            await interaction.response.send_message("Invalid ID.", ephemeral=True)
            return
        wanted = int(self.product_id.value.strip())
        products = self.cog.config(self.guild_id)["shop"]
        before = len(products)
        products[:] = [product for product in products if int(product["id"]) != wanted]
        if len(products) == before:
            await interaction.response.send_message("Product not found.", ephemeral=True)
            return
        self.cog.save()
        await interaction.response.send_message("Product removed.", ephemeral=True)


class CoinModal(discord.ui.Modal, title="Customize coin"):
    coin_name = discord.ui.TextInput(label="Coin name", max_length=24)
    coin_emoji = discord.ui.TextInput(label="Coin emoji", max_length=32)

    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id
        config = cog.config(guild_id)
        self.coin_name.default = str(config["coin_name"])
        self.coin_emoji.default = str(config["coin_emoji"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name = self.coin_name.value.strip()
        emoji = self.coin_emoji.value.strip()
        if not (2 <= len(name) <= 24) or not (1 <= len(emoji) <= 32):
            await interaction.response.send_message("Invalid name.", ephemeral=True)
            return
        config = self.cog.config(self.guild_id)
        config["coin_name"] = name
        config["coin_emoji"] = emoji
        self.cog.save()
        await interaction.response.send_message(
            f"Coin set to {coin_label(config, 1)}.", ephemeral=True
        )


def parse_member_id(guild: discord.Guild, raw: str) -> int | None:
    raw = raw.strip()
    mention = re.fullmatch(r"<@!?(\d+)>", raw)
    if mention:
        return int(mention.group(1))
    return int(raw) if raw.isdigit() else None


class AdminCoinModal(discord.ui.Modal):
    """Admin: give or take coins from a member's account."""

    def __init__(self, cog: "EconomyCog", guild_id: int, mode: str):
        self.mode = mode
        title = "Dar moedas" if mode == "give" else "Tirar moedas"
        super().__init__(title=title)
        self.cog = cog
        self.guild_id = guild_id
        self.member_input = discord.ui.TextInput(label="ID ou menção do membro", max_length=40)
        self.amount_input = discord.ui.TextInput(label="Quantidade", max_length=9)
        self.add_item(self.member_input)
        self.add_item(self.amount_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Only server managers can adjust coins.", ephemeral=True)
            return
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Use this inside a server.", ephemeral=True)
            return
        member_id = parse_member_id(guild, self.member_input.value)
        if member_id is None:
            await interaction.response.send_message("Invalid member ID or mention.", ephemeral=True)
            return
        member = guild.get_member(member_id)
        if member is None:
            try:
                member = await guild.fetch_member(member_id)
            except (discord.NotFound, discord.HTTPException):
                member = None
        if member is None:
            await interaction.response.send_message("Member not found in this server.", ephemeral=True)
            return
        raw_amount = self.amount_input.value.strip()
        if not raw_amount.isdigit():
            await interaction.response.send_message("Amount must be a positive integer.", ephemeral=True)
            return
        amount = int(raw_amount)
        if amount <= 0 or amount > MAX_BALANCE:
            await interaction.response.send_message(f"Amount must be 1 to {MAX_BALANCE}.", ephemeral=True)
            return
        config = self.cog.config(guild.id)
        account = self.cog.account(guild.id, member.id)
        if self.mode == "give":
            granted = self.cog.add_coins(account, amount)
            self.cog.save()
            await interaction.response.send_message(
                f"Gave **{coin_label(config, granted)}** to {member.mention}. "
                f"New balance: {coin_label(config, int(account['coins']))}.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            before = int(account["coins"])
            account["coins"] = max(0, before - amount)
            removed = before - int(account["coins"])
            self.cog.mark_dirty()
            self.cog.save()
            await interaction.response.send_message(
                f"Removed **{coin_label(config, removed)}** from {member.mention}. "
                f"New balance: {coin_label(config, int(account['coins']))}.",
                allowed_mentions=discord.AllowedMentions.none(),
            )


class EconomyActionSelect(discord.ui.Select):
    def __init__(self, cog: "EconomyCog", guild_id: int):
        self.cog = cog
        self.guild_id = guild_id
        options = [
            discord.SelectOption(label="Minimums", value="core", description="Min/max de work, mine e fish", emoji="📊"),
            discord.SelectOption(label="Daily", value="rewards", description="Configurar recompensa diária/streak", emoji="📅"),
            discord.SelectOption(label="Cooldowns", value="cooldowns", description="Cooldowns de work/mine/fish", emoji="⏱️"),
            discord.SelectOption(label="Ores", value="ores", description="Chances de minérios", emoji="⛏️"),
            discord.SelectOption(label="Fish", value="fish", description="Chances de peixes", emoji="🎣"),
            discord.SelectOption(label="Adicionar produto", value="add_product", description="Cadastrar item na loja", emoji="➕"),
            discord.SelectOption(label="Remover produto", value="remove_product", description="Remover item da loja por ID", emoji="➖"),
            discord.SelectOption(label="Coin", value="coin", description="Nome/emoji da moeda", emoji="🪙"),
            discord.SelectOption(label="Dar moedas", value="admin_give", description="Adicionar moedas a um membro", emoji="💰"),
            discord.SelectOption(label="Tirar moedas", value="admin_take", description="Remover moedas de um membro", emoji="🧾"),
            discord.SelectOption(label="Atualizar painel", value="refresh", description="Recarregar o painel", emoji="🔄"),
        ]
        super().__init__(placeholder="Escolha uma configuração...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if not isinstance(view, EconomyDashboard) or not await view.manager(interaction):
            return
        action = self.values[0]
        if action == "core":
            await interaction.response.send_modal(CoreModal(self.cog, self.guild_id))
        elif action == "rewards":
            await interaction.response.send_modal(RewardsModal(self.cog, self.guild_id))
        elif action == "cooldowns":
            await interaction.response.send_modal(CooldownModal(self.cog, self.guild_id))
        elif action == "ores":
            await interaction.response.send_modal(OreRatesModal(self.cog, self.guild_id))
        elif action == "fish":
            await interaction.response.send_modal(FishRatesModal(self.cog, self.guild_id))
        elif action == "add_product":
            await interaction.response.send_modal(ProductModal(self.cog, self.guild_id))
        elif action == "remove_product":
            await interaction.response.send_modal(RemoveProductModal(self.cog, self.guild_id))
        elif action == "coin":
            await interaction.response.send_modal(CoinModal(self.cog, self.guild_id))
        elif action == "admin_give":
            await interaction.response.send_modal(AdminCoinModal(self.cog, self.guild_id, "give"))
        elif action == "admin_take":
            await interaction.response.send_modal(AdminCoinModal(self.cog, self.guild_id, "take"))
        elif action == "refresh":
            await interaction.response.edit_message(
                embed=self.cog.dashboard_embed(self.guild_id),
                view=EconomyDashboard(self.cog, self.guild_id),
            )


class EconomyDashboard(discord.ui.View):
    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.add_item(EconomyActionSelect(cog, guild_id))
        add_language_button(self, guild_id)

    async def manager(self, interaction: discord.Interaction) -> bool:
        if not is_server_manager(interaction):
            await interaction.response.send_message("Somente gerentes podem configurar a economia.", ephemeral=True)
            return False
        return True


class ShopBuySelect(discord.ui.Select):
    def __init__(self, cog: "EconomyCog", guild_id: int, page: int = 0):
        self.cog = cog
        self.guild_id = guild_id
        self.page = page
        config = cog.config(guild_id)
        products = config["shop"]
        per_page = 25
        start = page * per_page
        chunk = products[start:start + per_page]
        options: list[discord.SelectOption] = []
        for product in chunk:
            price = coin_label(config, int(product["price"]), short=True)
            label = f"{product['name']} — {price}"[:100]
            detail = (product.get("description") or "").strip()
            if not detail:
                detail = f"Cargo <@&{product['role_id']}>" if product["kind"] == "cargo" and product.get("role_id") else str(product.get("kind", "item"))
            options.append(discord.SelectOption(
                label=label,
                value=str(product["id"]),
                description=detail[:100],
                emoji=str(config.get("coin_emoji") or "🪙")[:2],
            ))
        if not options:
            options = [discord.SelectOption(label="Nenhum produto disponível", value="none", description="Sem itens na loja")]
        super().__init__(
            placeholder="Pick an item to buy...",
            min_values=1,
            max_values=1,
            options=options,
            disabled=not products,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.values[0] == "none":
            await interaction.response.send_message("No products available.", ephemeral=True)
            return
        product_id = int(self.values[0])
        result = await self.cog.buy(interaction.guild, interaction.user, product_id)
        if interaction.response.is_done():
            await interaction.followup.send(result, ephemeral=True)
        else:
            await interaction.response.send_message(result, ephemeral=True)


class ShopPickerView(discord.ui.View):
    def __init__(self, cog: "EconomyCog", guild_id: int, page: int = 0):
        super().__init__(timeout=180)
        self.cog = cog
        self.guild_id = guild_id
        self.page = page
        products = cog.config(guild_id)["shop"]
        self.total_pages = max(1, (len(products) + 24) // 25)
        self.add_item(ShopBuySelect(cog, guild_id, page))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_pages = self.total_pages > 1
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "shop_prev":
                    child.disabled = self.page <= 0
                    if not has_pages:
                        child.disabled = True
                elif child.custom_id == "shop_next":
                    child.disabled = self.page >= self.total_pages - 1
                    if not has_pages:
                        child.disabled = True

    @discord.ui.button(label="◀ Anterior", style=discord.ButtonStyle.secondary, custom_id="shop_prev", row=1)
    async def prev_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        await interaction.response.edit_message(view=ShopPickerView(self.cog, self.guild_id, self.page))

    @discord.ui.button(label="Próxima ▶", style=discord.ButtonStyle.secondary, custom_id="shop_next", row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.page = min(self.total_pages - 1, self.page + 1)
        await interaction.response.edit_message(view=ShopPickerView(self.cog, self.guild_id, self.page))


class ShopView(discord.ui.View):
    def __init__(self, cog: "EconomyCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id

    @discord.ui.button(label="Escolher item", emoji="🛒", style=discord.ButtonStyle.success)
    async def pick_item(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        config = self.cog.config(self.guild_id)
        if not config["shop"]:
            await interaction.response.send_message("Nenhum produto cadastrado no momento.", ephemeral=True)
            return
        view = ShopPickerView(self.cog, self.guild_id, page=0)
        # Hide pagination buttons when only one page to keep it compact.
        if view.total_pages <= 1:
            for child in list(view.children):
                if isinstance(child, discord.ui.Button):
                    view.remove_item(child)
        await interaction.response.send_message(
            content="Escolha o item que deseja comprar:",
            view=view,
            ephemeral=True,
        )


class EconomyCog(commands.Cog):
    casino = app_commands.Group(name="casino", description="Jogue dados e aposte no total.")
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = load_store()
        self.dirty = False
        self.save_task = asyncio.create_task(self.save_loop())

    def save(self) -> None:
        save_store(self.data)
        self.dirty = False

    async def save_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(SAVE_INTERVAL)
                if self.dirty:
                    self.save()
        except asyncio.CancelledError:
            self.save()
            raise

    async def cog_unload(self) -> None:
        self.save_task.cancel()

    def mark_dirty(self) -> None:
        self.dirty = True

    def config(self, guild_id: int) -> dict:
        config = self.data.setdefault("guilds", {}).setdefault(str(guild_id), deepcopy(DEFAULT_CONFIG))
        for key, value in DEFAULT_CONFIG.items():
            config.setdefault(key, deepcopy(value))
        for key in ("ore_rates", "fish_rates"):
            defaults = DEFAULT_CONFIG[key]
            current = config.get(key)
            if not isinstance(current, dict) or set(current) != set(defaults):
                config[key] = deepcopy(defaults)
        if not isinstance(config.get("shop"), list):
            config["shop"] = []
        for key in (
            "casino_min_bet", "casino_max_bet", "casino_cooldown",
            "dice_min_bet", "dice_max_bet", "dice_cooldown",
            "dice_payout_below7", "dice_payout_seven", "dice_payout_above7",
            "loan_max", "loan_cooldown", "debt_cap",
        ):
            try:
                config[key] = int(config[key])
            except (TypeError, ValueError):
                config[key] = int(DEFAULT_CONFIG[key])
        if not str(config.get("coin_name") or "").strip():
            config["coin_name"] = DEFAULT_CONFIG["coin_name"]
        if not str(config.get("coin_emoji") or "").strip():
            config["coin_emoji"] = DEFAULT_CONFIG["coin_emoji"]
        return config

    def account(self, guild_id: int, user_id: int) -> dict:
        accounts = self.data.setdefault("accounts", {}).setdefault(str(guild_id), {})
        account = accounts.setdefault(str(user_id), new_account())
        for key, value in new_account().items():
            account.setdefault(key, deepcopy(value))
        for key in ("ores", "fish", "inventory"):
            if not isinstance(account.get(key), dict):
                account[key] = {}
            for name, amount in new_account()[key].items():
                account[key].setdefault(name, deepcopy(amount))
        for key in ("casino_at", "casino_bets", "casino_wins", "casino_losses", "casino_profit", "debt", "loan_at", "dice_at"):
            try:
                account[key] = int(account[key])
            except (TypeError, ValueError):
                account[key] = int(new_account()[key])
        return account

    def next_product_id(self, products: list[dict]) -> int:
        used = {int(product.get("id", 0)) for product in products}
        return next(index for index in range(1, 13) if index not in used)

    def add_coins(self, account: dict, amount: int) -> int:
        before = int(account.get("coins", 0))
        granted = min(max(0, amount), MAX_BALANCE - before)
        account["coins"] = before + granted
        account["lifetime_coins"] = int(account.get("lifetime_coins", 0)) + granted
        self.mark_dirty()
        return granted

    def cooldown_remaining(self, account: dict, field: str, seconds: int) -> int:
        import time

        return max(0, int(account.get(field, 0)) + int(seconds) - int(time.time()))

    def mark_now(self, account: dict, field: str) -> None:
        import time

        account[field] = int(time.time())

    async def award_gamification_xp(self, interaction: discord.Interaction, amount: int) -> None:
        cog = self.bot.get_cog("GamificationCog")
        if cog is None or interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return
        account = cog.account(interaction.guild.id, interaction.user.id)
        account["daily_date"] = utc_date()
        account["stats"]["dailies"] = int(account["stats"].get("dailies", 0)) + 1
        cog.bump(account, "dailies")
        await cog.award_xp(account, interaction.guild, interaction.user, amount)
        cog.save()

    def dashboard_embed(self, guild_id: int) -> discord.Embed:
        config = self.config(guild_id)
        embed = discord.Embed(title="King XF economy panel", color=discord.Color.gold())
        embed.description = "Configure all minimums, chances, coin, dice and shop products."
        embed.add_field(
            name="Coin",
            value=f"{config['coin_emoji']} `{config['coin_name']}`",
            inline=True,
        )
        embed.add_field(
            name="Dice",
            value=(
                f"Bet: {coin_label(config, int(config['dice_min_bet']))} a "
                f"{coin_label(config, int(config['dice_max_bet']))}\n"
                f"Cooldown: {int(config['dice_cooldown'])}s · "
                f"below 7 ×{int(config['dice_payout_below7'])} · "
                f"exactly 7 ×{int(config['dice_payout_seven'])} · "
                f"above 7 ×{int(config['dice_payout_above7'])}"
            ),
            inline=False,
        )
        embed.add_field(
            name="Earnings",
            value=(
                f"/work: {config['work_min']}–{config['work_max']}\n"
                f"/mine: {config['mine_min']}–{config['mine_max']}\n"
                f"/fish: {config['fish_min']}–{config['fish_max']}\n"
                f"/daily: {config['daily_min']} + {config['daily_streak_bonus']} per streak "
                f"(max. {config['daily_streak_cap']})"
            ),
            inline=False,
        )
        embed.add_field(
            name="Cooldowns",
            value=(
                f"work {config['work_cooldown']}s · mine {config['mine_cooldown']}s · "
                f"fish {config['fish_cooldown']}s"
            ),
            inline=False,
        )
        embed.add_field(name="Ores", value=format_rate_map(config["ore_rates"], ORE_LABELS), inline=False)
        embed.add_field(name="Fish", value=format_rate_map(config["fish_rates"], FISH_LABELS), inline=False)
        products = config["shop"]
        product_lines = [
            f"`{product['id']}` {product['name']} — {coin_label(config, int(product['price']))}"
            for product in products
        ]
        embed.add_field(
            name="Loja",
            value="\n".join(product_lines) if product_lines else "No products registered.",
            inline=False,
        )
        embed.set_footer(text="King XF • renewed panel")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def wallet_embed(self, guild_id: int, user: discord.abc.User) -> discord.Embed:
        account = self.account(guild_id, user.id)
        config = self.config(guild_id)
        coins = int(account["coins"])
        debt = int(account.get("debt", 0))
        net = coins - debt
        color = discord.Color.red() if net < 0 else discord.Color.gold()
        embed = discord.Embed(title=f"Wallet of {user.display_name}", color=color)
        embed.set_thumbnail(url=user.display_avatar.url)
        embed.add_field(name="Balance", value=coin_label(config, coins), inline=True)
        embed.add_field(name="Total earned", value=coin_label(config, int(account['lifetime_coins'])), inline=True)
        embed.add_field(name="Streak", value=f"{int(account['streak'])} day(s)", inline=True)
        embed.add_field(name="Bank debt", value=coin_label(config, debt), inline=True)
        embed.add_field(name="Net balance", value=coin_label(config, net), inline=True)
        if net < 0:
            embed.set_footer(text="Negative balance: pay your loan to return to positive.")
        return embed

    @app_commands.command(name="ecodashboard", description="Configure the economy, earnings and shop.")
    async def ecodashboard(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_server_manager(interaction):
            await interaction.response.send_message("You need Manage Server to open this panel.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild.id),
            view=EconomyDashboard(self, interaction.guild.id),
            ephemeral=True,
        )

    @app_commands.command(name="work", description="Work and earn server coins.")
    async def work(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        remaining = self.cooldown_remaining(account, "work_at", config["work_cooldown"])
        if remaining:
            await interaction.response.send_message(f"Come back in {remaining}s to work again.", ephemeral=True)
            return
        reward = random.randint(int(config["work_min"]), int(config["work_max"]))
        granted = self.add_coins(account, reward)
        self.mark_now(account, "work_at")
        self.save()
        await interaction.response.send_message(
            f"You worked and earned **{coin_label(config, granted)}**."
        )

    @app_commands.command(name="mine", description="Mine ores and sell for coins.")
    async def mine(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        remaining = self.cooldown_remaining(account, "mine_at", config["mine_cooldown"])
        if remaining:
            await interaction.response.send_message(f"Come back in {remaining}s to mine again.", ephemeral=True)
            return
        ore = weighted_pick(config["ore_rates"])
        base = random.randint(int(config["mine_min"]), int(config["mine_max"]))
        reward = min(MAX_BALANCE, base * ORE_MULTIPLIERS[ore])
        granted = self.add_coins(account, reward)
        account["ores"][ore] = int(account["ores"].get(ore, 0)) + 1
        self.mark_now(account, "mine_at")
        self.save()
        await interaction.response.send_message(
            f"You found **{ORE_LABELS[ore]}** and sold it for **{coin_label(config, granted)}**."
        )

    @app_commands.command(name="fish", description="Catch fish and sell for coins.")
    async def fish(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        remaining = self.cooldown_remaining(account, "fish_at", config["fish_cooldown"])
        if remaining:
            await interaction.response.send_message(f"Come back in {remaining}s to fish again.", ephemeral=True)
            return
        fish = weighted_pick(config["fish_rates"])
        base = random.randint(int(config["fish_min"]), int(config["fish_max"]))
        reward = min(MAX_BALANCE, base * FISH_MULTIPLIERS[fish])
        granted = self.add_coins(account, reward)
        account["fish"][fish] = int(account["fish"].get(fish, 0)) + 1
        self.mark_now(account, "fish_at")
        self.save()
        await interaction.response.send_message(
            f"You caught **{FISH_LABELS[fish]}** and sold it for **{coin_label(config, granted)}**."
        )

    @app_commands.command(name="daily", description="Claim daily coins and increase your streak.")
    async def daily(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        today = utc_date()
        if account["daily_date"] == today:
            await interaction.response.send_message("You already claimed today's daily.", ephemeral=True)
            return
        last = str(account.get("daily_date", ""))
        streak = int(account.get("streak", 0))
        if last:
            difference = datetime.now(timezone.utc).toordinal() - utc_ordinal(last)
            streak = streak + 1 if difference == 1 else 1
        else:
            streak = 1
        bonus_steps = min(streak - 1, int(config["daily_streak_cap"]))
        reward = int(config["daily_min"]) + bonus_steps * int(config["daily_streak_bonus"])
        account["daily_date"] = today
        account["streak"] = streak
        granted = self.add_coins(account, reward)
        self.save()
        gamification = self.bot.get_cog("GamificationCog")
        xp_amount = int(gamification.config(interaction.guild.id)["daily_xp"]) if gamification else 0
        if xp_amount:
            await self.award_gamification_xp(interaction, xp_amount)
        await interaction.response.send_message(
            f"Daily claimed: **{coin_label(config, granted)}**. Streak: **{streak} day(s)**."
        )

    @casino.command(name="dice", description="Roll two dice and bet on the total.")
    @app_commands.describe(bet="Bet amount", choice="Below 7, exactly 7, or above 7")
    @app_commands.choices(choice=[
        app_commands.Choice(name="Below 7", value="below7"),
        app_commands.Choice(name="Exactly 7", value="seven"),
        app_commands.Choice(name="Above 7", value="above7"),
    ])
    async def dice(
        self,
        interaction: discord.Interaction,
        bet: app_commands.Range[int, 1, MAX_BALANCE],
        choice: str,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        minimum = int(config["dice_min_bet"])
        maximum = int(config["dice_max_bet"])
        if bet < minimum or bet > maximum:
            await interaction.response.send_message(f"Bet between {coin_label(config, minimum)} and {coin_label(config, maximum)}.", ephemeral=True)
            return
        if int(account["coins"]) < bet:
            await interaction.response.send_message(f"Balance insuficiente: {coin_label(config, int(account['coins']))}.", ephemeral=True)
            return
        remaining = self.cooldown_remaining(account, "dice_at", int(config["dice_cooldown"]))
        if remaining:
            await interaction.response.send_message(f"Wait {remaining}s to bet again.", ephemeral=True)
            return

        d1 = random.randint(1, 6)
        d2 = random.randint(1, 6)
        total = d1 + d2

        won = False
        multiplier = 0
        if choice == "below7" and total < 7:
            won = True
            multiplier = int(config["dice_payout_below7"])
        elif choice == "seven" and total == 7:
            won = True
            multiplier = int(config["dice_payout_seven"])
        elif choice == "above7" and total > 7:
            won = True
            multiplier = int(config["dice_payout_above7"])

        account["coins"] = int(account["coins"]) - bet
        self.mark_now(account, "dice_at")
        self.mark_dirty()

        if won:
            payout = min(MAX_BALANCE, bet * multiplier)
            granted = self.add_coins(account, payout)
            account["casino_wins"] = int(account.get("casino_wins", 0)) + 1
            account["casino_profit"] = int(account.get("casino_profit", 0)) + granted - bet
            self.save()
            label = "below 7" if choice == "below7" else "exactly 7" if choice == "seven" else "above 7"
            await interaction.response.send_message(
                f"🎲 {d1} + {d2} = **{total}** ({label}). You won **{coin_label(config, granted)}**!"
            )
        else:
            account["casino_losses"] = int(account.get("casino_losses", 0)) + 1
            account["casino_profit"] = int(account.get("casino_profit", 0)) - bet
            self.save()
            await interaction.response.send_message(
                f"🎲 {d1} + {d2} = **{total}**. You lost {coin_label(config, bet)}."
            )

    @app_commands.command(name="wallet", description="See your balance or another member's.")
    @app_commands.describe(member="Optional member")
    async def wallet(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        target = member or interaction.user
        await interaction.response.send_message(
            embed=self.wallet_embed(interaction.guild.id, target),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="ecoranking", description="See the server coin ranking.")
    async def ecoranking(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        accounts = self.data.get("accounts", {}).get(str(interaction.guild.id), {})
        ranking = sorted(
            accounts.items(),
            key=lambda pair: int(pair[1].get("coins", 0)) - int(pair[1].get("debt", 0)),
            reverse=True,
        )[:10]
        config = self.config(interaction.guild.id)
        lines = [
            f"**{index}.** <@{user_id}> — "
            f"{coin_label(config, int(data.get('coins', 0)) - int(data.get('debt', 0)))}"
            for index, (user_id, data) in enumerate(ranking, 1)
        ]
        embed = discord.Embed(title=f"{config['coin_name']} ranking", color=discord.Color.gold())
        embed.description = "\n".join(lines) if lines else "No coins registered yet."
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="inventory", description="See your ores, fish and purchased items.")
    async def inventory(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        account = self.account(interaction.guild.id, interaction.user.id)
        embed = discord.Embed(title="Your inventory", color=discord.Color.blurple())
        embed.add_field(
            name="Ores",
            value="\n".join(f"{ORE_LABELS[name]}: {int(account['ores'].get(name, 0))}" for name in ORE_NAMES),
            inline=True,
        )
        embed.add_field(
            name="Fish",
            value="\n".join(f"{FISH_LABELS[name]}: {int(account['fish'].get(name, 0))}" for name in FISH_NAMES),
            inline=True,
        )
        bought = account.get("inventory", {})
        embed.add_field(
            name="Purchased items",
            value="\n".join(f"{name} ×{amount}" for name, amount in bought.items()) or "None",
            inline=False,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="shop", description="Open the server coin shop.")
    async def shop(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        embed = discord.Embed(title="🛒 XF-Store", color=discord.Color.from_rgb(47, 49, 54))
        embed.set_author(name=f"{interaction.guild.name} Store" if interaction.guild else "XF-Store")
        if config["shop"]:
            lines: list[str] = []
            for product in config["shop"]:
                price = coin_label(config, int(product["price"]))
                name = str(product.get("name") or "Item")
                kind = str(product.get("kind") or "item")
                role_id = int(product.get("role_id") or 0)
                if kind == "cargo" and role_id:
                    lines.append(f"**{name}** — {price}\nRole: <@&{role_id}>")
                else:
                    desc = str(product.get("description") or kind)
                    lines.append(f"**{name}** — {price}\n{desc}")
            embed.description = "\n\n".join(lines)
            embed.set_footer(text="Use o botão abaixo para abrir a seleção e comprar um item • /buy <id> também funciona")
        else:
            embed.description = "Nenhum produto cadastrado. Um gerente pode cadastrar pelo `/ecodashboard`."
            embed.set_footer(text="Loja vazia")
        await interaction.response.send_message(
            embed=embed,
            view=ShopView(self, interaction.guild.id),
            ephemeral=False,
        )

    @app_commands.command(name="buy", description="Buy a shop product by ID.")
    @app_commands.describe(product_id="Product ID mostrado no /shop")
    async def buy_command(self, interaction: discord.Interaction, product_id: int) -> None:
        result = await self.buy(interaction.guild, interaction.user, product_id)
        await interaction.response.send_message(result, ephemeral=True)

    async def buy(
        self,
        guild: discord.Guild | None,
        user: discord.abc.User,
        product_id: int,
    ) -> str:
        if guild is None:
            return "Use the shop inside a server."
        config = self.config(guild.id)
        product = next((item for item in config["shop"] if int(item["id"]) == product_id), None)
        if product is None:
            return "Product not found."
        account = self.account(guild.id, user.id)
        price = int(product["price"])
        if price <= 0:
            return "Invalid product."
        if int(account["coins"]) < price:
            return f"You don't have enough {config['coin_name']}."
        role = None
        member = None
        if product["kind"] == "cargo":
            role = guild.get_role(int(product["role_id"]))
            member = guild.get_member(user.id)
            if role is None or member is None:
                return "Role unavailable right now; nothing was charged."
            if guild.me is None or role >= guild.me.top_role or not guild.me.guild_permissions.manage_roles:
                return "I don't have permission to assign that role. Contact the staff."
        account["coins"] = int(account["coins"]) - price
        if product["kind"] == "cargo":
            try:
                await member.add_roles(role, reason="King XF shop purchase")
            except (discord.Forbidden, discord.HTTPException):
                account["coins"] = int(account["coins"]) + price
                return "Couldn't assign the role; nothing was charged."
        else:
            name = str(product["name"])
            bought = account.setdefault("inventory", {})
            bought[name] = int(bought.get(name, 0)) + 1
        self.save()
        return f"Purchase complete: **{product['name']}**."

    @app_commands.command(name="pay", description="Transfer coins to another member.")
    @app_commands.describe(member="Who will receive", amount="Coin amount")
    async def pay(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 1, MAX_BALANCE],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if member.id == interaction.user.id:
            await interaction.response.send_message("You can't transfer to yourself.", ephemeral=True)
            return
        if member.bot:
            await interaction.response.send_message("Bots don't receive coins.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        sender = self.account(interaction.guild.id, interaction.user.id)
        receiver = self.account(interaction.guild.id, member.id)
        if int(sender["coins"]) < amount:
            await interaction.response.send_message(
                f"Insufficient balance. You have {coin_label(config, int(sender['coins']))}.",
                ephemeral=True,
            )
            return
        room = MAX_BALANCE - int(receiver["coins"])
        if room <= 0:
            await interaction.response.send_message(
                "The receiver's balance is already at maximum.", ephemeral=True
            )
            return
        actual = min(amount, room)
        sender["coins"] = int(sender["coins"]) - actual
        granted = self.add_coins(receiver, actual)
        self.mark_dirty()
        self.save()
        note = "" if actual == amount else f" (the rest didn't go through: recipient balance cap)"
        await interaction.response.send_message(
            f"You transferred **{coin_label(config, granted)}** to {member.mention}{note}.\n"
            f"Your balance now: {coin_label(config, int(sender['coins']))}.",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="loan", description="Take a coin loan from the bank.")
    @app_commands.describe(amount="How much you want to borrow")
    async def loan(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, MAX_BALANCE],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        max_loan = int(config["loan_max"])
        debt_cap = int(config["debt_cap"])
        debt = int(account.get("debt", 0))
        if amount > max_loan:
            await interaction.response.send_message(
                f"Maximum per loan is {coin_label(config, max_loan)}.", ephemeral=True
            )
            return
        if debt + amount > debt_cap:
            await interaction.response.send_message(
                f"Debt limit reached ({coin_label(config, debt_cap)}). "
                f"Your current debt: {coin_label(config, debt)}.",
                ephemeral=True,
            )
            return
        if int(account["coins"]) + amount > MAX_BALANCE:
            await interaction.response.send_message(
                "Your balance would hit the cap; request a smaller amount.", ephemeral=True
            )
            return
        cooldown = int(config["loan_cooldown"])
        if cooldown:
            remaining = self.cooldown_remaining(account, "loan_at", cooldown)
            if remaining:
                await interaction.response.send_message(
                    f"Wait {remaining}s to take another loan.", ephemeral=True
                )
                return
        granted = self.add_coins(account, amount)
        account["debt"] = debt + amount
        self.mark_now(account, "loan_at")
        self.save()
        await interaction.response.send_message(
            f"🏦 O banco emprestou **{coin_label(config, granted)}**.\n"
            f"Balance: {coin_label(config, int(account['coins']))} · "
            f"Debt: {coin_label(config, int(account['debt']))}.\n"
            f"Use `/repay` to pay."
        )

    @app_commands.command(name="repay", description="Pay back the bank loan.")
    @app_commands.describe(amount="How much to pay (empty = pay everything you can)")
    async def repay(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, MAX_BALANCE] | None = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        debt = int(account.get("debt", 0))
        if debt <= 0:
            await interaction.response.send_message("You have no debt with the bank.", ephemeral=True)
            return
        wanted = debt if amount is None else min(amount, debt)
        pay_amount = min(wanted, int(account["coins"]))
        if pay_amount <= 0:
            await interaction.response.send_message(
                f"You have no coins to pay. Current debt: {coin_label(config, debt)}.",
                ephemeral=True,
            )
            return
        account["coins"] = int(account["coins"]) - pay_amount
        account["debt"] = debt - pay_amount
        self.mark_dirty()
        self.save()
        remaining = int(account["debt"])
        if remaining <= 0:
            await interaction.response.send_message(
                f"✅ Loan paid off! You paid {coin_label(config, pay_amount)}."
            )
        else:
            await interaction.response.send_message(
                f"You paid {coin_label(config, pay_amount)}. "
                f"Remaining debt: {coin_label(config, remaining)} · "
                f"Balance: {coin_label(config, int(account['coins']))}."
            )

    @app_commands.command(name="ecoadmin", description="(Managers) Give or take coins from a member.")
    @app_commands.describe(member="Member", amount="Amount", action="Give or take")
    @app_commands.choices(action=[
        app_commands.Choice(name="Dar moedas", value="give"),
        app_commands.Choice(name="Tirar moedas", value="take"),
    ])
    async def ecoadmin(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 1, MAX_BALANCE],
        action: str,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        if not is_server_manager(interaction):
            await interaction.response.send_message("Only server managers can adjust coins.", ephemeral=True)
            return
        if member.bot:
            await interaction.response.send_message("Bots don't have economy accounts.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, member.id)
        if action == "give":
            granted = self.add_coins(account, amount)
            self.save()
            await interaction.response.send_message(
                f"Gave **{coin_label(config, granted)}** to {member.mention}. "
                f"New balance: {coin_label(config, int(account['coins']))}.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            before = int(account["coins"])
            account["coins"] = max(0, before - amount)
            removed = before - int(account["coins"])
            self.mark_dirty()
            self.save()
            await interaction.response.send_message(
                f"Removed **{coin_label(config, removed)}** from {member.mention}. "
                f"New balance: {coin_label(config, int(account['coins']))}.",
                allowed_mentions=discord.AllowedMentions.none(),
            )

    @app_commands.command(name="bank", description="See bank rules and your debt.")
    async def bank(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
            return
        config = self.config(interaction.guild.id)
        account = self.account(interaction.guild.id, interaction.user.id)
        coins = int(account["coins"])
        debt = int(account.get("debt", 0))
        net = coins - debt
        embed = discord.Embed(
            title="🏦 King XF Bank",
            color=discord.Color.red() if net < 0 else discord.Color.blurple(),
        )
        embed.add_field(name="Maximum loan", value=coin_label(config, int(config["loan_max"])), inline=True)
        embed.add_field(name="Debt cap", value=coin_label(config, int(config["debt_cap"])), inline=True)
        embed.add_field(name="Cooldown", value=f"{int(config['loan_cooldown'])}s", inline=True)
        embed.add_field(name="Seu saldo", value=coin_label(config, coins), inline=True)
        embed.add_field(name="Your debt", value=coin_label(config, debt), inline=True)
        embed.add_field(name="Net balance", value=coin_label(config, net), inline=True)
        embed.description = (
            "`/loan` — pegue moedas emprestadas\n"
            "`/repay` — pay back the debt\n"
            "`/pay` — transfer coins to another member"
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EconomyCog(bot))
