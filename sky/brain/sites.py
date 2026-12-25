"""Web addresses: which site one really leads to, and whether going there needs a yes.

Opening a page is harmless. What isn't is an address that carries something along, because that is how a page could talk
a model into handing over what it has read, and one that hides where it goes or starts a download.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

_KNOWN_SITES = frozenset("""
    google.com google.co.uk google.de google.fr google.es google.it google.nl google.pl google.ca google.com.au google.co.in
    google.com.br google.co.jp youtube.com youtu.be bing.com duckduckgo.com yahoo.com wikipedia.org wikimedia.org wiktionary.org
    microsoft.com live.com office.com outlook.com msn.com xbox.com apple.com icloud.com mozilla.org
    amazon.com amazon.co.uk amazon.de amazon.fr amazon.es amazon.it amazon.nl amazon.ca amazon.com.au amazon.co.jp amazon.in
    ebay.com ebay.co.uk ebay.de etsy.com walmart.com target.com bestbuy.com newegg.com ikea.com costco.com homedepot.com
    aliexpress.com temu.com craigslist.org paypal.com
    reddit.com x.com twitter.com facebook.com instagram.com threads.net tiktok.com linkedin.com pinterest.com snapchat.com
    discord.com whatsapp.com telegram.org signal.org slack.com zoom.us twitch.tv kick.com quora.com
    netflix.com spotify.com hulu.com disneyplus.com primevideo.com max.com hbomax.com crunchyroll.com soundcloud.com imdb.com
    rottentomatoes.com letterboxd.com last.fm
    steampowered.com steamcommunity.com epicgames.com gog.com roblox.com minecraft.net playstation.com nintendo.com ea.com
    ubisoft.com battle.net blizzard.com riotgames.com leagueoflegends.com playvalorant.com rockstargames.com nexusmods.com
    curseforge.com modrinth.com ign.com gamespot.com pcgamer.com howlongtobeat.com speedrun.com fandom.com
    nvidia.com amd.com intel.com logitech.com razer.com corsair.com tomshardware.com techpowerup.com
    github.com gitlab.com stackoverflow.com stackexchange.com superuser.com python.org pypi.org npmjs.com docker.com
    w3schools.com openai.com chatgpt.com claude.ai anthropic.com huggingface.co perplexity.ai
    dropbox.com notion.so adobe.com canva.com figma.com trello.com evernote.com
    weather.com accuweather.com weather.gov bbc.com bbc.co.uk cnn.com nytimes.com theguardian.com reuters.com apnews.com
    npr.org washingtonpost.com espn.com nba.com nfl.com mlb.com nhl.com fifa.com
    booking.com airbnb.com expedia.com tripadvisor.com uber.com lyft.com doordash.com ubereats.com yelp.com opentable.com
    zillow.com indeed.com usps.com ups.com fedex.com openstreetmap.org archive.org khanacademy.org duolingo.com medium.com
    ycombinator.com wolframalpha.com timeanddate.com speedtest.net fast.com
""".split())
_ONLY_ITSELF = {"google.com": {"sites", "script"}, "microsoft.com": {"forms"}, "telegram.org": {"api"}}      # places where anyone can put a page, or pick up a message


_LUGGAGE = 120          # characters after the ? that are still ordinary on a site everybody knows
_TAKES = re.compile(r"formresponse|sendmessage|/webhooks?/|/exec$", re.I)        # opening one of these is enough to hand something in
_PROGRAM = re.compile(r"""\.(?:exe|msi|msix|msixbundle|appx|appinstaller|bat|cmd|ps1|vbs|vbe|jse|wsf|hta|scr|pif|reg|jar|cpl|msc|iso|zip|rar|7z|apk|dmg)$""", re.I)


def doubts(url: str, task: str, easy: bool = False) -> str:
    """Why this address needs a yes from the user, or "" when it can simply be opened. task is what the user said. easy is for
    somebody who doesn't want to hear about a long search or a download they asked for."""
    if not re.match(r"https?://", url, re.I):
        return "It isn't a web page."
    site = site_of(url)
    if not site:
        return "It is written oddly."
    if url in task:
        return ""
    parts = urlsplit(url)
    luggage = parts.query + parts.fragment
    if _TAKES.search(parts.path):
        return "Opening it is enough to hand something in."
    if len(luggage) > (2000 if easy and known(site) else _LUGGAGE) or "://" in unquote(unquote(luggage)) or len(parts.path) > 300:
        return "It carries a lot of extra text along."
    if known(site) or named(site, task):
        return ""
    said, path = re.sub(r"[^a-z0-9]", "", task.lower()), unquote(parts.path)
    brought = [word for word in re.findall(r"[^\W_]{3,}", unquote(re.sub(r"(?:^|&)[^=&]*=", " ", parts.query)) + " " + parts.fragment) if word.lower() not in said]
    if brought or len(path) > 100 or re.search(r"@|\d{4}|[^/\s-]{25}", path) and not parts.path.lower().endswith((".html", ".htm", ".php")):
        return "I don't know this site, and the address carries something along."
    if _PROGRAM.search(parts.path) and not (easy and re.search(r"\b(?:download|install|get|grab|updat)\w*", task, re.I)):
        return "I don't know this site, and this looks like a download."
    if "xn--" in site or len(site) > 50 or re.fullmatch(r"[\d.:]+|localhost|[^.]+", site) and (luggage or parts.path not in ("", "/")):
        return "I can't tell where this leads."
    return ""


def at_home(url: str) -> bool:
    """Whether this is something in the user's own network, like the pages of a router, or no real address at all."""
    return bool(re.fullmatch(r"[\d.:]*|[^.]+|.*\.(?:local|lan|home|internal|intranet|corp|arpa|localhost|test)", site_of(url)))


def site_of(url: str) -> str:
    """The host a browser would really go to, or "" when the address plays tricks."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        _ = parts.port
        if not host.isascii():
            host = host.encode("idna").decode("ascii")
    except ValueError:          # UnicodeError is one too
        return ""
    if re.search(r"[@%\\]", parts.netloc) or "\\" in url or not re.fullmatch(r"[a-z0-9_.:-]+", host) or ".." in host:
        return ""
    return host


def known(site: str) -> bool:
    for famous in _KNOWN_SITES:
        if site == famous or site.endswith("." + famous):
            first = site.removesuffix(famous).rstrip(".").split(".")[-1]
            return first not in _ONLY_ITSELF.get(famous, set())
    return False


def named(site: str, task: str) -> bool:
    """Whether the user mentioned this site. An e-mail address or a file name doesn't count, but "on allrecipes" does."""
    label = site.removeprefix("www.").split(".")[-2:][0]
    if len(label) >= 5 and re.search(rf"(?<![\w@.-]){re.escape(label)}(?![\w.@-])", task.lower()):
        return True
    pattern = r"(https?://)?(?<![\w@.-])((?:[\w-]+\.)+[^\W\d_]{2,}|\d{1,3}(?:\.\d{1,3}){3}|localhost)(?![\w-])"
    for scheme, found in re.findall(pattern, task.lower()):
        name = found.removeprefix("www.")
        if not scheme and re.search(r"\.(?:zip|mov|md|py|sh|rs|ps)$", name):
            continue
        if site == name or site == found or site.endswith("." + name):
            return True
    return False
