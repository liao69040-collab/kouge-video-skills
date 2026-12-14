"""Original eight-bar instrumental. Render locally, without samples or network."""
import math
from array import array
import random
import sys
import wave
from pathlib import Path

BPM, SR = 84, 24000
BEAT = 60 / BPM
# Each bar has a bass, a voicing on soft keys and a short answering phrase.
SCORE = [
    (38,(54,57,61,64),((1.5,69),(2.75,66))),
    (37,(52,57,59,64),((2,64),)),
    (35,(50,54,57,61),((1.5,62),(2.5,66))),
    (33,(49,52,57,59),((2.75,64),)),
    (31,(47,50,54,57),((1,59),(2.5,62))),
    (30,(45,50,52,57),((1.5,64),(3,62))),
    (28,(47,50,55,59),((2.5,59),)),
    (33,(49,52,55,59),((1,61),(2.5,64))),
]


def write_loop(dest):
    length = round(len(SCORE) * 4 * BEAT * SR)
    pcm = array('f', [0]) * length
    rng = random.Random(84)
    tau = 2 * math.pi

    def note(at, pitch, gain, decay, attack=.03):
        pos = round(SR * BEAT * at)
        step = tau * 440 * 2**((pitch-69)/12) / SR
        for i in range(round(6 * decay * SR)):
            t = i / SR
            env = min(t/attack, 1) * math.exp(-t/decay)
            f = i * step
            val = math.sin(f) + .17*math.sin(f*2.002) + .05*math.sin(f*3)
            pcm[(pos+i) % length] += gain * env * val

    for b, (root, chord, answer) in enumerate(SCORE):
        base = b * 4
        note(base, root, .135, .76)
        note(base+2.48, root+12, .053, .32)
        for j, pitch in enumerate(chord):
            note(base+.015*j, pitch, .065, .67)
            note(base+2.04+.018*j, pitch, .032, .52)
        for when, pitch in answer:
            note(base+when, pitch, .048, .39)
            note(base+when+.75, pitch, .011, .28)
        for beat in (0, 2.5):
            for i in range(round(SR*.32)):
                t = i/SR
                pcm[(round((base+beat)*BEAT*SR)+i)%length] += .09*math.exp(-17*t)*math.sin(tau*(55*t+.86*(1-math.exp(-44*t))))
        for beat in (.54, 1.52, 2.54, 3.52):
            for i in range(round(SR*.09)):
                t = i/SR
                pcm[(round((base+beat)*BEAT*SR)+i)%length] += rng.uniform(-.012,.012)*math.exp(-54*t)
    samples = array('h', (round(v*24000) for v in pcm))
    if sys.byteorder != 'little':
        samples.byteswap()
    with wave.open(str(dest), 'wb') as f:
        f.setparams((1,2,SR,0,'NONE','NONE'))
        f.writeframes(samples.tobytes())


if __name__ == '__main__':
    dest = Path(sys.argv[1] if len(sys.argv)>1 else '.local/晚自习.wav')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise SystemExit('已有同名文件，请指定新的 WAV 路径')
    write_loop(dest)
    print(dest)
