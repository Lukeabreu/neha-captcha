"""Writes assets/alert.wav: two short rising tones."""
import math
import struct
import wave
from pathlib import Path

RATE = 22050
TONES = ((880.0, 0.15), (1320.0, 0.15))
FADE = int(RATE * 0.01)
VOLUME = 0.6

samples = []
for frequency, seconds in TONES:
    count = int(RATE * seconds)
    for index in range(count):
        envelope = min(1.0, index / FADE, (count - index) / FADE)
        samples.append(int(32767 * VOLUME * envelope * math.sin(2 * math.pi * frequency * index / RATE)))

target = Path(__file__).resolve().parents[1] / "assets" / "alert.wav"
target.parent.mkdir(exist_ok=True)
with wave.open(str(target), "wb") as output:
    output.setnchannels(1)
    output.setsampwidth(2)
    output.setframerate(RATE)
    output.writeframes(struct.pack(f"<{len(samples)}h", *samples))
