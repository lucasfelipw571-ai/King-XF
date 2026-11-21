import discord
from discord import app_commands
from discord.ext import commands


class ServerToolsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="memberinfo", description="View useful information about a server member.")
    async def memberinfo(self, interaction: discord.Interaction, member: discord.Member):
        embed = discord.Embed(title=f"Member: {member.display_name}", color=member.color if member.color.value else discord.Color.blurple())
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Username", value=f"{member.name} ({member.mention})", inline=False)
        embed.add_field(name="User ID", value=str(member.id), inline=True)
        embed.add_field(name="Joined server", value=discord.utils.format_dt(member.joined_at, style="R") if member.joined_at else "Unknown", inline=True)
        embed.add_field(name="Discord account created", value=discord.utils.format_dt(member.created_at, style="D"), inline=True)
        roles = [role.mention for role in reversed(member.roles) if role != interaction.guild.default_role]
        embed.add_field(name=f"Roles ({len(roles)})", value=", ".join(roles[:15]) if roles else "No roles", inline=False)
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="roleinfo", description="View information about a server role.")
    async def roleinfo(self, interaction: discord.Interaction, role: discord.Role):
        embed = discord.Embed(title=f"Role: {role.name}", color=role.color if role.color.value else discord.Color.blurple())
        embed.add_field(name="Role ID", value=str(role.id), inline=True)
        embed.add_field(name="Members", value=str(len(role.members)), inline=True)
        embed.add_field(name="Position", value=str(role.position), inline=True)
        embed.add_field(name="Mentionable", value="Yes" if role.mentionable else "No", inline=True)
        embed.add_field(name="Displayed separately", value="Yes" if role.hoist else "No", inline=True)
        embed.add_field(name="Created", value=discord.utils.format_dt(role.created_at, style="D"), inline=True)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="serverinfo", description="View information about this server.")
    async def serverinfo(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        embed = discord.Embed(title=guild.name, color=discord.Color.blurple())
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
        embed.add_field(name="Server ID", value=str(guild.id), inline=True)
        embed.add_field(name="Members", value=str(guild.member_count or 0), inline=True)
        embed.add_field(name="Roles", value=str(max(0, len(guild.roles) - 1)), inline=True)
        embed.add_field(name="Text channels", value=str(len(guild.text_channels)), inline=True)
        embed.add_field(name="Voice channels", value=str(len(guild.voice_channels)), inline=True)
        embed.add_field(name="Created", value=discord.utils.format_dt(guild.created_at, style="D"), inline=True)
        if guild.owner:
            embed.add_field(name="Owner", value=guild.owner.mention, inline=True)
        await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="avatar", description="Show a member's avatar.")
    async def avatar(self, interaction: discord.Interaction, member: discord.Member | None = None):
        target = member or interaction.user
        embed = discord.Embed(title=f"{target.display_name}'s Avatar", color=discord.Color.blurple())
        embed.set_image(url=target.display_avatar.with_size(1024).url)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ServerToolsCog(bot))
