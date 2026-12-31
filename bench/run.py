"""Speak 20 made-up nights, then compare two ways of answering "does it all fit?".

Squawk: transcribe, let the model list the jobs, add up the time in code.
Model alone: the same model reads the same transcript and does its own sums.

The voices are synthetic. The nights come from a fixed seed, and every one is reported.
Run on the Sprite, where the connectors are: python -m bench.run 2027 out.json
"""

import asyncio
import io
import itertools
import json
import math
import random
import sys
import wave
from array import array
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from squawk import ai
from squawk.plan import shortfall

NIGHTS, ZONE = 20, "America/New_York"
NOW = datetime(2026, 12, 30, 19, 10, tzinfo=ZoneInfo(ZONE))
VOICES = ["aura-2-thalia-en", "aura-2-apollo-en", "aura-2-draco-en", "aura-2-hyperion-en", "aura-2-luna-en"]
JOBS = {
    "taxes": "pay my taxes", "dentist": "call the dentist", "report": "send the report to my boss",
    "printer": "fix the printer", "laundry": "do the laundry", "dog": "walk the dog", "dishes": "wash the dishes",
    "essay": "finish my essay", "mom": "call my mom", "suitcase": "pack my suitcase", "plants": "water the plants",
    "slides": "finish the slides", "groceries": "order groceries", "invoice": "send the invoice",
    "bike": "fix my bike", "email": "answer the landlord's email",
}
LENGTHS = {5: "five minutes", 10: "ten minutes", 15: "fifteen minutes", 20: "twenty minutes", 25: "twenty five minutes",
           30: "half an hour", 40: "forty minutes", 45: "forty five minutes", 60: "an hour", 90: "an hour and a half"}
HOURS = "twelve one two three four five six seven eight nine ten eleven".split()
PAST = {0: "o'clock", 5: "oh five", 10: "ten", 15: "fifteen", 20: "twenty", 25: "twenty five", 30: "thirty",
        35: "thirty five", 40: "forty", 45: "forty five", 50: "fifty", 55: "fifty five"}


def spoken(at):
    return f"{HOURS[at.hour % 12]} {PAST[at.minute]}"


def night(rng):
    while True:
        jobs = [{"key": k, "minutes": rng.choice(list(LENGTHS)), "due": None} for k in rng.sample(list(JOBS), rng.randint(4, 6))]
        total = sum(j["minutes"] for j in jobs)
        stop = NOW + timedelta(minutes=total + rng.choice([-1, 1]) * rng.randrange(5, 50, 5))
        if total <= 235 and stop.date() == NOW.date() and stop > NOW + timedelta(minutes=40):
            break
    if rng.random() < 0.5:
        job = rng.choice(jobs)
        job["due"] = NOW + timedelta(minutes=rng.randrange(job["minutes"] + 5, job["minutes"] + 90, 5) // 5 * 5)
    parts = []
    for job in jobs:
        due = f", by {spoken(job['due'])}" if job["due"] else ""
        parts.append(rng.choice(["{0}, that's {1}{2}.", "{0}, {1}{2}.", "{0}, which takes {1}{2}."]).format(JOBS[job["key"]], LENGTHS[job["minutes"]], due))
    text = "Tonight I have to " + " Then ".join(parts) + f" I stop at {spoken(stop)}."
    return {"text": text, "jobs": jobs, "stop": stop, "short": truth(jobs, stop)}


def truth(jobs, stop):
    """Try every order. This does not use Squawk's own planner."""
    best = math.inf
    for order in itertools.permutations(jobs):
        at, worst = NOW, 0
        for job in order:
            at += timedelta(minutes=job["minutes"])
            worst = max(worst, (at - min(job["due"] or stop, stop)).total_seconds() / 60)
        best = min(best, worst)
    return round(best)


async def say(text, voice):
    response = await ai._post(f"{ai.SPEECH}/v1/speak", params={"model": voice, "encoding": "linear16", "container": "wav", "sample_rate": "16000"}, json={"text": text})
    with wave.open(io.BytesIO(response.content)) as clip:
        return array("h", clip.readframes(10**8))


def loudness(samples):
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def to_wav(samples):
    out = io.BytesIO()
    with wave.open(out, "wb") as clip:
        clip.setparams((1, 2, 16000, 0, "NONE", ""))
        clip.writeframes(samples.tobytes())
    return out.getvalue()


def in_a_crowd(clip, others, rng, snr=5):
    """Mix in three other people talking, 5 dB quieter than the speaker."""
    crowd = [0.0] * len(clip)
    for other in others:
        shift = rng.randrange(len(other))
        for i in range(len(clip)):
            crowd[i] += other[(i + shift) % len(other)]
    gain = loudness(clip) / loudness(crowd) / 10 ** (snr / 20)
    return array("h", (max(-32768, min(32767, int((s + c * gain) * 0.7))) for s, c in zip(clip, crowd)))


ALONE = """It is now {now}. The user says what they have to do tonight, how long each job takes, any deadlines, and when they stop.
They do one job at a time, in whatever order works best. Work out step by step whether everything can be finished in time.
Then, on the last line, write only JSON: {{"minutes_short": 0}} if everything fits, or the fewest minutes they are short by."""


async def check(item, clip):
    text = await ai.transcribe(to_wav(clip), "audio/wav")
    now = NOW.timestamp()
    result = {"heard": text}
    try:
        tasks, stop = await ai.split(text, now, ZONE)
        words = [t["title"].lower() for t in tasks]
        result["jobs_right"] = len(tasks) == len(item["jobs"]) and all(any(j["key"] in w for w in words) for j in item["jobs"])
        result["squawk"] = shortfall(tasks, now, stop) if stop else None
    except ai.ServiceError as error:
        result["jobs_right"], result["squawk"] = False, None
        result["error"] = str(error)
    reply = await ai._ask(ALONE.format(now=NOW.strftime("%A %H:%M")), text, 1500)
    try:
        result["alone"] = round(json.loads(reply[reply.rindex("{") : reply.rindex("}") + 1])["minutes_short"])
    except (ValueError, KeyError, TypeError):
        result["alone"] = None
    return result


async def main(seed, path):
    rng = random.Random(seed)
    nights = [night(rng) for _ in range(NIGHTS)]
    gate = asyncio.Semaphore(5)

    async def limited(work):
        async with gate:
            return await work

    clips = await asyncio.gather(*(limited(say(n["text"], VOICES[i % len(VOICES)])) for i, n in enumerate(nights)))
    noisy = [in_a_crowd(clip, [clips[(i + k) % NIGHTS] for k in (3, 7, 11)], rng) for i, clip in enumerate(clips)]
    quiet = await asyncio.gather(*(limited(check(n, c)) for n, c in zip(nights, clips)))
    crowd = await asyncio.gather(*(limited(check(n, c)) for n, c in zip(nights, noisy)))
    rows = [{"said": n["text"], "voice": VOICES[i % len(VOICES)], "truth": n["short"], "quiet": q, "crowd": c}
            for i, (n, q, c) in enumerate(zip(nights, quiet, crowd))]
    totals = {place: {who: sum(r[place][who] == r["truth"] for r in rows) for who in ("squawk", "alone")}
              | {"jobs_right": sum(r[place]["jobs_right"] for r in rows)} for place in ("quiet", "crowd")}
    report = {"ran_at": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"), "seed": seed, "nights": NIGHTS, "model": ai.MODEL, "totals": totals, "rows": rows}
    with open(path, "w") as file:
        json.dump(report, file, indent=1)
    print(json.dumps(totals))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), sys.argv[2]))
