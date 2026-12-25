# Sky

A small glowing ball that hides behind a cloud at the top of your screen and uses your PC for you. Press **Ctrl+Alt+B** or call **"Sky"**,
say or type what you want, and it gets it done.

![Somebody says "Sky, dark mode, and put Notes on the left", and a moment later that's how it is. Then they ask for a pizza timer.](docs/sky.gif)

*Drawn, but that's the real bar.*

Free and open source, for 64-bit Windows 10 and 11. Inspired by OpenAI's Skydive. Not affiliated with OpenAI, nor with its Sky for Mac.

## What it can do

- **Use your PC.** *Find the photo from the lake and mail it to Sam.* It looks at the window in front, clicks, types and scrolls until the
  job is done.
- **Skip the clicking.** Volume, windows, files, settings, starting programs and games: where there is a way without the mouse, it takes
  that. Simple wishes need no model at all.
- **Know things.** *What's the newest version of Blender?* Or select something and say *explain this*, *translate this*, *make it shorter*.
  Or drop a file on it and say what to do with that.
- **Listen and talk.** It comes when you call it, keeps listening while it works, and answers in one of 18 voices.
- **Write what you say.** *Take dictation*, and your words land wherever the cursor is. *Read this to me* goes the other way.
- **Keep track of time.** Timers, alarms and reminders.
- **Remember.** *Starfish on Discord is my friend Nora.* From then on, *text Nora that I'm late* is enough.
- **Do five things at a word.** *When I say game time, open Discord and Steam, and volume 40.*
- **Dance.** To whatever is playing, on the beat. No reason.

![Sky dances](docs/dance.gif)

## Start

1. Get the zip from [Releases](../../releases/latest) and unzip it somewhere you'll find it again.
2. Double-click `Sky.exe`.
3. Pick a brain, press **Ctrl+Alt+B** and ask for something small. Or ask: *what can you do?*

Windows will warn you first (SmartScreen: "Windows protected your PC"), because nobody has signed Sky yet. If you trust it, choose *More
info* and *Run anyway*. Smart App Control blocks unsigned programs altogether.

## Pick a brain

| | Claude | API key | This PC |
| --- | --- | --- | --- |
| What | Your own Claude Code | OpenAI, Google Gemini, OpenRouter, xAI, Mistral, Groq, or any server that speaks their language | [LM Studio](https://lmstudio.ai), [Ollama](https://ollama.com) or [Open WebUI Desktop](https://github.com/open-webui/desktop) |
| Costs | Part of your plan's limits | What you use | Nothing |
| Smart and quick | The most | Depends on the model | The least |
| Who gets to see your screen | Anthropic | That service | Nobody |
| Looks things up | By itself | In your browser | Hardly |

**Claude.** You need a paid plan or an Anthropic API key. Claude Code is Anthropic's program and not included. Sky can have Windows install
it, which accepts Anthropic's terms for you, and runs it unchanged. You sign in yourself, on Anthropic's own page, and Sky never sees your
password. Anthropic neither made nor endorses Sky. [Its rules](https://code.claude.com/docs/en/legal-and-compliance) don't let other
programs offer a Claude sign-in of their own or send other people's requests through a plan.

**API key.** Choose the service in the settings and paste a key from there. Windows keeps it encrypted. A free key can cost more than money:
Google, for one, learns from what goes through its free tier.

**This PC.** Load a model that can see, and in LM Studio start its server, too. Qwen3.5 9B is a good size for a graphics card with 8 GB or
more. Sky finds it by itself. It can click and type, but not run commands or move files.

Whichever it is, it gets your wish and the last three, what Sky remembers for you, the names of your open windows, and the buttons and words
in the one in front. A picture only goes along when that isn't enough, and you can switch those off.

## Call it by name

Switch on *Come when I say "Sky"* in the settings. Then "Sky, open Spotify" works in one breath, and while it talks, "Sky" cuts it off. "The
sky is blue" doesn't count. "Hey Sky" is easier to hear than "Sky".

While it works for you, and 15 seconds longer, go on without the name: "and turn it up a bit", "no, the other one", "stop". Say "keep
listening", and it stays until you say "that's it".

When it asks something, answer out loud: "Send it", "No", or "Send to DM, not the public chat", which changes the plan. What can do harm
takes a click, because a video near your PC can say yes too. If you pick *Almost all*, its name in the answer is enough, except for paying.

You can talk to it in English, German, Spanish, French, Italian, Portuguese or Dutch: *I speak*, on the same page. English works best. The
buttons know nothing else, and neither do the 18 voices, so for the others Windows lends it one.

## Who's in charge

You are.

- **Esc** stops it.
- It thinks and answers while you work or play. Before it clicks or types itself it waits for you, except in games.
- What it asks you first is up to you. *Big things*, unless you change it: paying, deleting for good, and anything risky you didn't ask for.
  What you did ask for just happens, messages too, so speak clearly. *Risky things*: also sending, installing, agreeing and most commands.
  *Everything*: each step. It can't press its own buttons.
- It never types into password boxes, never changes Windows' own folders, and stays out of files where passwords and keys are kept. A
  password manager that's open on your screen, it does see.
- What it replaces or throws away goes to the Recycle Bin, except when a command does it.
- Those checks are ordinary code, not the good intentions of a model. A web page may still try to talk it into something, so read the
  question.

## Privacy

- No account, no ads, no statistics. Sky talks to the brain you picked. Only if you switch them on, it also gets two voice models from
  Hugging Face, once (480 MB to hear you, 65 MB to talk), and asks GitHub once a day whether there is a new version. When Claude reads a web
  page, your PC fetches it.
- Your voice becomes text on your own PC, and the recording is never saved. The microphone is only on while you talk to it, or all the time
  if you let it wait for its name.
- What you told it about yourself, its last hundred answers with your questions, and your reminders are plain files in its `data` folder.
  Look at them, change them or throw them away in the settings. It tries to leave out passwords and card numbers.
- `data\log.txt` holds what it did and how long that took, not what it typed or saw.

## Make it yours

![Two pages of the settings, in blue and in orange](docs/settings.png)

Pick a color and everything follows. Make it see-through, or let it be a little wave instead of a face. Drag it along the top or to another
screen. Be nice to it and see what happens.

## What it can't do

- Be as clever as you. Check its work when it matters.
- Touch programs that run as administrator, Windows' permission questions or the lock screen. Windows doesn't allow it.
- Play your games. It hides while something runs full screen, and anti-cheat software dislikes anything that moves a mouse, so keep it away
  from online games.

## When something's wrong

Run the check-up in the settings. If it doesn't get that far, run `.\Sky.exe --check` and read `data\check.txt` a minute later. Then [tell
us](../../issues/new/choose).

If Claude's sign-in page gives you a code instead of saying you're done, paste it in Claude Code's window. Never in Sky.

## Getting rid of it

Switch off *Start with Windows* in the settings, choose Quit in the tray, then delete the folder and any icons you added. Your settings, the
log and the voice models are in `data` in that same folder. (Somewhere read-only, like Program Files, they're in `%LOCALAPPDATA%\Sky`.)
Claude Code and your local model stay.

## Change it

On Windows, with [uv](https://docs.astral.sh/uv/):

```
uv run sky                    start it
uv run pytest                 run the tests
uv run packaging/build.py     build the zip; needs MinGW-w64
```

The download has the same source in its `app` folder: change it, start Sky again, and that's your version. [DESIGN.md](DESIGN.md) explains
how it works inside, and [CONTRIBUTING.md](CONTRIBUTING.md) how to get a change in here.

MIT licence. The work of others that's in the box is listed in [THIRD_PARTY.md](THIRD_PARTY.md).