"""Hears music through Windows' own sound system and finds its beat. Wine has no copy of what goes to the speakers, so there this is
a microphone next to them: play a made-up song and see what comes back.
"""
import ctypes
import logging
import sys
import time

sys.path.insert(0, __file__.rsplit("tests", 1)[0])
import numpy as np
import sounddevice

from sky.hands import direct
from sky.voice import music
from tests.test_dance import RATE, song

logging.basicConfig(level=logging.INFO, format="%(message)s")
if hasattr(ctypes.windll.ntdll, "wine_get_version"):
    music._Speakers.LOOPBACK = 0
    music._Speakers._device = staticmethod(lambda: direct.Com(direct._devices().get(4, 1, 1, types=(ctypes.c_int, ctypes.c_int))))
listener = music.Music()
time.sleep(1.5)
before = listener.quiet
sound, _ = song(124, 14)
sounddevice.play(np.repeat(sound[:, None], 2, 1), RATE)
time.sleep(12)
pulse, quiet = listener.pulse(time.perf_counter()), listener.quiet
sounddevice.stop()
time.sleep(2)
print(f"it played {124}, and heard {pulse.pace * 60:.1f}, this sure: {pulse.sure:.2f}")
print(f"seconds of silence before {before:.1f}, while it played {quiet:.1f}, and after {listener.quiet:.1f}")
listener.close()
print("ok" if abs(pulse.pace * 60 - 124) < 2 and pulse.sure > .4 and before > 1 and quiet < .5 and listener.quiet > 1 else "SOMETHING IS WRONG")
