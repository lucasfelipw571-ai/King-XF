import asyncio
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands


PROJECT_DIR = Path(__file__).resolve().parent
TICKET_DATA_FILE = PROJECT_DIR / "ticket_data.json"


def load_store() -> dict:
    if not TICKET_DATA_FILE.exists():
        return {"guilds": {}}
    try:
        data = json.loads(TICKET_DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}}
    return data if isinstance(data, dict) else {"guilds": {}}


def save_store(data: dict) -> None:
    temporary = TICKET_DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(TICKET_DATA_FILE)


def can_manage_tickets(interaction: discord.Interaction) -> bool:
    guild = interaction.guild
    user = interaction.user
    return bool(
        guild is not None
        and isinstance(user, discord.Member)
        and (
            user.id == guild.owner_id
            or user.guild_permissions.manage_guild
            or user.guild_permissions.administrator
        )
    )


DEFAULT_PANEL_TITLE = "King XF Support Center"
DEFAULT_PANEL_DESCRIPTION = (
    "Need help? Press **Open a Ticket** below and tell our support team what you need. "
    "Your ticket will be private to you and the support team."
)
BUTTON_STYLES = {
    "azul": discord.ButtonStyle.primary,
    "cinza": discord.ButtonStyle.secondary,
    "verde": discord.ButtonStyle.success,
    "vermelho": discord.ButtonStyle.danger,
}


def configured_panel_color(config: dict) -> discord.Color:
    try:
        return discord.Color(int(config.get("panel_color", 0x5865F2)))
    except (TypeError, ValueError):
        return discord.Color.blurple()


def make_ticket_panel_embed(config: dict) -> discord.Embed:
    embed = discord.Embed(
        title=str(config.get("panel_title") or DEFAULT_PANEL_TITLE)[:256],
        description=str(config.get("panel_description") or DEFAULT_PANEL_DESCRIPTION)[:4096],
        color=configured_panel_color(config),
    )
    footer = str(config.get("panel_footer", "King XF Tickets"))
    if footer:
        embed.set_footer(text=footer[:2048])
    return embed


class TicketCreateModal(discord.ui.Modal, title="Open a Support Ticket"):
    subject = discord.ui.TextInput(
        label="What do you need help with?",
        placeholder="Short subject",
        max_length=100,
    )
    details = discord.ui.TextInput(
        label="Describe your request",
        placeholder="Include the details our support team needs.",
        style=discord.TextStyle.paragraph,
        max_length=1500,
    )

    def __init__(self, cog: "TicketCog") -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "Tickets can only be opened inside a server.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        channel, error = await self.cog.create_ticket(
            interaction.guild,
            interaction.user,
            str(self.subject.value).strip(),
            str(self.details.value).strip(),
        )
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        await interaction.followup.send(
            f"Your private ticket is ready: {channel.mention}", ephemeral=True
        )


class TicketPanelSettingsModal(discord.ui.Modal):
    def __init__(self, cog: "TicketCog", guild_id: int) -> None:
        super().__init__(title="Personalizar mensagem do painel")
        config = cog.guild_config(guild_id)
        self.cog = cog
        self.panel_title_input = discord.ui.TextInput(
            label="Título do painel",
            default=str(config.get("panel_title") or DEFAULT_PANEL_TITLE),
            max_length=256,
        )
        self.panel_description_input = discord.ui.TextInput(
            label="Mensagem do painel",
            default=str(config.get("panel_description") or DEFAULT_PANEL_DESCRIPTION),
            style=discord.TextStyle.paragraph,
            max_length=1000,
        )
        self.panel_footer_input = discord.ui.TextInput(
            label="Rodapé (opcional)",
            default=str(config.get("panel_footer", "King XF Tickets")),
            required=False,
            max_length=150,
        )
        self.panel_color_input = discord.ui.TextInput(
            label="Cor em hexadecimal",
            placeholder="#5865F2",
            default=f"#{int(config.get('panel_color', 0x5865F2)):06X}",
            max_length=7,
        )
        self.add_item(self.panel_title_input)
        self.add_item(self.panel_description_input)
        self.add_item(self.panel_footer_input)
        self.add_item(self.panel_color_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_tickets(interaction):
            await interaction.response.send_message(
                "Only server managers can change ticket settings.", ephemeral=True
            )
            return
        color_value = str(self.panel_color_input.value).strip().removeprefix("#")
        if len(color_value) != 6 or any(char not in "0123456789abcdefABCDEF" for char in color_value):
            await interaction.response.send_message(
                "Enter a valid six-digit hexadecimal color, for example `#5865F2`.",
                ephemeral=True,
            )
            return
        panel_title = str(self.panel_title_input.value).strip()
        if not panel_title:
            await interaction.response.send_message(
                "Enter a title for the ticket panel.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        config = self.cog.guild_config(interaction.guild.id)
        config["panel_title"] = panel_title
        config["panel_description"] = str(self.panel_description_input.value).strip()
        config["panel_footer"] = str(self.panel_footer_input.value).strip()
        config["panel_color"] = int(color_value, 16)
        self.cog.save()
        updated, failed = await self.cog.refresh_ticket_panels(interaction.guild)
        result = (
            f"Ticket panel settings saved and applied to {updated} existing panel(s)."
            if updated
            else "Ticket panel settings saved. They will appear when you post a new panel."
        )
        if failed:
            result += f" I could not update {failed} panel(s); check my channel permissions."
        await interaction.followup.send(result, ephemeral=True)


class TicketButtonSettingsModal(discord.ui.Modal):
    def __init__(self, cog: "TicketCog", guild_id: int) -> None:
        super().__init__(title="Personalizar botão do ticket")
        config = cog.guild_config(guild_id)
        self.cog = cog
        self.button_label_input = discord.ui.TextInput(
            label="Texto do botão",
            default=str(config.get("button_label") or "Open a Ticket"),
            max_length=80,
        )
        self.button_emoji_input = discord.ui.TextInput(
            label="Emoji do botão (opcional)",
            placeholder="🎫",
            default=str(config.get("button_emoji", "🎫")),
            required=False,
            max_length=20,
        )
        self.button_style_input = discord.ui.TextInput(
            label="Cor do botão",
            placeholder="azul, cinza, verde ou vermelho",
            default=str(config.get("button_style") or "azul"),
            max_length=10,
        )
        self.add_item(self.button_label_input)
        self.add_item(self.button_emoji_input)
        self.add_item(self.button_style_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_tickets(interaction):
            await interaction.response.send_message(
                "Only server managers can change ticket settings.", ephemeral=True
            )
            return
        button_style = str(self.button_style_input.value).strip().casefold()
        if button_style not in BUTTON_STYLES:
            await interaction.response.send_message(
                "Choose azul, cinza, verde, or vermelho for the button color.",
                ephemeral=True,
            )
            return
        config = self.cog.guild_config(interaction.guild.id)
        button_label = str(self.button_label_input.value).strip()
        if not button_label:
            await interaction.response.send_message(
                "Enter some text for the ticket button.", ephemeral=True
            )
            return
        config["button_label"] = button_label
        config["button_emoji"] = str(self.button_emoji_input.value).strip()
        config["button_style"] = button_style
        self.cog.save()
        await interaction.response.defer(ephemeral=True, thinking=True)
        updated, failed = await self.cog.refresh_ticket_panels(interaction.guild)
        result = (
            f"Ticket button settings saved and applied to {updated} existing panel(s)."
            if updated
            else "Ticket button settings saved. They will appear when you post a new panel."
        )
        if failed:
            result += f" I could not update {failed} panel(s); check my channel permissions."
        await interaction.followup.send(result, ephemeral=True)


class TicketGreetingSettingsModal(discord.ui.Modal):
    def __init__(self, cog: "TicketCog", guild_id: int) -> None:
        super().__init__(title="Personalizar mensagem dentro do ticket")
        config = cog.guild_config(guild_id)
        self.cog = cog
        self.ticket_title_input = discord.ui.TextInput(
            label="Título da mensagem",
            default=str(config.get("ticket_title") or "{subject}"),
            required=False,
            max_length=256,
        )
        self.ticket_description_input = discord.ui.TextInput(
            label="Texto de boas-vindas",
            default=str(config.get("ticket_description") or "{details}"),
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=2500,
        )
        self.add_item(self.ticket_title_input)
        self.add_item(self.ticket_description_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_tickets(interaction):
            await interaction.response.send_message(
                "Only server managers can change ticket settings.", ephemeral=True
            )
            return
        config = self.cog.guild_config(interaction.guild.id)
        config["ticket_title"] = str(self.ticket_title_input.value).strip()
        config["ticket_description"] = str(self.ticket_description_input.value).strip()
        self.cog.save()
        await interaction.response.send_message(
            "Ticket welcome message saved.", ephemeral=True
        )


class TicketCloseModal(discord.ui.Modal, title="Close This Ticket"):
    reason = discord.ui.TextInput(
        label="Closing note",
        placeholder="Briefly describe the outcome (optional).",
        required=False,
        max_length=500,
    )

    def __init__(self, cog: "TicketCog") -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog.close_ticket(
            interaction, str(self.reason.value).strip() or "No closing note provided."
        )
        await interaction.followup.send(result, ephemeral=True)


class TicketPanelView(discord.ui.View):
    def __init__(
        self,
        cog: "TicketCog",
        guild_id: int | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        config = cog.guild_config(guild_id) if guild_id is not None else {}
        button = next(
            item for item in self.children
            if isinstance(item, discord.ui.Button)
            and item.custom_id == "kingxf:tickets:open"
        )
        button.label = str(config.get("button_label") or "Open a Ticket")[:80]
        button.emoji = str(config.get("button_emoji", "🎫")) or None
        button.style = BUTTON_STYLES.get(
            str(config.get("button_style") or "azul").casefold(),
            discord.ButtonStyle.primary,
        )

    @discord.ui.button(
        label="Open a Ticket",
        emoji="🎫",
        style=discord.ButtonStyle.primary,
        custom_id="kingxf:tickets:open",
    )
    async def open_ticket(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.send_modal(TicketCreateModal(self.cog))


class TicketPanelPreviewView(discord.ui.View):
    def __init__(self, cog: "TicketCog", guild_id: int) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        config = cog.guild_config(guild_id)
        preview_button = discord.ui.Button(
            label=str(config.get("button_label") or "Open a Ticket")[:80],
            emoji=str(config.get("button_emoji", "🎫")) or None,
            style=BUTTON_STYLES.get(
                str(config.get("button_style") or "azul").casefold(),
                discord.ButtonStyle.primary,
            ),
            custom_id="kingxf:tickets:preview",
        )
        preview_button.callback = self.preview_only
        self.add_item(preview_button)

    async def preview_only(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            "This is only a preview. Use the public ticket panel to open a ticket.",
            ephemeral=True,
        )


class TicketChannelView(discord.ui.View):
    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(
        label="Claim Ticket",
        emoji="🙋",
        style=discord.ButtonStyle.secondary,
        custom_id="kingxf:tickets:claim",
    )
    async def claim_ticket(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self.cog.claim_ticket(interaction)

    @discord.ui.button(
        label="Close Ticket",
        emoji="🔒",
        style=discord.ButtonStyle.danger,
        custom_id="kingxf:tickets:close",
    )
    async def close_ticket_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.send_modal(TicketCloseModal(self.cog))


class TicketCategorySelect(discord.ui.ChannelSelect):
    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(
            placeholder="Selecione a categoria dos canais privados de ticket",
            channel_types=[discord.ChannelType.category],
            min_values=1,
            max_values=1,
            row=0,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_tickets(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can change ticket settings.", ephemeral=True
            )
            return
        channel = self.values[0]
        config = self.cog.guild_config(interaction.guild.id)
        config["category_id"] = channel.id
        self.cog.save()
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(interaction.guild), view=self.view
        )


class TicketLogChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(
            placeholder="Selecione o canal de registros e transcrições",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=1,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_tickets(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can change ticket settings.", ephemeral=True
            )
            return
        channel = self.values[0]
        config = self.cog.guild_config(interaction.guild.id)
        config["log_channel_id"] = channel.id
        self.cog.save()
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(interaction.guild), view=self.view
        )


class TicketStaffRoleSelect(discord.ui.RoleSelect):
    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(
            placeholder="Selecione os cargos da equipe de suporte (até 10)",
            min_values=1,
            max_values=10,
            row=2,
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction) -> None:
        if not can_manage_tickets(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can change ticket settings.", ephemeral=True
            )
            return
        config = self.cog.guild_config(interaction.guild.id)
        config["staff_role_ids"] = [role.id for role in self.values]
        self.cog.save()
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(interaction.guild), view=self.view
        )


class TicketDashboardView(discord.ui.View):
    def __init__(self, cog: "TicketCog") -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.add_item(TicketCategorySelect(cog))
        self.add_item(TicketLogChannelSelect(cog))
        self.add_item(TicketStaffRoleSelect(cog))

    def _manager_only(self, interaction: discord.Interaction) -> bool:
        return can_manage_tickets(interaction)

    @discord.ui.button(label="Atualizar", emoji="🔄", style=discord.ButtonStyle.secondary, row=3)
    async def refresh(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.edit_message(
            embed=self.cog.dashboard_embed(interaction.guild), view=self
        )

    @discord.ui.button(label="Publicar painel aqui", emoji="📨", style=discord.ButtonStyle.primary, row=3)
    async def post_panel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        config = self.cog.guild_config(interaction.guild.id)
        category = interaction.guild.get_channel(int(config.get("category_id") or 0))
        log_channel = interaction.guild.get_channel(int(config.get("log_channel_id") or 0))
        roles = [
            interaction.guild.get_role(int(role_id))
            for role_id in config.get("staff_role_ids", [])
        ]
        roles = [role for role in roles if role is not None]
        if not isinstance(category, discord.CategoryChannel) or not isinstance(
            log_channel, discord.TextChannel
        ) or not roles:
            await interaction.response.send_message(
                "Choose a ticket category, a transcript channel, and at least one support role first.",
                ephemeral=True,
            )
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Post the ticket panel from a regular text channel.", ephemeral=True
            )
            return
        panel_embed = make_ticket_panel_embed(config)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            panel_message = await interaction.channel.send(
                embed=panel_embed,
                view=TicketPanelView(self.cog, interaction.guild.id),
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "I need permission to send messages and embeds in this channel.", ephemeral=True
            )
            return
        except discord.HTTPException:
            await interaction.followup.send(
                "Discord could not post the ticket panel. Please try again.", ephemeral=True
            )
            return
        config.setdefault("panel_messages", []).append(
            {"channel_id": panel_message.channel.id, "message_id": panel_message.id}
        )
        self.cog.save()
        await interaction.followup.send(
            "The support panel has been posted in this channel.", ephemeral=True
        )

    @discord.ui.button(label="Tickets abertos", emoji="📂", style=discord.ButtonStyle.secondary, row=3)
    async def list_tickets(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        config = self.cog.guild_config(interaction.guild.id)
        tickets = [
            (channel_id, ticket)
            for channel_id, ticket in config["tickets"].items()
            if ticket.get("status") == "open"
        ]
        embed = discord.Embed(title="Tickets de suporte abertos", color=discord.Color.blurple())
        if not tickets:
            embed.description = "Não há tickets abertos no momento."
        else:
            for channel_id, ticket in tickets[:25]:
                channel = interaction.guild.get_channel(int(channel_id))
                owner_id = int(ticket.get("user_id", 0))
                claimer_id = int(ticket.get("claimed_by", 0))
                channel_value = channel.mention if channel else f"Canal `{channel_id}`"
                claimer = f" • Responsável: <@{claimer_id}>" if claimer_id else " • Sem responsável"
                embed.add_field(
                    name=str(ticket.get("subject", "Solicitação de suporte"))[:256],
                    value=f"{channel_value} • Aberto por <@{owner_id}>{claimer}",
                    inline=False,
                )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Personalizar painel", emoji="📝", style=discord.ButtonStyle.primary, row=4)
    async def customize_panel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_modal(
            TicketPanelSettingsModal(self.cog, interaction.guild.id)
        )

    @discord.ui.button(label="Personalizar botão", emoji="🔘", style=discord.ButtonStyle.secondary, row=4)
    async def customize_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_modal(
            TicketButtonSettingsModal(self.cog, interaction.guild.id)
        )

    @discord.ui.button(label="Mensagem do ticket", emoji="💬", style=discord.ButtonStyle.secondary, row=4)
    async def customize_ticket_message(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        await interaction.response.send_modal(
            TicketGreetingSettingsModal(self.cog, interaction.guild.id)
        )

    @discord.ui.button(label="Pré-visualizar painel", emoji="👁️", style=discord.ButtonStyle.secondary, row=4)
    async def preview_panel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not self._manager_only(interaction) or interaction.guild is None:
            await interaction.response.send_message(
                "Only server managers can use this dashboard.", ephemeral=True
            )
            return
        config = self.cog.guild_config(interaction.guild.id)
        await interaction.response.send_message(
            embed=make_ticket_panel_embed(config),
            view=TicketPanelPreviewView(self.cog, interaction.guild.id),
            ephemeral=True,
        )


class TicketCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.data = load_store()
        self.creation_locks: dict[tuple[int, int], asyncio.Lock] = {}

    async def cog_load(self) -> None:
        self.bot.add_view(TicketPanelView(self))
        self.bot.add_view(TicketChannelView(self))

    def save(self) -> None:
        save_store(self.data)

    def guild_config(self, guild_id: int) -> dict:
        guilds = self.data.setdefault("guilds", {})
        config = guilds.setdefault(
            str(guild_id),
            {
                "category_id": None,
                "log_channel_id": None,
                "staff_role_ids": [],
                "tickets": {},
                "panel_title": DEFAULT_PANEL_TITLE,
                "panel_description": DEFAULT_PANEL_DESCRIPTION,
                "panel_footer": "King XF Tickets",
                "panel_color": 0x5865F2,
                "button_label": "Open a Ticket",
                "button_emoji": "🎫",
                "button_style": "azul",
                "ticket_title": "{subject}",
                "ticket_description": "{details}",
                "panel_messages": [],
            },
        )
        config.setdefault("category_id", None)
        config.setdefault("log_channel_id", None)
        config.setdefault("staff_role_ids", [])
        config.setdefault("tickets", {})
        config.setdefault("panel_title", DEFAULT_PANEL_TITLE)
        config.setdefault("panel_description", DEFAULT_PANEL_DESCRIPTION)
        config.setdefault("panel_footer", "King XF Tickets")
        config.setdefault("panel_color", 0x5865F2)
        config.setdefault("button_label", "Open a Ticket")
        config.setdefault("button_emoji", "🎫")
        config.setdefault("button_style", "azul")
        config.setdefault("ticket_title", "{subject}")
        config.setdefault("ticket_description", "{details}")
        config.setdefault("panel_messages", [])
        return config

    def is_ticket_staff(self, member: discord.Member, config: dict) -> bool:
        return member.guild_permissions.manage_guild or any(
            role.id in config.get("staff_role_ids", []) for role in member.roles
        )

    def dashboard_embed(self, guild: discord.Guild) -> discord.Embed:
        config = self.guild_config(guild.id)
        category = guild.get_channel(int(config.get("category_id") or 0))
        log_channel = guild.get_channel(int(config.get("log_channel_id") or 0))
        role_mentions = [
            role.mention
            for role_id in config.get("staff_role_ids", [])
            if (role := guild.get_role(int(role_id))) is not None
        ]
        tickets = list(config["tickets"].values())
        open_count = sum(ticket.get("status") == "open" for ticket in tickets)
        closed_count = sum(ticket.get("status") == "closed" for ticket in tickets)
        embed = discord.Embed(
            title="Painel de Tickets do King XF",
            description=(
                "Configure tickets privados, personalize a mensagem e o botão do painel, escolha a equipe "
                "responsável e consulte os tickets abertos."
            ),
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Categoria dos tickets", value=category.mention if category else "Não configurada", inline=True)
        embed.add_field(name="Canal de transcrições", value=log_channel.mention if log_channel else "Não configurado", inline=True)
        embed.add_field(name="Cargos de suporte", value=", ".join(role_mentions) if role_mentions else "Não configurados", inline=False)
        embed.add_field(name="Abertos", value=str(open_count), inline=True)
        embed.add_field(name="Encerrados", value=str(closed_count), inline=True)
        embed.add_field(
            name="Mensagem do painel",
            value=(
                f"Título: **{str(config.get('panel_title') or DEFAULT_PANEL_TITLE)[:150]}**\n"
                f"Texto: {str(config.get('panel_description') or DEFAULT_PANEL_DESCRIPTION)[:500]}\n"
                f"Rodapé: {str(config.get('panel_footer', 'King XF Tickets') or 'Sem rodapé')[:100]}\n"
                f"Cor: `#{int(config.get('panel_color', 0x5865F2)):06X}`"
            ),
            inline=False,
        )
        embed.add_field(
            name="Botão de abertura",
            value=(
                f"{str(config.get('button_emoji', '🎫'))} "
                f"**{str(config.get('button_label') or 'Open a Ticket')[:80]}** • "
                f"Cor: **{str(config.get('button_style') or 'azul').title()}**"
            ),
            inline=True,
        )
        embed.add_field(
            name="Mensagem inicial do ticket",
            value=(
                f"Título: `{str(config.get('ticket_title') or '{subject}')[:200]}`\n"
                f"Texto: {str(config.get('ticket_description') or '{details}')[:500]}\n"
                "Variáveis: `{member}`, `{subject}`, `{details}`"
            ),
            inline=False,
        )
        embed.set_footer(text="Use os menus e botões abaixo para configurar os tickets deste servidor.")
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def format_ticket_template(
        self,
        template: str,
        member: discord.Member,
        subject: str,
        details: str,
    ) -> str:
        return (
            template.replace("{member}", member.mention)
            .replace("{subject}", subject)
            .replace("{details}", details)
        )

    async def refresh_ticket_panels(self, guild: discord.Guild) -> tuple[int, int]:
        config = self.guild_config(guild.id)
        updated = 0
        failed = 0
        retained: list[dict[str, int]] = []
        for panel in config.get("panel_messages", []):
            channel = guild.get_channel(int(panel.get("channel_id", 0)))
            if not isinstance(channel, discord.TextChannel):
                retained.append(panel)
                failed += 1
                continue
            try:
                message = await channel.fetch_message(int(panel.get("message_id", 0)))
                await message.edit(
                    embed=make_ticket_panel_embed(config),
                    view=TicketPanelView(self, guild.id),
                )
                retained.append(panel)
                updated += 1
            except discord.NotFound:
                continue
            except (discord.Forbidden, discord.HTTPException):
                retained.append(panel)
                failed += 1
        config["panel_messages"] = retained
        self.save()
        return updated, failed

    async def create_ticket(
        self, guild: discord.Guild, member: discord.Member, subject: str, details: str
    ) -> tuple[discord.TextChannel | None, str | None]:
        lock = self.creation_locks.setdefault((guild.id, member.id), asyncio.Lock())
        async with lock:
            return await self._create_ticket_locked(guild, member, subject, details)

    async def _create_ticket_locked(
        self, guild: discord.Guild, member: discord.Member, subject: str, details: str
    ) -> tuple[discord.TextChannel | None, str | None]:
        config = self.guild_config(guild.id)
        category = guild.get_channel(int(config.get("category_id") or 0))
        log_channel = guild.get_channel(int(config.get("log_channel_id") or 0))
        roles = [guild.get_role(int(role_id)) for role_id in config.get("staff_role_ids", [])]
        roles = [role for role in roles if role is not None]
        if not isinstance(category, discord.CategoryChannel) or not isinstance(
            log_channel, discord.TextChannel
        ) or not roles:
            return None, "The support ticket system is not fully configured yet. Please contact a server manager."
        for channel_id, ticket in config["tickets"].items():
            if ticket.get("status") == "open" and int(ticket.get("user_id", 0)) == member.id:
                existing = guild.get_channel(int(channel_id))
                if existing:
                    return None, f"You already have an open ticket: {existing.mention}"
                ticket["status"] = "closed"
                ticket["closed_at"] = datetime.now(timezone.utc).isoformat()
                ticket["close_reason"] = "The ticket channel was deleted."
                self.save()

        bot_member = guild.me
        if bot_member is None:
            return None, "I could not verify my server permissions. Please try again shortly."
        safe_name = re.sub(r"[^a-z0-9-]+", "-", member.display_name.casefold()).strip("-")[:45]
        name = f"ticket-{safe_name or 'member'}-{str(member.id)[-4:]}"[:100]
        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
            ),
        }
        for role in roles:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )
        try:
            channel = await guild.create_text_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                topic=f"King XF ticket | owner_id={member.id} | {subject[:100]}",
                reason=f"Support ticket opened by {member} ({member.id})",
            )
        except discord.Forbidden:
            return None, "I need Manage Channels and View Channel permissions to create a ticket."
        except discord.HTTPException:
            return None, "Discord could not create the ticket channel. Please try again."

        ticket = {
            "user_id": member.id,
            "subject": subject,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "claimed_by": 0,
            "status": "open",
            "prompt_message_id": 0,
        }
        config["tickets"][str(channel.id)] = ticket
        self.save()
        staff_pings = " ".join(role.mention for role in roles)
        title_template = str(config.get("ticket_title") or "{subject}")
        description_template = str(config.get("ticket_description") or "{details}")
        title = self.format_ticket_template(title_template, member, subject, details)[:256]
        description = self.format_ticket_template(
            description_template, member, subject, details
        )[:4000]
        embed = discord.Embed(
            title=title or subject[:256] or "Support request",
            description=description or None,
            color=configured_panel_color(config),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Opened by", value=member.mention, inline=True)
        embed.add_field(name="Status", value="Open • Unclaimed", inline=True)
        embed.set_footer(text="King XF Tickets")
        try:
            prompt = await channel.send(
                content=f"{member.mention} {staff_pings}",
                embed=embed,
                view=TicketChannelView(self),
                allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False),
            )
            ticket["prompt_message_id"] = prompt.id
            self.save()
        except discord.HTTPException:
            config["tickets"].pop(str(channel.id), None)
            self.save()
            await channel.delete(reason="Ticket setup failed while sending its control panel")
            return None, "The ticket channel was created, but I could not send its controls. Please try again."
        return channel, None

    async def claim_ticket(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This action is only available inside a server.", ephemeral=True)
            return
        channel_id = str(interaction.channel_id)
        config = self.guild_config(interaction.guild.id)
        ticket = config["tickets"].get(channel_id)
        if not ticket or ticket.get("status") != "open":
            await interaction.response.send_message("This is not an open King XF ticket.", ephemeral=True)
            return
        if not self.is_ticket_staff(interaction.user, config):
            await interaction.response.send_message("Only the support team can claim tickets.", ephemeral=True)
            return
        claimed_by = int(ticket.get("claimed_by", 0))
        if claimed_by and claimed_by != interaction.user.id:
            await interaction.response.send_message(
                f"This ticket has already been claimed by <@{claimed_by}>.", ephemeral=True
            )
            return
        if claimed_by == interaction.user.id:
            await interaction.response.send_message("You already own this ticket.", ephemeral=True)
            return
        ticket["claimed_by"] = interaction.user.id
        self.save()
        await interaction.response.defer(ephemeral=True, thinking=True)
        if isinstance(interaction.channel, discord.TextChannel):
            try:
                await interaction.channel.edit(
                    topic=f"King XF ticket | owner_id={ticket['user_id']} | claimed_by={interaction.user.id} | {ticket['subject'][:100]}"
                )
                await interaction.channel.send(
                    f"🙋 This ticket has been claimed by {interaction.user.mention}."
                )
            except discord.HTTPException:
                await interaction.followup.send(
                    "Your claim was saved, but I could not update the ticket channel.",
                    ephemeral=True,
                )
                return
        await interaction.followup.send("You claimed this ticket.", ephemeral=True)

    async def close_ticket(self, interaction: discord.Interaction, reason: str) -> str:
        guild = interaction.guild
        channel = interaction.channel
        user = interaction.user
        if guild is None or not isinstance(channel, discord.TextChannel) or not isinstance(user, discord.Member):
            return "This action is only available inside a server ticket."
        config = self.guild_config(guild.id)
        ticket = config["tickets"].get(str(channel.id))
        if not ticket or ticket.get("status") != "open":
            return "This is not an open King XF ticket."
        is_owner = int(ticket.get("user_id", 0)) == user.id
        if not is_owner and not self.is_ticket_staff(user, config):
            return "Only the ticket owner or support team can close this ticket."

        ticket["status"] = "closed"
        ticket["closed_at"] = datetime.now(timezone.utc).isoformat()
        ticket["closed_by"] = user.id
        ticket["close_reason"] = reason
        self.save()
        transcript = await self.make_transcript(channel, ticket, user, reason)
        log_channel = guild.get_channel(int(config.get("log_channel_id") or 0))
        transcript_saved = False
        if isinstance(log_channel, discord.TextChannel):
            log_embed = discord.Embed(
                title="Support Ticket Closed",
                color=discord.Color.dark_grey(),
                timestamp=discord.utils.utcnow(),
            )
            log_embed.add_field(name="Ticket", value=f"`{channel.name}` (`{channel.id}`)", inline=False)
            log_embed.add_field(name="Opened by", value=f"<@{ticket['user_id']}>", inline=True)
            log_embed.add_field(name="Closed by", value=user.mention, inline=True)
            log_embed.add_field(name="Subject", value=str(ticket.get("subject", "Support request"))[:1024], inline=False)
            log_embed.add_field(name="Closing note", value=reason[:1024], inline=False)
            try:
                await log_channel.send(
                    embed=log_embed,
                    file=discord.File(io.BytesIO(transcript), filename=f"ticket-{channel.id}.txt"),
                )
                transcript_saved = True
            except discord.HTTPException:
                transcript_saved = False

        prompt_id = int(ticket.get("prompt_message_id", 0))
        if prompt_id:
            try:
                prompt = await channel.fetch_message(prompt_id)
                await prompt.edit(view=None)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
        owner = guild.get_member(int(ticket.get("user_id", 0)))
        if owner:
            try:
                await channel.set_permissions(
                    owner,
                    overwrite=discord.PermissionOverwrite(view_channel=False, send_messages=False),
                    reason="Ticket closed",
                )
            except discord.HTTPException:
                pass
        try:
            await channel.edit(
                name=f"closed-{channel.name}"[:100],
                topic=f"Closed King XF ticket | owner_id={ticket['user_id']} | closed_by={user.id}",
                reason=f"Ticket closed by {user} ({user.id})",
            )
            await channel.send(f"🔒 Ticket closed by {user.mention}. {reason}")
        except discord.HTTPException:
            pass
        if transcript_saved:
            return "Ticket closed and the transcript was sent to the configured log channel."
        return "Ticket closed and archived, but I could not save its transcript. Check the log channel permissions."

    async def make_transcript(
        self,
        channel: discord.TextChannel,
        ticket: dict,
        closer: discord.Member,
        reason: str,
    ) -> bytes:
        lines = [
            f"King XF ticket transcript: #{channel.name} ({channel.id})",
            f"Owner ID: {ticket.get('user_id')}",
            f"Subject: {ticket.get('subject', '')}",
            f"Closed by: {closer} ({closer.id})",
            f"Closing note: {reason}",
            "=" * 72,
        ]
        byte_limit = 7_000_000
        current_size = sum(len(line.encode("utf-8")) + 1 for line in lines)
        async for message in channel.history(limit=5000, oldest_first=True):
            stamp = message.created_at.astimezone(timezone.utc).isoformat()
            content = message.clean_content or ""
            attachments = " ".join(attachment.url for attachment in message.attachments)
            if message.embeds:
                embeds = " ".join(embed.title or "[embed]" for embed in message.embeds)
                content = f"{content} [Embeds: {embeds}]".strip()
            if attachments:
                content = f"{content} [Attachments: {attachments}]".strip()
            line = f"[{stamp}] {message.author} ({message.author.id}): {content}"
            lines.append(line)
            current_size += len(line.encode("utf-8")) + 1
            if current_size >= byte_limit:
                lines.append("Transcript truncated because it exceeded the file size limit.")
                break
        return "\n".join(lines).encode("utf-8")

    @app_commands.command(name="ticketdashboard", description="Abrir o painel de configuração e gerenciamento de tickets.")
    async def ticket_dashboard(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage_tickets(interaction):
            await interaction.response.send_message(
                "This dashboard is available to server managers only.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild),
            view=TicketDashboardView(self),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TicketCog(bot))
