import asyncio
import zoneinfo
from datetime import datetime, timedelta

import dateparser
import discord
from discord.ext import tasks

import Bot
import other.Logger as Logger
import other.Settings as Settings


remindme_settings = Settings.Settings()

timezones: dict[str, str] = {
    tz.lower(): tz for tz in sorted(zoneinfo.available_timezones())
    if "/" in tz and not tz.startswith((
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
    ))
}


class Reminder:
    def __init__(self, uid:int, made:int, when:int, note:str, guild:int, channel:int, message:int):
        self.uid = uid
        self.made = made
        self.when = when
        self.note = note
        self.guild = guild
        self.channel = channel
        self.message = message

class TimeSelectModal(discord.ui.Modal, title="When would you like to be reminded?"):
    time = discord.ui.TextInput(required=True, label="Time", placeholder="e.g. \"2026-12-07\", \"tomorrow at 11:30 AM\", \"March 3rd\"")
    zone = discord.ui.TextInput(required=False, label="Time Zone", placeholder="e.g. \"America/Phoenix\", \"Europe/Athens\", \"Asia/Seoul\"")

    def __init__(self, reminder: Reminder) -> None:
        super().__init__()
        self.reminder = reminder

    async def on_submit(self, interaction: discord.Interaction):
        r = self.reminder
        if not (reminder := await confirmReminder(ctx=interaction, time=self.time.value, zone=self.zone.value)):
            return
        when, _ = reminder
        setReminder(r.uid, r.made, when, r.note, r.message, r.guild, r.channel)

class ReminderView(discord.ui.LayoutView):
    class RemindRow(discord.ui.ActionRow):
        @discord.ui.button(label="Remind me again later", style=discord.ButtonStyle.primary)
        async def remind_again(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
            assert self.view, "remind again run outside view"
            await interaction.response.send_modal(TimeSelectModal(self.view.reminder))

    def __init__(self, reminder: Reminder) -> None:
        super().__init__(timeout=None)
        self.reminder = reminder
        container = discord.ui.Container(
            discord.ui.TextDisplay("# Reminder"),
            discord.ui.TextDisplay(f"""Hello I'm here to remind you of a thing you left on <t:{reminder.made}>{f" (https://discord.com/channels/{reminder.guild}/{reminder.channel}/{reminder.message})"
                                if reminder.guild and reminder.channel and reminder.message else ""} {f"```{reminder.note}```" if reminder.note else ""}"""),
            discord.ui.Separator(),
            self.RemindRow()
        )

        self.add_item(container)

class ConfirmView(discord.ui.LayoutView):
    message: discord.Message | None

    class ConfirmRow(discord.ui.ActionRow):
        @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success, custom_id="confirm")
        async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
            assert self.view, "confirm run outside view"
            await self.view.finish(interaction=interaction, confirm=True)

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, custom_id="cancel")
        async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
            assert self.view, "cancel run outside view"
            await self.view.finish(interaction=interaction, confirm=False)
    
    class SetZoneRow(discord.ui.ActionRow):
        @discord.ui.button(label="Set time zone as default", style=discord.ButtonStyle.secondary, custom_id="setzone")
        async def setzone(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
            assert self.view, "setzone run outside view"
            remindme_settings.set_setting(uid=interaction.user.id, name="timezone", value=self.view.zone)
            await interaction.response.send_message(f"Your default time zone is now {self.view.zone}.", ephemeral=True)

    def __init__(self, uid:int, dt:datetime) -> None:
        super().__init__(timeout=60)
        self.uid = uid
        self.dt = dt

        self.confirm = False
        self.done = asyncio.Event()

        self.when = int(dt.timestamp())
        self.zone = str(dt.tzinfo)
        offset = format_offset(dt.utcoffset())

        self.header = discord.ui.TextDisplay("# Confirm reminder")
        self.body = discord.ui.TextDisplay(f"You'll receive a reminder on <t:{self.when}>. Is that ok?")
        self.footer = discord.ui.TextDisplay(f"-# {self.zone} ({offset}) - {dt:%Y-%m-%d at %H:%M}")
        self.separator = discord.ui.Separator()
        self.buttons = self.ConfirmRow()

        self.container = discord.ui.Container(
            self.header,
            self.body,
            *([self.footer] if self.dt.tzinfo else []), # don't show the time zone if there is none
            self.separator,
            self.buttons,
        )
        self.add_item(self.container)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.done.is_set() and interaction.user.id != self.uid:
            await interaction.response.send_message(content="You didn't request this reminder!", ephemeral=True)
            return False
        return True
    
    async def finish(self, interaction: discord.Interaction | None, confirm: bool) -> None:
        if self.done.is_set():
            return

        self.confirm = confirm
        self.done.set()

        self.header.content = "## Reminder set" if confirm else "## Reminder cancelled"
        self.body.content = f"I'll DM you on <t:{self.when}>." if confirm else "You won't be reminded."

        self.container.remove_item(self.buttons)

        if confirm:
            self.timeout = None
            self.container.accent_color = discord.Color.green()
            if self.dt.tzinfo:
                self.container.add_item(self.SetZoneRow())
            else:
                self.stop()
                self.container.remove_item(self.separator)
        else:
            self.stop()
            self.container.accent_color = discord.Color.red()
            self.container.remove_item(self.separator)
            if self.dt.tzinfo:
                self.container.remove_item(self.footer)
        
        if interaction:
            await interaction.response.edit_message(view=self)
        elif self.message:
            await self.message.edit(view=self)
    
    async def on_timeout(self) -> None:
        await self.finish(interaction=None, confirm=False)


def format_offset(offset:timedelta|None) -> str:
    if offset is None:
        return ""

    total_minutes = int(offset.total_seconds()) // 60

    sign = "-" if total_minutes < 0 else "+"
    hours, minutes = divmod(abs(total_minutes), 60)

    return(f"UTC{sign}{hours:02d}:{minutes:02d}")

def setReminder(uid: int, made: int, when: int, note: str, message: int|None,guild:int|None, channel:int|None) -> None:
    Bot.Deweybase.write_data(statement=Bot.Deweybase.create_write_statement(table="remindme",
    values=["uid","made","whenr","note","message","guild","channel"]), data=(uid,made,when,note,message,guild,channel))

def removeReminder(uid:int,when:int,made:int,messageid:int|None) -> None:
    Bot.Deweybase.write_data(statement=Bot.Deweybase.create_delete_statement(table="remindme",
    where=["uid","whenr","made"] if not messageid else ["uid","whenr","made","message"]), data=(uid,when,made,)if not messageid else(uid,when,made,messageid,))

def getReminders(whose: None | int = None) -> list[Reminder]:
    try:
        a = Bot.Deweybase.read_data(statement=Bot.Deweybase.create_read_statement(table="remindme",values=["uid","made","whenr","note","message","guild","channel"],
                                                                                    where=["uid"] if whose else []), parameters=(whose,) if whose else ())
        b = []

        for i in a:
            b.append(Reminder(uid=i[0],made=i[1],when=i[2],note=i[3],message=i[4],guild=i[5],channel=i[6]))

        return b
    except IndexError:
        return []

async def confirmReminder(ctx : discord.Interaction, time:str, zone:str) -> tuple[int, int] | None:
    await ctx.response.defer()

    dt = dateparser.parse(
        date_string=time,
        settings={
            "RETURN_AS_TIMEZONE_AWARE": False,
            "PARSERS": ["timestamp", "relative-time"],
        },
    )

    if not dt:
        if not zone:
            if not (tz_setting := remindme_settings.get_setting(uid=ctx.user.id, name="timezone")):
                await ctx.followup.send("Setting an absolute time requires a time zone!")
                return
            assert type(tz_setting) == str, "time zone setting returned non-string"
            zone = tz_setting

        if not (tz := timezones.get(zone.lower().strip())):
            await ctx.followup.send("Please enter a valid time zone.")
            return
    
        dt = dateparser.parse(
            date_string=time,
            settings={
                "TIMEZONE": tz,
                "RETURN_AS_TIMEZONE_AWARE": True,
                "PREFER_DATES_FROM": "future",
            },
        )
    
    if not dt:
        await ctx.followup.send("Couldn't parse the time")
        return

    view = ConfirmView(uid=ctx.user.id, dt=dt)
    view.message = await ctx.followup.send(view=view, wait=True)
    message = view.message.id
    assert message, "response message ID not found"

    await view.done.wait()
    if not view.confirm:
        return

    when = int(dt.timestamp())
    return when, message

@tasks.loop(name="remindme-task", minutes=1)
async def remindme_task():
    Logger.log(" [EVIL REMINDER TASK] im runnninggg")
    reminders = getReminders()
    reminder_qualifiers:list[Reminder] = []

    timestamp = int(datetime.now().timestamp())
    for user in reminders:
        if timestamp >= user.when:
            reminder_qualifiers.append(user)


    for i in reminder_qualifiers:
        try:
            user = Bot.client.get_user(i.uid)
            if user == None: user = await Bot.client.fetch_user(i.uid)
            
            await user.send(view=ReminderView(i))
        except discord.errors.Forbidden:
            pass
        except discord.errors.NotFound:
            pass

        #set the timeout to -2 so they don't qualify again (we don't dm them again)
        removeReminder(uid=i.uid,when=i.when,made=i.made,messageid=i.message)

Bot.client.on_ready_functions.append(remindme_task.start)