"""What people say about time, and what comes of it."""
import json
import time
from datetime import datetime

import pytest

from sky import config, reminders
from sky.brain.actions import Invalid, Remind, to_action
from sky.brain.lines import Lines, item
from sky.contracts import Screen
from sky.reminders import Due, Wish, duration, moment, understand

NOW = datetime(2026, 12, 24, 17, 14)        # a Thursday


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    return tmp_path


@pytest.mark.parametrize("said, seconds", [
    ("10 minutes", 600), ("ten minutes", 600), ("an hour", 3600), ("an hour and a half", 5400), ("half an hour", 1800), ("two and a half hours", 9000), ("1h 30m", 5400), ("90s", 90),
    ("1 hour and 20 minutes", 4800), ("a quarter of an hour", 900), ("three quarters of an hour", 2700), ("twenty five minutes", 1500), ("a couple of minutes", 120), ("2 days", 172800),
    ("1.5 hours", 5400), ("25-minute", 1500), ("ten", None), ("soon", None), ("ten minutes ago", None), ("0 minutes", None), ("900 days", None)])
def test_how_long(said, seconds):
    assert duration(said) == seconds


@pytest.mark.parametrize("said, at, again", [
    ("in 20 minutes", "24 17:34", ""), ("at 6", "24 18:00", ""), ("6 pm", "24 18:00", ""), ("at 6 p.m.", "24 18:00", ""), ("6:30", "24 18:30", ""), ("18:30", "24 18:30", ""), ("at 5", "25 17:00", ""),
    ("noon", "25 12:00", ""), ("at midnight", "25 00:00", ""), ("quarter to 7", "24 18:45", ""), ("half past eight", "24 20:30", ""), ("ten past six", "24 18:10", ""), ("7 o'clock", "24 19:00", ""),
    ("tomorrow", "25 09:00", ""), ("tomorrow at 9", "25 09:00", ""), ("tomorrow at 3", "25 15:00", ""), ("tomorrow at half past 8 in the evening", "25 20:30", ""), ("tomorrow morning", "25 09:00", ""),
    ("tomorrow night", "25 21:00", ""), ("tonight", "24 20:00", ""), ("tonight at 11", "24 23:00", ""), ("this evening", "24 19:00", ""), ("the day after tomorrow at noon", "26 12:00", ""),
    ("friday", "25 09:00", ""), ("on sunday at 1", "27 13:00", ""), ("next thursday at 10", "31 10:00", ""), ("the 28th at 3 pm", "28 15:00", ""), ("9 on monday", "28 09:00", ""),
    ("every day at 8", "25 08:00", "0,1,2,3,4,5,6"), ("daily at 20:15", "24 20:15", "0,1,2,3,4,5,6"), ("every weekday at 5:45", "24 17:45", "0,1,2,3,4"), ("at 9 every weekday", "25 09:00", "0,1,2,3,4"),
    ("every monday and thursday at 6", "24 18:00", "0,3"), ("every morning", "25 09:00", "0,1,2,3,4,5,6"), ("on weekends at 10", "26 10:00", "5,6"), ("every 2 hours", "24 19:14", "7200"),
    ("every half hour", "24 17:44", "1800"), ("2026-12-26 08:05", "26 08:05", ""), ("at 8", "24 20:00", ""), ("monday to friday at 7", "25 07:00", "0,1,2,3,4"), ("7 am monday through friday", "25 07:00", "0,1,2,3,4"),
    ("friday to monday at 7", "25 07:00", "4,5,6,0"), ("on mondays at 7", "28 07:00", "0"), ("mondays and fridays", "25 09:00", "0,4"), ("this weekend", "26 09:00", ""), ("on the weekend at 11", "26 11:00", "")])
def test_when(said, at, again):
    found = moment(said, NOW)
    assert found and (f"{found.at:%d %H:%M}", found.again) == (at, again)


def test_dates_further_away():
    assert moment("january 5th", NOW).at == datetime(2027, 1, 5, 9) and moment("on the 3rd of march at 14:00", NOW).at == datetime(2027, 3, 3, 14)
    assert moment("the 31st", datetime(2026, 11, 2)).at == datetime(2026, 12, 31, 9), "November has none"


@pytest.mark.parametrize("said", ["", "when she gets home", "an hour before my flight", "soon", "25:00", "at 13 pm", "february 30th", "today at 3", "every other day", "2026-12-24 09:00", "2026-02-30 10:00",
                                  "every minute of the day", "6 7", "monday tuesday", "in 10", "9 to 5", "weekend", "weekday", "next weekend", "saturday and sunday"])
def test_what_is_no_time(said):
    assert moment(said, NOW) is None


@pytest.mark.parametrize("said, how, at, what", [
    ("Set a timer for 10 minutes.", "timer", "24 17:24", ""), ("timer 10 minutes", "timer", "24 17:24", ""), ("Can you set a ten-minute timer, please?", "timer", "24 17:24", ""),
    ("start a 5 minute timer for the pizza", "timer", "24 17:19", "pizza"), ("Set a pizza timer for 12 minutes", "timer", "24 17:26", "pizza"), ("set a timer called tea for 4 minutes", "timer", "24 17:18", "tea"),
    ("Set a timer for an hour and a half", "timer", "24 18:44", ""), ("count down 30 seconds", "timer", "24 17:14", ""),
    ("Wake me up at 7", "alarm", "25 07:00", ""), ("set an alarm for 7:30 a.m.", "alarm", "25 07:30", ""), ("set an alarm for tomorrow at 8 for the dentist", "alarm", "25 08:00", "dentist"),
    ("set a 6 am alarm", "alarm", "25 06:00", ""), ("set an alarm for 5:45 every weekday", "alarm", "25 05:45", ""), ("wake me up in half an hour", "alarm", "24 17:44", ""),
    ("Remind me to call mom at 6.", "reminder", "24 18:00", "call mom"), ("remind me in 20 minutes to check the oven", "reminder", "24 17:34", "check the oven"),
    ("Remind me tomorrow at nine about the meeting", "reminder", "25 09:00", "the meeting"), ("remind me tomorrow to call mom at 9", "reminder", "25 09:00", "call mom"),
    ("remind me to take the trash out tomorrow morning", "reminder", "25 09:00", "take the trash out"), ("in 10 minutes remind me to stretch", "reminder", "24 17:24", "stretch"),
    ("set a reminder for 8 pm to feed the cat", "reminder", "24 20:00", "feed the cat"), ("Don't let me forget to call Dad tomorrow at 5", "reminder", "25 17:00", "call Dad"),
    ("remind me to check my mail at 14:30", "reminder", "25 14:30", "check your mail"), ("remind me in 5 minutes", "reminder", "24 17:19", "")])
def test_wishes(said, how, at, what):
    wish = understand(said, NOW)
    assert wish and (wish.how, f"{wish.when.at:%d %H:%M}", wish.what) == (how, at, what)


@pytest.mark.parametrize("said", ["set a timer", "remind me to buy milk", "remind me when Nora writes", "what time is it", "set the volume to 30", "open the timer app", "play alarm by Anne-Marie", "what's a kitchen timer",
                                  "search youtube for a 10 minute timer", "how much is a tesla", "how long is the great wall", "how long until christmas", "stop", "remind me an hour before my flight",
                                  "write a reminder to Sam about the rent", "buy me a 10 minute timer on amazon", "ten minutes", "what is left of rome", "cancel my subscription", "add 5 minutes of silence to the video"])
def test_what_is_for_somebody_who_thinks(said):
    assert understand(said, NOW) is None


def carried(said, now=NOW):
    return reminders.carry_out(understand(said, now), now.timestamp())


def test_a_day_with_timers():
    assert carried("set a pizza timer for 12 minutes") == "12 minutes for pizza, starting now."
    assert carried("set a timer for an hour") == "1 hour, starting now."
    later = NOW.replace(minute=17)
    assert carried("how much time is left on the pizza timer", later) == "9 minutes left on the pizza timer."
    assert carried("add 5 minutes to the pizza timer", later) == "Okay, 14 minutes left."
    assert carried("cancel the timer", later).startswith("Which one? There's ") and len(reminders.pending()) == 2
    assert carried("cancel the pizza timer", later) == "The timer is off."
    assert carried("what timers do I have", later) == "57 minutes left on the timer."
    assert carried("cancel all timers") == "The timer is off." and carried("cancel the timer") == "No timer is running."
    assert carried("wake me up at 7") == "Your alarm goes off tomorrow at 7:00 AM."
    assert carried("remind me every weekday at 9 to stand up") == "I'll remind you every weekday at 9:00 AM: stand up."
    assert carried("remind me every two hours to drink water") == "I'll remind you every 2 hours: drink water."
    assert carried("remind me on sunday at 1 about the game") == "I'll remind you on Sunday, December 27 at 1:00 PM: the game."
    assert carried("what are my reminders") == ("Reminder every 2 hours: drink water, reminder every weekday at 9:00 AM: stand up, and reminder on Sunday, December 27 at 1:00 PM: the game.")
    assert carried("cancel my reminder about the game") == "Okay, no reminder." and carried("cancel my 7:00 alarm") == "The alarm is off."
    assert carried("delete my reminder about the dentist").startswith("I can't find that reminder.")
    assert [due.what for due in reminders.pending()] == ["drink water", "stand up"]


def test_what_is_due_and_what_comes_back():
    at = NOW.timestamp()
    for said in ("set a timer for 10 minutes", "remind me every weekday at 9 to stand up", "remind me every 2 hours to drink water"):
        carried(said)
    assert reminders.take_due(at + 599) == []
    before = reminders.changes()
    assert [due.kind for due in reminders.take_due(at + 601)] == ["timer"] and reminders.take_due(at + 601) == [] and reminders.changes() > before
    monday = datetime(2026, 12, 28, 8, 59).timestamp()          # the PC was off since Thursday
    assert [due.what for due in reminders.take_due(monday)] == ["drink water", "stand up"]
    assert [(due.what, f"{datetime.fromtimestamp(due.at):%d %H:%M}") for due in reminders.pending()] == [("stand up", "28 09:00"), ("drink water", "28 09:14")]
    assert reminders.title(Due(1, "timer", 0, "pizza")) == "Time's up: pizza" and reminders.title(Due(1, "reminder", 0, "call your mom")) == "Call your mom"
    assert reminders.title(Due(1, "alarm", NOW.timestamp())) == "It's 5:14 PM" and [reminders.short(s) for s in (59.2, 0, 125, 3600)] == ["1:00", "0:00", "2:05", "1:00:00"]


@pytest.mark.parametrize("broken", ["", "{}", "[1]", '[{"id": 1}]', "null"])
def test_a_broken_file(home, broken):
    (home / "reminders.json").write_text(broken, "utf-8")
    assert reminders.pending() == [] and carried("set a timer for 1 minute") and len(json.loads((home / "reminders.json").read_text("utf-8"))) == 1


# --- what the brain writes ---

def said(line):
    lines = Lines()
    lines.feed(line + "\n")
    return to_action(item(lines.next()), "", Screen(None), True, False, (1000, 1000), True)


def test_the_brain_has_words_for_it():
    assert said('timer 10m "pizza"') == Remind("timer", "in 10m", "pizza") and said("timer 1h 30m") == Remind("timer", "in 1h 30m")
    assert said('alarm "7:00" "gym"') == Remind("alarm", "7:00", "gym") and said("alarm 7:00") == Remind("alarm", "7:00")
    assert said('remind "tomorrow 9:00" "call the dentist"') == Remind("reminder", "tomorrow 9:00", "call the dentist")
    assert said("remind list") == Remind("list") and said('remind cancel "dentist"') == Remind("cancel", what="dentist")
    for wrong in ('remind "whenever" "x"', "timer pizza", 'remind "call mom"'):
        with pytest.raises(Invalid, match="time"):
            said(wrong)


@pytest.mark.parametrize("said", [
    "remind me to read chapter 5", "remind me to buy milk at 7 eleven", "remind me to send the report by friday", "remind me to do it on a weekday", "wake me up at 7 for my flight on saturday",
    "set an alarm for 7 to go to the gym on monday", "remind me to take my pills at 8 a.m. and 8 p.m.", "remind me on the 5th of every month to pay rent", "remind me to drink water every hour from 9 to 5",
    "remind me to call the office before noon"])
def test_what_somebody_has_to_think_about(said):
    """Half of a time in there and half of it left over makes a reminder at the wrong moment."""
    assert understand(said, NOW) is None


@pytest.mark.parametrize("said, at, what", [
    ("remind me to read page 6 tomorrow", "25 09:00", "read page 6"), ("remind me to pick up the kids at 3", "25 15:00", "pick up the kids"), ("remind me to clean the garage this weekend", "26 09:00", "clean the garage"),
    ("remind me in 10 minutes that the party is on friday at 6", "24 17:24", "the party is on friday at 6"), ("remind me at 2:45 about the meeting at 3", "25 14:45", "the meeting at 3"), ("remind me to buy a 2 at 6", "24 18:00", "buy a 2"), ("remind me at 9 to call mom on saturday", "26 09:00", "call mom")])
def test_what_needs_no_thinking(said, at, what):
    found = understand(said, NOW)
    assert (f"{found.when.at:%d %H:%M}", found.what) == (at, what)


def test_after_midnight_it_says_which_day_it_means():
    late = datetime(2026, 12, 25, 0, 40)                # a Friday, for whoever is still up Thursday night
    assert reminders.confirm(understand("remind me to call mom tomorrow at 7", late), late) == "I'll remind you tomorrow, Saturday, at 7:00 AM: call mom."
    assert reminders.confirm(understand("wake me up at 8", late), late) == "Your alarm goes off today, Friday, at 8:00 AM."
    assert reminders.confirm(understand("remind me to go to bed at 2", late), late) == "I'll remind you at 2:00 AM: go to bed."
    assert understand("remind me to lock up at 1", datetime(2026, 12, 24, 22, 0)).when.at == datetime(2026, 12, 25, 1)


@pytest.fixture
def new_york(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("only where a program can choose its time zone")
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("now, said, seconds", [(datetime(2026, 11, 1, 1, 20), "set a timer for 1 hour", 3600), (datetime(2026, 11, 1, 1, 20, fold=1), "set a timer for 10 minutes", 600),
                                                (datetime(2027, 3, 14, 1, 50), "set a timer for 90 minutes", 5400), (datetime(2026, 11, 1, 0, 30), "wake me up in 8 hours", 28800)])
def test_the_night_in_which_the_clocks_change(new_york, now, said, seconds):
    assert understand(said, now).when.at.timestamp() - now.timestamp() == seconds


def test_what_comes_back_at_nine_does_so_everywhere(new_york, monkeypatch):
    friday = datetime(2027, 3, 12, 15)
    reminders.carry_out(understand("wake me up every day at 2:30 am", friday), friday.timestamp())
    rang = []
    for _ in range(4):
        due = reminders.pending()[0]
        rang.append(f"{datetime.fromtimestamp(due.at):%d %H:%M}")
        assert reminders.take_due(due.at + 1)
    assert rang == ["13 02:30", "14 03:30", "15 02:30", "16 02:30"], "there is no 2:30 that night, and the days after it's as before"
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    assert f"{datetime.fromtimestamp(reminders.pending()[0].at):%H:%M}" == "02:30", "the computer has come along on a trip"
