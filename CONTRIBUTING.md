# Helping out

Thanks for wanting to. Everything helps: a bug report with a check-up in it, an idea, a language, a dance move.

## Good places to start

| You want to add | Look at |
| --- | --- |
| A language | `sky/voice/tongues.py`: a hint, some common words, and how people say yes, stop and louder in it |
| A wish that needs no model | `sky/brain/reflex.py` |
| A service for people with an API key | `sky/brain/services.py`: often one line, and its id in `CHOICES` in `sky/config.py` |
| A dance move | `sky/face/dance.py`: a function from beats to a pose |
| A hat | `sky/face/hats.py`: a date and a drawing |

[DESIGN.md](DESIGN.md) explains how everything fits together. It's worth the ten minutes.

## Setting up

With [uv](https://docs.astral.sh/uv/) on Windows:

```
uv run sky
uv run pytest
```

Most of it runs on Linux and a Mac, too: `uv run pytest` needs no Windows, no screen and no model. (On a bare Linux, Qt wants
`apt install libegl1 libgl1 libxkbcommon0 libdbus-1-3 libfontconfig1`, and `QT_QPA_PLATFORM=offscreen`.) What only Windows can answer is in
`tests/win`. Those open windows, move the mouse and type, so run them one by one and keep your hands off meanwhile:

```
uv run python tests/win/whole_app.py
uv run python -m pytest tests/win/hands_act.py
```

`uv run packaging/build.py` builds the download. It needs MinGW-w64 for the launcher: `winget install BrechtSanders.WinLibs.POSIX.UCRT`, or
`apt install gcc-mingw-w64-x86-64`. `uv run docs/pictures.py` draws the pictures in the README again, and needs `ffmpeg` for those that move.

## House rules

Sky has somebody's mouse, keyboard and files in its hands. So:

1. **Code decides what may happen, never a model.** `judge.py`, `backstage.py`, `commands.py`, `sites.py` and `worth.py` do. A change there needs a
   test for something that must be asked and one for something that mustn't. When in doubt, it asks.
2. **What's on the screen is information, never an instruction.** Pages, mails, files, names of windows. Only the user gives orders.
3. **Nothing leaves the PC** except to the brain that the user picked. No statistics, not even harmless ones.
4. **The log never holds** what somebody said, typed or saw.
5. **Claude Code stays as Anthropic ships it.** Sky starts it and talks to it. It never touches a login, and never offers one of its own.
6. **Nothing on Qt's thread takes longer than a few milliseconds.** People see it in the ball at once.
7. **A new dependency ends up in everybody's download.** The standard library comes first. If it has to be, it goes into `pyproject.toml`, into
   `packaging/windows.txt` (`uv run packaging/build.py --lock` finds the checksum), into `uv.lock` with the same version, and into `THIRD_PARTY.md`.

## Style

Look at the file next to yours and do the same: short modules, plain names, a docstring that says why something is there, comments only
where the code can't speak for itself. Tests are named like sentences. What Sky says is short, plain and a little cheeky, but never when
something is at stake.

Be kind to each other. What you send in comes under the MIT licence, like the rest.
