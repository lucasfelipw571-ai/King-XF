import asyncio
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import aiohttp
from aiohttp import web
import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button


DATA_FILE = Path(__file__).resolve().parent / "mercadopago_store_data.json"
PREFERENCES_URL = "https://api.mercadopago.com/checkout/preferences"
PAYMENT_URL = "https://api.mercadopago.com/v1/payments/"
MAX_PRODUCTS = 25
MAX_CART_PRODUCTS = 10
MAX_QUANTITY = 99


def load_store() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"guilds": {}, "orders": {}, "processed_notifications": []}
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}, "orders": {}, "processed_notifications": []}


def save_store(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def can_manage_store(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        )
    )


def parse_brl_amount(value: str) -> int | None:
    try:
        amount = Decimal(value.strip().replace(",", "."))
    except InvalidOperation:
        return None
    if amount < Decimal("0.50") or amount > Decimal("999999.99"):
        return None
    cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return cents if cents >= 50 else None


def format_brl(amount_cents: int) -> str:
    return f"R$ {amount_cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def safe_thread_name(name: str, order_id: str) -> str:
    cleaned = re.sub(r"[^a-z0-9-]", "-", name.casefold())
    cleaned = re.sub(r"-+", "-", cleaned).strip("-") or "customer"
    return f"order-{cleaned[:45]}-{order_id[-6:]}"[:100]


def verify_webhook_signature(
    *, secret: str, signature: str, request_id: str, payment_id: str
) -> bool:
    fields: dict[str, str] = {}
    for value in signature.split(","):
        key, separator, item = value.strip().partition("=")
        if separator and key and item:
            fields[key] = item
    timestamp = fields.get("ts")
    remote_hash = fields.get("v1")
    if not timestamp or not remote_hash:
        return False
    manifest = f"id:{payment_id.lower()};request-id:{request_id};ts:{timestamp};"
    expected = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, remote_hash)


class ProductModal(discord.ui.Modal, title="Adicionar produto Mercado Pago"):
    product_name = discord.ui.TextInput(label="Nome do produto", placeholder="VIP Gold", max_length=80)
    price = discord.ui.TextInput(label="Preço em reais", placeholder="19,90", max_length=12)
    description = discord.ui.TextInput(
        label="Descrição", style=discord.TextStyle.paragraph, required=False, max_length=500
    )

    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int):
        super().__init__()
        self.cog = cog
        self.guild_id = guild_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not can_manage_store(interaction):
            await interaction.response.send_message("Only server managers can add products.", ephemeral=True)
            return
        amount_cents = parse_brl_amount(str(self.price.value))
        name = str(self.product_name.value).strip()
        if not name or amount_cents is None:
            await interaction.response.send_message(
                "Use a product name and a price of at least R$ 0,50, for example `19,90`.", ephemeral=True
            )
            return
        try:
            product_id = self.cog.add_product(
                self.guild_id, name=name, description=str(self.description.value).strip(), amount_cents=amount_cents
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            f"Produto salvo com ID `{product_id}`. Ele aparecerá no carrinho quando a loja for publicada.", ephemeral=True
        )


class ProductRemoveSelect(discord.ui.Select):
    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int):
        self.cog = cog
        self.guild_id = guild_id
        options = [
            discord.SelectOption(
                label=product["name"][:100],
                description=f"{format_brl(int(product['amount_cents']))} • {product_id}"[:100],
                value=product_id,
            )
            for product_id, product in cog.products(guild_id, include_inactive=False)
        ]
        super().__init__(placeholder="Selecione o produto para desativar", options=options[:25], min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_store(interaction):
            await interaction.response.send_message("Only server managers can change the store.", ephemeral=True)
            return
        product = self.cog.guild_config(self.guild_id).get("products", {}).get(self.values[0])
        if not product:
            await interaction.response.send_message("Esse produto não existe mais.", ephemeral=True)
            return
        product["active"] = False
        self.cog.save()
        await interaction.response.send_message(
            f"**{product['name']}** não aparecerá em novos carrinhos.", ephemeral=True
        )


class ProductRemoveView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int):
        super().__init__(timeout=180)
        self.add_item(ProductRemoveSelect(cog, guild_id))


class SalesChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int, *, purpose: str):
        placeholder = "Selecione o canal onde os tópicos de pedido serão criados" if purpose == "orders" else "Selecione o canal privado de registros de venda"
        super().__init__(placeholder=placeholder, channel_types=[discord.ChannelType.text], min_values=1, max_values=1)
        self.cog = cog
        self.guild_id = guild_id
        self.purpose = purpose

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_store(interaction):
            await interaction.response.send_message("Only server managers can change the store.", ephemeral=True)
            return
        key = "order_channel_id" if self.purpose == "orders" else "log_channel_id"
        self.cog.guild_config(self.guild_id)[key] = self.values[0].id
        self.cog.save()
        message = "Order channel saved." if self.purpose == "orders" else "Sales log channel saved."
        await interaction.response.send_message(message, ephemeral=True)


class SalesChannelView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int, *, purpose: str):
        super().__init__(timeout=180)
        self.add_item(SalesChannelSelect(cog, guild_id, purpose=purpose))


class CheckoutLinkView(discord.ui.View):
    def __init__(self, url: str):
        super().__init__(timeout=1800)
        self.add_item(discord.ui.Button(label="Open Mercado Pago checkout", style=discord.ButtonStyle.link, url=url))


class StoreFrontView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        button = discord.ui.Button(
            label="Start an Order", emoji="🛒", style=discord.ButtonStyle.success,
            custom_id=f"kingxf:mercadopago:open:{guild_id}",
        )
        button.callback = self.open_order
        self.add_item(button)

    async def open_order(self, interaction: discord.Interaction) -> None:
        await self.cog.start_order(interaction, self.guild_id)


class CartProductSelect(discord.ui.Select):
    def __init__(self, cog: "MercadoPagoStoreCog", order_id: str):
        self.cog = cog
        self.order_id = order_id
        order = cog.data["orders"].get(order_id, {})
        options = [
            discord.SelectOption(
                label=product["name"][:100],
                description=f"{format_brl(int(product['amount_cents']))} — add one"[:100],
                value=product_id,
            )
            for product_id, product in cog.products(int(order.get("guild_id", 0)), include_inactive=False)
        ]
        super().__init__(placeholder="Escolha um produto para adicionar", options=options[:25], min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        result = self.cog.add_to_cart(self.order_id, interaction.user.id, self.values[0])
        if result is None:
            await interaction.response.send_message("This cart cannot be changed anymore.", ephemeral=True)
            return
        await self.cog.refresh_cart_message(self.order_id)
        await interaction.response.send_message(result, ephemeral=True)


class CartProductView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", order_id: str):
        super().__init__(timeout=180)
        self.add_item(CartProductSelect(cog, order_id))


class QuantityModal(discord.ui.Modal, title="Alterar quantidade"):
    quantity = discord.ui.TextInput(label="Quantidade (0 remove o produto)", max_length=2)

    def __init__(self, cog: "MercadoPagoStoreCog", order_id: str, product_id: str, current_quantity: int):
        super().__init__()
        self.cog = cog
        self.order_id = order_id
        self.product_id = product_id
        self.quantity.default = str(current_quantity)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            quantity = int(self.quantity.value)
        except ValueError:
            await interaction.response.send_message("Enter a whole number from 0 to 99.", ephemeral=True)
            return
        result = self.cog.change_quantity(self.order_id, interaction.user.id, self.product_id, quantity)
        if result is None:
            await interaction.response.send_message("This cart cannot be changed anymore.", ephemeral=True)
            return
        await self.cog.refresh_cart_message(self.order_id)
        await interaction.response.send_message(result, ephemeral=True)


class CartQuantitySelect(discord.ui.Select):
    def __init__(self, cog: "MercadoPagoStoreCog", order_id: str):
        self.cog = cog
        self.order_id = order_id
        order = cog.data["orders"].get(order_id, {})
        products = cog.guild_config(int(order.get("guild_id", 0))).get("products", {})
        options = []
        for product_id, quantity in order.get("cart", {}).items():
            product = products.get(product_id)
            if product:
                options.append(discord.SelectOption(label=product["name"][:100], description=f"Current quantity: {quantity}", value=product_id))
        super().__init__(placeholder="Selecione um produto para alterar", options=options[:25], min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        order = self.cog.data["orders"].get(self.order_id, {})
        if order.get("user_id") != interaction.user.id or order.get("status") != "open":
            await interaction.response.send_message("This cart cannot be changed anymore.", ephemeral=True)
            return
        product_id = self.values[0]
        await interaction.response.send_modal(QuantityModal(self.cog, self.order_id, product_id, int(order["cart"][product_id])))


class CartQuantityView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", order_id: str):
        super().__init__(timeout=180)
        self.add_item(CartQuantitySelect(cog, order_id))


class CartView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", order_id: str):
        super().__init__(timeout=None)
        self.cog = cog
        self.order_id = order_id
        controls = (
            ("Add products", "➕", discord.ButtonStyle.secondary, "add", self.add_products),
            ("Edit quantity", "✏️", discord.ButtonStyle.secondary, "quantity", self.edit_quantity),
            ("Pay securely", "💳", discord.ButtonStyle.success, "pay", self.pay),
            ("Cancel order", "✖️", discord.ButtonStyle.danger, "cancel", self.cancel),
            ("Refresh", "🔄", discord.ButtonStyle.primary, "refresh", self.refresh),
        )
        for label, emoji, style, action, callback in controls:
            button = discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"kingxf:mercadopago:cart:{action}:{order_id}")
            button.callback = callback
            self.add_item(button)

    async def owner_only(self, interaction: discord.Interaction) -> bool:
        order = self.cog.data["orders"].get(self.order_id)
        if not order or order.get("user_id") != interaction.user.id:
            await interaction.response.send_message("This order belongs to another member.", ephemeral=True)
            return False
        return True

    async def add_products(self, interaction: discord.Interaction) -> None:
        if not await self.owner_only(interaction):
            return
        order = self.cog.data["orders"].get(self.order_id, {})
        if order.get("status") != "open":
            await interaction.response.send_message("This cart is no longer open for changes.", ephemeral=True)
            return
        if not self.cog.products(int(order["guild_id"]), include_inactive=False):
            await interaction.response.send_message("There are no available products right now.", ephemeral=True)
            return
        await interaction.response.send_message("Choose a product to add to your cart.", view=CartProductView(self.cog, self.order_id), ephemeral=True)

    async def edit_quantity(self, interaction: discord.Interaction) -> None:
        if not await self.owner_only(interaction):
            return
        order = self.cog.data["orders"].get(self.order_id, {})
        if order.get("status") != "open" or not order.get("cart"):
            await interaction.response.send_message("There are no editable items in this cart.", ephemeral=True)
            return
        await interaction.response.send_message("Choose the product whose quantity you want to change.", view=CartQuantityView(self.cog, self.order_id), ephemeral=True)

    async def pay(self, interaction: discord.Interaction) -> None:
        if not await self.owner_only(interaction):
            return
        await self.cog.create_checkout(interaction, self.order_id)

    async def cancel(self, interaction: discord.Interaction) -> None:
        if not await self.owner_only(interaction):
            return
        order = self.cog.data["orders"].get(self.order_id, {})
        if order.get("status") != "open":
            await interaction.response.send_message("This order can no longer be cancelled here.", ephemeral=True)
            return
        order["status"] = "cancelled"
        order["cancelled_at"] = int(time.time())
        self.cog.save()
        await self.cog.refresh_cart_message(self.order_id)
        await interaction.response.send_message("Your order was cancelled.", ephemeral=True)

    async def refresh(self, interaction: discord.Interaction) -> None:
        if not await self.owner_only(interaction):
            return
        await interaction.response.edit_message(embed=self.cog.cart_embed(self.order_id), view=self)


class PaymentDashboardView(discord.ui.View):
    def __init__(self, cog: "MercadoPagoStoreCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        add_language_button(self, guild_id)

    async def allowed(self, interaction: discord.Interaction) -> bool:
        if can_manage_store(interaction):
            return True
        await interaction.response.send_message("Only server managers can use this dashboard.", ephemeral=True)
        return False

    @discord.ui.button(label="Adicionar produto", style=discord.ButtonStyle.success, row=0)
    async def add_product(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.allowed(interaction):
            await interaction.response.send_modal(ProductModal(self.cog, self.guild_id))

    @discord.ui.button(label="Desativar produto", style=discord.ButtonStyle.danger, row=0)
    async def remove_product(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.allowed(interaction):
            return
        if not self.cog.products(self.guild_id, include_inactive=False):
            await interaction.response.send_message("Não há produtos ativos para desativar.", ephemeral=True)
            return
        await interaction.response.send_message("Selecione o produto que deixará de aparecer em novos carrinhos.", view=ProductRemoveView(self.cog, self.guild_id), ephemeral=True)

    @discord.ui.button(label="Canal dos pedidos", style=discord.ButtonStyle.secondary, row=0)
    async def order_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.allowed(interaction):
            await interaction.response.send_message("Escolha o canal que criará os tópicos privados dos pedidos.", view=SalesChannelView(self.cog, self.guild_id, purpose="orders"), ephemeral=True)

    @discord.ui.button(label="Canal de vendas", style=discord.ButtonStyle.secondary, row=0)
    async def log_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.allowed(interaction):
            await interaction.response.send_message("Escolha um canal privado para os pagamentos aprovados.", view=SalesChannelView(self.cog, self.guild_id, purpose="log"), ephemeral=True)

    @discord.ui.button(label="Publicar loja aqui", style=discord.ButtonStyle.primary, row=0)
    async def publish(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.allowed(interaction):
            await self.cog.publish_store(interaction, self.guild_id)

    @discord.ui.button(label="Ver produtos", style=discord.ButtonStyle.secondary, row=1)
    async def view_products(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.allowed(interaction):
            await interaction.response.send_message(embed=self.cog.products_embed(self.guild_id), ephemeral=True)

    @discord.ui.button(label="Atualizar", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if await self.allowed(interaction):
            await interaction.response.edit_message(embed=self.cog.dashboard_embed(interaction.guild), view=self)


class MercadoPagoStoreCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = load_store()
        self.data.setdefault("guilds", {})
        self.data.setdefault("orders", {})
        self.data.setdefault("processed_notifications", [])
        self.web_runner: web.AppRunner | None = None

    async def cog_load(self) -> None:
        for guild_id, config in self.data["guilds"].items():
            if int(config.get("panel_message_id", 0)):
                self.bot.add_view(StoreFrontView(self, int(guild_id)), message_id=int(config["panel_message_id"]))
        for order_id, order in self.data["orders"].items():
            if order.get("status") == "open" and int(order.get("cart_message_id", 0)):
                self.bot.add_view(CartView(self, order_id), message_id=int(order["cart_message_id"]))
        await self.start_webhook_listener()

    def cog_unload(self) -> None:
        if self.web_runner is not None:
            asyncio.create_task(self.web_runner.cleanup())

    def save(self) -> None:
        save_store(self.data)

    def guild_config(self, guild_id: int) -> dict:
        return self.data["guilds"].setdefault(
            str(guild_id),
            {"products": {}, "order_channel_id": 0, "log_channel_id": 0, "panel_channel_id": 0, "panel_message_id": 0},
        )

    def products(self, guild_id: int, *, include_inactive: bool) -> list[tuple[str, dict]]:
        products = self.guild_config(guild_id).setdefault("products", {})
        return [(product_id, product) for product_id, product in products.items() if include_inactive or product.get("active", True)]

    @staticmethod
    def payment_configured() -> bool:
        return bool(
            os.getenv("MERCADOPAGO_ACCESS_TOKEN", "").strip()
            and os.getenv("MERCADOPAGO_WEBHOOK_SECRET", "").strip()
            and os.getenv("MERCADOPAGO_PUBLIC_BASE_URL", "").strip().startswith("https://")
        )

    def add_product(self, guild_id: int, *, name: str, description: str, amount_cents: int) -> str:
        config = self.guild_config(guild_id)
        products = config.setdefault("products", {})
        if len(products) >= MAX_PRODUCTS:
            raise ValueError("A loja já possui 25 produtos. Desative um produto antigo antes de adicionar outro.")
        product_id = uuid.uuid4().hex[:12]
        products[product_id] = {
            "name": name[:80], "description": description[:500], "amount_cents": amount_cents,
            "active": True, "created_at": int(time.time()),
        }
        self.save()
        return product_id

    def products_embed(self, guild_id: int) -> discord.Embed:
        embed = discord.Embed(title="Produtos Mercado Pago", color=discord.Color.blue())
        products = self.products(guild_id, include_inactive=True)
        if not products:
            embed.description = "Nenhum produto cadastrado."
            return embed
        for product_id, product in products:
            state = "ativo" if product.get("active", True) else "desativado"
            embed.add_field(
                name=f"{product['name']} — {format_brl(int(product['amount_cents']))}",
                value=f"Estado: {state}\nID: `{product_id}`\n{product.get('description') or 'Sem descrição.'}"[:1024],
                inline=False,
            )
        return embed

    def dashboard_embed(self, guild: discord.Guild | None) -> discord.Embed:
        config = self.guild_config(guild.id) if guild else {}
        order_channel = guild.get_channel(int(config.get("order_channel_id", 0))) if guild else None
        log_channel = guild.get_channel(int(config.get("log_channel_id", 0))) if guild else None
        webhook_state = "escutando nesta máquina" if self.web_runner is not None else "não iniciado"
        credentials = "configurado" if self.payment_configured() else "faltando"
        embed = discord.Embed(title="Painel Mercado Pago", color=discord.Color.blue())
        embed.description = (
            f"Produtos ativos: **{len(self.products(guild.id, include_inactive=False)) if guild else 0}**\n"
            f"Canal dos pedidos: {order_channel.mention if order_channel else 'não configurado'}\n"
            f"Canal de vendas: {log_channel.mention if log_channel else 'não configurado'}\n"
            f"Credenciais e URL HTTPS: **{credentials}**\n"
            f"Webhook local: **{webhook_state}**\n\n"
            "Os membros abrem um tópico privado, montam o carrinho e pagam no checkout seguro do Mercado Pago."
        )
        embed.set_footer(text="A equipe entrega os produtos manualmente no tópico após a confirmação do pagamento.")
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def storefront_embed(self, guild_id: int) -> discord.Embed:
        embed = discord.Embed(
            title="King XF Store",
            description="Press **Start an Order** to open your private cart. Add products, set quantities, then pay securely with Mercado Pago.",
            color=discord.Color.blue(),
        )
        for _, product in self.products(guild_id, include_inactive=False):
            embed.add_field(name=f"{product['name']} — {format_brl(int(product['amount_cents']))}", value=(product.get("description") or "Available in the private cart.")[:1024], inline=False)
        embed.set_footer(text="Pix and card options are shown by Mercado Pago when available.")
        return embed

    def cart_lines(self, order_id: str) -> tuple[list[tuple[str, dict, int]], list[str]]:
        order = self.data["orders"].get(order_id, {})
        products = self.guild_config(int(order.get("guild_id", 0))).get("products", {})
        lines, unavailable = [], []
        for product_id, quantity in order.get("cart", {}).items():
            product = products.get(product_id)
            if not product or not product.get("active", True):
                unavailable.append(product_id)
                continue
            lines.append((product_id, product, int(quantity)))
        return lines, unavailable

    def cart_total(self, order_id: str) -> int:
        return sum(int(product["amount_cents"]) * quantity for _, product, quantity in self.cart_lines(order_id)[0])

    def cart_embed(self, order_id: str) -> discord.Embed:
        order = self.data["orders"].get(order_id, {})
        status = str(order.get("status", "open"))
        title = "Your Private Cart" if status == "open" else "Order Status"
        color = discord.Color.blue() if status == "open" else (discord.Color.gold() if status == "pending" else discord.Color.green())
        embed = discord.Embed(title=title, color=color)
        lines, unavailable = self.cart_lines(order_id)
        if lines:
            description = "\n".join(f"• **{product['name']}** × {quantity} — {format_brl(int(product['amount_cents']) * quantity)}" for _, product, quantity in lines)
            embed.description = description[:4096]
            embed.add_field(name="Total", value=format_brl(self.cart_total(order_id)), inline=False)
        else:
            embed.description = "Your cart is empty. Add a product to continue."
        if unavailable:
            embed.add_field(name="Action needed", value="One or more items are no longer available. Remove them or ask the staff for help.", inline=False)
        if status == "pending":
            embed.add_field(name="Payment", value="A checkout link was created. Complete payment in Mercado Pago.", inline=False)
        elif status == "approved":
            embed.add_field(name="Payment", value="Payment approved. The sales team will deliver your product here.", inline=False)
        elif status == "cancelled":
            embed.add_field(name="Payment", value="This order was cancelled.", inline=False)
        embed.set_footer(text=f"Order ID: {order_id}")
        return embed

    async def start_webhook_listener(self) -> None:
        if not self.payment_configured():
            return
        try:
            port = int(os.getenv("MERCADOPAGO_WEBHOOK_PORT", "4242"))
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            print("Mercado Pago webhook listener was not started: MERCADOPAGO_WEBHOOK_PORT must be a valid port.")
            return
        app = web.Application(client_max_size=1024 * 1024)
        app.router.add_post("/mercadopago/webhook", self.webhook)
        app.router.add_get("/mercadopago/health", self.health)
        try:
            self.web_runner = web.AppRunner(app, access_log=None)
            await self.web_runner.setup()
            await web.TCPSite(self.web_runner, "0.0.0.0", port).start()
            print(f"Mercado Pago webhook listener ready on port {port}.")
        except OSError:
            self.web_runner = None
            print("Mercado Pago webhook listener could not start. Check that the configured port is free.")

    async def health(self, request: web.Request) -> web.Response:
        return web.Response(text="King XF Mercado Pago webhook is running.")

    async def webhook(self, request: web.Request) -> web.Response:
        secret = os.getenv("MERCADOPAGO_WEBHOOK_SECRET", "").strip()
        try:
            body = await request.json()
        except (json.JSONDecodeError, aiohttp.ContentTypeError):
            return web.Response(status=400, text="Invalid JSON.")
        payment_id = str(request.query.get("data.id") or body.get("data", {}).get("id") or "")
        notification_id = str(body.get("id", ""))
        signature = request.headers.get("x-signature", "")
        request_id = request.headers.get("x-request-id", "")
        if not payment_id or not secret or not verify_webhook_signature(secret=secret, signature=signature, request_id=request_id, payment_id=payment_id):
            return web.Response(status=401, text="Invalid webhook signature.")
        if body.get("type") != "payment":
            return web.Response(text="Event received.")
        if notification_id and notification_id in self.data["processed_notifications"]:
            return web.Response(text="Already processed.")
        try:
            result = await self.process_payment(payment_id)
        except (RuntimeError, aiohttp.ClientError, asyncio.TimeoutError):
            return web.Response(status=500, text="Temporary payment lookup failure.")
        if result and notification_id:
            self.mark_notification_processed(notification_id)
        return web.Response(text="Processed." if result else "Payment not approved yet.")

    async def process_payment(self, payment_id: str) -> bool:
        token = os.getenv("MERCADOPAGO_ACCESS_TOKEN", "").strip()
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(PAYMENT_URL + payment_id, headers={"Authorization": f"Bearer {token}"}) as response:
                if response.status >= 400:
                    raise RuntimeError("Mercado Pago could not verify the payment.")
                payment = await response.json()
        if payment.get("status") != "approved":
            return False
        order_id = str(payment.get("external_reference", ""))
        order = self.data["orders"].get(order_id)
        if not order:
            return False
        if order.get("status") == "approved":
            return True
        expected = int(order.get("total_cents", 0))
        paid_cents = int(
            (Decimal(str(payment.get("transaction_amount", "0"))) * 100).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        if expected <= 0 or paid_cents != expected or str(payment.get("currency_id", "")).upper() != "BRL":
            return False
        order.update({"status": "approved", "payment_id": payment_id, "approved_at": int(time.time())})
        self.save()
        await self.notify_payment_approved(order_id)
        return True

    def mark_notification_processed(self, notification_id: str) -> None:
        processed = self.data.setdefault("processed_notifications", [])
        if notification_id not in processed:
            processed.append(notification_id)
            del processed[:-1000]
            self.save()

    async def notify_payment_approved(self, order_id: str) -> None:
        order = self.data["orders"].get(order_id, {})
        guild = self.bot.get_guild(int(order.get("guild_id", 0)))
        if guild is None:
            return
        thread = guild.get_thread(int(order.get("thread_id", 0)))
        if thread is not None:
            try:
                await thread.send("✅ **Payment approved.** The sales team will deliver your product here soon.", allowed_mentions=discord.AllowedMentions.none())
                message_id = int(order.get("cart_message_id", 0))
                if message_id:
                    message = await thread.fetch_message(message_id)
                    await message.edit(embed=self.cart_embed(order_id), view=None)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        config = self.guild_config(guild.id)
        channel = guild.get_channel(int(config.get("log_channel_id", 0)))
        if isinstance(channel, discord.TextChannel):
            items = ", ".join(f"{item['name']} × {item['quantity']}" for item in order.get("items", [])) or "No items"
            embed = discord.Embed(title="Mercado Pago payment approved", color=discord.Color.green(), timestamp=discord.utils.utcnow())
            embed.add_field(name="Buyer", value=f"<@{order['user_id']}>", inline=True)
            embed.add_field(name="Total", value=format_brl(int(order["total_cents"])), inline=True)
            embed.add_field(name="Products", value=items[:1024], inline=False)
            embed.add_field(name="Order", value=f"`{order_id}`", inline=True)
            embed.add_field(name="Private thread", value=f"<#{order['thread_id']}>", inline=True)
            try:
                await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions(users=False, roles=False, everyone=False))
            except discord.HTTPException:
                pass

    def add_to_cart(self, order_id: str, user_id: int, product_id: str) -> str | None:
        order = self.data["orders"].get(order_id)
        if not order or order.get("user_id") != user_id or order.get("status") != "open":
            return None
        product = self.guild_config(int(order["guild_id"])).get("products", {}).get(product_id)
        if not product or not product.get("active", True):
            return "That product is no longer available."
        cart = order.setdefault("cart", {})
        if product_id not in cart and len(cart) >= MAX_CART_PRODUCTS:
            return f"A cart can contain up to {MAX_CART_PRODUCTS} different products."
        cart[product_id] = min(MAX_QUANTITY, int(cart.get(product_id, 0)) + 1)
        self.save()
        return f"Added **{product['name']}** to your cart."

    def change_quantity(self, order_id: str, user_id: int, product_id: str, quantity: int) -> str | None:
        order = self.data["orders"].get(order_id)
        if not order or order.get("user_id") != user_id or order.get("status") != "open":
            return None
        if quantity < 0 or quantity > MAX_QUANTITY or product_id not in order.get("cart", {}):
            return "Use a whole number from 0 to 99."
        if quantity == 0:
            del order["cart"][product_id]
            self.save()
            return "Product removed from your cart."
        order["cart"][product_id] = quantity
        self.save()
        return "Quantity updated."

    async def refresh_cart_message(self, order_id: str) -> None:
        order = self.data["orders"].get(order_id, {})
        guild = self.bot.get_guild(int(order.get("guild_id", 0)))
        thread = guild.get_thread(int(order.get("thread_id", 0))) if guild else None
        if thread is None or not int(order.get("cart_message_id", 0)):
            return
        try:
            message = await thread.fetch_message(int(order["cart_message_id"]))
            view = CartView(self, order_id) if order.get("status") == "open" else None
            await message.edit(embed=self.cart_embed(order_id), view=view)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    async def start_order(self, interaction: discord.Interaction, guild_id: int) -> None:
        if interaction.guild_id != guild_id or interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Open the store inside its Discord server.", ephemeral=True)
            return
        if not self.products(guild_id, include_inactive=False):
            await interaction.response.send_message("The store has no available products yet.", ephemeral=True)
            return
        config = self.guild_config(guild_id)
        parent = interaction.guild.get_channel(int(config.get("order_channel_id", 0)))
        if not isinstance(parent, discord.TextChannel):
            await interaction.response.send_message("The store owner has not configured the order channel yet.", ephemeral=True)
            return
        for old_order_id, old_order in self.data["orders"].items():
            if old_order.get("guild_id") == guild_id and old_order.get("user_id") == interaction.user.id and old_order.get("status") in {"open", "pending"}:
                await interaction.response.send_message(f"You already have an open order: <#{old_order['thread_id']}>.", ephemeral=True)
                return
        await interaction.response.defer(ephemeral=True, thinking=True)
        order_id = "mp-" + uuid.uuid4().hex[:10]
        try:
            thread = await parent.create_thread(
                name=safe_thread_name(interaction.user.display_name, order_id),
                type=discord.ChannelType.private_thread,
                invitable=False,
                auto_archive_duration=1440,
                reason=f"King XF Mercado Pago order for {interaction.user}",
            )
            await thread.add_user(interaction.user)
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("I could not create your private order thread. Ask the server owner to check my Create Private Threads and Send Messages in Threads permissions.", ephemeral=True)
            return
        self.data["orders"][order_id] = {
            "guild_id": guild_id, "user_id": interaction.user.id, "thread_id": thread.id,
            "cart_message_id": 0, "status": "open", "cart": {}, "created_at": int(time.time()),
        }
        self.save()
        try:
            message = await thread.send(
                content=f"Welcome, {interaction.user.mention}! Build your cart below, then pay securely through Mercado Pago.",
                embed=self.cart_embed(order_id), view=CartView(self, order_id),
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except (discord.Forbidden, discord.HTTPException):
            self.data["orders"][order_id]["status"] = "cancelled"
            self.save()
            await interaction.followup.send("I created the order thread but could not send the cart. Please ask staff for help.", ephemeral=True)
            return
        self.data["orders"][order_id]["cart_message_id"] = message.id
        self.save()
        self.bot.add_view(CartView(self, order_id), message_id=message.id)
        await interaction.followup.send(f"Your private cart is ready: {thread.mention}", ephemeral=True)

    async def create_checkout(self, interaction: discord.Interaction, order_id: str) -> None:
        order = self.data["orders"].get(order_id)
        if not order or order.get("status") != "open":
            await interaction.response.send_message("This cart is no longer open for payment.", ephemeral=True)
            return
        if not self.payment_configured():
            await interaction.response.send_message("The store owner has not finished configuring Mercado Pago yet.", ephemeral=True)
            return
        lines, unavailable = self.cart_lines(order_id)
        if not lines:
            await interaction.response.send_message("Add at least one available product before paying.", ephemeral=True)
            return
        if unavailable:
            await interaction.response.send_message("Remove unavailable products from your cart before paying.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        items = [
            {
                "id": product_id, "title": product["name"], "description": product.get("description") or None,
                "quantity": quantity, "currency_id": "BRL", "unit_price": float(Decimal(int(product["amount_cents"])) / 100),
            }
            for product_id, product, quantity in lines
        ]
        order["items"] = [
            {"product_id": product_id, "name": product["name"], "quantity": quantity, "unit_amount_cents": int(product["amount_cents"])}
            for product_id, product, quantity in lines
        ]
        order["total_cents"] = sum(item["quantity"] * item["unit_amount_cents"] for item in order["items"])
        guild_id, thread_id = int(order["guild_id"]), int(order["thread_id"])
        public_base = os.getenv("MERCADOPAGO_PUBLIC_BASE_URL", "").rstrip("/")
        discord_return = f"https://discord.com/channels/{guild_id}/{thread_id}"
        preference = {
            "items": items,
            "external_reference": order_id,
            "notification_url": f"{public_base}/mercadopago/webhook",
            "back_urls": {"success": discord_return, "pending": discord_return, "failure": discord_return},
            "auto_return": "approved",
            "payment_methods": {"installments": 12},
        }
        token = os.getenv("MERCADOPAGO_ACCESS_TOKEN", "").strip()
        try:
            timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(PREFERENCES_URL, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, json=preference) as response:
                    if response.status >= 400:
                        raise RuntimeError("Mercado Pago could not create the checkout.")
                    response_data = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError):
            await interaction.followup.send("I could not create the Mercado Pago checkout. Please try again later.", ephemeral=True)
            return
        use_sandbox = os.getenv("MERCADOPAGO_USE_SANDBOX", "").strip().casefold() in {"1", "true", "yes"}
        checkout_url = response_data.get("sandbox_init_point") if use_sandbox else response_data.get("init_point")
        if not isinstance(checkout_url, str) or not checkout_url.startswith("https://"):
            await interaction.followup.send("Mercado Pago returned an invalid checkout link. Please contact the server staff.", ephemeral=True)
            return
        order.update({"status": "pending", "preference_id": response_data.get("id", ""), "checkout_created_at": int(time.time())})
        self.save()
        await self.refresh_cart_message(order_id)
        await interaction.followup.send(
            "Your secure Mercado Pago checkout is ready. Choose Pix or card on the payment page. King XF will notify this private thread when Mercado Pago confirms the payment.",
            view=CheckoutLinkView(checkout_url),
            ephemeral=True,
        )

    async def publish_store(self, interaction: discord.Interaction, guild_id: int) -> None:
        if interaction.channel is None or not hasattr(interaction.channel, "send"):
            await interaction.response.send_message("Open this dashboard in a text channel.", ephemeral=True)
            return
        config = self.guild_config(guild_id)
        if not self.products(guild_id, include_inactive=False):
            await interaction.response.send_message("Adicione ao menos um produto antes de publicar a loja.", ephemeral=True)
            return
        if not isinstance(interaction.guild.get_channel(int(config.get("order_channel_id", 0))), discord.TextChannel):
            await interaction.response.send_message("Escolha primeiro o **Canal dos pedidos**.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        old_channel = interaction.guild.get_channel(int(config.get("panel_channel_id", 0)))
        old_message_id = int(config.get("panel_message_id", 0))
        if isinstance(old_channel, discord.TextChannel) and old_message_id:
            try:
                old_message = await old_channel.fetch_message(old_message_id)
                await old_message.edit(view=None)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        view = StoreFrontView(self, guild_id)
        try:
            message = await interaction.channel.send(embed=self.storefront_embed(guild_id), view=view)
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("I could not publish the store. Check my Send Messages and Embed Links permissions.", ephemeral=True)
            return
        config["panel_channel_id"] = interaction.channel.id
        config["panel_message_id"] = message.id
        self.save()
        self.bot.add_view(view, message_id=message.id)
        await interaction.followup.send("Store panel published.", ephemeral=True)

    @app_commands.command(name="paymentdashboard", description="Configure the Mercado Pago cart store.")
    async def payment_dashboard(self, interaction: discord.Interaction) -> None:
        if not can_manage_store(interaction):
            await interaction.response.send_message("You need Manage Server permission to open the payment dashboard.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self.dashboard_embed(interaction.guild), view=PaymentDashboardView(self, interaction.guild_id), ephemeral=True)

    @app_commands.command(name="store", description="Open the King XF private-cart store.")
    async def store(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Open the store inside its Discord server.", ephemeral=True)
            return
        if not self.products(interaction.guild.id, include_inactive=False):
            await interaction.response.send_message("The store has no available products yet.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self.storefront_embed(interaction.guild.id), view=StoreFrontView(self, interaction.guild.id), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MercadoPagoStoreCog(bot))
