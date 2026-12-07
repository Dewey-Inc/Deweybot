import zoneinfo
from datetime import datetime

import discord

import Bot
import other.Remindme as Remindme


COMMON_TIMEZONES = [
    "Pacific/Honolulu",
    "America/Anchorage",
    "America/Los_Angeles",
    "America/Vancouver",
    "America/Denver",
    "America/Phoenix",
    "America/Chicago",
    "America/New_York",
    "America/Halifax",
    "America/Sao_Paulo",
    "Europe/London",
    "Europe/Paris",
    "Europe/Athens",
    "Europe/Moscow",
    "Europe/Istanbul",
    "Asia/Dubai",
    "Asia/Karachi",
    "Asia/Bangkok",
    "Asia/Shanghai",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Australia/Sydney",
    "Australia/Adelaide",
    "Pacific/Auckland",
]

timezones = {
    tz.lower(): tz for tz in sorted(zoneinfo.available_timezones())
    if tz == "UTC" or ("/" in tz and not tz.startswith((
        # exclude legacy and non-standard names
        "Etc/",
        "SystemV/",
        "posix/",
        "right/",
        "US/",
        "Canada/",
        "Brazil/",
        "Chile/",
        "Mexico/",
    )))
}

remindme_settings = Remindme.remindme_settings


def timezone_offset(zone: str) -> str:
    try:
        tz = zoneinfo.ZoneInfo(zone)
    except zoneinfo.ZoneInfoNotFoundError:
        return ""

    return Remindme.format_offset(datetime.now(tz).utcoffset())

async def timezone_autocomplete(ctx : discord.Interaction, current:str) -> list[discord.app_commands.Choice[str]]:
    query = current.lower().strip().replace(" ", "_")

    if not query:
        return [
            discord.app_commands.Choice(name=f"{zone} ({timezone_offset(zone)})", value=zone)
            for zone in COMMON_TIMEZONES
        ]
    
    match_start = [
        zone for tz_lower, zone in timezones.items()
        if tz_lower.startswith(query)
    ]
    match_contains = [
        zone for tz_lower, zone in timezones.items()
        if query in tz_lower and not tz_lower.startswith(query)
    ]

    return [
        discord.app_commands.Choice(name=f"{zone} ({timezone_offset(zone)})", value=zone)
        for zone in (match_start + match_contains)[:25]
    ]

remindme_group = discord.app_commands.Group(name="remindme", description="Dewey reminders")

@remindme_group.command(name="add", description="Schedule a reminder DM")
@discord.app_commands.describe(
    time="When the reminder should be sent (e.g. \"2026-12-07\", \"tomorrow at 11:30 AM\", \"March 3rd\")",
    zone="Time zone override (e.g. \"America/Phoenix\", \"GMT\", \"UTC+3\")",
    note="Message to include with the reminder",
)
@discord.app_commands.autocomplete(zone=timezone_autocomplete)
async def remindme_add(ctx:discord.Interaction, time:str, zone:str="", note: str="") -> None:
    if len(note) > 256:
        await ctx.response.send_message("Note must be 256 characters or less")
        return

    if not (reminder := await Remindme.confirmReminder(ctx=ctx, time=time, zone=zone)):
        return
    when, message = reminder

    now = int(datetime.today().timestamp())
    Remindme.setReminder(uid=ctx.user.id,made=now,when=when,note=note,message=message,guild=ctx.guild_id,channel=ctx.channel_id)


remindme_settings_group = discord.app_commands.Group(name="settings", description="Dewey remindme settings")

@remindme_settings_group.command(name="time-zone", description="Change your default time zone for new reminders")
@discord.app_commands.describe(
    zone="What time zone to use (e.g. \"America/Phoenix\", \"Europe/Athens\", \"Pacific/Auckland\")"
)
@discord.app_commands.autocomplete(zone=timezone_autocomplete)
async def remindme_settings_timezone(ctx : discord.Interaction, zone:str) -> None:
    if not (tz := timezones.get(zone.lower().strip())):
        await ctx.response.send_message("Please enter a valid time zone.")
        return
    
    remindme_settings.set_setting(uid=ctx.user.id, name="timezone", value=tz)
    await ctx.response.send_message(f"Your default time zone is now {tz}. This does not affect existing reminders.")

remindme_group.add_command(remindme_settings_group)
Bot.tree.add_command(remindme_group)
