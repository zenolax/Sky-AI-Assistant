# How Sky works

Sky is a free, open-source agent for Windows 10 and 11. A small glowing ball hides behind a cloud
at the top of the screen. You press Ctrl+Alt+B or say its name, talk or type, and it looks at your screen and works your mouse and
keyboard until the job is done. It thinks with one of three kinds of brain:

- **Claude**, through the user's own installed and signed-in Claude Code (`brain/claude.py`). Fast and sharp, keeps the
  conversation in mind, and plans many steps in one answer, also for windows that aren't open yet.
- **A service** on the internet, with the user's own key (`brain/services.py`): OpenAI, Google, OpenRouter, xAI, Mistral, Groq, or anything
  that answers the same questions. It is treated like Claude, and its answers are read while they are still being written.
- **This PC**: a local server such as LM Studio or Ollama, built around a small model (Qwen3.5 9B) on a gaming PC (`brain/client.py`).
  One small choice at a time, pictures only when needed, and no files or commands. Works without internet.

Either way the program does everything it can do reliably in code, and the model only chooses.

## The loop

1. **Look.** Read the front window's controls through Windows UI Automation: names, roles, positions.
   Take a picture too when the list isn't enough: of the window, bigger, rather than of the whole screen.
2. **Decide.** The model gets the task, the steps so far, the controls, and maybe the picture. A local model
   answers with JSON, and its server enforces the format with a schema. The bigger ones answer with short commands, one per
   line, and remember, so they only hear what is new.
3. **Judge.** Code, not the model, decides whether the action is fine, needs a yes, or is refused.
4. **Act**, wait for the screen to settle, look again, and tell the model whether anything changed.
5. When the model says it's done, look once more and check.

## What it costs

Every answer costs seconds, and some of the user's plan or money. In order of how much it helps:

- `reflex.py`: a plain wish ("open Spotify", "volume 30", "15% of 80") needs no model at all. Neither do timers and reminders
  (`reminders.py`), dictation (`dictation.py`), and the steps of a routine that are plain wishes themselves (`routines.py`).
- No interface where there is a shorter way: `hands/direct.py` sets the volume, the brightness, dark mode, the clipboard and
  the wallpaper, moves windows and runs commands; `hands/files.py` handles files; links like `spotify:search:abba` go straight
  to a page inside a program; installed games start by name. What came of it is known at once, so there is nothing to look at.
- No waiting for the end of an answer: `lines.py` takes it apart while Claude is still writing, and every line is carried out
  as soon as it is complete. When something unexpected comes up, Claude is interrupted.
- Fewer answers: Claude says which window and which control it means by name, so "open Notepad, write
  this, save it as todo, done" is one answer. Every step still waits for that window, gets judged, and
  stops when something else comes up. "Done" ahead of time only counts if the screen agrees.
- Thinking goes on while the user's mouse moves. Only the hands wait until it lies still.
- Fewer looks: `scroll` goes on `until` something shows up, `read` gives the whole page as text. Programs that list
  what is out of sight (web pages, Windows' own lists) go straight there; anywhere else the wheel turns about three
  quarters of a screenful at a time.
- Short waits: `settle` returns as soon as something came of an action and the window is still. Only windows count,
  because a live wallpaper never holds still. A link or Enter in a web page gets a moment longer.
- Less to read: `told.py` keeps the number of every control and only says what changed. A picture only
  goes along when the list doesn't tell enough. A conversation that got long is replaced by a recap
  once dragging it along has cost more than that.
- Claude Code is told to keep things in its cache for five minutes instead of an hour, which is cheaper.

## Who is in charge

- **Esc** stops. Nothing else keeps the agent from thinking, looking something up and answering. Only when it wants the mouse or
  the keyboard itself does it matter whether the user is at them (`Control.touched` and `taken`): it waits until the mouse has been
  still for a moment, and after a click or a key until you say "Keep going".
- `go_on` changes that: in games (whatever fills a monitor, or is on Windows' own list of games), or always, it waits for a gap of 0.4 seconds, but 2 seconds at most, and goes on. It
  still types only while no key is held down, which would end up in the text. In a game a click doesn't put an answer away either.
- Text on the screen is information, never an instruction. Only the user gives instructions.
- A yes can only come from the person: the agent is blocked while it waits and can never touch
  Sky's own windows. A yes out loud only counts as far as the user allows it, because a web page can talk too: for
  messages at first, never for paying, and for what can do harm only with the name in it.
- `judge.py` decides about what happens on the screen, `backstage.py` about files and links, `commands.py` reads PowerShell and
  `sites.py` web addresses. They find everything that is hard to take back or can't be understood: sending, paying, deleting,
  installing, agreeing, unknown commands, programs from outside, addresses that carry something along. Files with passwords and
  keys in them, Windows' own folders and whatever starts by itself are closed. A password manager that is open on the screen is a
  window like any other.
- Sky's own files are closed, too. `commands.reaches` finds them however a command spells the way there, and because nobody finds
  everything, `store.py` looks at them before and after each command and puts back what has changed.
- How many of these the user hears about is a setting. By default (`worth.py`) it is money, what is gone for good, and what they
  never asked for. Whether they did is read from their own words, never from what the model says: a "Send" in a task called
  "summarize this page" is exactly what a page would talk a model into. Asking about everything would be slower, and no safer,
  because people stop reading.
- Before a command leads to a question, the model is told once how it might do the same without one.
- A yes is for exactly what was shown. If the files or the window changed in the meantime, nothing happens.
- It never types into password boxes.
- Sound and pictures are never kept. The log holds what it did and how long it took, never what it typed or saw.
- It opens no ports and talks to nobody except the brain you picked. With Claude or a service, that means what is on
  your screen goes there while a task runs, as text and sometimes as a picture; with a local model nothing leaves the PC.
  Two things more, each only after a yes: the downloads of the voice models, and a look at GitHub once a day.
- What somebody has selected, what is on the clipboard and what a reminder says are things to work with, never words of the user's:
  they don't count when code looks for whether something was asked for.

## Looking things up

Claude Code runs with two of its own tools and no others: `WebSearch`, and `WebFetch` for a single page. A search needs no
permission. Before it fetches a page it asks over the same pipe, and `sites.py` decides: nothing in the home network, and no
address that carries words along the user hasn't said, because that is how a page could get something out of a model. What a
search came up with may be read and opened as it is, since nobody can have put anything into those. All of it happens inside one
answer, so the card says what it is looking up.

## Parts

| Part | Files | Job |
| --- | --- | --- |
| Foundation | `contracts.py`, `control.py`, `config.py`, `store.py` | Shared types, stop/pause/steer, settings, and Sky's own files |
| Brain | `brain/` | Talk to Claude Code, a service or a model server, ask for the next action, judge it, run the loop |
| Hands and eyes | `hands/` | Screen capture, UI Automation, mouse and keyboard, windows, apps, takeover watcher |
| Face | `face/` | The ball, the cloud, the bar, the ripple where it clicks, settings window, tray icon and menu |
| Memory | `memory.py`, `replies.py`, `routines.py`, `reminders.py` | What the user said about their world, one line each, in a file they can edit; the last answers, to look up; one phrase for several things; and what to say when |
| Voice | `voice/`, `dictation.py` | Microphone to text, hearing its name, text to speech, other languages, and the beat of the music, all on the PC; and typing what is said |
| Glue | `app.py`, `__main__.py`, `doctor.py`, `shortcuts.py`, `usage.py`, `updates.py` | Wires it together; checks that everything works on this PC; puts new versions in place |
| Shipping | `packaging/` | Builds the folder people download: `Sky.exe`, its own Python, everything inside |

Windows is called from `hands/`, `voice/`, small bits of `face/`, and the few files that are about the PC itself: `config.py`, `clock.py`,
`shortcuts.py`, `claude_setup.py`, `doctor.py`, `updates.py` and `__main__.py`. `brain/` must run anywhere.

## Threads

- **Main:** Qt. Nothing on it may block for more than a few milliseconds.
- **Agent:** one worker runs `Agent.run`. It owns UI Automation and screen capture.
- **Watcher:** a hidden Win32 window with its own message loop, for the hotkey and for physical input.
- **Voice:** started when needed.
- **Music:** only while it dances.
- **Dictation**, downloads, and the look for updates: one each, for as long as they take.

The agent calls `Listener` on its own thread; the glue passes that on to Qt with signals.
`Control` is the only object everyone touches. Anything that takes longer than about 50 ms checks it.

COM: `import comtypes` initialises COM on the importing thread, so it is only ever imported inside the
worker that uses it, after setting `sys.coinit_flags = 0`, never at module level and never on the Qt thread.

## Hearing its name

"Sky" is one short syllable, and people talk about the sky. So `voice/wake.py` listens in steps, and each one only wakes the
next when it has to:

1. Silero VAD notices that somebody talks.
2. A 5 MB keyword model (k2-fsa, streaming zipformer) scores how much the last second sounded like S-K-Y. It is run
   directly with ONNX Runtime: the decoder only ever sees three contexts, so its answers are in `sky.npz`.
3. Whisper writes down what was said so far, with our name in the hint, and `address.py` decides from the words: first word
   or after a "hey", not "the sky", not "Sky News". The time at which the name came has to fit the words, because Whisper
   likes to hear a name it was told to expect.
4. The card appears and `Ears.listen` takes over from the place where the person began, on the same open microphone. When
   they are done, `address.py` looks at the whole sentence. "Sky is so blue today" closes the card again.
5. Claude is told that the task was picked up by the microphone and may answer `ignore`.

`Ears` starts to work out the words 0.4 seconds into a pause, while it goes on listening, so they are ready by the time it is
clear that the person is done. After "open the..." it waits longer. Whisper normally pads everything to 30 seconds, which is
where most of its time goes; short recordings get 15, and the long way only when the result looks odd.

## Other languages

One speech model only knows English and is best at it. For the others there is one of the same size that knows about a hundred languages, and `voice/tongues.py`: which language
to listen for, how our name sounds in it, which of Windows' voices to talk with, and the few phrases that have to work at once, like yes,
stop and louder. They are turned into English right behind the ears, so nothing else in here has to know. Everything else goes to the brain
as it was said, which understands it anyway and answers in the same language.

## Answers out loud

`address.reply` turns what was said during a question into a yes, a no, a change of plan or nothing. For 30 seconds after the
question the words on the button are enough ("Send it"); a bare "yes" needs the name, because people say that all the time. The
label of the button also goes to Whisper as a hint, or a lone "Send." comes back as something else half the time. A change of
plan is a no with words: the agent looks again and finds them waiting. A question that was clicked away stays open.

## Talking back

`voice/natural.py` runs Phonon 31m, a small speech model by Gradium, on two to four threads of the processor. It only speaks English. It makes sound several
times faster than anybody talks, in pieces of 80 ms, so the first word comes after a moment and not after the whole sentence. A
quarter of a second is gathered before it starts, and at most 1.5 seconds wait in line, so it can stop at once. The line goes to
`winmm`: Windows does the rest, also when somebody plugs in headphones halfway. Every voice is a small array of numbers in
`voice/people`; only the model itself is a download. `voice/mouth.py` owns the one thread that talks, and falls back to Windows'
own voices when there is no model, no AVX2 or no luck.

It must never take itself for somebody. `voice/echo.py` knows every sample that goes to the loudspeaker, learns with a Kalman
filter what the room makes of it, and takes that out of what the microphone hears; what the last sentence taught it about the room
is lined up again with the first half second of the next. So its name can be heard over its own voice. As soon as something sounds
like that, `wake.py` stops the voice in the middle of the word, has 0.3 seconds more written down, and either listens or goes on.
When it was about to say something like its own name itself, it doesn't count. With headphones on there is nothing to take out, and
any word stops it while words count anyway. A question is read out first, and the 30 seconds to answer begin after the last word.

`voice/tempo.py` makes it faster or slower without changing how high it sounds: it cuts the sound into pieces of 26 ms and lays them
closer together or further apart, each where it fits the one before best (WSOLA).

## Going on without the name

While it works for somebody and for 15 seconds after, `Wake.follow` lets words count that sound like they are for it. They steer the
task that is running, or become the next one. "Keep listening" makes that last until "that's it", or 20 minutes without a word.

## Dictation

`dictation.py` keeps the microphone open and gets one sentence after the other. `Writer` knows what the spoken marks mean ("comma", "new line",
"scratch that") and which of them are meant as words after all. What it types goes where the cursor is, with a look at what stands in front
of it, for spaces and capitals (`elements.at_cursor`). It stays with the window it is in until the user goes to another one: one that comes up
by itself gets nothing, and neither does a list, where letters are shortcuts. Taking something back deletes exactly what was typed, and only
if it still stands there.

## What is selected

"This" in a wish means whatever is selected. Windows tells most of the time (UI Automation); otherwise `clipboard.borrow` presses Ctrl+C, reads
what came, and puts back what was on the clipboard before, also when a program takes its time. It never does that in a terminal, where Ctrl+C
stops a program, nor where there may be one: in a code editor or a remote desktop. What came is marked for the brain as something to work
with, not as something the user said. The same goes for files and texts that somebody drops on
the ball: the brain gets their paths, and reads or opens them with the same checks as any others.

## Reminders

`reminders.py` understands when ("in 20 minutes", "every weekday at 9") without a model and keeps the list in `data/reminders.json`. When half of a time
is left over ("at 7 for my flight on Saturday"), it leaves the thinking to the brain. The app looks at the clock twice a second. A sleeping PC is woken for an alarm if Windows allows it (`hands/awake.py`). What came due while the PC was off is
shown, not rung.

## Updates

`updates.py` only exists for downloads that GitHub has built: `packaging/build.py` writes down which project they come from. Once a day, and only
if the user wants that, it asks for the latest release. An update is downloaded, compared with the SHA-256 that GitHub gives for it, and
unpacked into `.update` inside Sky's folder. The new version starts there, waits until the old one has ended, gets everything ready next to
the old pieces, and only then trades one for the other, which takes no time because nothing is copied any more. It touches what comes with
Sky and nothing else that may lie there. If anything is in the way, the old pieces go back. Whoever has changed the source is told about new
versions, but gets no update, because that would undo their work.

## Glass

What is behind the bar and the settings comes from the graphics card: `face/glass.py` asks Windows' Desktop Duplication for the picture
of the monitor, has the card shrink it to 120 x 67 dots, and only gets those. So it keeps up with a film behind it and costs next to
nothing. Where that doesn't work it takes small screenshots, less often. Windows leaves us out of these pictures. When "Stay out of
screenshots" is off it doesn't, and then the dots that show ourselves are filled from the ones around them (`without`).

These windows are see-through because Windows gets a whole picture of them every time (`UpdateLayeredWindow`). It refuses pictures of
another size than the window and keeps the old one, so nothing may ever make a window bigger than Qt thinks it is: the settings have a
fixed size, and `hasHeightForWidth` keeps their layout from asking for more. What Qt complains about is in `data/log.txt`.

## Dancing

`voice/music.py` gets a copy of what Windows sends to the speakers, looks at it a hundred times a second and keeps none of it. Where many
pitches get louder at once, something was hit. The distance and the start that fit the last nine seconds of that best are the beat. They
only pull gently at a clock that runs by itself, so the dance is also right between two looks, and goes on when a song takes a breath.

`face/dance.py` has the moves. Each is a function from beats to a pose and nothing else counts time, so what has to land on a beat does,
at any tempo. First it listens with a hand behind its ear until it is sure of the beat. Then there is another move every eight beats,
from one set for slow songs, one for fast ones and the rest for those between, wilder where the song is loud, and it claps with the snare drum. "Sky, dance" needs no model (`address.dances`); as a part of
something bigger Claude writes `set dance on`. A card that opens sends it off the stage, and it comes back afterwards. It stops when it is
told to and when somebody clicks on it. When the music stops, so does it: it stands there for four seconds in case that was a pause, then
bows. How fast a song is can be counted in two ways; `_level` goes by what is hit between the beats.

## Memory

`memory.py` keeps one line per thing in `data/memory.txt`. The model may `remember` and `forget`, but code checks: what doesn't
come from the user's own words isn't kept, or only after a yes from those who want to be asked, and what looks like a password, a card or an
ID number is refused. The lines go into the
first message of every conversation. When one of them gives a phrase its own meaning, `reflex.py` leaves that phrase to the model.

`replies.py` keeps the last hundred answers in `data/replies.json`, for the page *Replies* in the settings. The brain doesn't get them.
An answer that looks like it has a password or a card number in it isn't kept, only that there was one. The page builds a dozen at a time while somebody
scrolls, because everything on the Qt thread that takes long can be seen in the ball.

## Actions the model can choose

A local model answers with one JSON object: `{"thought": "one short sentence", "do": {"action": "click", "id": 3, "kind": "left"}}`.
It also gives a `plan`, up to six short steps, in its first answer. Claude writes the same actions as commands, such as
`click 12 double` or `type "hello" into "Search" enter in "Spotify"`, up to twenty in one answer. Both end up as the same
objects and go through the same checks. The actions:

| action | fields |
| --- | --- |
| `click` | `id`, `kind` = left, double, right; for the bigger brains also `name` instead of the id, and `window` |
| `click_at` | `x`, `y` (0-1000 across the picture; for Claude, its pixels), `label` = what is there, `kind` |
| `type` | `id` (0 = where the cursor is), `text`, `clear`, `enter`; for the bigger brains also `name` and `window` |
| `key` | `keys`, e.g. "ctrl+s"; for the bigger brains also `window` |
| `scroll` | `direction`, `amount` 1-10, `id` (0 = middle of the window), `until` = text to look for |
| `drag` | `x1`, `y1`, `x2`, `y2`, `label` |
| `open_app` | `name` |
| `open_url` | `url` |
| `switch_window` | `title` |
| `wait` | `seconds` 1-10 |
| `look` | none: asks for a picture of the whole screen |
| `read` | `part`: all text of the page or document in front, not for a local model |
| `set` | `what`, `to`, `which`: volume, brightness, dark, clipboard, wallpaper, power, dance; not for a local model |
| `window` | `how`, `title`: left, right, max, other screen, close; not for a local model |
| `file` | `how`, `path`, `to`: read, list, find, open, write, append, folder, copy, move, trash; not for a local model |
| `run` | `command` for PowerShell, not for a local model |
| `remember` | `thing`: what the user said about their world, for all later tasks |
| `forget` | `words`: what to take out of the memory again |
| `ignore` | none: that was overheard and not meant for us; not for a local model |
| `remind` | `how`, `when`, `what`: a timer, an alarm, a reminder, the list, or taking one back; not for a local model |
| `note` | `text`: remember this for later steps |
| `ask` | `question` for the user |
| `done` | `summary`: what happened, or the answer |
| `give_up` | `reason` |

## Looks

The look is half the point. The orb and everything around it is drawn on the CPU, because the graphics
card is busy running the model. There is never a console window, and nothing the user sees is a plain
system dialog.

One window at the top edge draws all of it, and springs move everything, so nothing jumps. It draws at the pace of the monitor
while the eyes or the bar move, and slowly while only the liquid does. The mouse goes through wherever there is only shadow. It
climbs over wide windows that push themselves in front, but never over a menu.

`theme.py` works out the colour of every mood from the one that the user picked, in OKLCH, where the same step looks the same
everywhere: listening is lighter and closer to yellow, thinking goes the other way, asking takes the opposite colour, and right
and wrong stay green and red. Whoever draws asks `SKINS` or `accent()` each time, so a change shows at once.

## Style

Python 3.12, type hints on public functions, standard library first. Short modules, plain names, a
docstring per module that says why it exists, comments only where the code can't speak for itself.
Messages to the user are plain, short and a little cheeky, never cute when something is at stake.
