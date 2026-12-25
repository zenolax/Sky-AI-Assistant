"""When "Sky" is a name and when it is only the sky."""
import pytest

from sky.voice import address
from sky.voice.address import called, dances, expected, goes_on, is_wish, keeps_listening, reply, says_stop, says_wait, unfinished, words_for_us


@pytest.mark.parametrize("said, wanted", [
    ("Sky.", ""), ("Sky!", ""), ("Sky?", ""), ("Hey Sky", ""), ("Hey, Skye.", ""), ("Okay Sky.", ""), ("Yo Sky!", ""), ("Skying.", ""), ("Um, hey Sky...", ""),
    ("Sky, open Spotify.", "Open Spotify."), ("Sky open Spotify", "Open Spotify"), ("Hey Sky, what time is it?", "What time is it?"), ("Skye, turn the volume down.", "Turn the volume down."),
    ("Sky. Open Discord.", "Open Discord."), ("Sky, can you make a new folder?", "Can you make a new folder?"),
    ("Okay, so, Sky, play some music.", "Play some music."), ("Sky, is it going to rain?", "Is it going to rain?"), ("Sky is the Wi-Fi on?", "Is the Wi-Fi on?"),
    ("Sky, I need you to rename that file.", "I need you to rename that file."), ("Sky, stop.", "Stop."), ("Sky. Sky, stop that.", "Stop that."), ("Sky, in Notepad, write hello.", "In Notepad, write hello."),
    ("Sky, volume 20.", "Volume 20."), ("Sky, and also close Discord.", "And also close Discord."), ("Sky, today is my mom's birthday, write her something nice.", "Today is my mom's birthday, write her something nice."),
    ("Sky opens Spotify.", "Open Spotify."), ("Sky searches YouTube for cats.", "Search YouTube for cats."), ("Sky turns the volume down.", "Turn the volume down."), ("Sky closes it", "Close it"),
    ("What? Sky, open Spotify. And play some jazz.", "Open Spotify. And play some jazz."), ("I'm bored. Hey Sky!", ""), ("Sky, is it raining? I want to go out.", "Is it raining? I want to go out."),
    ("The sky set the volume to 20.", "Set the volume to 20."), ("YoSky open YouTube.", "Open YouTube."), ("HeySkye, stop.", "Stop."), ("the sky, can you open it?", "Can you open it?"),
    ("Open Spotify, Sky.", "Open Spotify"), ("What time is it, Sky?", "What time is it?"), ("Can you turn that down, Sky?", "Can you turn that down?")])
def test_these_are_for_us(said, wanted):
    assert words_for_us(said) == wanted


@pytest.mark.parametrize("said", [
    "The sky is really blue today.", "Look at the sky, it's beautiful.", "There's not a cloud in the sky.", "Sky is the limit.", "Sky's the limit.", "Sky, is the limit, man.", "Skyrim is still the best game ever.",
    "Prices are going sky high again.", "Sky News is on.", "Sky high prices everywhere.", "Sky blue is my favorite color.", "Sky and sea looked the same.", "I love the night sky.", "We went skydiving.",
    "Did you see the sky?", "What a sky!", "This guy is so annoying.", "Let's jump on Skype later.", "Sky looks pretty tonight.", "He painted a red sky.", "She named her dog Sky.", "I talked to Sky yesterday.",
    "Skywalker is his father.", "The Skyblock server is down.", "Skies are grey.", "Look, the sky.", "The sky turned red.", "The sky opened up.", "The sky show was great.", "The sky.", "The skyscraper, open it.", "I saw the sky open up.", "Sky turned red.", "Sky turns dark at five.", "Look outside. Sky is so blue.", "Sky is blue. Isn't it?", "It was dark, sky.", "Hello there.", "", "Skyscrapers are tall."])
def test_these_are_not(said):
    assert words_for_us(said) is None


@pytest.mark.parametrize("so_far, yes", [("Sky", True), ("Hey Sky, op", True), ("Okay Skye", True), ("Skyda", True), ("The sky is", False), ("This guy", False), ("Skype", False), ("Skyrim is", False),
                                         ("I open", False), ("Let's go sky", False), ("What? Sky", True), ("Oh wow. The sky", False), ("The sky set the", True), ("The sky was", False), ("YoSky", True), ("The sky", False), ("", False), ("Did you ski", False), ("Skyscraper", False), ("Skydiving is", False)])
def test_the_first_moment(so_far, yes):
    assert called(so_far) == yes


def test_the_name_has_to_come_when_the_words_say_so():
    """Somebody said "he painted a red sky", and the speech model, which expects its name, wrote "Hey Sky, what's up?"."""
    assert called("Sky, open", 0.3) and called("Hey Sky", 0.8) and called("Okay, so, Sky", 1.6) and called("I'm bored. Hey Sky", 1.9)
    assert not called("Sky, what's up?", 0.8) and not called("Hey Sky, what's up?", 1.3)


@pytest.mark.parametrize("text, yes", [
    ("Play some jazz.", True), ("And turn it up.", True), ("No, the other one.", False), ("Now close it.", True), ("What about tomorrow?", True), ("How big is it?", True), ("Can you make it louder?", True),
    ("Actually, open the second one.", True), ("Next song.", True), ("Louder!", True), ("Never mind.", True), ("Yeah, I'll be there in five.", False), ("I'm coming, mom.", False), ("That was a good game.", False),
    ("He said he would call me.", False), ("What a day.", False), ("Thanks.", False), ("Look's good.", False), ("Is he serious", False), ("Dinner's ready.", False), ("", False)])
def test_does_it_sound_like_a_wish(text, yes):
    assert is_wish(text) == yes


@pytest.mark.parametrize("text, more", [("Open the", True), ("Write a letter to", True), ("Open Spotify and...", True), ("Search for,", True), ("Make a folder called", True), ("Um", True), ("Open Spotify.", False),
                                        ("What time is it?", False), ("Turn it on.", True), ("Stop.", False), ("Log in.", True), ("Close this window", False)])
def test_somebody_who_is_still_thinking(text, more):
    assert unfinished(text) == more             # "turn it on" costs half a second more, which is better than cutting people off


def test_stop():
    assert all(says_stop(t) for t in ("Stop.", "Stop it!", "please stop", "Cancel that.", "Never mind.", "No, stop", "Forget it"))
    assert not any(says_stop(t) for t in ("Stop the music at ten.", "Don't stop", "Open it", "", "Cancel my subscription"))


@pytest.mark.parametrize("said, kind", [
    ("Send.", "yes"), ("Send it!", "yes"), ("Yes, send it.", "yes"), ("Okay, go ahead and send it.", "yes"), ("Sky send", "yes"), ("SkySend.", "yes"), ("Hey Sky, do it.", "yes"), ("Sky, looks good, send it.", "yes"), ("Yep, send.", "yes"),
    ("Yes.", "almost"), ("Yeah", "almost"), ("Send it?", "almost"), ("Go ahead.", "almost"),
    ("No.", "no"), ("Nope", "no"), ("Know.", "no"), ("Sky know", "no"), ("Don't send it.", "no"), ("No, don't.", "no"), ("Cancel.", "no"), ("Sky, stop.", "no"), ("Never mind.", "no"),
    ("Sky.", "called"), ("Hey Skye!", "called"),
    ("Send to DM, not the public Discord chat.", "change"), ("Send it to the DM instead.", "change"), ("Not there, in his DMs.", "change"), ("Know the other one.", "change"), ("Change hello to hey.", "change"), ("Yes, but to the DM.", "change"),
    ("That's the wrong channel.", "change"), ("Sky, send it to Nora.", "change"), ("Sky, is that the right Nora?", "change"), ("Sky, send it, but say hi first.", "change"),
    ("Sent it already, bro.", ""), ("Send it already bro.", ""), ("I'll send it in a sec.", ""), ("Yeah, for sure.", ""), ("No way, that's crazy.", ""), ("Did you send it?", ""), ("You know what.", ""), ("Go left, go left!", ""), ("Tell him to come online.", ""),
    ("Not bad.", ""), ("The sky is blue.", ""), ("", ""), ("Sending it now.", "")])
def test_answers_to_a_question(said, kind):
    assert reply(said, "Send it").kind == kind


def test_answers_depend_on_the_button():
    assert reply("Don't save.", "Don't save").kind == "yes" and reply("Don't.", "Don't save").kind == "no" and reply("Save it.", "Don't save").kind == ""
    assert reply("Go ahead.", "Go ahead").kind == "yes" and reply("Run it.", "Run it") == ("yes", "Run it.", False) and reply("Sky, run it.", "Run it").named
    assert reply("Know the other one.", "Send it").words == "No, the other one."
    assert expected("Send it") == " Send it. Send. No. No, don't send it." and expected("Go ahead") == " Go ahead. Go ahead. No. No, don't."


# --- going on without the name ---

@pytest.mark.parametrize("text, yes", [
    ("Now close it.", True), ("No, the other one.", True), ("No, not that one.", True), ("And open Discord.", True), ("Hold on.", True), ("Keep going.", True), ("Stop.", True), ("Keep listening.", True),
    ("Yes, to the DM.", True), ("Thanks.", False), ("I'm coming, mom.", False), ("That was a good game.", False), ("He said he would call me.", False), ("", False)])
def test_what_counts_in_the_middle_of_something(text, yes):
    assert goes_on(text) == yes


@pytest.mark.parametrize("text, wait", [
    ("Hold on.", True), ("Wait a second.", True), ("Wait, sky.", True), ("Pause.", True), ("Give me a moment please.", True), ("Oh wait.", True), ("Okay, go on.", False), ("Keep going.", False), ("Continue, please.", False),
    ("Resume.", False), ("Wait for the download and open it.", None), ("Pause the music.", None), ("Hold on to that file.", None), ("Go on YouTube.", None), ("Open it.", None), ("", None)])
def test_hold_on_and_go_on(text, wait):
    assert says_wait(text) is wait


@pytest.mark.parametrize("text, move", [
    ("Dance.", "dance"), ("dance for me!", "dance"), ("Can you dance?", "dance"), ("Dance to this song.", "dance"), ("Dance to the music, please", "dance"), ("Start dancing", "dance"),
    ("Show me your moves", "dance"), ("Let's dance", "dance"), ("Do the moonwalk!", "moonwalk"), ("Do the robot.", "robot"), ("Do a spin", "spin"), ("Moonwalk", "moonwalk"),
    ("Dance to whatever is playing", "dance"), ("Dance to the music playing on my PC.", "dance"), ("Dance to what's on", "dance"), ("Dance to Thriller", None),
    ("Make the emoji dance", "dance"), ("Can you make the little dude dance to the music?", "dance"), ("Make it dance", "dance"), ("I want you to dance", "dance"), ("Make the emoji stop dancing", ""),
    ("Make it spin", None), ("Make it louder", None), ("Get the dance video", None), ("Let it go", None),
    ("Stop dancing.", ""), ("You can stop dancing now", ""), ("Okay, stop the dance", ""), ("No more dancing", ""),
    ("Play Dance Monkey", None), ("Open Just Dance", None), ("Play some dance music", None), ("What's the best dance?", None), ("Spin", None), ("Stop", None), ("Dance Monkey by Tones and I", None),
    ("Play Thriller and dance", None), ("Look up how to do the robot dance", None), ("Lean", None), ("", None)])
def test_dancing(text, move):
    assert dances(text) == move


@pytest.mark.parametrize("heard, wish", [("Skydance.", "Dance."), ("Sky Dance", "Dance"), ("Skydancey", "Dance"), ("Hey Sky Dance", "Dance"), ("Sky danced to this song.", "Dance to this song."),
                                         ("Sky, dance for me.", "Dance for me."), ("Dance, Sky!", "Dance"), ("Skydance Media bought Paramount.", None), ("I saw it at Skydance Studios", None)])
def test_a_command_that_sounds_like_a_film_studio(heard, wish):
    assert words_for_us(heard) == wish


@pytest.mark.parametrize("text, stay", [
    ("Keep listening.", True), ("Sky, keep listening to me.", None), ("Active listening.", True), ("Turn on active listening.", True), ("Start listening", True), ("Don't go away.", True), ("Please stay with me.", True),
    ("Can you keep listening?", True), ("Stop listening.", False), ("Turn off active listening.", False), ("Okay, you can stop listening now.", False), ("Don't listen to me.", False),
    ("Listen to some music.", None), ("Keep listening to that song.", None), ("Open the listening settings.", None), ("That's it.", None), ("Bye.", None)])
def test_keep_listening(text, stay):
    assert keeps_listening(text) is stay


def test_that_is_it_only_means_something_while_it_stays():
    for text in ("That's it.", "That's all, thanks.", "Bye.", "I'm done.", "Okay, that's all for now.", "You can go now.", "Nothing else."):
        assert keeps_listening(text) is None and keeps_listening(text, True) is False, text
    for text in ("That's the wrong one.", "I'm done with that file, close it.", "Open it.", "That's all wrong."):
        assert keeps_listening(text, True) is None, text


@pytest.mark.parametrize("said, how", [("What did you say?", "say"), ("Sorry, what was that?", "say"), ("Say that again.", "say"), ("Can you repeat that?", "say"), ("Pardon me?", "say"), ("I didn't catch that.", "say"),
                                       ("What was your last answer?", "say"), ("Show me your last answer", "say"), ("Copy that.", "copy"), ("copy your last answer", "copy"), ("Can you copy that to my clipboard?", "copy"),
                                       ("Put that on my clipboard, please", "copy"), ("What did he say?", ""), ("copy the file to my desktop", ""), ("repeat the song", ""), ("put that in the trash", ""), ("say hello to Nora", ""),
                                       ("what was the score", ""), ("say that again to Nora in the chat", ""), ("", "")])
def test_it_is_about_the_last_answer(said, how):
    assert address.again(said) == how


@pytest.mark.parametrize("said, seconds", [("okay", 0), ("Okay, thanks.", 0), ("stop", 0), ("turn it off", 0), ("I'm up, I'm up", 0), ("got it", 0), ("snooze", 300), ("later", 300), ("five more minutes", 300), ("Give me ten more minutes", 600),
                                           ("snooze for an hour", 3600), ("not now", 300), ("in half an hour", 1800), ("remind me again in 20 minutes", 1200), ("what's the weather", None), ("open spotify", None), ("", None),
                                           ("he said okay", None), ("two minutes ago", None)])
def test_what_is_said_to_a_bell(said, seconds):
    assert address.about_bell(said) == seconds


@pytest.mark.parametrize("said", ["turn off the alarm", "Cancel the alarm.", "stop my alarm", "switch it off", "Okay, turn it off", "cancel my reminder", "turn that off, please", "delete the alarm", "dismiss", "off", "silence"])
def test_silencing_a_bell_is_no_wish_to_lose_the_alarm(said):
    """An alarm for every weekday was gone for good after that."""
    assert address.about_bell(said) == 0


def test_other_words_about_an_alarm_are_a_wish():
    assert address.about_bell("cancel my 8 o'clock alarm") is None and address.about_bell("cancel all alarms") is None and address.about_bell("open Spotify") is None


def test_copy_this_is_about_what_they_have_selected():
    assert address.again("copy this") == address.again("copy it") == "" and address.again("copy that") == address.again("copy your last answer") == "copy"
