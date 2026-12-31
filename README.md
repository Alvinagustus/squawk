# Squawk

Say everything you have to do tonight and when you stop. A control tower treats each job as a plane, works out what won't fit, and asks which one to turn away.

**Try it:** https://squawk-b6wzq.sprites.app. Press "Take the 60 second test". It needs no login and no microphone.

## What it does

1. You talk. Each job gets a length, and a deadline if you gave one.
2. The tower answers out loud: "4 planes, and you're 20 minutes short. Which one do I turn away?"
3. You pick. It writes the message to whoever was waiting. You send it yourself.
4. It clears one job at a time. If a job runs over and breaks the night, it says so.
5. Close the page and it sleeps. It wakes itself at the minute your plan breaks, works out new times, and writes them down for when you come back. Tap "Notify me" and it tells you right then.
6. On your own copy, it remembers how long things really took. "Pay my taxes, you said 1 hour, but last time it took 1 hour and 35 minutes."

It never drops a job by itself, and it never writes to anyone but you.

## How it uses Sprites

- **It sets its own alarm.** The app works out when a plan will fail and points one Sprite automation at that minute. The Sprite wakes, checks, sets the next alarm and goes back to sleep. Nothing polls. See [watch.py](squawk/watch.py).
- **It keeps your nights on its own disk.** One SQLite file holds the plans, so what it knows about you lives in your Sprite.
- **It holds no provider keys.** Speech and the AI model are reached through Sprite connectors, which add the credentials outside the machine. The one key on its disk is one it makes itself, to sign its notifications.

## Who does what

The AI model only turns speech into a list of jobs and drafts the messages. Ordinary code does the sums, the order, the alarms and the comparison with last time. See [plan.py](squawk/plan.py) and [memory.py](squawk/memory.py).

## What was measured

I made up 80 nights with a script, in four rounds of 20, and had computer voices read them. Squawk had to say exactly how many minutes short each night was. The right answers came from trying every possible order.

| Exactly right | Round 1 | Round 2 | Round 3 | Round 4 | All 80 |
| --- | --- | --- | --- | --- | --- |
| Squawk, quiet room | 18 | 18 | 20 | 19 | 75 |
| The same AI model alone, quiet room | 19 | 20 | 19 | 20 | 78 |
| Squawk, three other people talking | 15 | 13 | 12 | 11 | 51 |
| The same AI model alone, three other people talking | 13 | 10 | 12 | 10 | 45 |

Every round used new nights, and Squawk was changed between rounds. [Every sentence and what was heard](https://squawk-b6wzq.sprites.app/static/results.html) is public, and the raw files are in [bench](bench).

What this doesn't show: the voices weren't human, and Squawk isn't better at sums than the model alone. Noise is its real weakness, which is why it shows every job it heard and lets you change it.

## Limits

- It speaks and understands English.
- It takes up to 15 jobs a night.
- Notifications come through your browser. On Android they should arrive with the browser closed. On a computer the browser has to be running, or they wait up to four hours for it to open. On an iPhone you have to add Squawk to your home screen first. Only Firefox on a computer has been tested. Without a notification, open the same link to see what it found.
- A real time counts only if you press "It's done" when you finish. Jobs marked more than an hour after the night ended are ignored.
- Anyone with a plan's link can open that plan. Guest plans are deleted after a day.

## Its first real night

The coding agent that built Squawk used it to plan the last evening of the build: an independent review, the fixes, the demo script, the submission text and the final checks. The times on the front page come from those jobs, marked done as each one finished.

## Install your own

Squawk is meant for one person. Your own copy uses your own accounts, and your nights stay in your own Sprite. You need the Fly.io command line tool, a Deepgram account and a model provider with an OpenAI-style chat API.

1. Create a Sprite: `fly sprites create my-squawk --skip-console`
2. In the Fly.io dashboard, add a Deepgram connector and a custom API connector for your model provider, and allow both for `my-squawk`. The custom API connector's base address should end where `/chat/completions` begins.
3. Find their gateway addresses: `fly sprites connectors list -s my-squawk`
4. Copy `env.example.sh` to `env.sh` and put the two addresses in it. Set `SQUAWK_MODEL` to your model's name.
5. From this folder, copy the files over and install:

   ```sh
   tar cz squawk run.sh watch.sh env.sh requirements.txt | fly sprites exec -s my-squawk --stdin -- sh -c 'mkdir -p ~/squawk && tar xz -C ~/squawk'
   fly sprites exec -s my-squawk -- sh -c 'cd ~/squawk && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'
   fly sprites services register http -s my-squawk --port 8080 -- /bin/sh /home/sprite/squawk/run.sh
   ```

6. Open the address from `fly sprites url -s my-squawk`. Leave it private if only you use it.
7. Set a monthly limit in dollars if you like: `fly sprites spend-limit set my-squawk 5`. This covers the Sprite, not your speech and model accounts.

### Let it learn your habits

Plan one night. The part of its address after `#` is the plan's id. Keep it:

```sh
fly sprites exec -s my-squawk -- sh -c 'cd ~/squawk && .venv/bin/python -m squawk.watch keep PLAN_ID'
```

From then on press "Start a new night" on a kept night, and the new one is kept and compared with your earlier ones. Use `forget` in place of `keep` to delete a night.

## Tests

`pip install -r requirements.txt pytest && pytest`

## Credits

Built for the Fly.io Hack-mas. The typeface is Schibsted Grotesk, under the [Open Font License](squawk/static/schibsted-LICENSE.txt).

Technical note: speech uses Deepgram nova-3 and aura-2. The model is DeepSeek V4.1 Flash, served by Nebius.
