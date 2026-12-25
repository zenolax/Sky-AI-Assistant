# What's in the box besides Sky

Sky itself is MIT licensed. The Windows download also contains the programs below. Parts nobody needs were left out, and most
Python files are compiled. Apart from that they are as their makers published them, except for the keyword spotter and the
voices, which were changed as it says there. The links lead to their source code, and the full licence texts are in the
`licenses` folder.

| What | For | Licence | Text |
| --- | --- | --- | --- |
| [Python 3.12](https://www.python.org), as built by [python-build-standalone](https://github.com/astral-sh/python-build-standalone), with OpenSSL, libffi, Expat, libmpdec, liblzma, bzip2 and zlib inside | Running everything | PSF-2.0, Apache-2.0, MIT, BSD-2-Clause and others | python.txt |
| [Qt 6 and PySide6, Shiboken6](https://doc.qt.io/qtforpython) | Everything you see | LGPL-3.0 | pyside6-essentials.txt, shiboken6.txt, LGPL-3.0.txt, GPL-3.0.txt |
| [Figtree](https://github.com/erikdkennedy/figtree) | The font | OFL-1.1 | app\sky\face\fonts\OFL.txt |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper), with [Silero VAD](https://github.com/snakers4/silero-vad) inside | Speech to text | MIT | faster-whisper.txt |
| [Keyword spotter by the k2-fsa project](https://github.com/k2-fsa/sherpa-onnx), its smallest English model, trained on GigaSpeech. One of its three parts is replaced by a table of what it says about "Sky" | Hearing its name | Apache-2.0 | app\sky\voice\name\LICENSE.txt |
| [CTranslate2](https://github.com/OpenNMT/CTranslate2), with Intel oneMKL, oneDNN and Intel OpenMP inside | Running the speech model | MIT, Intel Simplified Software License, Apache-2.0 | ctranslate2.txt |
| [ptts](https://github.com/gradium-ai/xn-ptts) by Gradium | Talking | MIT or Apache-2.0 | ptts.txt |
| [Phonon's voices](https://huggingface.co/gradium/phonon-voices) by Gradium: 18 of them, in half the precision | Who it sounds like | Apache-2.0 | app\sky\voice\people\LICENSE.txt |
| [ONNX Runtime](https://onnxruntime.ai) | Hearing when you talk, and its name | MIT | onnxruntime.txt |
| [Tokenizers](https://github.com/huggingface/tokenizers) | Speech to text | Apache-2.0 | tokenizers.txt |
| [sounddevice](https://github.com/spatialaudio/python-sounddevice), with [PortAudio](http://www.portaudio.com) inside; the compiled half of [CFFI](https://github.com/python-cffi/cffi) | The microphone | MIT, MIT-0 | sounddevice.txt, cffi.txt |
| [NumPy](https://numpy.org), with OpenBLAS inside | Numbers | BSD-3-Clause and others | numpy.txt |
| [Pillow](https://python-pillow.org) | Pictures | MIT-CMU | pillow.txt |
| [MSS](https://github.com/BoboTiG/python-mss) | Screen capture | MIT | mss.txt |
| [comtypes](https://github.com/enthought/comtypes) | Talking to Windows | MIT | comtypes.txt |
| [HTTPX](https://www.python-httpx.org), [HTTP Core](https://www.encode.io/httpcore), [h11](https://github.com/python-hyper/h11), [AnyIO](https://anyio.readthedocs.io), [idna](https://github.com/kjd/idna) | Talking to a model server | BSD-3-Clause, MIT | httpx.txt, httpcore.txt, h11.txt, anyio.txt, idna.txt |
| [certifi](https://github.com/certifi/python-certifi) | Knowing who to trust on the internet | MPL-2.0 | certifi.txt |
| [tqdm](https://tqdm.github.io) | Needed by faster-whisper | MPL-2.0 and MIT | tqdm.txt |
| [typing_extensions](https://github.com/python/typing_extensions) | Needed by AnyIO | PSF-2.0 | typing-extensions.txt |
| Microsoft Visual C++ runtime (`msvcp140*.dll`, `vcruntime140*.dll`) | Needed by nearly everything above | Microsoft's terms for redistributable code | |

Qt is used under the LGPL: you may swap the Qt DLLs in `runtime\packages\PySide6` for your own build of the same
version. The source is at <https://download.qt.io/official_releases/QtForPython/pyside6/> and
<https://download.qt.io/official_releases/qt/6.12/6.12.1/>.

Not in the box:

- The speech model. If you turn voice on, Sky downloads one of two, for English or for other languages, too:
  [Whisper](https://github.com/openai/whisper) by OpenAI, converted by
  [Systran](https://huggingface.co/Systran), from Hugging Face. MIT licence.
- The voice model. If you want Sky to sound like a person, it downloads
  [Phonon 31m](https://huggingface.co/gradium/phonon-31m-en) by Gradium from Hugging Face. Apache-2.0 licence.
- Claude Code. It is Anthropic's program. You install it and sign in to it yourself, under Anthropic's terms.
- The local model and the program that runs it. Those are yours.
