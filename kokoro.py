# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["mlx-audio", "misaki", "spacy", "num2words", "espeakng-loader", "phonemizer-fork", "soundfile",
#   "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"]
# ///
"""kokoro.py [voice] [speed] [model]: a natural voice for edit.py, on a Mac with an Apple chip.

It reads "<text file> <wav file to make>" lines. The first letter of the voice is its language: a American, b British, e Spanish,
f French, h Hindi, i Italian, p Portuguese. The model is a name on Hugging Face or a folder that has it already.
"""
import os, sys
from pathlib import Path
import numpy, soundfile
from mlx_audio.tts.utils import load_model

voice, speed, model = [*sys.argv[1:], *("af_heart", "1", "mlx-community/Kokoro-82M-bf16")[len(sys.argv) - 1:]]
here = os.path.isdir(model)
speaker = load_model(Path(model) if here else model, model_type="kokoro")
for line in sys.stdin:
    text, wav = line.split()
    with open(text, encoding="utf-8") as f:
        said = speaker.generate(f.read(), voice="%s/voices/%s.safetensors" % (model, voice) if here else voice, speed=float(speed), lang_code=voice[0])
        soundfile.write(wav, numpy.concatenate([numpy.array(s.audio).reshape(-1) for s in said]), 24000)
